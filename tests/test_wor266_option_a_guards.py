"""Focused guard/observability regressions for WOR-266 Option A."""

from __future__ import annotations

import json
import time
from dataclasses import replace
from types import SimpleNamespace

from osia import desktop_scene
from osia.agent import OSIAAgent, _claim_provider_native_call_id
from osia.chatgpt_account.app_server_client import _canonical_native_tools
from osia.chatgpt_account.provider import (
    _AccountChatClient,
    _canonical_native_tool_text,
)
from osia.chatgpt_account.app_server_client import AppServerError
from osia.execution_strategy import (
    tool_applicability,
    visual_mouse_capability_applicable,
)
from osia.tool_contracts import get_tool_spec, validate_tool_arguments
from osia.turn_terminality import TurnTerminalityController

from tests.test_wor266_final_actuation_gates import (
    _CLICK_INTENT,
    _frame,
    _scene,
    _visual_arguments,
    _visual_strategy,
)


def _leased_direct_click(
    monkeypatch,
    *,
    source=None,
    acknowledge_at: float | None = None,
    before_dispatch=lambda: None,
    prepare_dispatch=None,
    observations=None,
):
    source = source or _frame()
    foreground, window = _scene()
    fresh = replace(
        source,
        capture_id=source.capture_id + "_fresh",
        captured_at=time.time(),
        expires_at=time.time() + 8.0,
    )
    sequence = list(observations or [(foreground, window, "")])

    def observe(*_args, **_kwargs):
        return sequence.pop(0) if len(sequence) > 1 else sequence[0]

    monkeypatch.setattr(
        desktop_scene, "_observe_exact_bound_visual_scene", observe,
    )
    monkeypatch.setattr(
        desktop_scene, "_capture_bound_visual_surface",
        lambda *_args, **_kwargs: fresh,
    )
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    turn = desktop_scene.begin_desktop_turn()
    try:
        desktop_scene._VISUAL_FRAMES.get()[source.frame_id] = source
        desktop_scene.register_visual_actuation_frame(source)
        if acknowledge_at is not None:
            desktop_scene.acknowledge_visual_actuation_frame(
                source.frame_id,
                provider="openai",
                model="gpt-5.4",
                now=acknowledge_at,
            )
        return desktop_scene.vision_guided_desktop_click(
            "CLICK TEST",
            (lambda _prepared: "clicked")
            if prepare_dispatch is not None else
            (lambda _x, _y: "clicked"),
            visual_frame_id=source.frame_id,
            visual_bbox={
                "left": .2, "top": .2, "right": .8, "bottom": .8,
            },
            surface_ref="dsr_fixture",
            expected_application="fixture",
            expected_window_generation="win_fixture",
            expected_native_window_id="101",
            before_dispatch=before_dispatch,
            prepare_dispatch=prepare_dispatch,
        )
    finally:
        desktop_scene.end_desktop_turn(turn)
        desktop_scene.reset_effective_model(route)


def test_background_exposes_only_bounded_focus_transition():
    strategy = _visual_strategy(with_frame=False, foreground=False)
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        tools = _canonical_native_tools(strategy)
    finally:
        desktop_scene.reset_effective_model(route)
    names = {item["name"] for item in tools}
    assert "activate_desktop_surface" in names
    assert "desktop_click" not in names
    focus = next(item for item in tools if item["name"] == "activate_desktop_surface")
    assert focus["inputSchema"]["properties"]["action_pattern"] == {
        "type": "string", "const": "Window",
    }


def test_foreground_exposes_observation_and_click_without_focus_or_frame():
    strategy = _visual_strategy(with_frame=False, foreground=True)
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        tools = _canonical_native_tools(strategy)
    finally:
        desktop_scene.reset_effective_model(route)
    names = {item["name"] for item in tools}
    assert "activate_desktop_surface" not in names
    assert {"request_visual_observation", "desktop_click"} <= names
    click = next(item for item in tools if item["name"] == "desktop_click")
    assert set(click["inputSchema"]["required"]) == {
        "description", "visual_frame_id", "visual_bbox",
    }


def test_invoking_advertised_click_without_frame_fails_structurally():
    strategy = _visual_strategy(with_frame=False, foreground=True)
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        applicable, reason = tool_applicability(
            strategy,
            "desktop_click",
            {
                "description": "CLICK TEST",
                "visual_frame_id": "missing_frame",
                "visual_bbox": {
                    "left": .2, "top": .2, "right": .8, "bottom": .8,
                },
            },
        )
    finally:
        desktop_scene.reset_effective_model(route)
    assert applicable is False
    assert reason == "fresh_authoritative_visual_target_required"


def test_multiword_expected_application_is_a_valid_semantic_label():
    spec = get_tool_spec("request_visual_observation")
    for label in (
        "OSIA Controlled Vision Fixture", "MSI Center", "Visual Studio Code",
    ):
        clean = validate_tool_arguments(spec, {
            "surface_ref": "dsr_fixture",
            "reason": "verification",
            "expected_application": label,
        })
        assert clean["expected_application"] == label


def test_unrelated_uia_does_not_suppress_visual_mouse():
    strategy = _visual_strategy(with_frame=False, foreground=True)
    strategy._latest_desktop_observation["uia_actionable_frontier"] = [{
        "surface_ref": "dsr_system",
        "window_surface_ref": "dsr_fixture",
        "window_generation": "win_fixture",
        "label": "Système",
        "background_safe": True,
        "action_pattern": "Invoke",
        "patterns": ["Invoke"],
    }]
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        assert visual_mouse_capability_applicable(strategy) == (True, "")
    finally:
        desktop_scene.reset_effective_model(route)


def test_exact_uia_target_remains_stronger_than_visual_mouse():
    strategy = _visual_strategy(
        with_frame=False, foreground=True, actionable_uia=True,
    )
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        assert visual_mouse_capability_applicable(strategy) == (
            False, "stronger_exact_uia_frontier_available",
        )
    finally:
        desktop_scene.reset_effective_model(route)


def test_weak_keyboard_route_does_not_suppress_visual_mouse():
    strategy = _visual_strategy(with_frame=False, foreground=True)
    strategy._latest_desktop_observation.update({
        "focus_observable": False,
        "focused_surface_ref": "",
    })
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        assert visual_mouse_capability_applicable(strategy) == (True, "")
    finally:
        desktop_scene.reset_effective_model(route)


def test_exact_proven_keyboard_route_may_remain_stronger():
    strategy = _visual_strategy(with_frame=False, foreground=True)
    strategy._latest_desktop_observation.update({
        "foreground_application": "osia controlled vision fixture",
        "focus_observable": True,
        "focused_surface_ref": "dsr_click_test",
    })
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        assert visual_mouse_capability_applicable(strategy) == (
            False, "stronger_exact_keyboard_frontier_available",
        )
    finally:
        desktop_scene.reset_effective_model(route)


def test_unleased_visual_frame_rejects_before_dispatch(monkeypatch):
    calls = []
    result = _leased_direct_click(
        monkeypatch,
        acknowledge_at=None,
        before_dispatch=lambda: calls.append("claim"),
    )
    assert result["reason_code"] == "VISUAL_FRAME_UNLEASED"
    assert calls == []


def test_provider_ack_extends_actuation_beyond_read_ttl(monkeypatch):
    now = time.time()
    source = _frame(captured_at=now - 10.0, expires_at=now - 1.0)
    result = _leased_direct_click(
        monkeypatch,
        source=source,
        acknowledge_at=now,
    )
    assert result["dispatched"] is True
    assert result["receipt"]["actuation_lease"]["state"] == (
        "actuation_leased"
    )


def test_expired_actuation_lease_rejects_before_dispatch(monkeypatch):
    now = time.time()
    result = _leased_direct_click(
        monkeypatch,
        source=_frame(captured_at=now - 10.0, expires_at=now - 1.0),
        acknowledge_at=now - 31.0,
    )
    assert result["reason_code"] == "VISUAL_FRAME_LEASE_EXPIRED"
    assert result["dispatched"] is False


def test_no_actiontruth_context_means_no_mouse_dispatch(monkeypatch):
    now = time.time()
    result = _leased_direct_click(
        monkeypatch,
        acknowledge_at=now,
        before_dispatch=None,
    )
    assert result["reason_code"] == "ACTION_TRUTH_CONTEXT_REQUIRED"
    assert result["dispatched"] is False


def test_backend_failure_occurs_before_dispatch_claim(monkeypatch):
    claims = []
    result = _leased_direct_click(
        monkeypatch,
        acknowledge_at=time.time(),
        before_dispatch=lambda: claims.append("claim"),
        prepare_dispatch=lambda _x, _y: "ERROR: backend unavailable",
    )
    assert result["reason_code"] == "MOUSE_BACKEND_NOT_READY"
    assert result["receipt"]["dispatch_count"] == 0
    assert claims == []


def test_last_moment_foreground_loss_rejects_without_claim(monkeypatch):
    foreground, window = _scene(foreground=True)
    background, _ = _scene(foreground=False)
    claims = []
    result = _leased_direct_click(
        monkeypatch,
        acknowledge_at=time.time(),
        before_dispatch=lambda: claims.append("claim"),
        prepare_dispatch=lambda _x, _y: object(),
        observations=[
            (foreground, window, ""),
            (background, window, ""),
        ],
    )
    assert result["reason_code"] == "LAST_MOMENT_FOREGROUND_LOST"
    assert result["receipt"]["dispatch_count"] == 0
    assert claims == []


def test_native_handoff_and_attempt_context_preserve_provider_call_id():
    error = AppServerError(
        "handoff",
        native_tool_call={
            "tool": "desktop_click",
            "arguments": _visual_arguments(),
            "call_id": "native_call_exact_123",
        },
    )
    text = _canonical_native_tool_text(error)
    assert '"_provider_native_call_id"' not in text
    assert '"tool": "desktop_click"' in text
    account_client = _AccountChatClient(
        SimpleNamespace(), conversation_id="conversation",
    )
    account_client._set_native_tool_handoff(error.native_tool_call)
    assert account_client.consume_native_tool_handoff()["call_id"] == (
        "native_call_exact_123"
    )
    assert account_client.consume_native_tool_handoff() == {}

    agent = OSIAAgent.__new__(OSIAAgent)
    agent._tool_attempt_metadata = {
        "conversation_id": "conversation",
        "turn_id": "turn",
        "request_id": "request",
        "owner_scope": "chat",
    }
    agent.provider = "chatgpt_account"
    agent.model = "gpt-5.6-terra"
    agent.turn_context = None
    agent.client = SimpleNamespace(conversation_id="conversation")
    context = agent._new_tool_attempt_context(
        tool_name="desktop_click",
        arguments=_visual_arguments(),
        provider_native_call_id="native_call_exact_123",
    )
    assert context["tool_call_id"] == "native_call_exact_123"
    assert context["provider_references"]["provider_native_call_id"] == (
        "native_call_exact_123"
    )
    seen = set()
    assert _claim_provider_native_call_id(seen, "native_call_exact_123") is True
    assert _claim_provider_native_call_id(seen, "native_call_exact_123") is False


def test_provider_tool_receipt_is_durable_exact_and_pixel_free(tmp_path):
    controller = TurnTerminalityController(
        turn_id="turn-receipt",
        objective=_CLICK_INTENT,
        required_postconditions=("CLICKED_ONCE",),
        execution_required=True,
        storage_dir=tmp_path,
    )
    invocation = controller.begin_invocation(
        provider_route="chatgpt_account:gpt-5.6-terra",
        strategy_id="desktop_visual_activation",
        postcondition="CLICKED_ONCE",
    )
    fingerprint = "a" * 64
    controller.record_provider_invocation_completed(
        invocation,
        native_thread_id="native-thread",
        native_turn_id="native-turn",
        native_status="completed",
        native_tool_names=(
            "inspect_desktop_surfaces",
            "request_visual_observation",
            "desktop_click",
        ),
        native_tool_schema_fingerprint=fingerprint,
        strategy_revision=7,
        world_revision=8,
    )
    receipt = controller.snapshot()["invocations"][-1]
    assert receipt["native_tool_names"][-1] == "desktop_click"
    assert receipt["native_tool_schema_fingerprint"] == fingerprint
    assert receipt["strategy_revision"] == 7
    assert receipt["world_revision"] == 8
    encoded = json.dumps(receipt, sort_keys=True)
    assert "data:image" not in encoded
    assert "base64" not in encoded


def test_repeated_provider_segment_never_terminates_or_retires_frontier(tmp_path):
    controller = TurnTerminalityController(
        turn_id="turn-frontier",
        objective=_CLICK_INTENT,
        required_postconditions=("CLICKED_ONCE",),
        execution_required=True,
        storage_dir=tmp_path,
    )
    base_snapshot = {
        "mission": {"action_nodes": []},
        "alternatives_still_applicable": [
            "native_accessibility:preparatory_focus",
        ],
        "available_tools": [
            "activate_desktop_surface", "desktop_click",
            "inspect_desktop_surfaces", "request_visual_observation",
        ],
        "evidence_revision": 7,
        "latest_desktop_observation": {
            "target_resolution": "exact_target",
            "window_generation": "win_fixture",
            "target_foreground": False,
            "evidence_revision": 7,
        },
    }

    def complete(names):
        invocation = controller.begin_invocation(
            provider_route="chatgpt_account:gpt-5.6-terra",
            strategy_id="desktop_visual_activation",
            postcondition="CLICKED_ONCE",
        )
        controller.record_provider_invocation_completed(
            invocation,
            native_tool_names=names,
            native_tool_schema_fingerprint=(
                "a" * 64 if "activate_desktop_surface" in names else "b" * 64
            ),
            strategy_revision=7,
            world_revision=7,
        )
        controller.set_strategy_snapshot(base_snapshot)

    complete(("inspect_desktop_surfaces", "request_visual_observation"))
    complete((
        "inspect_desktop_surfaces", "request_visual_observation",
        "activate_desktop_surface",
    ))
    after_focus_frontier = controller.snapshot()
    # WOR-303: there is no objective-level no-progress state any more.
    assert "no_progress_repeat_count" not in after_focus_frontier
    assert "structural_no_progress_reason" not in after_focus_frontier
    assert after_focus_frontier["strategy_frontier"]
    assert after_focus_frontier["terminal_state"] == ""

    complete((
        "inspect_desktop_surfaces", "request_visual_observation",
        "activate_desktop_surface",
    ))
    unchanged = controller.snapshot()
    # An identical provider segment is not a terminal and never retires the
    # safe frontier.
    assert unchanged["terminal_state"] == ""
    assert unchanged["strategy_frontier"]
    assert unchanged["strategy_frontier"] == after_focus_frontier[
        "strategy_frontier"
    ]
    assert not unchanged.get("no_progress_history")
