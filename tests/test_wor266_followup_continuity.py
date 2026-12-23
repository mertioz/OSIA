"""WOR-266 physical Unified Chat follow-up and language regressions."""

from __future__ import annotations

import json
import types

from osia import conversations, desktop_scene
from osia.agent import OSIAAgent
from osia.chatgpt_account.app_server_client import _canonical_native_tools
from osia.execution_strategy import build_execution_strategy
from osia.goal_contract import goal_contract_from_semantic_mission
from osia.server import server
from osia.turn_context import (
    fixed_turn_context,
    persisted_language_drift_diagnostic,
    resolve_turn_context,
    response_language_drift,
)


MODEL = "gpt-5.6-terra"
MSI_REQUEST = "tu vois quoi sur la fenetre msi center ?"
DETAIL_FOLLOWUP = "donne plus de details"
STEAM_FOLLOWUP = "et sur steam ?"
MSI_ANSWER = (
    "Je vois MSI Center ouvert sur la page de surveillance matérielle. "
    "Les indicateurs affichent 23 % pour le processeur et 0 % pour le GPU."
)
STEAM_PHYSICAL_CANDIDATE = """Steam est ouvert en arrière-plan, sur la **Bibliothèque**.

- À gauche : le panneau **Library Filters** avec « Games and Software », puis des catégories comme *Players*, *Play State*, *Hardware*, *Support*, *Features*, *Language*, *Genre*, *Store Tags* et *Friends*.
- En haut : les menus **Steam**, **View**, **Friends**, **Games** et **Help**.
- Une notification en bas indique que le client Steam est déjà à jour.
- La zone principale de la bibliothèque est présente, mais son contenu détaillé n’est pas lisible dans l’observation actuelle."""


def _history(*, target: str = "msi") -> list[dict]:
    if target == "steam":
        user = STEAM_FOLLOWUP
        answer = "Je vois Steam ouvert sur la Bibliothèque et son panneau de filtres."
    else:
        user = MSI_REQUEST
        answer = MSI_ANSWER
    return [
        {"role": "user", "content": user, "_language": "fr"},
        {"role": "assistant", "content": answer, "_language": "fr"},
    ]


def _run_followup(
    user_text: str,
    history: list[dict],
    final: str,
    *,
    inject_internal: str = "",
) -> tuple[str, object, list[list[dict]]]:
    context = resolve_turn_context(user_text, history=history, saved_language="en")
    agent = OSIAAgent(lang="en")
    captured: list[list[dict]] = []

    def stream(self, _callback, *, on_first_token=None, guard=None):
        captured.append(self._wire_messages())
        if inject_internal:
            self.messages.append({
                "role": "user",
                "content": inject_internal,
                "_internal": True,
            })
        return final

    agent._stream_with_sentences = types.MethodType(stream, agent)
    result = agent.run(
        user_text,
        history=history,
        on_sentence=lambda _text: None,
        current_conversation_id="wor266-followup-conversation",
        turn_context=context,
    )
    return result, context, captured


def test_french_visual_request_accepts_verified_french_answer():
    context = resolve_turn_context(MSI_REQUEST, client_locale="fr-FR")

    assert context.canonical_language == "fr"
    assert response_language_drift(MSI_ANSWER, context) is None


def test_short_french_followup_keeps_french_conversational_language():
    final = "MSI Center affiche aussi les sections Monitor Center et Réglages."
    result, context, captured = _run_followup(
        DETAIL_FOLLOWUP, _history(), final,
    )

    assert context.canonical_language == "fr"
    assert result == final
    assert len(captured) == 1


def test_english_tool_receipt_never_poison_final_answer_validation():
    final = "Les valeurs visibles restent cohérentes avec la surveillance matérielle."
    receipt = (
        "The requested result was verified. IMAGE_INPUT_SENT "
        '{"reason_code":"semantic_desktop_surface_observed"}'
    )
    result, context, captured = _run_followup(
        DETAIL_FOLLOWUP,
        _history(),
        final,
        inject_internal=receipt,
    )

    assert result == final
    assert response_language_drift(final, context) is None
    assert len(captured) == 1


def test_english_execution_activity_is_not_final_answer_language_input():
    history = _history()
    history[-1]["_execution_trace_v1"] = {
        "events": [{
            "kind": "public_reasoning_summary",
            "summary": "Inspecting desktop environment and verifying result",
        }],
    }
    final = "La fenêtre observée présente les indicateurs matériels demandés."
    result, _context, captured = _run_followup(
        DETAIL_FOLLOWUP, history, final,
    )

    assert result == final
    assert "Inspecting desktop environment" not in json.dumps(
        captured, ensure_ascii=False,
    )


def test_followup_can_answer_from_previous_safe_assistant_evidence():
    final = "Le processeur était à 23 %, tandis que le GPU et le NPU étaient à 0 %."
    result, _context, captured = _run_followup(
        DETAIL_FOLLOWUP, _history(), final,
    )
    wire_text = json.dumps(captured[0], ensure_ascii=False)

    assert result == final
    assert MSI_ANSWER in wire_text
    assert "<tool_result>" not in wire_text


def test_fresh_visual_observation_remains_available_when_followup_needs_it():
    strategy = build_execution_strategy(
        DETAIL_FOLLOWUP,
        ("inspect_desktop_surfaces", "request_visual_observation"),
    )
    route = desktop_scene.bind_effective_model("chatgpt_account", MODEL)
    try:
        names = [item["name"] for item in _canonical_native_tools(strategy)]
    finally:
        desktop_scene.reset_effective_model(route)

    assert "inspect_desktop_surfaces" in names
    assert "request_visual_observation" in names


def test_explicit_user_language_switch_wins_over_french_history():
    context = resolve_turn_context(
        "Please continue in English and give more details.",
        history=_history(),
    )

    assert context.canonical_language == "en"
    assert context.source in {"explicit_request", "current_request"}


def test_turn_isolation_clears_visual_frames_without_context_amnesia():
    first_turn = desktop_scene.begin_desktop_turn()
    try:
        desktop_scene._VISUAL_FRAMES.get()["frame-msi"] = object()
    finally:
        desktop_scene.end_desktop_turn(first_turn)

    second_turn = desktop_scene.begin_desktop_turn()
    try:
        assert "frame-msi" not in desktop_scene._VISUAL_FRAMES.get()
    finally:
        desktop_scene.end_desktop_turn(second_turn)

    final = "Je peux préciser le rôle des indicateurs visibles dans MSI Center."
    result, _context, captured = _run_followup(
        DETAIL_FOLLOWUP, _history(), final,
    )
    assert result == final
    assert MSI_ANSWER in json.dumps(captured[0], ensure_ascii=False)


def test_previous_execution_control_frames_cannot_contaminate_new_turn():
    history = [
        *_history(),
        {
            "role": "assistant",
            "content": "PRIVATE OLD STREAM BUFFER",
            "_internal": True,
        },
        {
            "role": "user",
            "content": "<tool_result>PRIVATE OLD TOOL RESULT</tool_result>",
        },
    ]
    final = "Voici uniquement les précisions liées au résultat précédent."
    result, _context, captured = _run_followup(
        DETAIL_FOLLOWUP, history, final,
    )
    wire = json.dumps(captured[0], ensure_ascii=False)

    assert result == final
    assert "PRIVATE OLD STREAM BUFFER" not in wire
    assert "PRIVATE OLD TOOL RESULT" not in wire


def test_msi_visual_frame_cannot_cross_into_steam_turn():
    msi_turn = desktop_scene.begin_desktop_turn()
    try:
        desktop_scene._VISUAL_FRAMES.get()["frame-msi"] = {
            "application": "msi center",
        }
    finally:
        desktop_scene.end_desktop_turn(msi_turn)

    steam_turn = desktop_scene.begin_desktop_turn()
    try:
        assert desktop_scene._VISUAL_FRAMES.get() == {}
    finally:
        desktop_scene.end_desktop_turn(steam_turn)


def test_steam_followup_resolves_new_read_only_target():
    strategy = build_execution_strategy(
        STEAM_FOLLOWUP,
        ("inspect_desktop_surfaces", "request_visual_observation"),
    )
    contract = goal_contract_from_semantic_mission(strategy.mission)

    assert strategy.goal.target_object == "steam"
    assert strategy.goal.required_application == "steam"
    assert contract.nodes[0].read_only is True
    assert contract.nodes[0].mutation is False


def test_steam_answer_with_exact_english_ui_labels_remains_french():
    context = resolve_turn_context(STEAM_FOLLOWUP, history=_history())

    assert context.canonical_language == "fr"
    assert response_language_drift(STEAM_PHYSICAL_CANDIDATE, context) is None


def test_markdown_cannot_hide_a_genuine_foreign_final_sentence():
    context = fixed_turn_context("fr", source="wor266-markdown-guard")

    assert response_language_drift(
        "**The Application Is Ready And Stable.**", context,
    ) == "en"


def test_genuine_foreign_final_gets_one_repair_then_useful_fallback():
    context = fixed_turn_context("fr", source="wor266-language-diagnostic")
    agent = OSIAAgent(lang="fr")
    rounds = iter((
        "The application is ready and the visible status is stable.",
        "The second response still uses the wrong language.",
    ))
    calls = []

    def stream(self, _callback, *, on_first_token=None, guard=None):
        calls.append(self._wire_messages())
        return next(rounds)

    agent._stream_with_sentences = types.MethodType(stream, agent)
    final = agent.run(
        DETAIL_FOLLOWUP,
        history=_history(),
        on_sentence=lambda _text: None,
        turn_context=context,
    )

    assert len(calls) == 2
    assert final == "The application is ready and the visible status is stable."
    assert agent.last_run_diagnostic is not None
    assert agent.last_run_diagnostic["analysis_scope"] == (
        "user_facing_final_answer"
    )
    assert agent.last_run_diagnostic["expected_language"] == "fr"
    assert agent.last_run_diagnostic["detected_final_answer_language"] == "en"
    assert agent.last_run_diagnostic["analyzed_text_span"] == (
        "The second response still uses the wrong language."
    )
    assert agent.last_run_diagnostic["confidence"] >= 0.85
    assert agent.last_run_diagnostic["reason"] == (
        "foreign_assistant_prose_response"
    )
    durable = persisted_language_drift_diagnostic({
        **agent.last_run_diagnostic,
        "private_reasoning": "must not persist",
    })
    assert durable == {
        "schema_version": 1,
        "analysis_scope": "user_facing_final_answer",
        "expected_language": "fr",
        "detected_final_answer_language": "en",
        "analyzed_text_span": (
            "The second response still uses the wrong language."
        ),
        "confidence": agent.last_run_diagnostic["confidence"],
        "reason": "foreign_assistant_prose_response",
    }
    assert "private_reasoning" not in durable


def test_language_repair_diagnostic_is_durably_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr(conversations, "CONVERSATIONS_DIR", tmp_path)
    conversation = conversations.create_conversation()
    turn_meta = {
        "request_id": "desktop_req_wor266",
        "turn_id": "desktop_turn_wor266",
        "run_id": "desktop_turn_wor266",
        "provider_id": "chatgpt_account",
        "model_id": MODEL,
        "effective_reasoning": "auto",
        "user_message_id": "user_wor266",
        "assistant_message_id": "assistant_wor266",
        "_terminality_objective": "wor266_followup_terminal",
        "language": "fr",
        "_language_validation_diagnostic_v1": {
            "analysis_scope": "user_facing_final_answer",
            "expected_language": "fr",
            "detected_final_answer_language": "en",
            "analyzed_text_span": "The answer still uses the wrong language.",
            "confidence": 1.0,
            "reason": "foreign_assistant_prose_response",
            "private_reasoning": "must not persist",
        },
    }

    assert server._persist_accepted_user_message(
        conversation["id"], DETAIL_FOLLOWUP, turn_meta,
    )
    assert server._persist_completed_assistant_message(
        conversation["id"],
        "The answer is useful even if its presentation repair was imperfect.",
        turn_meta,
        {"event_id": "response_wor266", "sequence": 1},
        {"event_id": "terminal_wor266", "sequence": 2, "status": "done"},
    )
    stored = conversations.get_conversation(conversation["id"])["messages"][-1]
    durable = stored["_language_validation_diagnostic_v1"]
    assert durable["schema_version"] == 1
    assert durable["expected_language"] == "fr"
    assert durable["detected_final_answer_language"] == "en"
    assert durable["analyzed_text_span"] == (
        "The answer still uses the wrong language."
    )
    assert "private_reasoning" not in durable


def test_visual_capability_names_remain_available_without_old_seam_failure(
    monkeypatch,
):
    monkeypatch.setattr(
        "osia.model_capabilities._exact_account_metadata",
        lambda _model: {
            "id": MODEL,
            "provider": "chatgpt_account",
            "inputModalities": ["text", "image"],
        },
    )
    strategy = build_execution_strategy(
        MSI_REQUEST,
        ("inspect_desktop_surfaces", "request_visual_observation"),
    )
    route = desktop_scene.bind_effective_model("chatgpt_account", MODEL)
    try:
        names = [item["name"] for item in _canonical_native_tools(strategy)]
    finally:
        desktop_scene.reset_effective_model(route)

    assert "inspect_desktop_surfaces" in names
    assert "request_visual_observation" in names
