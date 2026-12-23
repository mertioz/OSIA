from __future__ import annotations

import itertools
import time

import pytest

from osia.computer_use_v4_integration import (
    computer_use_v4_test_scope,
    computer_use_v4_turn_scope,
)
from osia.execution_strategy import (
    build_execution_strategy,
    derive_semantic_mission,
    tool_preflight,
)
from osia.goal_contract import goal_contract_from_semantic_mission
from osia.goal_contract_v2 import (
    GoalContractV2ValidationError,
    compare_v1_v2_contracts,
    goal_contract_v2_evaluation_scope,
    goal_contract_v2_from_model_proposal,
    semantic_mission_from_goal_contract_v2,
    semantic_v2_equivalence_score,
)


ENTITIES = tuple(f"Synthetic Entity {index:03d}" for index in range(8))
LOCATE_MODES = (
    "implicit_locate",
    "explicit_search",
    "explicit_typing",
    "already_visible",
    "scroll_needed",
)
PUNCTUATION = ("commas", "semicolons", "extra_clause")
LANGUAGES = ("en", "fr")

TOOLS = {
    "computer_screenshot", "computer_observation", "computer_click",
    "computer_type", "computer_scroll", "computer_actions",
}


def _request(entity: str, language: str, mode: str, punctuation: str) -> str:
    if language == "fr":
        locate = {
            "implicit_locate": f"localise {entity} et ouvre ses détails",
            "explicit_search": f"utilise la recherche pour {entity} puis ouvre ses détails",
            "explicit_typing": f"saisis {entity} dans la recherche et ouvre ses détails",
            "already_visible": f"{entity} est déjà visible ; ouvre ses détails",
            "scroll_needed": f"fais défiler si nécessaire pour ouvrir les détails de {entity}",
        }[mode]
        base = (
            f"Dans AppX, atteins Library, {locate}; si l'action principale est "
            "disponible exécute-la, sinon utilise l'alternative disponible"
        )
        harmless = " en conservant le même compte"
    else:
        locate = {
            "implicit_locate": f"locate {entity} and open its details",
            "explicit_search": f"use search for {entity} and open its details",
            "explicit_typing": f"enter {entity} in search and open its details",
            "already_visible": f"{entity} is already visible; open its details",
            "scroll_needed": f"scroll if needed to open {entity} details",
        }[mode]
        base = (
            f"Inside AppX, reach Library, {locate}; when the primary action is "
            "available use it, otherwise use the available fallback"
        )
        harmless = " while keeping the same account"
    if punctuation == "semicolons":
        return base.replace(", ", "; ")
    if punctuation == "extra_clause":
        return base + harmless
    return base


def _proposal(entity: str, mode: str) -> dict:
    constraints = []
    if mode in {"explicit_search", "explicit_typing"}:
        constraints.append({
            "kind": "explicit_method_constraint",
            "value": (
                "use_requested_search"
                if mode == "explicit_search" else
                "enter_target_in_requested_search"
            ),
            "source": "user_objective",
        })
    return {"goals": [
        {
            "goal_id": "goal_surface",
            "intent_family": "reach_surface",
            "semantic_target": "library",
            "required_application": "appx",
            "required_surface": "library",
            "required_account": "",
            "desired_state": "library_surface_reached",
            "observable_postcondition": "AppX visibly shows the Library surface",
            "explicit_constraints": [],
            "side_effect_class": "reversible_local",
            "depends_on": "",
            "conditional_mode": "",
            "branches": [],
        },
        {
            "goal_id": "goal_details",
            "intent_family": "open_target_details",
            "semantic_target": entity,
            "required_application": "appx",
            "required_surface": "library",
            "required_account": "",
            "desired_state": "target_details_open",
            "observable_postcondition": f"{entity} details are visibly open in AppX Library",
            "explicit_constraints": constraints,
            "side_effect_class": "reversible_local",
            "depends_on": "goal_surface",
            "conditional_mode": "",
            "branches": [],
        },
        {
            "goal_id": "goal_conditional",
            "intent_family": "conditional_outcome",
            "semantic_target": entity,
            "required_application": "appx",
            "required_surface": "library",
            "required_account": "",
            "desired_state": "exactly_one_supported_outcome_applied",
            "observable_postcondition": "exactly one grounded supported branch is complete",
            "explicit_constraints": [],
            "side_effect_class": "external_mutation",
            "depends_on": "goal_details",
            "conditional_mode": "exactly_one_observed_branch",
            "branches": [
                {
                    "branch_id": "branch_primary",
                    "predicate": "primary_action_available",
                    "desired_effect": "apply_primary_action",
                    "priority": 0,
                    "fallback": False,
                },
                {
                    "branch_id": "branch_fallback",
                    "predicate": "primary_action_unavailable AND fallback_action_available",
                    "desired_effect": "apply_fallback_action",
                    "priority": 1,
                    "fallback": True,
                },
            ],
        },
    ]}


def _contract(request: str, entity: str, mode: str):
    return goal_contract_v2_from_model_proposal(
        request,
        _proposal(entity, mode),
        execution_binding={
            "conversation_id": "comparison",
            "request_id": "comparison",
            "turn_id": "comparison",
            "run_id": "comparison",
            "provider_id": "fixture",
            "model_id": "fixture",
        },
        compiler_provenance={
            "compiler": "fixture_structured_proposal",
            "provider_id": "fixture",
            "model_id": "fixture",
        },
    )


CASES = tuple(itertools.product(
    ENTITIES, LANGUAGES, LOCATE_MODES, PUNCTUATION,
))


@pytest.mark.parametrize(("entity", "language", "mode", "punctuation"), CASES)
def test_v2_large_metamorphic_family_is_semantic_not_procedural(
    entity: str,
    language: str,
    mode: str,
    punctuation: str,
) -> None:
    request = _request(entity, language, mode, punctuation)
    v2 = _contract(request, entity, mode)
    expected = _contract(request, entity, mode)
    v1 = goal_contract_from_semantic_mission(derive_semantic_mission(request))
    comparison = compare_v1_v2_contracts(v1, v2)

    assert semantic_v2_equivalence_score(v2, expected) == 1.0
    assert comparison["v2_malformed"] is False
    assert comparison["v2_procedural_goal_count"] == 0
    assert comparison["v2_conditional_goal_count"] == 1
    assert comparison["v2_constraints_preserved"] is True
    assert [goal.intent_family for goal in v2.goals] == [
        "reach_surface", "open_target_details", "conditional_outcome",
    ]
    assert [goal.semantic_target for goal in v2.goals] == [
        "library", entity, entity,
    ]
    mission = semantic_mission_from_goal_contract_v2(v2)
    assert [node.requested_action for node in mission.action_nodes] == [
        "navigate", "open", "activate",
    ]
    assert all(
        node.requested_action not in {"type", "scroll", "keypress"}
        for node in mission.action_nodes
    )


def test_v2_evaluation_scope_is_fail_closed_and_v1_remains_callable() -> None:
    request = _request(ENTITIES[0], "en", "implicit_locate", "commas")
    contract = _contract(request, ENTITIES[0], "implicit_locate")
    baseline = derive_semantic_mission(request)

    with goal_contract_v2_evaluation_scope(contract):
        strategy = build_execution_strategy(request, TOOLS)
        assert strategy.mission.fingerprint == contract.fingerprint[:24]
        with pytest.raises(GoalContractV2ValidationError) as exc:
            build_execution_strategy(request + " changed", TOOLS)
        assert "v2_objective_binding_mismatch" in exc.value.errors

    assert derive_semantic_mission(request).fingerprint == baseline.fingerprint


def test_v2_rejects_micro_action_goal_families() -> None:
    request = "synthetic semantic objective"
    proposal = _proposal(ENTITIES[0], "implicit_locate")
    proposal["goals"][1]["intent_family"] = "type"
    with pytest.raises(GoalContractV2ValidationError) as exc:
        goal_contract_v2_from_model_proposal(request, proposal)
    assert "procedural_intent_family_forbidden" in exc.value.errors


def test_v2_rejects_state_changes_mislabeled_read_only() -> None:
    request = "synthetic semantic objective"
    proposal = _proposal(ENTITIES[0], "implicit_locate")
    proposal["goals"][0]["side_effect_class"] = "read_only"
    with pytest.raises(GoalContractV2ValidationError) as exc:
        goal_contract_v2_from_model_proposal(request, proposal)
    assert "state_changing_goal_marked_read_only" in exc.value.errors


def test_v2_requires_one_conditional_fallback() -> None:
    request = "synthetic semantic objective"
    proposal = _proposal(ENTITIES[0], "implicit_locate")
    for branch in proposal["goals"][2]["branches"]:
        branch["fallback"] = False
    with pytest.raises(GoalContractV2ValidationError) as exc:
        goal_contract_v2_from_model_proposal(request, proposal)
    assert "conditional_fallback_invalid" in exc.value.errors


def test_v2_allows_model_selected_intermediate_actions_without_completing_goal() -> None:
    request = _request(ENTITIES[0], "en", "implicit_locate", "commas")
    contract = _contract(request, ENTITIES[0], "implicit_locate")
    with goal_contract_v2_evaluation_scope(contract):
        strategy = build_execution_strategy(request, TOOLS)
    first = strategy.mission.action_nodes[0]
    first.status = "succeeded"
    strategy.proven_postconditions[first.observable_success_postcondition] = (
        "fixture_surface_visible"
    )
    assert strategy.goal is strategy.mission.action_nodes[1]

    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="v2-eval", turn_id="v2-eval-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        click = tool_preflight(
            "computer_click",
            {
                "frame_id": "frame-current", "x": 100, "y": 100,
                "intent": "activate the relevant search control",
            },
            strategy=strategy,
        )
        typed = tool_preflight(
            "computer_type",
            {
                "frame_id": "frame-current", "text": ENTITIES[0],
                "intent": "enter the semantic target",
            },
            strategy=strategy,
        )

    assert click is not None and click.allowed is True
    assert typed is not None and typed.allowed is True
    assert strategy.goal.status != "succeeded"


def _runtime_contract(*, conditional: bool = False, two_goals: bool = False):
    request = "Synthetic runtime semantic objective"
    goals = []
    if two_goals:
        goals.append({
            "goal_id": "goal_surface",
            "intent_family": "reach_surface",
            "semantic_target": "library",
            "required_application": "appx",
            "required_surface": "library",
            "required_account": "",
            "desired_state": "library_surface_reached",
            "observable_postcondition": "AppX visibly shows Library",
            "explicit_constraints": [],
            "side_effect_class": "reversible_local",
            "depends_on": "",
            "conditional_mode": "",
            "branches": [],
        })
    goals.append({
        "goal_id": "goal_outcome",
        "intent_family": (
            "conditional_outcome" if conditional else "open_target_details"
        ),
        "semantic_target": "Synthetic Target",
        "required_application": "appx",
        "required_surface": "library",
        "required_account": "",
        "desired_state": (
            "one_supported_branch_applied"
            if conditional else "target_details_open"
        ),
        "observable_postcondition": (
            "exactly one grounded supported branch is complete"
            if conditional else "Synthetic Target details are visibly open"
        ),
        "explicit_constraints": [],
        "side_effect_class": (
            "external_mutation" if conditional else "reversible_local"
        ),
        "depends_on": "goal_surface" if two_goals else "",
        "conditional_mode": (
            "exactly_one_observed_branch" if conditional else ""
        ),
        "branches": ([
            {
                "branch_id": "branch_primary",
                "predicate": "primary_action_available",
                "desired_effect": "apply_primary_action",
                "priority": 0,
                "fallback": False,
            },
            {
                "branch_id": "branch_fallback",
                "predicate": (
                    "primary_action_unavailable AND fallback_action_available"
                ),
                "desired_effect": "apply_fallback_action",
                "priority": 1,
                "fallback": True,
            },
        ] if conditional else []),
    })
    contract = goal_contract_v2_from_model_proposal(
        request,
        {"goals": goals},
        execution_binding={
            "conversation_id": "runtime-conversation",
            "request_id": "runtime-request",
            "turn_id": "runtime-turn",
            "run_id": "runtime-run",
            "provider_id": "chatgpt_account",
            "model_id": "gpt-5.6-terra",
        },
        compiler_provenance={
            "compiler": "fixture_structured_proposal",
            "provider_id": "fixture",
            "model_id": "fixture",
        },
    )
    with goal_contract_v2_evaluation_scope(contract):
        strategy = build_execution_strategy(request, TOOLS)
    return strategy


def _goal_evidence(
    strategy,
    goal_id: str,
    *,
    captured_at: float | None = None,
    phase: str = "post_dispatch",
    authoritative: bool = False,
    turn_id: str = "runtime-turn",
) -> dict:
    runtime = strategy.semantic_goal_v2_runtime()
    goal = runtime["goals"][goal_id]
    now = float(captured_at or time.time())
    return {
        "evidence_purpose": "semantic_goal",
        "semantic_goal_id": goal_id,
        "semantic_target": goal["semantic_target"],
        "required_application": goal["required_application"],
        "required_surface": goal["required_surface"],
        "postcondition": goal["observable_postcondition"],
        "conversation_id": "runtime-conversation",
        "turn_id": turn_id,
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-terra",
        "freshness": "fresh",
        "frame_id": "v4frame-runtime",
        "v4_loop_id": "v4loop-runtime",
        "native_window_id": "101",
        "window_generation": "generation-runtime",
        "captured_at": now,
        "expires_at": now + 120.0,
        "evidence_phase": phase,
        "authoritative_postcondition_verified": authoritative,
    }


def _method(strategy, *, intent: str = "open Synthetic Target"):
    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="runtime-conversation", turn_id="runtime-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        decision = tool_preflight(
            "computer_click",
            {
                "frame_id": "v4frame-runtime",
                "x": 100,
                "y": 100,
                "intent": intent,
            },
            strategy=strategy,
        )
    assert decision is not None and decision.allowed is True
    return decision


def _verify_method_effect(strategy, decision) -> float:
    attempt = strategy.attempt_by_id(decision.attempt_id)
    assert attempt is not None
    observed_at = float(attempt.dispatched_at) + 1.0
    assert strategy.record_semantic_goal_v2_action_effect(
        decision.attempt_id,
        evidence="actiontruth:verified",
        observed_at=observed_at,
        evidence_kind="actiontruth_verified_dispatch_result",
    )
    return observed_at


def test_v2_useful_progress_keeps_goal_pending_without_failure_or_success() -> None:
    strategy = _runtime_contract()
    decision = _method(strategy)
    observed_at = _verify_method_effect(strategy, decision)
    state = strategy.record_semantic_goal_v2_observation(
        goal_id="goal_outcome",
        status="not_satisfied",
        evidence="frame:progress",
        evidence_details=_goal_evidence(
            strategy, "goal_outcome", captured_at=observed_at + 1.0,
        ),
    )

    runtime = strategy.semantic_goal_v2_runtime()["goals"]["goal_outcome"]
    assert state == "goal_pending"
    assert runtime["status"] == "pending"
    assert runtime["progress_receipts"][-1]["status"] == "not_satisfied"
    assert strategy.succeeded is False
    assert strategy.terminal_blocker == ""


def test_v2_wrong_goal_evidence_is_rejected() -> None:
    strategy = _runtime_contract(two_goals=True)
    state = strategy.record_semantic_goal_v2_observation(
        goal_id="goal_outcome",
        status="satisfied",
        evidence="frame:wrong-goal",
        evidence_details=_goal_evidence(strategy, "goal_outcome"),
    )

    assert state == "goal_evidence_invalid"
    assert strategy.proven_postconditions == {}


def test_v2_old_goal_evidence_is_rejected_after_frontier_advances() -> None:
    strategy = _runtime_contract(two_goals=True)
    first = strategy.record_semantic_goal_v2_observation(
        goal_id="goal_surface",
        status="satisfied",
        evidence="frame:first-goal",
        evidence_details=_goal_evidence(
            strategy,
            "goal_surface",
            phase="pre_dispatch",
            authoritative=True,
        ),
    )
    replay = strategy.record_semantic_goal_v2_observation(
        goal_id="goal_surface",
        status="satisfied",
        evidence="frame:old-goal",
        evidence_details=_goal_evidence(
            strategy,
            "goal_surface",
            phase="pre_dispatch",
            authoritative=True,
        ),
    )

    assert first == "goal_satisfied"
    assert strategy.semantic_goal_v2_runtime()["active_goal_id"] == "goal_outcome"
    assert replay == "goal_evidence_invalid"


def test_v2_same_uncertain_action_is_not_replayed() -> None:
    strategy = _runtime_contract()
    decision = _method(strategy)
    strategy.record(
        decision,
        "ambiguous",
        failure_reason="effect_possible_postcondition_unknown",
    )

    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="runtime-conversation", turn_id="runtime-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        replay = tool_preflight(
            "computer_click",
            {
                "frame_id": "v4frame-runtime",
                "x": 100,
                "y": 100,
                "intent": "open Synthetic Target",
            },
            strategy=strategy,
        )

    assert replay is not None and replay.allowed is False
    assert replay.reason_code == "ambiguous_effect_requires_reconciliation"


def test_v2_different_progress_action_allowed_after_effect_reconciliation() -> None:
    strategy = _runtime_contract()
    decision = _method(strategy)
    attempt = strategy.record(
        decision,
        "ambiguous",
        failure_reason="effect_possible_postcondition_unknown",
    )
    assert attempt is not None
    observed_at = float(attempt.dispatched_at) + 1.0
    assert strategy.reconcile(
        succeeded=True,
        evidence="frame:action-effect",
        evidence_details={
            "postcondition": attempt.primitive_postcondition,
            "observed_at": observed_at,
        },
    )
    assert strategy.record_semantic_goal_v2_action_effect(
        decision.attempt_id,
        evidence="frame:action-effect",
        observed_at=observed_at,
        evidence_kind="v4_grounded_action_effect",
    )

    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="runtime-conversation", turn_id="runtime-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        different = tool_preflight(
            "computer_scroll",
            {
                "frame_id": "v4frame-next",
                "direction": "down",
                "amount": 3,
                "intent": "reveal more current results",
            },
            strategy=strategy,
        )

    assert different is not None and different.allowed is True
    assert strategy.succeeded is False


def test_v2_conditional_no_executed_branch_is_truthfully_blocked() -> None:
    strategy = _runtime_contract(conditional=True)
    decision = _method(strategy, intent="inspect available choices")
    observed_at = _verify_method_effect(strategy, decision)
    state = strategy.record_semantic_goal_v2_observation(
        goal_id="goal_outcome",
        status="satisfied",
        evidence="frame:no-branch",
        evidence_details=_goal_evidence(
            strategy, "goal_outcome", captured_at=observed_at + 1.0,
        ),
    )

    assert state == "conditional_branch_effect_not_grounded"
    assert strategy.succeeded is False


def test_v2_conditional_branch_proposed_but_not_executed_cannot_succeed() -> None:
    strategy = _runtime_contract(conditional=True)
    _method(strategy, intent="apply_primary_action")
    state = strategy.record_semantic_goal_v2_observation(
        goal_id="goal_outcome",
        status="satisfied",
        evidence="frame:proposal-only",
        evidence_details=_goal_evidence(strategy, "goal_outcome"),
    )

    assert state == "goal_completion_missing_effect_witness"
    assert strategy.succeeded is False


def test_v2_executed_conditional_branch_without_final_state_stays_pending() -> None:
    strategy = _runtime_contract(conditional=True)
    decision = _method(strategy, intent="apply_fallback_action")
    observed_at = _verify_method_effect(strategy, decision)
    state = strategy.record_semantic_goal_v2_observation(
        goal_id="goal_outcome",
        status="not_satisfied",
        evidence="frame:branch-outcome-absent",
        evidence_details=_goal_evidence(
            strategy, "goal_outcome", captured_at=observed_at + 1.0,
        ),
    )

    assert state == "goal_pending"
    assert strategy.succeeded is False


def test_v2_executed_conditional_branch_needs_grounded_final_completion() -> None:
    strategy = _runtime_contract(conditional=True)
    decision = _method(strategy, intent="apply_fallback_action")
    observed_at = _verify_method_effect(strategy, decision)
    state = strategy.record_semantic_goal_v2_observation(
        goal_id="goal_outcome",
        status="satisfied",
        evidence="frame:branch-outcome-present",
        evidence_details=_goal_evidence(
            strategy, "goal_outcome", captured_at=observed_at + 1.0,
        ),
    )

    runtime = strategy.semantic_goal_v2_runtime()["goals"]["goal_outcome"]
    assert state == "goal_satisfied"
    assert runtime["completion_receipt"]["executed_branch_id"] == (
        "branch_fallback"
    )
    assert strategy.succeeded is True


def test_v2_genuine_preexisting_state_can_suppress_mutation_only_with_authority() -> None:
    strategy = _runtime_contract()
    rejected = strategy.record_semantic_goal_v2_observation(
        goal_id="goal_outcome",
        status="satisfied",
        evidence="frame:unverified-preexisting",
        evidence_details=_goal_evidence(
            strategy, "goal_outcome", phase="pre_dispatch",
        ),
    )
    accepted = strategy.record_semantic_goal_v2_observation(
        goal_id="goal_outcome",
        status="satisfied",
        evidence="frame:authoritative-preexisting",
        evidence_details=_goal_evidence(
            strategy,
            "goal_outcome",
            phase="pre_dispatch",
            authoritative=True,
        ),
    )

    assert rejected == "goal_completion_missing_effect_witness"
    assert accepted == "goal_satisfied"
    assert strategy.preview(next(iter(strategy._mechanisms.values()))).reason_code == (
        "postcondition_already_satisfied"
    )


def test_v2_generic_completion_authority_cannot_bypass_grounded_goal_path() -> None:
    strategy = _runtime_contract()
    postcondition = strategy.goal.observable_success_postcondition

    assert not strategy.verify_postcondition(
        "provider-prose-or-method-receipt",
        postcondition=postcondition,
    )
    assert strategy.succeeded is False


class _V2ProjectionController:
    def __init__(self, strategy) -> None:
        self.strategy = strategy
        self.typed = []
        self.proven = []

    def snapshot(self):
        runtime = self.strategy.semantic_goal_v2_runtime()
        return {
            "execution_binding": runtime["execution_binding"],
            "required_postconditions": list(
                self.strategy.required_postconditions
            ),
        }

    def record_typed_evidence(self, **kwargs):
        self.typed.append(dict(kwargs))

    def prove_postcondition(self, postcondition, evidence):
        self.proven.append((postcondition, evidence))
        return True

    def reconcile_unknown(self, *args, **kwargs):
        return None

    def set_strategy_snapshot(self, snapshot):
        self.snapshot_value = snapshot


def test_v2_false_success_e_claim_without_branch_dispatch_is_rejected() -> None:
    from osia.agent import OSIAAgent

    strategy = _runtime_contract(conditional=True)
    runtime = strategy.semantic_goal_v2_runtime()
    binding = runtime["execution_binding"]
    strategy.bind_goal_contract(goal_contract_from_semantic_mission(
        strategy.mission,
        execution_binding={**binding, "effective_reasoning": "low"},
    ))
    now = time.time()
    strategy._latest_desktop_observation["visual_evidence_history"] = [{
        "frame_id": "v4frame-e-false-success",
        "v4_loop_id": "v4loop-e-false-success",
        "conversation_id": binding["conversation_id"],
        "turn_id": binding["turn_id"],
        "provider_id": binding["provider_id"],
        "model_id": binding["model_id"],
        "application": "appx",
        "window_generation": "generation-e",
        "native_window_id": "101",
        "image_input_sent": True,
        "image_input_consumed": True,
        "authoritative_postcondition_verified": False,
    }]
    goal = strategy.goal
    assert strategy.stage_v4_grounded_observation({
        **binding,
        "v4_loop_id": "v4loop-e-false-success",
        "frame_id": "v4frame-e-false-success",
        "window_generation": "generation-e",
        "native_window_id": "101",
        "captured_at": now,
        "expires_at": now + 120.0,
        "postcondition": goal.observable_success_postcondition,
        "evidence_purpose": "semantic_goal",
        "status": "satisfied",
        "observed_state": "A branch is merely available, not executed.",
    })
    controller = _V2ProjectionController(strategy)
    agent = object.__new__(OSIAAgent)

    projected = agent._project_v4_grounded_observation(
        controller,
        strategy,
        segment_strategy="provider_initial",
        segment_postcondition="",
    )

    assert projected is False
    assert strategy.attempts == []
    assert strategy.proven_postconditions == {}
    assert strategy.succeeded is False
    assert controller.proven == []
    assert controller.typed[-1]["reason_code"] == (
        "goal_completion_missing_effect_witness"
    )
    preview = strategy.preview(next(iter(strategy._mechanisms.values())))
    assert preview.reason_code != "postcondition_already_satisfied"


def _freeze_v2_method(strategy):
    decision = _method(strategy, intent="open search field")
    attempt = strategy.record(
        decision,
        "ambiguous",
        failure_reason="effect_possible_postcondition_unknown",
    )
    assert attempt is not None and strategy.frozen_reason
    return decision, attempt


def _release_with_consumed_frame(
    strategy,
    attempt,
    *,
    conversation_id: str = "runtime-conversation",
    turn_id: str = "runtime-turn",
    expires_delta: float = 120.0,
):
    captured_at = float(attempt.dispatched_at) + 1.0
    strategy._latest_desktop_observation["visual_evidence_history"] = [{
        "frame_id": "v4frame-refreshed",
        "v4_loop_id": "v4loop-refreshed",
        "conversation_id": conversation_id,
        "turn_id": turn_id,
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-terra",
        "native_window_id": "101",
        "window_generation": "generation-refreshed",
        "captured_at": captured_at,
        "expires_at": time.time() + expires_delta,
        "image_input_sent": True,
        "image_input_consumed": True,
    }]
    return strategy.release_semantic_goal_v2_after_consumed_frame(
        previous_strategy_attempt_id=attempt.attempt_id,
        previous_tool_attempt_id="durable-attempt-1",
        previous_action_id="action-1",
        unresolved_action_ids=("action-1",),
        provider_id="chatgpt_account",
        model_id="gpt-5.6-terra",
    )


def test_v2_consumed_fresh_frame_allows_different_progress_without_verdict() -> None:
    strategy = _runtime_contract()
    _decision, attempt = _freeze_v2_method(strategy)
    receipt = _release_with_consumed_frame(strategy, attempt)

    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="runtime-conversation", turn_id="runtime-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        different = tool_preflight(
            "computer_scroll",
            {
                "frame_id": "v4frame-refreshed",
                "direction": "down",
                "amount": 3,
                "intent": "reveal current results",
            },
            strategy=strategy,
        )

    next_attempt = strategy.attempt_by_id(different.attempt_id)
    assert receipt["purpose"] == "current_state_refreshed_after_effect"
    assert different is not None and different.allowed is True
    assert next_attempt is not None
    assert next_attempt.state_refreshed_after_action_ids == ["action-1"]
    assert strategy.succeeded is False
    assert strategy.proven_postconditions == {}
    runtime = strategy.semantic_goal_v2_runtime()["goals"]["goal_outcome"]
    assert runtime["action_effect_receipts"] == []


def test_v2_consumed_fresh_frame_still_blocks_same_uncertain_effect() -> None:
    strategy = _runtime_contract()
    _decision, attempt = _freeze_v2_method(strategy)
    assert _release_with_consumed_frame(strategy, attempt)

    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="runtime-conversation", turn_id="runtime-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        replay = tool_preflight(
            "computer_click",
            {
                "frame_id": "v4frame-refreshed",
                "x": 124,
                "y": 121,
                "intent": "focus the visible input control",
            },
            strategy=strategy,
        )

    assert replay is not None and replay.allowed is False
    assert replay.reason_code == (
        "mechanism_retired_after_outcome_unknown_state_refreshed"
    )


def test_v2_without_fresh_post_action_frame_keeps_global_mutation_freeze() -> None:
    strategy = _runtime_contract()
    _decision, attempt = _freeze_v2_method(strategy)

    released = strategy.release_semantic_goal_v2_after_consumed_frame(
        previous_strategy_attempt_id=attempt.attempt_id,
        previous_tool_attempt_id="durable-attempt-1",
        previous_action_id="action-1",
        unresolved_action_ids=("action-1",),
        provider_id="chatgpt_account",
        model_id="gpt-5.6-terra",
    )

    assert released == {}
    assert strategy.frozen_reason == "effect_possible_postcondition_unknown"


def test_v2_consumed_frame_before_ambiguity_transition_still_releases_gate() -> None:
    strategy = _runtime_contract()
    decision = _method(strategy, intent="open search field")
    attempt = strategy.attempt_by_id(decision.attempt_id)
    assert attempt is not None and attempt.status == "selected"
    assert _release_with_consumed_frame(strategy, attempt)

    strategy.record(
        decision,
        "ambiguous",
        failure_reason="effect_possible_postcondition_unknown",
    )

    assert strategy.frozen_reason == ""
    assert strategy.succeeded is False
    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="runtime-conversation", turn_id="runtime-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        same = tool_preflight(
            "computer_click",
            {
                "frame_id": "v4frame-refreshed",
                "x": 120,
                "y": 120,
                "intent": "focus the input",
            },
            strategy=strategy,
        )
    assert same is not None and same.allowed is False
    assert "outcome_unknown_state_refreshed" in same.reason_code


@pytest.mark.parametrize(
    ("conversation_id", "turn_id", "expires_delta"),
    (
        ("wrong-conversation", "runtime-turn", 120.0),
        ("runtime-conversation", "wrong-turn", 120.0),
        ("runtime-conversation", "runtime-turn", -1.0),
    ),
)
def test_v2_wrong_turn_or_stale_frame_cannot_release_continuation(
    conversation_id: str,
    turn_id: str,
    expires_delta: float,
) -> None:
    strategy = _runtime_contract()
    _decision, attempt = _freeze_v2_method(strategy)

    assert _release_with_consumed_frame(
        strategy,
        attempt,
        conversation_id=conversation_id,
        turn_id=turn_id,
        expires_delta=expires_delta,
    ) == {}
    assert strategy.frozen_reason


def test_v2_current_state_refresh_does_not_resolve_terminal_actiontruth(
    tmp_path,
) -> None:
    from osia.turn_terminality import TurnTerminalityController

    controller = TurnTerminalityController(
        turn_id="runtime-turn",
        objective="Synthetic runtime semantic objective",
        required_postconditions=("Synthetic Target details are visibly open",),
        execution_required=True,
        storage_dir=tmp_path,
    )
    controller.record_typed_evidence(
        outcome="outcome_unknown",
        evidence="possible effect",
        postcondition="the intended control is active",
        attempt_id="durable-attempt-1",
        reason_code="postcondition_not_observed",
    )
    now = time.time()
    receipt = {
        "purpose": "current_state_refreshed_after_effect",
        "previous_tool_attempt_id": "durable-attempt-1",
        "previous_action_id": "action-1",
        "refreshed_action_ids": ["action-1"],
        "turn_id": "runtime-turn",
        "frame_id": "v4frame-refreshed",
        "v4_loop_id": "v4loop-refreshed",
        "native_window_id": "101",
        "window_generation": "generation-refreshed",
        "captured_at": now,
        "expires_at": now + 120.0,
        "captured_after_dispatch": True,
        "image_consumed_by_same_model": True,
        "effect_verified": False,
        "goal_satisfied": False,
    }

    assert controller.record_current_state_refresh(
        "durable-attempt-1", receipt,
    )
    controller.set_strategy_frontier(("direct:computer_use_v4:goal_outcome",))
    decision = controller.evaluate(
        provider_route="chatgpt_account:gpt-5.6-terra",
    )
    invocation_id = controller.begin_invocation(
        provider_route="chatgpt_account:gpt-5.6-terra",
        strategy_id=decision.next_strategy,
        postcondition=decision.postcondition,
    )
    snapshot = controller.snapshot()
    unknown = snapshot["unknown_effects"]["durable-attempt-1"]
    assert unknown["outcome"] == "outcome_unknown"
    assert unknown["current_state_refresh"]["effect_verified"] is False
    assert snapshot["proven_postconditions"] == {}
    assert decision.action == "continue"
    assert decision.next_strategy == "direct:computer_use_v4:goal_outcome"
    assert invocation_id.startswith("inv_")


def test_v2_refresh_carries_from_active_attempt_into_unknown_effect(
    tmp_path,
) -> None:
    from osia.turn_terminality import TurnTerminalityController

    controller = TurnTerminalityController(
        turn_id="runtime-active-race",
        objective="Synthetic active receipt race",
        required_postconditions=("Synthetic Target details are visibly open",),
        execution_required=True,
        storage_dir=tmp_path,
    )
    controller.set_attempt_state("durable-active", status="active")
    now = time.time()
    receipt = {
        "purpose": "current_state_refreshed_after_effect",
        "previous_tool_attempt_id": "durable-active",
        "previous_action_id": "action-active",
        "refreshed_action_ids": ["action-active"],
        "turn_id": "runtime-active-race",
        "frame_id": "v4frame-active",
        "v4_loop_id": "v4loop-active",
        "native_window_id": "101",
        "window_generation": "generation-active",
        "captured_at": now,
        "expires_at": now + 120.0,
        "captured_after_dispatch": True,
        "image_consumed_by_same_model": True,
        "effect_verified": False,
        "goal_satisfied": False,
    }
    assert controller.record_current_state_refresh(
        "durable-active", receipt,
    )
    controller.record_typed_evidence(
        outcome="outcome_unknown",
        evidence="possible effect",
        attempt_id="durable-active",
        reason_code="postcondition_not_observed",
    )
    controller.set_attempt_state("durable-active", status="completed")
    controller.set_strategy_frontier(("direct:next-method",))

    snapshot = controller.snapshot()
    decision = controller.evaluate(provider_route="provider:model")
    carried = snapshot["unknown_effects"]["durable-active"][
        "current_state_refresh"
    ]
    assert carried["frame_id"] == "v4frame-active"
    assert carried["effect_verified"] is False
    assert decision.action == "continue"
    assert decision.next_strategy == "direct:next-method"


def test_actiontruth_allows_only_different_effect_after_current_state_refresh() -> None:
    from osia.action_truth import (
        ActionIntent,
        ActionRecord,
        ActionState,
        CanonicalEffectClass,
        EffectTruth,
        gate_action,
    )

    unresolved = ActionRecord(
        action_id="action-1",
        semantic_effect_id="effect-library",
        run_id="runtime-run",
        turn_id="runtime-turn",
        request_id="runtime-request",
        goal_contract_ref="contract-v2",
        effect_class=CanonicalEffectClass.NON_IDEMPOTENT_WRITE.value,
        operation="computer_click",
        target={"kind": "desktop", "application": "appx"},
        idempotency_identity="",
        current_state=ActionState.EFFECT_POSSIBLE.value,
        effect_truth=EffectTruth.POSSIBLE.value,
        dependencies=["goal_outcome"],
    )
    different = gate_action(ActionIntent(
        effect_class=CanonicalEffectClass.NON_IDEMPOTENT_WRITE,
        semantic_effect_id="effect-search",
        semantic_node_id="goal_outcome",
        state_refreshed_after_action_ids=("action-1",),
    ), [unresolved])
    same = gate_action(ActionIntent(
        effect_class=CanonicalEffectClass.NON_IDEMPOTENT_WRITE,
        semantic_effect_id="effect-library",
        semantic_node_id="goal_outcome",
        state_refreshed_after_action_ids=("action-1",),
    ), [unresolved])

    assert different.allowed is True
    assert different.reason_code == "independent_branch_allowed"
    assert same.allowed is False
    assert same.reason_code == "blocked_due_to_possible_duplicate_effect"
