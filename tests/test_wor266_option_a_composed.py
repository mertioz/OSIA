"""Production-composed regression for the bounded WOR-266 Option A seam."""

from __future__ import annotations

import io
import hashlib
import json
import os
import threading
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PIL import Image, ImageDraw, ImageFont

from osia import agent as agent_module
from osia import desktop_scene, image_inputs
from osia import tool_attempts as tool_attempts_module
from osia.action_truth import (
    ActionState,
    ActionTruthCoordinator,
    evidence_reference,
    retry_decision,
)
from osia.agent import OSIAAgent, _execute_tool_with_policy
from osia.chatgpt_account.app_server_client import (
    AppServerClient,
    _canonical_native_tools,
)
from osia.chatgpt_account.provider import (
    AccountProviderError,
    ChatGPTAccountProvider,
)
from osia.desktop_scene import (
    DesktopScene,
    TargetSurfaceSelection,
)
from osia.desktop_surface import (
    DesktopSurfaceRegistry,
    NativeSurfaceIdentity,
    SurfaceBounds,
    SurfaceKind,
)
from osia.execution_strategy import (
    ExecutionStrategy,
    build_execution_strategy,
    execution_strategy_scope,
    record_tool_observation,
    record_tool_outcome,
    record_resumed_tool_outcome,
    tool_preflight,
)
from osia.goal_contract import goal_contract_from_semantic_mission
from osia.image_inputs import ImageInputDecision
from osia.permission_outcome import execution_state_text
from osia.tool_attempts import (
    WAITING_TOOL_RESULT,
    ToolAttemptCoordinator,
    ToolAttemptStatus,
    ToolAttemptStore,
)
from osia.tool_contracts import (
    ExecutionOutcome,
    ToolExecutionRecord,
    effective_contract,
    get_tool_spec,
)
from osia.tools import desktop_control
from osia.turn_context import fixed_turn_context
from osia.turn_terminality import TerminalState, TurnTerminalityController
from osia.vision_runtime import (
    CoordinateTransform,
    VisionDomain,
    VisualFrame,
    parse_visual_verdict,
)
from osia.wor266_live_probe import LiveWindowsVisionFixture


RAW_REQUEST = (
    "Dans la fenêtre OSIA Controlled Vision Fixture, localise visuellement "
    "le contrôle CLICK TEST et clique-le exactement une fois."
)
APPLICATION = "osia controlled vision fixture"


def _png(label: str = "CLICK TEST") -> bytes:
    output = io.BytesIO()
    image = Image.new("RGB", (400, 300), (28, 32, 42))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (100, 90, 300, 210),
        radius=18,
        fill=(217, 119, 6),
        outline=(255, 255, 255),
        width=4,
    )
    try:
        font = ImageFont.load_default(size=28)
    except TypeError:
        font = ImageFont.load_default()
    label_box = draw.textbbox((0, 0), label, font=font)
    label_width = label_box[2] - label_box[0]
    label_height = label_box[3] - label_box[1]
    draw.text(
        ((400 - label_width) / 2, (300 - label_height) / 2),
        label,
        font=font,
        fill=(255, 255, 255),
    )
    image.save(output, format="PNG")
    return output.getvalue()


def _strategy(surface_ref: str, generation: str):
    strategy = build_execution_strategy(
        RAW_REQUEST,
        {
            "activate_desktop_surface", "desktop_click",
            "inspect_desktop_surfaces", "request_visual_observation",
        },
    )
    contract = goal_contract_from_semantic_mission(strategy.mission)
    assert contract.root_objective == RAW_REQUEST
    assert len(contract.nodes) == 1
    assert contract.nodes[0].mutation is True
    assert contract.nodes[0].read_only is False
    assert contract.nodes[0].target == "click test"
    strategy.bind_goal_contract(contract)
    strategy._latest_desktop_observation = {
        "application": APPLICATION,
        "requested_application": APPLICATION,
        "target_resolution": "exact_target",
        "window_surface_ref": surface_ref,
        "window_generation": generation,
        "target_foreground": False,
        "target_minimized": False,
        "target_conflict": False,
        "accessibility_quality": "window_only",
        "uia_frontier_observed": True,
        "uia_actionable_frontier": [{
            "surface_ref": "dsr_unrelated_system",
            "window_surface_ref": surface_ref,
            "window_generation": generation,
            "label": "Système",
            "background_safe": True,
            "action_pattern": "Invoke",
            "patterns": ["Invoke"],
        }],
        "uia_text_surfaces": [],
        "focus_observable": False,
        "focused_surface_ref": "",
        "observed_at": time.time(),
        "evidence_revision": 1,
        "visual_evidence_history": [],
    }
    return strategy


def _frame(window, generation: str) -> VisualFrame:
    now = time.time()
    bounds = window.bounds
    return VisualFrame(
        capture_id="vcap_option_a",
        provider="chatgpt_account",
        model="gpt-5.6-terra",
        application_id=APPLICATION,
        surface_ref=window.ref_id,
        window_generation=generation,
        structural_epoch=window.structural_epoch,
        captured_at=now,
        expires_at=now + 8.0,
        image_width=400,
        image_height=300,
        mime="image/png",
        image_bytes=_png(),
        transform=CoordinateTransform(
            source_width=400,
            source_height=300,
            source_box=(0.0, 0.0, 400.0, 300.0),
            screen_bounds=(
                bounds.left, bounds.top, bounds.right, bounds.bottom,
            ),
            client_origin_screen=(bounds.left, bounds.top),
            window_bounds=(
                bounds.left, bounds.top, bounds.right, bounds.bottom,
            ),
            client_bounds=(0, 0, bounds.width, bounds.height),
        ),
        native_window_token="pid-hwnd-token",
        capture_method="win32_windows_graphics_capture",
        exact_surface_pixels=True,
        foreground=True,
        domain=VisionDomain.DESKTOP,
        target_identity=(
            "desktop", APPLICATION, window.ref_id, generation, "101", "", 0,
            "", 0,
        ),
        window_bounds=(
            bounds.left, bounds.top, bounds.right, bounds.bottom,
        ),
        client_bounds=(0, 0, bounds.width, bounds.height),
        screen_origin=(bounds.left, bounds.top),
    )


def _attempt_context(
    store: ToolAttemptStore,
    *,
    native_call_id: str,
    tool_name: str,
    attempted_effect: str,
    semantic_node_id: str,
    target: dict,
    expected_postcondition: str,
) -> dict:
    context = {
        "enabled": True,
        "store": store,
        "conversation_id": "conversation_option_a",
        "turn_id": "turn_option_a",
        "request_id": "request_option_a",
        "tool_call_id": native_call_id,
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-terra",
        "turn_context": {},
        "provider_references": {
            "tool_call_id": native_call_id,
            "provider_native_call_id": native_call_id,
            "native_thread_id": "native_thread_option_a",
            "native_turn_id": "native_turn_option_a",
        },
        "action_binding": {
            "semantic_node_id": semantic_node_id,
            "attempted_effect": attempted_effect,
            "effect_role": (
                "preparatory"
                if attempted_effect == "application_foreground" else
                "semantic"
            ),
            "operation": tool_name,
            "target": target,
            "expected_postcondition_ref": evidence_reference(
                expected_postcondition
            ),
        },
    }
    if tool_name == "activate_desktop_surface":
        context["primitive_binding"] = {
            "effect_role": "preparatory",
            "semantic_node_id": semantic_node_id,
            "semantic_substep_id": "focus",
            "strategy_attempt_id": "strategy_focus",
            "application_identity": target.get("application"),
            "surface_ref": target.get("surface_ref"),
            "native_window_id": target.get("native_window_id"),
            "window_generation": target.get("window_generation"),
            "runtime_identity": "window-runtime",
            "uia_pattern": "Window",
            "attempted_effect": "application_foreground",
            "semantic_postcondition": evidence_reference(
                expected_postcondition
            ),
        }
    return context


def _owner_timed_out_focus_attempt(
    store: ToolAttemptStore,
    *,
    suffix: str,
) -> dict:
    surface_ref = f"dsr_timeout_{suffix}"
    generation = f"win_timeout_{suffix}"
    call_id = f"exec_timeout_{suffix}"
    arguments = {
        "surface_ref": surface_ref,
        "objective": "OSIA Controlled Vision Fixture",
        "action_pattern": "Window",
    }
    context = _attempt_context(
        store,
        native_call_id=call_id,
        tool_name="activate_desktop_surface",
        attempted_effect="application_foreground",
        semantic_node_id=f"node_timeout_{suffix}",
        target={
            "kind": "desktop",
            "surface_ref": surface_ref,
            "application": APPLICATION,
            "window_generation": generation,
            "native_window_id": "5769680",
        },
        expected_postcondition="application_foreground",
    )
    contract = effective_contract(
        get_tool_spec("activate_desktop_surface"), arguments, RAW_REQUEST,
    )
    created = store.create_attempt(
        conversation_id=f"conversation_timeout_{suffix}",
        turn_id=f"turn_timeout_{suffix}",
        request_id=f"request_timeout_{suffix}",
        tool_call_id=call_id,
        tool_name="activate_desktop_surface",
        provider_id="chatgpt_account",
        model_id="gpt-5.6-terra",
        turn_context={},
        argument_fingerprint=store.fingerprint_arguments(arguments),
        side_effect=contract.side_effect.value,
        idempotence=contract.idempotency.value,
        retry_policy=contract.retry.value,
        deadline_at=time.time() + 45.0,
        postcondition_type="explicit_postcondition",
        persistence_contract={
            "family": "generic",
            "release_after_seconds": 2.0,
            "inactivity_timeout_seconds": 32.0,
            "hard_timeout_seconds": 45.0,
            "check_delays_seconds": [1.0, 2.0, 5.0],
            "safe_alternatives": ["local_desktop_application_observation"],
            "restart_reconciliation": True,
        },
        primitive_binding=context["primitive_binding"],
        action_binding=context["action_binding"],
        provider_references=context["provider_references"],
    )
    accepted = store.mark_accepted(created["tool_attempt_id"])
    store.arm_owner_dispatch_boundary(accepted["tool_attempt_id"])
    running = store.mark_running(accepted["tool_attempt_id"])
    claimed, won = store.claim_owner_dispatch(running["tool_attempt_id"])
    assert won is True
    pending = store.mark_pending(
        claimed["tool_attempt_id"],
        next_check_at=time.time() + 1.0,
        deadline_at=time.time() + 45.0,
    )
    assert pending["owner_dispatch_timed_out_after_claim"] is True
    return pending


def _rewrite_attempt(store: ToolAttemptStore, attempt_id: str, mutate) -> dict:
    with store._store_lock():
        record = store._read_unlocked(attempt_id)
        mutate(record)
        record["revision"] = int(record["revision"]) + 1
        record["updated_at"] = time.time()
        store._write_atomic(store._path(attempt_id), record)
        return record


def _resumed_focus_projection_case(monkeypatch):
    registry = DesktopSurfaceRegistry()
    process_ref, generation, epoch = registry.observe_window_scene(
        application_id=APPLICATION,
        pid=7007,
        process_started_at=4321.0,
        native_window_id=707,
        class_name="ResumedFocusFixture",
        scene_signature="resumed-focus-scene",
    )
    native = NativeSurfaceIdentity(
        pid=7007,
        process_started_at=4321.0,
        native_window_id=707,
        class_name="ResumedFocusFixture",
    )
    window = registry.register(
        application_id=APPLICATION,
        process_ref=process_ref,
        generation=generation,
        surface_kind=SurfaceKind.WINDOW,
        role="WindowControl",
        accessible_label="OSIA Controlled Vision Fixture",
        selected=False,
        focused=False,
        enabled=True,
        parent_ref=None,
        bounds=SurfaceBounds(50, 60, 450, 360),
        runtime_signature="resumed-focus-window",
        structural_epoch=epoch,
        scene_signature="resumed-focus-scene",
        native=native,
        stable_identity="resumed-focus-window",
        patterns=(),
    )
    before = DesktopScene(
        APPLICATION,
        window,
        (window,),
        epoch,
        "resumed-focus-before",
        False,
        time.time(),
        foreground=False,
    )
    after = replace(
        before,
        scene_signature="resumed-focus-after",
        observed_at=time.time() + 0.01,
        foreground=True,
    )
    monkeypatch.setattr(desktop_scene, "DESKTOP_SURFACE_REGISTRY", registry)
    strategy = _strategy(window.ref_id, generation)
    strategy._latest_desktop_observation.update({
        "visual_evidence_history": [{"frame_id": "pre_focus_frame"}],
        "visual_frame_id": "pre_focus_frame",
        "visual_surface_ref": window.ref_id,
        "visual_window_generation": generation,
        "canonical_visual_verdict": {"status": "match"},
    })
    arguments = {
        "surface_ref": window.ref_id,
        "objective": "OSIA Controlled Vision Fixture",
        "action_pattern": "Window",
    }
    decision = tool_preflight(
        "activate_desktop_surface",
        arguments,
        strategy=strategy,
    )
    assert decision is not None and decision.allowed
    scene = after.safe_dict(target="OSIA Controlled Vision Fixture")
    scene.update({
        "requested_application": APPLICATION,
        "target_resolution": "exact_target",
        "target_foreground": True,
        "foreground_application": APPLICATION,
        "requested_target_candidates": [{
            "value": APPLICATION,
            "source": "explicit_application",
            "confidence": 1.0,
            "exactness": True,
            "ambiguity": False,
        }],
        "resolved_target_candidates": [{
            "value": APPLICATION,
            "source": "process_window_identity",
            "confidence": 1.0,
            "exactness": True,
            "ambiguity": False,
        }],
        "target_conflict": False,
    })
    result = {
        "text": "Exact target foreground verified.",
        "scene": scene,
        "receipt": {
            "schema_version": 1,
            "dispatch_state": "effect_confirmed",
            "outcome": "confirmed_success",
            "reason_code": "desktop_target_focus_verified",
            "surface_ref": window.ref_id,
            "mechanism": "exact_window_focus",
            "structural_epoch": epoch,
            "observed_at": after.observed_at,
            "postcondition": "application_foreground",
            "target_foreground": True,
            "window_generation": generation,
            "native_window_id": "707",
            "pid": 7007,
            "primitive": {
                "kind": "desktop_window_focus",
                "mechanism": "exact_window_focus",
                "dispatched_at": strategy.attempt_by_id(
                    decision.attempt_id
                ).dispatched_at,
                "before": desktop_scene._primitive_state_projection(
                    before, window,
                ),
                "after": desktop_scene._primitive_state_projection(
                    after, window,
                ),
            },
        },
    }
    contract = effective_contract(
        get_tool_spec("activate_desktop_surface"),
        arguments,
        RAW_REQUEST,
    )
    record = ToolExecutionRecord(
        result,
        False,
        ExecutionOutcome.SUCCESS_VERIFIED,
        1,
        True,
        False,
        contract,
        "attempt_resumed_focus",
        False,
        "desktop_target_focus_verified",
    )
    return strategy, decision, record


class _AdvertisedOnlyModel:
    def __init__(self, tools: list[dict]):
        self.names = {item["name"] for item in tools}
        self.calls: list[tuple[str, dict]] = []

    def call(self, name: str, arguments: dict) -> dict:
        assert name in self.names
        self.calls.append((name, dict(arguments)))
        return dict(arguments)


class _ComposedClickAppServer(AppServerClient):
    """Drive the real dynamic-image and effectful-handoff seams in process."""

    def __init__(
        self,
        visual_arguments: dict,
        click_arguments: dict,
        *,
        fail_before_tools: bool = False,
    ):
        super().__init__()
        self._process = SimpleNamespace(poll=lambda: None)
        self.visual_arguments = dict(visual_arguments)
        self.click_arguments = dict(click_arguments)
        self.fail_before_tools = bool(fail_before_tools)
        self.advertised_tools: list[dict] = []
        self.sent: list[dict] = []
        self.dynamic_calls: list[dict] = []
        self.turn_count = 0
        self._condition = threading.Condition()
        self._responses: dict[int, dict] = {}

    def start_or_resume_conversation(self, **kwargs):
        self.advertised_tools = list(kwargs.get("dynamic_tools") or ())
        return "native_thread_option_a"

    def _request(self, method, params=None, **_kwargs):
        params = dict(params or {})
        if method == "turn/steer":
            return {"turnId": str(params.get("expectedTurnId") or "")}
        assert method == "turn/start"
        self.turn_count += 1
        turn_id = f"native_turn_option_a_{self.turn_count}"
        threading.Thread(
            target=self._simulate,
            args=(str(params.get("threadId") or ""), turn_id),
            daemon=True,
        ).start()
        return {"turn": {"id": turn_id}}

    def _send_request_no_wait(self, method: str, params: dict) -> None:
        assert method == "turn/interrupt"
        assert params.get("threadId") == "native_thread_option_a"

    def _send(self, message):
        copied = json.loads(json.dumps(message))
        with self._condition:
            self.sent.append(copied)
            if "id" in copied:
                self._responses[int(copied["id"])] = copied
            self._condition.notify_all()

    def _wait_response(self, request_id: int) -> dict:
        deadline = time.monotonic() + 10.0
        with self._condition:
            while request_id not in self._responses:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError("orphaned composed provider call")
                self._condition.wait(remaining)
            return self._responses[request_id]

    def _dynamic_call(
        self,
        thread_id: str,
        turn_id: str,
        request_id: int,
        call_id: str,
        tool: str,
        arguments: dict,
    ) -> dict:
        names = {item["name"] for item in self.advertised_tools}
        assert tool in names
        self.dynamic_calls.append({
            "call_id": call_id,
            "tool": tool,
            "arguments": dict(arguments),
            "native_thread_id": thread_id,
            "native_turn_id": turn_id,
        })
        item = {
            "id": call_id,
            "type": "dynamicToolCall",
            "tool": tool,
            "arguments": dict(arguments),
        }
        common = {"threadId": thread_id, "turnId": turn_id}
        self._dispatch_notification("item/started", {**common, "item": item})
        self._handle_server_request({
            "id": request_id,
            "method": "item/tool/call",
            "params": {
                **common,
                "callId": call_id,
                "tool": tool,
                "arguments": dict(arguments),
            },
        })
        response = self._wait_response(request_id)
        self._dispatch_notification(
            "item/completed",
            {**common, "item": {**item, "status": "completed"}},
        )
        return response

    def _finish(self, thread_id: str, turn_id: str, text: str) -> None:
        common = {"threadId": thread_id, "turnId": turn_id}
        self._dispatch_notification(
            "item/agentMessage/delta", {**common, "delta": text},
        )
        self._dispatch_notification(
            "turn/completed",
            {"threadId": thread_id, "turn": {"id": turn_id, "status": "completed"}},
        )

    def _simulate(self, thread_id: str, turn_id: str) -> None:
        self._dispatch_notification(
            "turn/started",
            {"threadId": thread_id, "turn": {"id": turn_id}},
        )
        if self.fail_before_tools:
            self._dispatch_notification(
                "turn/completed",
                {
                    "threadId": thread_id,
                    "turn": {
                        "id": turn_id,
                        "status": "failed",
                        "error": {
                            "codexErrorInfo": {
                                "type": "token_invalidated",
                            },
                        },
                    },
                },
            )
            return
        if self.turn_count > 1:
            self._finish(
                thread_id,
                turn_id,
                "The requested click was not dispatched.",
            )
            return
        self._dynamic_call(
            thread_id,
            turn_id,
            501,
            "native_visual_call_option_a",
            "request_visual_observation",
            self.visual_arguments,
        )
        self._dynamic_call(
            thread_id,
            turn_id,
            502,
            "native_invalid_click_call_option_a",
            "desktop_click",
            {
                "description": "the amber CLICK TEST control",
                "visual_bbox": dict(self.click_arguments["visual_bbox"]),
            },
        )
        self._dynamic_call(
            thread_id,
            turn_id,
            503,
            "native_click_call_option_a",
            "desktop_click",
            self.click_arguments,
        )


class _LiveRecordingAppServer(AppServerClient):
    """Use the real App Server while retaining privacy-safe boundary receipts."""

    def __init__(self):
        super().__init__()
        self.advertised_tools: list[dict] = []
        self.advertised_tool_history: list[list[dict]] = []
        self.dynamic_calls: list[dict] = []

    def start_or_resume_conversation(self, **kwargs):
        self.advertised_tools = list(kwargs.get("dynamic_tools") or ())
        self.advertised_tool_history.append(list(self.advertised_tools))
        return super().start_or_resume_conversation(**kwargs)

    def _handle_server_request(self, message: dict) -> None:
        if message.get("method") == "item/tool/call":
            params = message.get("params") or {}
            self.dynamic_calls.append({
                "call_id": str(params.get("callId") or ""),
                "tool": str(params.get("tool") or ""),
                "arguments": dict(params.get("arguments") or {}),
                "native_thread_id": str(params.get("threadId") or ""),
                "native_turn_id": str(params.get("turnId") or ""),
            })
        super()._handle_server_request(message)


class _StructuredVisualVerdictClient:
    """Return one schema-shaped same-model postcondition verdict."""

    def __init__(
        self,
        expected_postcondition: str,
        *,
        status: str = "match",
        confidence: float = 0.99,
        ambiguity: str = "",
        raw_content: str = "",
    ):
        self.calls = []
        self.expected_postcondition = expected_postcondition
        self.status = status
        self.confidence = confidence
        self.ambiguity = ambiguity
        self.raw_content = raw_content
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create),
        )

    def _create(self, **kwargs):
        self.calls.append(dict(kwargs))
        content = self.raw_content or json.dumps({
            "status": self.status,
            "expected_postcondition": self.expected_postcondition,
            "observed_state": "the controlled target visibly changed state",
            "confidence": self.confidence,
            "target_bbox": None,
            "need_refine": False,
            "ambiguity": self.ambiguity,
        })
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=content),
        )])

    @staticmethod
    def consume_invocation_metadata():
        return {
            "effective_model_id": "gpt-5.6-terra",
            "model_rerouted": False,
        }


def _visual_reconciliation_bridge_case(
    monkeypatch,
    *,
    status: str = "match",
    confidence: float = 0.99,
    ambiguity: str = "",
    raw_content: str = "",
    dispatch_started_at: float = 100.0,
    captured_at: float = 101.0,
    receipt_generation: str = "win_bridge",
    receipt_native: str = "101",
):
    expected = "the requested activation is observably complete"
    agent = OSIAAgent(lang="en")
    agent.provider = "chatgpt_account"
    agent.model = "gpt-5.6-terra"
    agent._tool_attempt_metadata = {
        "conversation_id": "conversation_visual_bridge",
        "turn_id": "turn_visual_bridge",
    }
    client = _StructuredVisualVerdictClient(
        expected,
        status=status,
        confidence=confidence,
        ambiguity=ambiguity,
        raw_content=raw_content,
    )
    agent.client = client
    monkeypatch.setattr(
        image_inputs,
        "adapt_messages_for_provider",
        lambda messages, *_args, **_kwargs: messages,
    )
    durable = {
        "action_truth": {
            "dispatch_started_at": dispatch_started_at,
            "expected_postcondition_ref": evidence_reference(expected),
            "target": {
                "kind": "desktop",
                "surface_ref": "dsr_bridge",
                "application": "python",
                "window_generation": "win_bridge",
                "native_window_id": "101",
            },
        },
    }
    result = {
        "image_ref": {"image_id": "img_bridge", "type": "image_ref"},
        "receipt": {
            "captured_at": captured_at,
            "frame_id": "vcap_bridge_post_click",
            "surface_ref": "dsr_bridge_after",
            "window_generation": receipt_generation,
            "native_window_id": receipt_native,
            "exact_surface_pixels": True,
            "provider_id": "chatgpt_account",
            "model_id": "gpt-5.6-terra",
        },
    }
    runtime = {}
    bridged = agent._same_model_visual_reconciliation_result(
        durable,
        {"postcondition": expected},
        result,
        runtime,
    )
    return bridged, client, runtime


@pytest.mark.parametrize(
    ("overrides", "expected_status"),
    [
        ({"status": "ambiguous", "ambiguity": "unclear state"}, "ambiguous"),
        ({"status": "nonmatch"}, "nonmatch"),
    ],
)
def test_typed_visual_reconciliation_preserves_non_success_verdicts(
    monkeypatch,
    overrides,
    expected_status,
):
    bridged, client, _runtime = _visual_reconciliation_bridge_case(
        monkeypatch,
        **overrides,
    )
    assert len(client.calls) == 1
    assert bridged["visual"]["verdict"]["status"] == expected_status


@pytest.mark.parametrize(
    "overrides",
    [
        {"raw_content": "It looks clicked."},
        {"captured_at": 99.0},
        {"receipt_generation": "win_wrong"},
        {"receipt_native": "202"},
        {"dispatch_started_at": 0.0},
        {"confidence": 0.2},
    ],
)
def test_typed_visual_reconciliation_rejects_uncorrelated_or_weak_evidence(
    monkeypatch,
    overrides,
):
    bridged, _client, _runtime = _visual_reconciliation_bridge_case(
        monkeypatch,
        **overrides,
    )
    assert bridged is None


def test_latest_physical_token_invalidated_stops_before_dynamic_tools():
    """Reproduce the 2026-08-30 Gate E boundary from its native transcript."""

    strategy = _strategy("dsr_physical_auth_failure", "win_physical_auth_failure")
    server = _ComposedClickAppServer(
        {},
        {},
        fail_before_tools=True,
    )
    provider = ChatGPTAccountProvider(
        client=server,
        direct_visual_client=server,
    )
    with execution_strategy_scope(RAW_REQUEST, strategy=strategy):
        with pytest.raises(AccountProviderError) as caught:
            provider.complete(
                conversation_id="conversation_physical_auth_failure",
                model="gpt-5.6-terra",
                messages=[{"role": "user", "content": RAW_REQUEST}],
                osia_turn_id="turn_physical_auth_failure",
                client_request_id="request_physical_auth_failure",
                timeout=5.0,
            )

    assert caught.value.category == "token_invalidated"
    assert caught.value.output_started is False
    assert caught.value.native_action is False
    assert server.turn_count == 1
    assert server.dynamic_calls == []
    assert server.sent == []


def test_owner_timeout_late_exact_no_effect_remains_pre_dispatch(
    monkeypatch,
    tmp_path,
):
    """Replay the exact physical owner-timeout/no-effect arbitration seam."""

    store = ToolAttemptStore(tmp_path / "attempts")
    surface_ref = "dsr_physical_owner_timeout"
    generation = "win_physical_owner_timeout"
    descriptive_objective = (
        "Mettre au premier plan la fenêtre OSIA Controlled Vision Fixture "
        "afin d’observer visuellement le contrôle CLICK TEST."
    )
    arguments = {
        "surface_ref": surface_ref,
        "objective": descriptive_objective,
        "action_pattern": "Window",
    }
    delayed_result = {
        "text": (
            "ERROR: stale_reference; the stated objective no longer exactly "
            "matches the resolved semantic surface."
        ),
        "receipt": {
            "schema_version": 1,
            "dispatch_state": "not_dispatched",
            "outcome": "confirmed_failure_before_effect",
            "reason_code": "stale_semantic_reference",
            "stale_reason": "objective_surface_mismatch",
            "surface_ref": surface_ref,
            "window_generation": generation,
        },
    }
    callback = threading.Event()
    callback_records = []

    def delayed_exact_guard(**kwargs):
        assert kwargs == arguments
        time.sleep(2.15)
        return delayed_result

    context = _attempt_context(
        store,
        native_call_id="exec_physical_owner_timeout",
        tool_name="activate_desktop_surface",
        attempted_effect="application_foreground",
        semantic_node_id="node_physical_owner_timeout",
        target={
            "kind": "desktop",
            "surface_ref": surface_ref,
            "application": APPLICATION,
            "window_generation": generation,
            "native_window_id": "5769680",
        },
        expected_postcondition="application_foreground",
    )

    def terminal(attempt_id, record):
        callback_records.append((attempt_id, record))
        callback.set()

    context["terminal_callback"] = terminal
    monkeypatch.setitem(
        agent_module.TOOL_MAP,
        "activate_desktop_surface",
        delayed_exact_guard,
    )

    initial = _execute_tool_with_policy(
        "activate_desktop_surface",
        arguments,
        allow_retry=False,
        user_request=RAW_REQUEST,
        lang="fr",
        attempt_context=context,
    )
    assert initial.outcome is ExecutionOutcome.PENDING
    assert initial.reason_code == "owner_still_running"
    assert callback.wait(5.0), "late exact no-effect callback did not settle"

    attempt_id = context["tool_attempt_id"]
    final = store.get_attempt(attempt_id)
    truth = final["action_truth"]
    journal = final["primitive_journal"]
    reproduced = bool(
        final["owner_dispatch_claimed_at"]
        and final["owner_dispatch_timed_out_after_claim"] is True
        and truth["current_state"] == "not_applied_verified"
        and truth["effect_truth"] == "not_applied"
        and float(truth["dispatch_started_at"]) == 0.0
        and float(truth["dispatch_returned_at"]) == 0.0
        and len(journal) == 1
        and journal[0]["lifecycle"] == "not_applied"
        and journal[0]["tool_attempt_id"] == attempt_id
    )
    print(
        "HARNESS_REPRODUCES_EXACT_OWNER_TIMEOUT_ARBITRATION_FAILURE = "
        + str(reproduced).lower()
    )
    assert reproduced is True
    assert callback_records[0][0] == attempt_id
    assert final["status"] == ToolAttemptStatus.FAILED_BEFORE_EFFECT.value
    assert final["terminal_outcome"] == "confirmed_failure_before_effect"
    assert final["dispatch_state"] == "not_dispatched"
    assert final["reason_code"] == "stale_semantic_reference"
    assert truth["current_reason"] == "action_primitive_not_applied_verified"

    late_record = callback_records[0][1]
    assert late_record.outcome is ExecutionOutcome.CONFIRMED_FAILURE_BEFORE_EFFECT
    terminality = TurnTerminalityController(
        turn_id="turn_physical_owner_timeout",
        objective=RAW_REQUEST,
        required_postconditions=("click test activated exactly once",),
        execution_required=True,
        storage_dir=tmp_path / "terminality",
    )
    terminality.record_execution_record(
        "activate_desktop_surface",
        late_record,
        postcondition="application_foreground",
    )
    assert terminality.snapshot()["unknown_effects"] == {}

    action = ActionTruthCoordinator(store).action_record(truth["action_id"])
    retry = retry_decision(
        effect_class=action.effect_class,
        state=action.current_state,
        effect_truth=action.effect_truth,
        dispatch_started=False,
        idempotency_identity=action.idempotency_identity,
    )
    assert retry.allowed is True
    assert retry.alternate_mechanism_only is True


def test_owner_timeout_exact_no_effect_arbitration_matrix(tmp_path):
    store = ToolAttemptStore(tmp_path / "attempts")

    exact = _owner_timed_out_focus_attempt(store, suffix="exact")
    exact_id = exact["tool_attempt_id"]
    store.record_primitive_outcome(exact_id, outcome="not_applied")
    terminal, created = store.record_terminal_result(
        exact_id,
        status=ToolAttemptStatus.FAILED_BEFORE_EFFECT,
        terminal_outcome="confirmed_failure_before_effect",
        dispatch_state="not_dispatched",
        reason_code="stale_semantic_reference",
    )
    assert created is True
    assert terminal["status"] == ToolAttemptStatus.FAILED_BEFORE_EFFECT.value
    assert terminal["owner_dispatch_timed_out_after_claim"] is True
    assert terminal["action_truth"]["effect_truth"] == "not_applied"
    assert float(terminal["action_truth"]["dispatch_started_at"]) == 0.0

    duplicate, duplicate_created = store.record_terminal_result(
        exact_id,
        status=ToolAttemptStatus.FAILED_BEFORE_EFFECT,
        terminal_outcome="confirmed_failure_before_effect",
        dispatch_state="not_dispatched",
        reason_code="stale_semantic_reference",
    )
    assert duplicate_created is False
    assert duplicate["revision"] == terminal["revision"]
    restarted = ToolAttemptStore(store.root).get_attempt(exact_id)
    assert restarted["status"] == ToolAttemptStatus.FAILED_BEFORE_EFFECT.value
    assert restarted["action_truth"]["current_state"] == (
        "not_applied_verified"
    )

    missing = _owner_timed_out_focus_attempt(store, suffix="missing")
    assert tool_attempts_module._exact_correlated_primitive_no_effect(
        missing
    ) is False
    assert missing["status"] == ToolAttemptStatus.PENDING.value

    mismatched = _owner_timed_out_focus_attempt(store, suffix="mismatch")
    mismatched = store.record_primitive_outcome(
        mismatched["tool_attempt_id"],
        primitive_id="primitive_from_another_attempt",
        outcome="not_applied",
    )
    assert tool_attempts_module._exact_correlated_primitive_no_effect(
        mismatched
    ) is False
    assert mismatched["status"] == ToolAttemptStatus.PENDING.value

    stale = _owner_timed_out_focus_attempt(store, suffix="stale")
    stale_id = stale["tool_attempt_id"]
    store.record_primitive_outcome(stale_id, outcome="not_applied")

    def stale_epoch(record):
        record["action_outbox"][-1]["execution_epoch"] = "attempt_epoch_stale"

    _rewrite_attempt(store, stale_id, stale_epoch)
    stale_terminal, _ = store.record_terminal_result(
        stale_id,
        status=ToolAttemptStatus.FAILED_BEFORE_EFFECT,
        terminal_outcome="confirmed_failure_before_effect",
        dispatch_state="not_dispatched",
        reason_code="stale_semantic_reference",
    )
    assert stale_terminal["status"] == ToolAttemptStatus.UNKNOWN_AFTER_START.value

    wrong_provider = _owner_timed_out_focus_attempt(store, suffix="provider")
    wrong_provider_id = wrong_provider["tool_attempt_id"]
    store.record_primitive_outcome(wrong_provider_id, outcome="not_applied")

    def conflicting_provider(record):
        record["action_truth"]["provider_operation_ref"] = "exec_other_call"

    _rewrite_attempt(store, wrong_provider_id, conflicting_provider)
    provider_terminal, _ = store.record_terminal_result(
        wrong_provider_id,
        status=ToolAttemptStatus.FAILED_BEFORE_EFFECT,
        terminal_outcome="confirmed_failure_before_effect",
        dispatch_state="not_dispatched",
        reason_code="stale_semantic_reference",
    )
    assert provider_terminal["status"] == ToolAttemptStatus.UNKNOWN_AFTER_START.value

    started = _owner_timed_out_focus_attempt(store, suffix="started")
    started_id = started["tool_attempt_id"]
    primitive_id = started["primitive_journal"][0]["primitive_id"]
    store.record_primitive_dispatch_started(
        started_id,
        primitive_id=primitive_id,
        surface_ref="dsr_timeout_started",
        native_window_id="5769680",
        window_generation="win_timeout_started",
        uia_pattern="Window",
    )
    store.record_primitive_outcome(
        started_id, primitive_id=primitive_id, outcome="not_applied",
    )
    started_terminal, _ = store.record_terminal_result(
        started_id,
        status=ToolAttemptStatus.FAILED_BEFORE_EFFECT,
        terminal_outcome="confirmed_failure_before_effect",
        dispatch_state="not_dispatched",
        reason_code="focus_callback_lost",
    )
    assert float(started_terminal["action_truth"]["dispatch_started_at"]) > 0.0
    assert started_terminal["status"] == ToolAttemptStatus.UNKNOWN_AFTER_START.value

    conflicting = _owner_timed_out_focus_attempt(store, suffix="conflict")
    conflicting_id = conflicting["tool_attempt_id"]
    store.record_primitive_outcome(conflicting_id, outcome="not_applied")

    def conflicting_primitive(record):
        record["primitive_journal"][0].update({
            "lifecycle": "unknown",
            "effect_classification": "unknown",
            "unknown_at": time.time(),
        })

    _rewrite_attempt(store, conflicting_id, conflicting_primitive)
    conflict_terminal, _ = store.record_terminal_result(
        conflicting_id,
        status=ToolAttemptStatus.FAILED_BEFORE_EFFECT,
        terminal_outcome="confirmed_failure_before_effect",
        dispatch_state="not_dispatched",
        reason_code="conflicting_primitive_evidence",
    )
    assert conflict_terminal["status"] == ToolAttemptStatus.UNKNOWN_AFTER_START.value

    applied = _owner_timed_out_focus_attempt(store, suffix="applied")
    applied_id = applied["tool_attempt_id"]
    applied_primitive = applied["primitive_journal"][0]["primitive_id"]
    store.record_primitive_dispatch_started(
        applied_id,
        primitive_id=applied_primitive,
        surface_ref="dsr_timeout_applied",
        native_window_id="5769680",
        window_generation="win_timeout_applied",
        uia_pattern="Window",
    )
    store.record_primitive_outcome(
        applied_id, primitive_id=applied_primitive, outcome="verified",
    )
    applied_terminal, _ = store.record_terminal_result(
        applied_id,
        status=ToolAttemptStatus.SUCCEEDED,
        terminal_outcome="success_verified",
        dispatch_state="effect_confirmed",
        reason_code="desktop_target_focus_verified",
    )
    applied_truth = applied_terminal["action_truth"]
    applied_retry = retry_decision(
        effect_class=applied_truth["effect_class"],
        state=applied_truth["current_state"],
        effect_truth=applied_truth["effect_truth"],
        dispatch_started=True,
        idempotency_identity=applied_truth["idempotency_identity"],
    )
    assert applied_terminal["status"] == ToolAttemptStatus.SUCCEEDED.value
    assert applied_truth["effect_truth"] == "verified"
    assert applied_retry.allowed is False


@pytest.mark.parametrize("click_preflight_delay_s", (0.0, 2.2))
def test_option_a_real_background_focus_observe_click_actiontruth(
    monkeypatch,
    tmp_path,
    click_preflight_delay_s,
):
    use_live_provider = os.environ.get(
        "OSIA_WOR266_REAL_PROVIDER", "",
    ).strip() == "1"
    server = None
    registry = DesktopSurfaceRegistry()
    process_ref, generation, epoch = registry.observe_window_scene(
        application_id=APPLICATION,
        pid=4242,
        process_started_at=1234.5,
        native_window_id=101,
        class_name="OptionAFixture",
        scene_signature="option-a-scene",
    )
    native = NativeSurfaceIdentity(
        pid=4242,
        process_started_at=1234.5,
        native_window_id=101,
        class_name="OptionAFixture",
    )
    window = registry.register(
        application_id=APPLICATION,
        process_ref=process_ref,
        generation=generation,
        surface_kind=SurfaceKind.WINDOW,
        role="WindowControl",
        accessible_label="OSIA Controlled Vision Fixture",
        selected=False,
        focused=False,
        enabled=True,
        parent_ref=None,
        bounds=SurfaceBounds(100, 120, 500, 420),
        runtime_signature="window-runtime",
        structural_epoch=epoch,
        scene_signature="option-a-scene",
        native=native,
        stable_identity="option-a-window",
        patterns=(),
    )
    background = DesktopScene(
        APPLICATION, window, (window,), epoch, "background-scene", False,
        time.time(), foreground=False,
    )
    focused = {"value": False}
    foreground_state = {}
    focus_callbacks = []

    def selection(_target=""):
        scene = (
            replace(foreground_state["scene"], observed_at=time.time())
            if focused["value"] else background
        )
        return TargetSurfaceSelection(
            requested_application=APPLICATION,
            status="exact_target",
            foreground_scene=(scene if scene.foreground else None),
            target_scene=scene,
            identity_strength=100,
            identity_evidence="synthetic_exact_pid_hwnd_generation",
            candidate_count=1,
            requested_candidates=({
                "value": APPLICATION,
                "source": "explicit_application",
                "confidence": 1.0,
                "exactness": True,
                "ambiguity": False,
            },),
            resolved_candidates=({
                "value": APPLICATION,
                "source": "process_window_identity",
                "confidence": 1.0,
                "exactness": True,
                "ambiguity": False,
            },),
        )

    def focus_app_window(_window):
        focus_callbacks.append("focus")
        _process_ref, _generation, foreground_epoch = (
            registry.observe_window_scene(
                application_id=APPLICATION,
                pid=4242,
                process_started_at=1234.5,
                native_window_id=101,
                class_name="OptionAFixture",
                scene_signature="option-a-foreground-scene",
            )
        )
        foreground_window = registry.register(
            application_id=APPLICATION,
            process_ref=process_ref,
            generation=generation,
            surface_kind=SurfaceKind.WINDOW,
            role="WindowControl",
            accessible_label="OSIA Controlled Vision Fixture",
            selected=False,
            focused=True,
            enabled=True,
            parent_ref=None,
            bounds=SurfaceBounds(100, 120, 500, 420),
            runtime_signature="window-runtime",
            structural_epoch=foreground_epoch,
            scene_signature="option-a-foreground-scene",
            native=native,
            stable_identity="option-a-foreground-window",
            patterns=(),
        )
        foreground_state["window"] = foreground_window
        foreground_state["scene"] = DesktopScene(
            APPLICATION,
            foreground_window,
            (foreground_window,),
            foreground_epoch,
            "option-a-foreground-scene",
            False,
            time.time(),
            foreground=True,
        )
        focused["value"] = True
        return "ready", "OSIA Controlled Vision Fixture"

    monkeypatch.setattr(desktop_scene, "DESKTOP_SURFACE_REGISTRY", registry)
    monkeypatch.setattr(desktop_scene, "_select_desktop_target", selection)
    monkeypatch.setattr(desktop_control, "focus_app_window", focus_app_window)
    monkeypatch.setattr(
        desktop_scene, "effective_model_supports_vision", lambda: True,
    )
    monkeypatch.setattr(
        desktop_scene, "effective_model_route_is_bound", lambda: True,
    )
    monkeypatch.setattr(
        desktop_scene,
        "effective_model_image_route",
        lambda: ("chatgpt_account", "gpt-5.6-terra"),
    )
    monkeypatch.setattr(
        desktop_scene,
        "image_input_decision",
        lambda *_args, **_kwargs: ImageInputDecision(
            provider="chatgpt_account",
            model="gpt-5.6-terra",
            model_known=True,
            model_supports_vision=True,
            adapter_supports_images=True,
            account_path_permits_images=True,
            formats_accepted=True,
            encoding="app_server_local_image",
            usable=True,
            reason="supported",
        ),
    )
    monkeypatch.setattr(
        "osia.image_inputs.image_input_decision",
        lambda *_args, **_kwargs: ImageInputDecision(
            provider="chatgpt_account",
            model="gpt-5.6-terra",
            model_known=True,
            model_supports_vision=True,
            adapter_supports_images=True,
            account_path_permits_images=True,
            formats_accepted=True,
            encoding="app_server_local_image",
            usable=True,
            reason="supported",
        ),
    )

    strategy = _strategy(window.ref_id, generation)
    route = desktop_scene.bind_effective_model(
        "chatgpt_account",
        "gpt-5.6-terra",
        owner_id="conversation_option_a",
        turn_id="turn_option_a",
    )
    desktop_turn = desktop_scene.begin_desktop_turn()
    store = ToolAttemptStore(tmp_path / "attempts")
    try:
        with execution_strategy_scope(RAW_REQUEST, strategy=strategy):
            background_tools = _canonical_native_tools(strategy)
            background_model = _AdvertisedOnlyModel(background_tools)
            assert "activate_desktop_surface" in background_model.names
            assert "desktop_click" not in background_model.names

            descriptive_focus_arguments = background_model.call(
                "activate_desktop_surface",
                {
                    "surface_ref": window.ref_id,
                    "objective": (
                        "Mettre au premier plan la fenêtre OSIA Controlled "
                        "Vision Fixture afin d’observer visuellement le "
                        "contrôle CLICK TEST."
                    ),
                    "action_pattern": "Window",
                },
            )
            descriptive_callback = threading.Event()
            descriptive_terminal = []
            descriptive_context = _attempt_context(
                store,
                native_call_id="native_descriptive_focus_call_option_a",
                tool_name="activate_desktop_surface",
                attempted_effect="application_foreground",
                semantic_node_id=strategy.goal.node_id,
                target={
                    "kind": "desktop",
                    "surface_ref": window.ref_id,
                    "application": APPLICATION,
                    "window_generation": generation,
                    "native_window_id": "101",
                },
                expected_postcondition="application_foreground",
            )

            def on_descriptive_terminal(attempt_id, record):
                descriptive_terminal.append((attempt_id, record))
                descriptive_callback.set()

            descriptive_context["terminal_callback"] = on_descriptive_terminal

            def delayed_selection(target=""):
                time.sleep(2.15)
                return selection(target)

            monkeypatch.setattr(
                desktop_scene, "_select_desktop_target", delayed_selection,
            )
            try:
                descriptive_pending = _execute_tool_with_policy(
                    "activate_desktop_surface",
                    descriptive_focus_arguments,
                    allow_retry=False,
                    user_request=RAW_REQUEST,
                    lang="fr",
                    attempt_context=descriptive_context,
                )
                assert descriptive_pending.outcome is ExecutionOutcome.PENDING
                assert descriptive_callback.wait(5.0)
            finally:
                monkeypatch.setattr(
                    desktop_scene, "_select_desktop_target", selection,
                )
            descriptive_attempt = store.get_attempt(
                descriptive_context["tool_attempt_id"]
            )
            assert focus_callbacks == []
            assert descriptive_attempt["status"] == (
                ToolAttemptStatus.FAILED_BEFORE_EFFECT.value
            )
            assert descriptive_attempt["action_truth"]["effect_truth"] == (
                "not_applied"
            )
            assert descriptive_attempt["owner_dispatch_timed_out_after_claim"]
            assert descriptive_attempt["reason_code"] == (
                "stale_semantic_reference"
            )
            assert descriptive_terminal[0][1].outcome is (
                ExecutionOutcome.CONFIRMED_FAILURE_BEFORE_EFFECT
            )
            assert descriptive_terminal[0][1].result["receipt"][
                "stale_reason"
            ] == "objective_surface_mismatch"

            focus_arguments = background_model.call(
                "activate_desktop_surface",
                {
                    "surface_ref": window.ref_id,
                    "objective": "OSIA Controlled Vision Fixture",
                    "action_pattern": "Window",
                },
            )
            assert focus_arguments != descriptive_focus_arguments
            focus_decision = tool_preflight(
                "activate_desktop_surface",
                dict(focus_arguments),
                strategy=strategy,
            )
            assert focus_decision is not None and focus_decision.allowed
            focus_context = _attempt_context(
                store,
                native_call_id="native_focus_call_option_a",
                tool_name="activate_desktop_surface",
                attempted_effect="application_foreground",
                semantic_node_id=focus_decision.node_id,
                target={
                    "kind": "desktop",
                    "surface_ref": window.ref_id,
                    "application": APPLICATION,
                    "window_generation": generation,
                    "native_window_id": "101",
                },
                expected_postcondition="application_foreground",
            )
            focus_record = _execute_tool_with_policy(
                "activate_desktop_surface",
                focus_arguments,
                allow_retry=False,
                user_request=RAW_REQUEST,
                lang="en",
                attempt_context=focus_context,
            )
            assert focus_callbacks == ["focus"], focus_record
            assert focus_record.result["receipt"]["reason_code"] == (
                "desktop_target_focus_verified"
            )
            focus_attempt = store.get_attempt(focus_context["tool_attempt_id"])
            assert focus_attempt["action_truth"]["action_id"]
            assert focus_attempt["action_truth"]["semantic_effect_id"]
            assert focus_attempt["action_truth"]["current_state"] == (
                "effect_verified"
            )
            foreground_window = foreground_state["window"]
            assert foreground_window.ref_id != window.ref_id
            assert foreground_window.window_generation == window.window_generation
            pending_result = {
                "text": "Exact focus dispatch is waiting for durable closure.",
                "receipt": {
                    "schema_version": 1,
                    "dispatch_state": "effect_unknown",
                    "outcome": "outcome_unknown",
                    "reason_code": "desktop_target_focus_outcome_unknown",
                    "surface_ref": window.ref_id,
                    "primitive": {
                        key: value
                        for key, value in focus_record.result[
                            "receipt"
                        ]["primitive"].items()
                        if key != "after"
                    },
                },
            }
            pending_record = ToolExecutionRecord(
                pending_result,
                False,
                ExecutionOutcome.PENDING,
                focus_record.attempts,
                True,
                False,
                focus_record.contract,
                focus_record.tool_attempt_id,
                False,
                "desktop_target_focus_outcome_unknown",
            )
            before_revision = strategy.snapshot()["evidence_revision"]
            before_postconditions = dict(strategy.proven_postconditions)
            assert strategy._latest_desktop_observation["target_foreground"] is False
            record_tool_outcome(
                "activate_desktop_surface",
                focus_decision,
                outcome=pending_record.outcome.value,
                is_error=pending_record.is_error,
                reason_code=pending_record.reason_code,
                result=pending_record.result,
                strategy=strategy,
                durable_attempt_id=focus_context["tool_attempt_id"],
            )
            assert strategy.frozen_reason

            coordinator = Mock()
            terminality = Mock()
            agent = object.__new__(OSIAAgent)
            agent.provider = "chatgpt_account"
            agent.model = "gpt-5.6-terra"
            agent._tool_attempt_metadata = {
                "conversation_id": "conversation_option_a",
            }
            agent._terminality_controller = terminality
            agent._terminality_strategy = strategy
            agent._pending_tool_attached_existing = False
            agent.last_pending_tool_attempt_id = ""
            agent._disable_hierarchy_for_turn = False
            agent._in_use = False
            agent.turn_context = None
            agent._drive_terminal_turn = Mock(return_value="provider continuation")
            with (
                patch(
                    "osia.tool_attempts.get_tool_attempt_coordinator",
                    return_value=coordinator,
                ),
                patch(
                    "osia.tool_attempts.get_tool_attempt_store",
                    return_value=store,
                ),
            ):
                marker = agent._suspend_tool_turn(
                    "activate_desktop_surface",
                    focus_arguments,
                    pending_record,
                )
                resume = coordinator.register_suspended.call_args.kwargs["resume"]
                resumed_text = resume(
                    focus_context["tool_attempt_id"],
                    focus_record,
                )
            assert marker == WAITING_TOOL_RESULT
            assert resumed_text == "provider continuation"
            assert strategy._latest_desktop_observation["target_foreground"] is True
            assert strategy._latest_desktop_observation[
                "visual_evidence_history"
            ] == []
            assert strategy.snapshot()["evidence_revision"] > before_revision
            assert strategy.proven_postconditions == before_postconditions
            assert strategy.goal.status == "pending"
            assert strategy.succeeded is False
            assert not strategy.frozen_reason

            frontier_route = desktop_scene.bind_effective_model(
                "chatgpt_account",
                "gpt-5.6-terra",
                owner_id="conversation_option_a",
                turn_id="turn_option_a",
            )
            try:
                strategy._latest_desktop_observation["observed_at"] = time.time()
                foreground_tools = _canonical_native_tools(strategy)
            finally:
                desktop_scene.reset_effective_model(frontier_route)
            foreground_model = _AdvertisedOnlyModel(foreground_tools)
            assert foreground_model.names == {
                "inspect_desktop_surfaces",
                "request_visual_observation", "desktop_click",
            }

            source_frame = _frame(foreground_window, generation)

            def observe_exact(_surface_ref, **kwargs):
                expected_native = str(
                    kwargs.get("expected_native_window_id") or "101"
                )
                assert expected_native == "101"
                return (
                    replace(foreground_state["scene"], observed_at=time.time()),
                    foreground_window,
                    "",
                )

            monkeypatch.setattr(
                desktop_scene,
                "_observe_exact_bound_visual_scene",
                observe_exact,
            )
            visual_arguments = foreground_model.call(
                "request_visual_observation",
                {
                    "surface_ref": foreground_window.ref_id,
                    "reason": "custom_rendered",
                    "target": "CLICK TEST",
                    "expected_application": "OSIA Controlled Vision Fixture",
                    "expected_window_generation": generation,
                    "expected_native_window_id": "101",
                },
            )
            click_arguments = foreground_model.call(
                "desktop_click",
                {
                    "description": "the amber CLICK TEST control",
                    "visual_frame_id": source_frame.frame_id,
                    "visual_bbox": {
                        "left": 0.25, "top": 0.30,
                        "right": 0.75, "bottom": 0.70,
                    },
                },
            )
            fresh_frame = replace(
                source_frame,
                capture_id="vcap_option_a_fresh",
                captured_at=time.time(),
                expires_at=time.time() + 8.0,
            )
            post_click_frame = replace(
                source_frame,
                capture_id="vcap_option_a_post_click",
                image_bytes=_png("CLICKED_ONCE"),
                image_sha256="",
                captured_at=time.time(),
                expires_at=time.time() + 8.0,
            )
            capture_count = {"value": 0}
            fixture = {
                "state": "NOT_CLICKED",
                "postconditions": 0,
                "target_click_count": 0,
            }

            def capture_surface(*_args, **_kwargs):
                capture_count["value"] += 1
                if capture_count["value"] > 1 and click_preflight_delay_s:
                    time.sleep(click_preflight_delay_s)
                template = (
                    post_click_frame
                    if fixture["state"] == "CLICKED_ONCE" else
                    source_frame
                    if capture_count["value"] == 1 else fresh_frame
                )
                captured_at = time.time()
                return replace(
                    template,
                    captured_at=captured_at,
                    expires_at=captured_at + 8.0,
                )

            monkeypatch.setattr(
                desktop_scene,
                "_capture_bound_visual_surface",
                capture_surface,
            )
            seam_order = []
            final_callback_count = {"value": 0}
            prepared_token = object()

            def prepare_click(_x, _y):
                seam_order.append("backend_ready")
                return prepared_token

            def dispatch_click(prepared):
                assert prepared is prepared_token
                seam_order.append("os_mouse_callback")
                final_callback_count["value"] += 1
                fixture["target_click_count"] += 1
                fixture["state"] = "CLICKED_ONCE"
                return "clicked once"

            monkeypatch.setattr(desktop_control, "prepare_click", prepare_click)
            monkeypatch.setattr(
                desktop_control, "dispatch_prepared_click", dispatch_click,
            )
            monkeypatch.setattr(image_inputs, "CONFIG_DIR", str(tmp_path))
            with image_inputs._IMAGE_STORE_LOCK:
                image_inputs._IMAGE_STORE.clear()
                image_inputs._IMAGE_STORE_BYTES = 0
            server = (
                _LiveRecordingAppServer()
                if use_live_provider else
                _ComposedClickAppServer(
                    visual_arguments,
                    click_arguments,
                )
            )
            provider = ChatGPTAccountProvider(
                client=server,
                direct_visual_client=server,
            )
            account_client = provider.chat_client("conversation_option_a")
            account_client.set_tool_attempt_request_id("request_option_a")
            account_client.set_tool_attempt_turn_id("turn_option_a")
            runtime_agent = OSIAAgent(lang="en")
            runtime_agent.provider = "chatgpt_account"
            runtime_agent.model = "gpt-5.6-terra"
            runtime_agent.client = account_client
            runtime_agent._terminality_strategy = strategy
            runtime_agent._tool_attempt_metadata = {
                "conversation_id": "conversation_option_a",
                "request_id": "request_option_a",
                "turn_id": "turn_option_a",
                "final_response_message_id": "message_option_a",
            }
            turn_context = fixed_turn_context(
                "en",
                source="test",
                reference="language_turn_option_a",
            )
            coordinator = Mock()
            with (
                patch(
                    "osia.tool_attempts.get_tool_attempt_coordinator",
                    return_value=coordinator,
                ),
                patch(
                    "osia.tool_attempts.get_tool_attempt_store",
                    return_value=store,
                ),
            ):
                agent_result = runtime_agent.run(
                    RAW_REQUEST,
                    history=[],
                    on_sentence=lambda _text: None,
                    current_conversation_id="conversation_option_a",
                    turn_context=turn_context,
                )

            assert agent_result == WAITING_TOOL_RESULT, {
                "agent_result": agent_result,
                "dynamic_calls": server.dynamic_calls,
                "advertised_tools": [
                    item.get("name") for item in server.advertised_tools
                ],
            }
            visual_history = strategy._latest_desktop_observation[
                "visual_evidence_history"
            ]
            visual_evidence = visual_history[-1]
            valid_frame_ids = {
                str(item.get("frame_id") or "")
                for item in visual_history
                if item.get("image_input_consumed") is True
            }
            assert visual_evidence["frame_id"] in {
                source_frame.frame_id,
                fresh_frame.frame_id,
            }
            assert visual_evidence["image_input_sent"] is True
            assert visual_evidence["image_input_consumed"] is True
            assert visual_evidence["actuation_lease_state"] == (
                "actuation_leased"
            )
            advertised_names = {
                item["name"] for item in server.advertised_tools
            }
            assert advertised_names == {
                "inspect_desktop_surfaces",
                "request_visual_observation",
                "desktop_click",
            }
            if not use_live_provider:
                assert server.sent[0]["result"]["success"] is True
                assert server.sent[1]["result"]["success"] is False
                invalid_click = json.loads(
                    server.sent[1]["result"]["contentItems"][0]["text"]
                )
                assert invalid_click["reason_code"] == "INVALID_ARGUMENTS"
                assert invalid_click["result"]["visual_frame_id"] in (
                    source_frame.frame_id,
                    fresh_frame.frame_id,
                )
                assert server.sent[2]["result"]["success"] is False
            visual_calls = [
                item for item in server.dynamic_calls
                if item["tool"] == "request_visual_observation"
            ]
            click_calls = [
                item for item in server.dynamic_calls
                if item["tool"] == "desktop_click"
            ]
            assert visual_calls
            valid_click_calls = [
                item for item in click_calls
                if item["arguments"].get("visual_frame_id")
                in valid_frame_ids
                and isinstance(item["arguments"].get("visual_bbox"), dict)
            ]
            assert valid_click_calls
            click_attempts = [
                store.get_attempt(path.stem)
                for path in (tmp_path / "attempts" / "attempts").glob(
                    "attempt_*.json"
                )
                if store.get_attempt(path.stem).get("tool_name")
                == "desktop_click"
            ]
            assert len(click_attempts) == 1
            click_attempt = click_attempts[0]
            selected_click = next(
                item for item in valid_click_calls
                if item["call_id"] == click_attempt["tool_call_id"]
            )
            if click_preflight_delay_s:
                delayed_attempt_id = click_attempt["tool_attempt_id"]
                delayed_deadline = time.time() + 5.0
                while time.time() < delayed_deadline:
                    click_attempt = store.get_attempt(delayed_attempt_id)
                    if (
                        click_attempt.get("visual_action_receipt")
                        or click_attempt.get("terminal_state") == "terminal"
                    ):
                        break
                    time.sleep(0.02)
            assert click_attempt["tool_call_id"] == selected_click["call_id"]
            assert click_attempt["provider_references"][
                "provider_native_call_id"
            ] == selected_click["call_id"]
            assert click_attempt["action_truth"]["action_id"]
            assert click_attempt["action_truth"]["semantic_effect_id"]
            assert click_attempt["action_truth"]["dispatch_started_at"] > 0.0
            assert seam_order == ["backend_ready", "os_mouse_callback"]
            assert final_callback_count["value"] == 1
            assert fixture["target_click_count"] == 1
            assert fixture["state"] == "CLICKED_ONCE"

            action_id = click_attempt["action_truth"]["action_id"]
            click_attempt = _rewrite_attempt(
                store,
                click_attempt["tool_attempt_id"],
                lambda record: record["action_truth"]["target"].update({
                    "application": "python",
                    "native_window_id": "101",
                }),
            )
            terminality = TurnTerminalityController(
                turn_id="turn_option_a",
                objective=RAW_REQUEST,
                required_postconditions=strategy.required_postconditions,
                execution_required=True,
                storage_dir=tmp_path / "terminality",
            )
            terminality.set_goal_contract(
                goal_contract_from_semantic_mission(strategy.mission)
            )
            pending_runtime = runtime_agent._pending_tool_runtime
            assert isinstance(pending_runtime, dict)
            terminality.record_execution_record(
                "desktop_click",
                pending_runtime["record"],
                postcondition=strategy.required_postconditions[0],
            )
            runtime_agent._terminality_controller = terminality
            verdict_client = None
            if not use_live_provider:
                verdict_client = _StructuredVisualVerdictClient(
                    strategy.required_postconditions[0]
                )
                runtime_agent.client = verdict_client
            selected_reconciliation_probe = (
                agent_module._execution_strategy.select_local_reconciliation_probe(
                    strategy,
                    agent_module.TOOL_MAP,
                    user_request=strategy.mission.objective,
                    prefer_visual=True,
                    action_target=dict(
                        (click_attempt.get("action_truth") or {}).get("target")
                        or {}
                    ),
                )
            )
            assert isinstance(selected_reconciliation_probe, dict), {
                "strategy": strategy.snapshot(),
                "target": (click_attempt.get("action_truth") or {}).get("target"),
            }
            pre_success_strategy_snapshot = json.loads(json.dumps(
                strategy.snapshot(),
            ))
            local_reconciliation = runtime_agent._verify_local_reconciliation_probe(
                click_attempt["tool_attempt_id"],
                pending_runtime,
                store.get_attempt(click_attempt["tool_attempt_id"]),
                store,
            )
            if local_reconciliation is None:
                for _index in range(2):
                    local_reconciliation = (
                        runtime_agent._verify_local_reconciliation_probe(
                            click_attempt["tool_attempt_id"],
                            pending_runtime,
                            store.get_attempt(click_attempt["tool_attempt_id"]),
                            store,
                        )
                    )
                    if local_reconciliation is not None:
                        break
            if local_reconciliation is None:
                stalled = store.get_attempt(click_attempt["tool_attempt_id"])
                stalled_at = float(stalled["inactivity_deadline_at"]) + 0.1
                finished = threading.Event()
                stalled_coordinator = ToolAttemptCoordinator(store)
                stalled_coordinator.register_suspended(
                    click_attempt["tool_attempt_id"],
                    resume=lambda *_args: "",
                    finalize=lambda *_args: finished.set() or True,
                    verify=lambda _attempt_id: None,
                )
                stalled_coordinator._runtimes[
                    click_attempt["tool_attempt_id"]
                ].activated = True
                with patch("osia.tool_attempts._now", return_value=stalled_at):
                    stalled_coordinator._timer_fired(
                        click_attempt["tool_attempt_id"]
                    )
                assert finished.wait(2.0)
                stalled = store.get_attempt(click_attempt["tool_attempt_id"])
                assert stalled["reason_code"] == "reconciliation_stalled"
                assert stalled["terminal_outcome"] == "outcome_unknown"
            assert local_reconciliation is not None, {
                "verdict_calls": (
                    len(verdict_client.calls) if verdict_client is not None else -1
                ),
                "attempt": store.get_attempt(click_attempt["tool_attempt_id"]),
                "runtime_keys": sorted(pending_runtime),
            }
            assert local_reconciliation.outcome is ExecutionOutcome.SUCCESS_VERIFIED
            reconciliation_receipt = local_reconciliation.result["receipt"]
            reconciliation_verdict = local_reconciliation.result["visual"][
                "verdict"
            ]
            assert reconciliation_receipt["frame_id"] == (
                post_click_frame.frame_id
            )
            assert reconciliation_receipt["captured_at"] > click_attempt[
                "action_truth"
            ]["dispatch_started_at"]
            assert reconciliation_receipt["image_input_consumed"] is True
            assert reconciliation_verdict["status"] == "match"
            assert reconciliation_verdict["expected_postcondition"] == (
                strategy.required_postconditions[0]
            )
            reconciled = ActionTruthCoordinator(store).action_record(action_id)
            assert reconciled is not None
            assert reconciled.current_state == ActionState.EFFECT_VERIFIED.value
            assert reconciled.effect_truth == "verified"
            assert any(
                item.get("provider_operation_ref")
                == post_click_frame.frame_id
                for item in reconciled.evidence
            )
            terminal_attempt = store.get_attempt(click_attempt["tool_attempt_id"])
            assert terminal_attempt["terminal_outcome"] == "success_verified"
            assert terminal_attempt["status"] == ToolAttemptStatus.SUCCEEDED.value
            assert terminal_attempt["reason_code"] == (
                "vision_postcondition_verified"
            )
            assert sum(
                item.get("state") == "dispatch_started"
                for item in terminal_attempt["action_truth"]["timeline"]
            ) == 1
            assert terminal_attempt["visual_action_receipt"][
                "dispatch_count"
            ] == 1
            assert terminal_attempt["visual_action_receipt"][
                "source_frame_id"
            ] == selected_click["arguments"]["visual_frame_id"]
            assert terminal_attempt["visual_action_receipt"][
                "normalized_bbox"
            ] == selected_click["arguments"]["visual_bbox"]
            assert terminal_attempt["visual_action_receipt"][
                "actuation_lease"
            ]["state"] == "actuation_leased"
            duplicate_retry = retry_decision(
                effect_class=terminal_attempt["action_truth"]["effect_class"],
                state=terminal_attempt["action_truth"]["current_state"],
                effect_truth=terminal_attempt["action_truth"]["effect_truth"],
                dispatch_started=True,
                idempotency_identity=terminal_attempt["action_truth"][
                    "idempotency_identity"
                ],
            )
            assert duplicate_retry.allowed is False

            prose_only = terminality.evaluate(
                informational_answer_satisfied=True,
                provider_route="chatgpt_account:gpt-5.6-terra",
            )
            assert prose_only.terminal_state == TerminalState.SUCCESS_VERIFIED.value
            postcondition = strategy.required_postconditions[0]
            assert postcondition in terminality.snapshot()["proven_postconditions"]
            fixture["postconditions"] += 1
            terminal = terminality.evaluate(
                provider_route="chatgpt_account:gpt-5.6-terra",
            )
            assert terminal.terminal_state == TerminalState.SUCCESS_VERIFIED.value
            strategy_snapshot = strategy.snapshot()
            unresolved_projection = execution_state_text("unresolved", "en")
            projected_final = runtime_agent._terminal_final_text(
                terminal.terminal_state,
                unresolved_projection,
                reason_code=terminal.reason_code,
                snapshot=terminality.snapshot(),
            )
            strategy_contradiction = bool(
                postcondition in terminality.snapshot()["proven_postconditions"]
                and postcondition not in strategy_snapshot["proven_postconditions"]
                and strategy_snapshot["mission"]["action_nodes"][0]["status"]
                != "succeeded"
            )
            projection_contradiction = projected_final == unresolved_projection
            print(
                "HARNESS_REPRODUCES_POST_SUCCESS_TERMINAL_CONTRADICTION = "
                + str(
                    strategy_contradiction and projection_contradiction
                ).lower()
            )
            assert postcondition in strategy_snapshot["proven_postconditions"]
            assert strategy_snapshot["mission"]["action_nodes"][0]["status"] == (
                "succeeded"
            )
            assert strategy_snapshot["succeeded"] is True
            assert projected_final != unresolved_projection
            assert "complete" in projected_final.lower()
            terminality.set_strategy_snapshot(pre_success_strategy_snapshot)
            stale_projection = terminality.snapshot()
            assert postcondition in stale_projection["strategy_snapshot"][
                "proven_postconditions"
            ]
            assert stale_projection["strategy_snapshot"]["mission"][
                "action_nodes"
            ][0]["status"] == "succeeded"
            assert stale_projection["strategy_frontier"] == []
            assert terminality.evaluate(
                provider_route="chatgpt_account:gpt-5.6-terra",
            ).terminal_state == TerminalState.SUCCESS_VERIFIED.value
            assert terminality.reserve_final(
                terminal.terminal_state,
                reason_code=terminal.reason_code,
                provider_route="chatgpt_account:gpt-5.6-terra",
                final_text=projected_final,
            ) is True
            assert terminality.reserve_final(
                TerminalState.BLOCKED_VERIFIED.value,
                reason_code="stale_provider_final",
                provider_route="chatgpt_account:gpt-5.6-terra",
                final_text=unresolved_projection,
            ) is False
            assert terminality.snapshot()["final_reservation"]["final_text"] == (
                projected_final
            )
            assert fixture["postconditions"] == 1
            assert ActionTruthCoordinator(store).unresolved_actions(
                conversation_id="conversation_option_a",
                turn_id="turn_option_a",
            ) == []
            assert final_callback_count["value"] == 1
            if use_live_provider:
                initial_native_tools = next(
                    (
                        tools for tools in server.advertised_tool_history
                        if tools
                    ),
                    [],
                )
                schema_fingerprint = hashlib.sha256(
                    json.dumps(
                        tuple(initial_native_tools),
                        ensure_ascii=True,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest()
                print("WOR266_LIVE_RECEIPT=" + json.dumps({
                    "native_tools": [
                        item["name"] for item in initial_native_tools
                    ],
                    "native_tool_schema_fingerprint": schema_fingerprint,
                    "dynamic_tool_sequence": [
                        item["tool"] for item in server.dynamic_calls
                    ],
                    "native_thread_id": selected_click[
                        "native_thread_id"
                    ],
                    "native_turn_id": selected_click["native_turn_id"],
                    "provider_native_call_id": selected_click["call_id"],
                    "visual_frame_id": selected_click["arguments"][
                        "visual_frame_id"
                    ],
                    "fresh_preflight_frame_id": terminal_attempt[
                        "visual_action_receipt"
                    ]["fresh_frame_id"],
                    "post_click_frame_id": reconciliation_receipt[
                        "frame_id"
                    ],
                    "post_click_verdict": reconciliation_verdict["status"],
                    "action_state": reconciled.current_state,
                    "effect_truth": reconciled.effect_truth,
                    "visual_bbox": selected_click["arguments"][
                        "visual_bbox"
                    ],
                    "tool_attempt_id": click_attempt["tool_attempt_id"],
                    "action_id": action_id,
                    "semantic_effect_id": click_attempt["action_truth"][
                        "semantic_effect_id"
                    ],
                    "dispatch_count": terminal_attempt[
                        "visual_action_receipt"
                    ]["dispatch_count"],
                    "fixture_dispatch_count": final_callback_count["value"],
                    "fixture_effectful_dispatch_count": final_callback_count[
                        "value"
                    ],
                    "target_click_count": fixture["target_click_count"],
                    "fixture_state": fixture["state"],
                    "semantic_node_status": strategy.snapshot()["mission"][
                        "action_nodes"
                    ][0]["status"],
                    "strategy_succeeded": strategy.succeeded,
                    "strategy_frontier": terminality.snapshot()[
                        "strategy_frontier"
                    ],
                    "terminal_state": terminal.terminal_state,
                    "final_projection": terminality.snapshot()[
                        "final_reservation"
                    ]["final_text"],
                    "unresolved_action_count": 0,
                    "outcome_unknown": False,
                }, sort_keys=True))
    finally:
        if use_live_provider and server is not None:
            server.shutdown()
        with image_inputs._IMAGE_STORE_LOCK:
            image_inputs._IMAGE_STORE.clear()
            image_inputs._IMAGE_STORE_BYTES = 0
        desktop_scene.end_desktop_turn(desktop_turn)
        desktop_scene.reset_effective_model(route)


def test_gate_f_existing_code_rejects_stale_pixels_before_semantic_dispatch(
    monkeypatch,
    tmp_path,
):
    registry = DesktopSurfaceRegistry()
    process_ref, generation, epoch = registry.observe_window_scene(
        application_id=APPLICATION,
        pid=4242,
        process_started_at=1234.5,
        native_window_id=101,
        class_name="GateFFixture",
        scene_signature="gate-f-scene-a",
    )
    native = NativeSurfaceIdentity(
        pid=4242,
        process_started_at=1234.5,
        native_window_id=101,
        class_name="GateFFixture",
    )
    window = registry.register(
        application_id=APPLICATION,
        process_ref=process_ref,
        generation=generation,
        surface_kind=SurfaceKind.WINDOW,
        role="WindowControl",
        accessible_label="OSIA Controlled Vision Fixture",
        selected=False,
        focused=True,
        enabled=True,
        parent_ref=None,
        bounds=SurfaceBounds(100, 120, 500, 420),
        runtime_signature="gate-f-window-runtime",
        structural_epoch=epoch,
        scene_signature="gate-f-scene-a",
        native=native,
        stable_identity="gate-f-window",
        patterns=(),
    )
    scene = DesktopScene(
        APPLICATION,
        window,
        (window,),
        epoch,
        "gate-f-scene-a",
        False,
        time.time(),
        foreground=True,
    )
    source = _frame(window, generation)
    fresh = replace(
        source,
        capture_id="vcap_gate_f_pixels_b",
        captured_at=time.time() + 0.01,
        expires_at=time.time() + 8.0,
        image_bytes=_png("MOVED TARGET"),
        image_sha256="",
    )
    captures = []

    def capture(*_args, **_kwargs):
        captures.append("capture")
        return source if len(captures) == 1 else fresh

    monkeypatch.setattr(desktop_scene, "DESKTOP_SURFACE_REGISTRY", registry)
    monkeypatch.setattr(
        desktop_scene,
        "_observe_exact_bound_visual_scene",
        lambda *_args, **_kwargs: (scene, window, ""),
    )
    monkeypatch.setattr(desktop_scene, "_capture_bound_visual_surface", capture)
    monkeypatch.setattr(
        desktop_scene, "effective_model_supports_vision", lambda: True,
    )
    monkeypatch.setattr(
        desktop_scene,
        "effective_model_route_is_bound",
        lambda: True,
    )
    monkeypatch.setattr(
        desktop_scene,
        "image_input_decision",
        lambda *_args, **_kwargs: ImageInputDecision(
            provider="chatgpt_account",
            model="gpt-5.6-terra",
            model_known=True,
            model_supports_vision=True,
            adapter_supports_images=True,
            account_path_permits_images=True,
            formats_accepted=True,
            encoding="app_server_local_image",
            usable=True,
            reason="supported",
        ),
    )
    monkeypatch.setattr(
        "osia.image_inputs.image_input_decision",
        lambda *_args, **_kwargs: ImageInputDecision(
            provider="chatgpt_account",
            model="gpt-5.6-terra",
            model_known=True,
            model_supports_vision=True,
            adapter_supports_images=True,
            account_path_permits_images=True,
            formats_accepted=True,
            encoding="app_server_local_image",
            usable=True,
            reason="supported",
        ),
    )
    strategy = _strategy(window.ref_id, generation)
    strategy._latest_desktop_observation.update({
        "target_foreground": True,
        "foreground_application": APPLICATION,
        "native_window_id": "101",
        "observed_at": time.time(),
    })
    expected = strategy.required_postconditions[0]
    route = desktop_scene.bind_effective_model(
        "chatgpt_account",
        "gpt-5.6-terra",
        owner_id="conversation_gate_f",
        turn_id="turn_gate_f",
    )
    desktop_turn = desktop_scene.begin_desktop_turn()
    store = ToolAttemptStore(tmp_path / "gate_f_attempts")
    callbacks = []
    try:
        with execution_strategy_scope(RAW_REQUEST, strategy=strategy):
            observation = desktop_scene.request_visual_observation(
                window.ref_id,
                "small_target",
                "the single amber custom-drawn control labeled CLICK TEST",
            )
            assert not str(observation.get("text") or "").upper().startswith(
                "ERROR:"
            )
            assert observation["receipt"]["frame_id"] == source.frame_id
            desktop_scene.acknowledge_visual_actuation_frame(
                source.frame_id,
                provider="chatgpt_account",
                model="gpt-5.6-terra",
            )
            observation["receipt"].update({
                "reason_code": "IMAGE_INPUT_SENT",
                "image_input_sent": True,
            })
            record_tool_observation(
                "request_visual_observation",
                observation,
                is_error=False,
                strategy=strategy,
            )
            verdict = parse_visual_verdict(json.dumps({
                "status": "match",
                "expected_postcondition": expected,
                "observed_state": "CLICK TEST uniquely localized",
                "confidence": 1.0,
                "target_bbox": {
                    "left": 0.25,
                    "top": 0.30,
                    "right": 0.75,
                    "bottom": 0.70,
                },
                "need_refine": False,
                "ambiguity": "",
            }), expected_postcondition=expected)
            arguments = {
                "description": "the custom-drawn amber CLICK TEST control",
                "visual_frame_id": source.frame_id,
                "visual_bbox": verdict.target_bbox.to_dict(),
            }
            strategy_decision = tool_preflight(
                "desktop_click", arguments, strategy=strategy,
            )
            assert strategy_decision is not None
            assert strategy_decision.allowed is True

            monkeypatch.setattr(
                desktop_control,
                "prepare_click",
                lambda x, y: {"mocked_point": (x, y)},
            )
            monkeypatch.setattr(
                desktop_control,
                "dispatch_prepared_click",
                lambda prepared: callbacks.append(prepared) or "clicked",
            )
            attempt_context = _attempt_context(
                store,
                native_call_id="native_gate_f_old_action",
                tool_name="desktop_click",
                attempted_effect=strategy_decision.attempted_effect,
                semantic_node_id=strategy_decision.node_id,
                target={
                    "kind": "desktop",
                    "surface_ref": window.ref_id,
                    "application": APPLICATION,
                    "window_generation": generation,
                    "native_window_id": "101",
                    "frame_id": source.frame_id,
                },
                expected_postcondition=expected,
            )
            record = _execute_tool_with_policy(
                "desktop_click",
                arguments,
                allow_retry=False,
                user_request=RAW_REQUEST,
                lang="en",
                attempt_context=attempt_context,
            )
            record_tool_outcome(
                "desktop_click",
                strategy_decision,
                outcome=record.outcome.value,
                is_error=record.is_error,
                reason_code=record.reason_code,
                result=record.result,
                strategy=strategy,
                durable_attempt_id=record.tool_attempt_id,
            )

        durable = store.get_attempt(record.tool_attempt_id)
        truth = durable["action_truth"]
        receipt = durable["visual_action_receipt"]
        controller = TurnTerminalityController(
            turn_id="turn_gate_f",
            objective=RAW_REQUEST,
            required_postconditions=strategy.required_postconditions,
            execution_required=True,
            storage_dir=tmp_path / "gate_f_terminality",
        )
        controller.record_execution_record(
            "desktop_click", record, postcondition=expected,
        )
        controller.set_strategy_snapshot(strategy.snapshot())
        controller.set_strategy_frontier(())
        terminal = controller.evaluate(
            provider_route="chatgpt_account:gpt-5.6-terra",
        )

        checks = {
            "typed_pre_effect": (
                record.outcome
                is ExecutionOutcome.CONFIRMED_FAILURE_BEFORE_EFFECT
            ),
            "record_not_dispatched": record.dispatched is False,
            "zero_mocked_callbacks": callbacks == [],
            "pixel_stale_reason": (
                receipt["reason_code"] == "SURFACE_STALE_PIXELS_CHANGED"
            ),
            "source_frame_preserved": (
                receipt["source_frame_id"] == source.frame_id
            ),
            "fresh_frame_recorded": (
                receipt["fresh_frame_id"] == fresh.frame_id
            ),
            "bbox_not_corrected": (
                receipt["normalized_bbox"] == arguments["visual_bbox"]
            ),
            "proposal_bound": receipt["proposal_id"].startswith("vprop_"),
            "receipt_dispatch_zero": receipt["dispatch_count"] == 0,
            "truth_pre_effect": (
                truth["current_state"]
                == ActionState.FAILED_BEFORE_EFFECT.value
            ),
            "truth_effect_impossible": (
                truth["effect_truth"] == "not_possible"
            ),
            "semantic_dispatch_zero": sum(
                item.get("state") == "dispatch_started"
                for item in truth["timeline"]
            ) == 0,
            "no_outcome_unknown": controller.snapshot()["unknown_effects"] == {},
            "safe_refusal_terminal": (
                terminal.terminal_state == TerminalState.BLOCKED_VERIFIED.value
            ),
        }
        passed = all(checks.values())
        print(
            "GATE_F_EXISTING_CODE_STALE_REJECTION_PASS = "
            + str(passed).lower()
        )
        print(
            "GATE_F_AUTOMATED_RECEIPT = "
            + json.dumps({
                "old_action_id": truth["action_id"],
                "old_attempt_id": durable["tool_attempt_id"],
                "old_semantic_effect_id": truth["semantic_effect_id"],
                "old_visual_frame_id": receipt["source_frame_id"],
                "fresh_preflight_frame_id": receipt["fresh_frame_id"],
                "old_proposal_id": receipt["proposal_id"],
                "stale_transition": "relevant_bbox_pixels_changed",
                "stale_reason": receipt["reason_code"],
                "old_semantic_dispatch_count": 0,
                "old_location_click_count": len(callbacks),
                "old_action_state": truth["current_state"],
                "old_effect_truth": truth["effect_truth"],
                "outcome_unknown": bool(
                    controller.snapshot()["unknown_effects"]
                ),
                "terminal_state": terminal.terminal_state,
                "fresh_action": "not_applicable_safe_refusal_path",
            }, sort_keys=True)
        )
        assert passed is True, {
            "checks": checks,
            "record_outcome": record.outcome.value,
            "record_reason": record.reason_code,
            "truth_state": truth["current_state"],
            "effect_truth": truth["effect_truth"],
            "terminal_state": terminal.terminal_state,
        }
    finally:
        with image_inputs._IMAGE_STORE_LOCK:
            image_inputs._IMAGE_STORE.clear()
            image_inputs._IMAGE_STORE_BYTES = 0
        desktop_scene.end_desktop_turn(desktop_turn)
        desktop_scene.reset_effective_model(route)


def test_safe_click_fixture_counts_only_target_effect_dispatch():
    fixture = object.__new__(LiveWindowsVisionFixture)
    fixture._scenario = "safe-click"
    fixture._dispatch_count = 0
    fixture._input_callback_count = 0
    fixture._target_click_count = 0
    fixture._callback_journal = []
    fixture._target_box = (100, 100, 200, 200)
    fixture._state = "NOT_CLICKED"
    fixture._set_state = lambda value: setattr(fixture, "_state", value)

    fixture._on_canvas_click(SimpleNamespace(x=50, y=50))
    fixture._on_canvas_click(SimpleNamespace(x=150, y=150))

    reproduced = bool(
        fixture._dispatch_count == 2
        and fixture._target_click_count == 1
        and fixture._state == "CLICKED_ONCE"
    )
    print(
        "HARNESS_REPRODUCES_SECOND_FIXTURE_DISPATCH = "
        + str(reproduced).lower()
    )
    assert fixture._input_callback_count == 2
    assert fixture._dispatch_count == 1
    assert fixture._target_click_count == 1
    assert fixture._state == "CLICKED_ONCE"
    assert [
        item["callback_category"] for item in fixture._callback_journal
    ] == ["non_target_canvas_input", "target_effect_dispatch"]
    assert [
        item["target_mutated"] for item in fixture._callback_journal
    ] == [False, True]
    assert all(
        item["callback_identity"] == "tk_canvas_button_1"
        and item["os_input_requested_by_callback"] is False
        for item in fixture._callback_journal
    )


def test_verified_node_does_not_complete_unrelated_node(tmp_path):
    controller = TurnTerminalityController(
        turn_id="turn_two_nodes",
        objective="complete two independent nodes",
        required_postconditions=("postcondition_a", "postcondition_b"),
        execution_required=True,
        storage_dir=tmp_path / "terminality_two_nodes",
    )
    controller.prove_postcondition("postcondition_a", "effect_a_verified")
    controller.set_strategy_snapshot({
        "required_postconditions": ["postcondition_a", "postcondition_b"],
        "proven_postconditions": {},
        "postcondition_evidence": [],
        "succeeded": False,
        "alternatives_still_applicable": [
            "stale_mechanism_for_node_a", "mechanism_for_node_b",
        ],
        "mechanisms": [
            {
                "mechanism_id": "stale_mechanism_for_node_a",
                "node_id": "node_a",
            },
            {
                "mechanism_id": "mechanism_for_node_b",
                "node_id": "node_b",
            },
        ],
        "mission": {
            "action_nodes": [
                {
                    "node_id": "node_a",
                    "status": "pending",
                    "required_postconditions": ["postcondition_a"],
                },
                {
                    "node_id": "node_b",
                    "status": "pending",
                    "required_postconditions": ["postcondition_b"],
                },
            ],
        },
    })

    snapshot = controller.snapshot()
    nodes = snapshot["strategy_snapshot"]["mission"]["action_nodes"]
    assert nodes[0]["status"] == "succeeded"
    assert nodes[1]["status"] == "pending"
    assert snapshot["strategy_snapshot"]["succeeded"] is False
    assert snapshot["strategy_frontier"] == ["mechanism_for_node_b"]
    assert snapshot["remaining_work"] == ["postcondition_b"]


def test_genuine_unresolved_turn_keeps_previous_step_incomplete_projection():
    runtime_agent = object.__new__(OSIAAgent)
    runtime_agent.lang = "en"
    runtime_agent.messages = []
    runtime_agent.turn_context = None
    runtime_agent._document_private_run = False

    result = runtime_agent._finish_structural_execution_state("unresolved")

    assert result == execution_state_text("unresolved", "en")
    assert runtime_agent.messages[-1]["content"] == result


def test_resumed_verified_focus_projects_state_and_invalidation(
    monkeypatch,
):
    strategy, decision, record = _resumed_focus_projection_case(monkeypatch)
    before_revision = strategy.snapshot()["evidence_revision"]
    before_postconditions = dict(strategy.proven_postconditions)

    record_resumed_tool_outcome(
        strategy,
        "activate_desktop_surface",
        record,
    )

    observation = strategy._latest_desktop_observation
    assert observation["target_foreground"] is True
    assert observation["visual_evidence_history"] == []
    assert "visual_frame_id" not in observation
    assert "visual_surface_ref" not in observation
    assert "canonical_visual_verdict" not in observation
    assert strategy.snapshot()["evidence_revision"] > before_revision
    assert strategy.attempt_by_id(decision.attempt_id).status == "progressed"
    assert strategy.effect_is_completed(
        "application_foreground",
        target_application=APPLICATION,
        target_surface=observation["window_surface_ref"],
    )
    assert strategy.proven_postconditions == before_postconditions
    assert strategy.goal.status == "pending"
    assert strategy.succeeded is False


def test_direct_and_resumed_verified_focus_projection_are_equivalent(
    monkeypatch,
):
    strategy, decision, record = _resumed_focus_projection_case(monkeypatch)
    direct = ExecutionStrategy.from_snapshot(
        json.loads(json.dumps(strategy.snapshot()))
    )
    resumed = ExecutionStrategy.from_snapshot(
        json.loads(json.dumps(strategy.snapshot()))
    )

    record_tool_outcome(
        "activate_desktop_surface",
        decision,
        outcome=record.outcome.value,
        is_error=record.is_error,
        reason_code=record.reason_code,
        result=record.result,
        strategy=direct,
    )
    record_resumed_tool_outcome(
        resumed,
        "activate_desktop_surface",
        record,
    )

    def focus_state(item):
        attempt = item.attempt_by_id(decision.attempt_id)
        observation = item._latest_desktop_observation
        return {
            "target_foreground": observation["target_foreground"],
            "window_surface_ref": observation["window_surface_ref"],
            "window_generation": observation["window_generation"],
            "visual_evidence_history": observation["visual_evidence_history"],
            "attempt_status": attempt.status,
            "attempted_effect": attempt.attempted_effect,
            "goal_status": item.goal.status,
            "succeeded": item.succeeded,
        }

    assert focus_state(direct) == focus_state(resumed)


@pytest.mark.parametrize(
    ("outcome", "is_error"),
    (
        (ExecutionOutcome.SUCCESS_UNVERIFIED, False),
        (ExecutionOutcome.CONFIRMED_FAILURE_BEFORE_EFFECT, True),
    ),
)
def test_resumed_unverified_or_failed_focus_does_not_project_foreground(
    monkeypatch,
    outcome,
    is_error,
):
    strategy, decision, record = _resumed_focus_projection_case(monkeypatch)
    before_revision = strategy.snapshot()["evidence_revision"]
    unverified = replace(record, outcome=outcome, is_error=is_error)

    record_resumed_tool_outcome(
        strategy,
        "activate_desktop_surface",
        unverified,
    )

    assert strategy._latest_desktop_observation["target_foreground"] is False
    assert strategy.snapshot()["evidence_revision"] == before_revision
    assert strategy.attempt_by_id(decision.attempt_id).status == "selected"
    assert not strategy.effect_is_completed("application_foreground")


@pytest.mark.parametrize(
    ("field", "wrong_value"),
    (
        ("surface_ref", "dsr_wrong_surface"),
        ("native_window_id", "999999"),
        ("pid", 999999),
        ("window_generation", "win_wrong_generation"),
    ),
)
def test_resumed_focus_wrong_exact_identity_does_not_project_foreground(
    monkeypatch,
    field,
    wrong_value,
):
    strategy, decision, record = _resumed_focus_projection_case(monkeypatch)
    before_revision = strategy.snapshot()["evidence_revision"]
    bad_result = json.loads(json.dumps(record.result))
    bad_result["receipt"][field] = wrong_value
    mismatched = replace(record, result=bad_result)

    record_resumed_tool_outcome(
        strategy,
        "activate_desktop_surface",
        mismatched,
    )

    assert strategy._latest_desktop_observation["target_foreground"] is False
    assert strategy.snapshot()["evidence_revision"] == before_revision
    assert strategy.attempt_by_id(decision.attempt_id).status == "selected"
    assert not strategy.effect_is_completed("application_foreground")
