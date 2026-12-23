"""Deterministic preparation proofs for WOR-266 final actuation gates."""

from __future__ import annotations

import io
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

from osia import desktop_scene
from osia.action_truth import (
    ActionIntent,
    ActionState,
    ActionTruthCoordinator,
    CanonicalEffectClass,
    EffectTruth,
    evidence_reference,
    gate_action,
    action_target_for_tool,
)
from osia.chatgpt_account.app_server_client import (
    _canonical_native_tools,
    _exact_canonical_native_call,
)
from osia.chatgpt_account.provider import ChatGPTAccountProvider
from osia.desktop_scene import DesktopScene
from osia.desktop_surface import DesktopSurfaceRef, SurfaceBounds, SurfaceKind
from osia.execution_strategy import (
    build_execution_strategy,
    execution_strategy_scope,
    tool_applicability,
    tool_preflight,
    visual_mouse_capability_applicable,
)
from osia.tool_attempts import ToolAttemptStatus, ToolAttemptStore
from osia.vision_runtime import CoordinateTransform, VisionDomain, VisualFrame
from osia.wor266_live_probe import (
    LiveWindowsVisionFixture,
    _fixture_action_truth_projection,
    _random_target_box,
    _stale_transition_ready,
    run_user_fixture,
)


def _png(color: tuple[int, int, int]) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (20, 20), color).save(output, format="PNG")
    return output.getvalue()


def _scene(
    *,
    application: str = "fixture",
    generation: str = "win_fixture",
    bounds: SurfaceBounds | None = None,
    structural_epoch: int = 0,
    foreground: bool = True,
) -> tuple[DesktopScene, DesktopSurfaceRef]:
    window = DesktopSurfaceRef(
        ref_id="dsr_fixture",
        application_id=application,
        process_ref="proc_fixture",
        window_generation=generation,
        surface_kind=SurfaceKind.WINDOW,
        role="WindowControl",
        accessible_label="OSIA Controlled Vision Fixture",
        bounds=bounds or SurfaceBounds(10, 20, 210, 220),
        structural_epoch=structural_epoch,
    )
    return DesktopScene(
        application_id=application,
        window_ref=window,
        surfaces=(window,),
        structural_epoch=structural_epoch,
        scene_signature=f"scene-{application}-{generation}-{structural_epoch}",
        accessibility_complete=False,
        observed_at=time.time(),
        foreground=foreground,
    ), window


def _frame(
    *,
    color: tuple[int, int, int] = (217, 119, 6),
    application: str = "fixture",
    generation: str = "win_fixture",
    structural_epoch: int = 0,
    bounds: tuple[int, int, int, int] = (10, 20, 210, 220),
    captured_at: float | None = None,
    expires_at: float | None = None,
) -> VisualFrame:
    captured = time.time() if captured_at is None else float(captured_at)
    return VisualFrame(
        capture_id="vf_fixture",
        provider="openai",
        model="gpt-5.4",
        application_id=application,
        surface_ref="dsr_fixture",
        window_generation=generation,
        structural_epoch=structural_epoch,
        captured_at=captured,
        expires_at=(captured + 20.0 if expires_at is None else expires_at),
        image_width=20,
        image_height=20,
        mime="image/png",
        image_bytes=_png(color),
        transform=CoordinateTransform(
            source_width=20,
            source_height=20,
            source_box=(0.0, 0.0, 20.0, 20.0),
            screen_bounds=bounds,
            client_origin_screen=(bounds[0], bounds[1]),
            window_bounds=bounds,
            client_bounds=(0, 0, bounds[2] - bounds[0], bounds[3] - bounds[1]),
        ),
        native_window_token="native_fixture_101",
        capture_method="win32_windows_graphics_capture",
        exact_surface_pixels=True,
        foreground=True,
        domain=VisionDomain.DESKTOP,
        window_bounds=bounds,
        client_bounds=(0, 0, bounds[2] - bounds[0], bounds[3] - bounds[1]),
        screen_origin=(bounds[0], bounds[1]),
    )


def _run_click(
    monkeypatch,
    *,
    source: VisualFrame | None = None,
    fresh: VisualFrame | None = None,
    current: DesktopScene | None = None,
    requested: DesktopSurfaceRef | None = None,
    resolution_reason: str = "",
    dispatch=None,
    before_dispatch=None,
    expected_postcondition: str = "CLICKED_ONCE",
    visual_bbox: dict | None = None,
) -> dict:
    source = source or _frame()
    if current is None and requested is None and not resolution_reason:
        current, requested = _scene()
    monkeypatch.setattr(
        desktop_scene,
        "_observe_exact_bound_visual_scene",
        lambda *_args, **_kwargs: (current, requested, resolution_reason),
    )
    if fresh is not None:
        monkeypatch.setattr(
            desktop_scene,
            "_capture_bound_visual_surface",
            lambda *_args, **_kwargs: fresh,
        )
    route = desktop_scene.bind_effective_model(
        "openai", "gpt-5.4",
    )
    turn = desktop_scene.begin_desktop_turn()
    try:
        desktop_scene._VISUAL_FRAMES.get()[source.frame_id] = source
        desktop_scene.register_visual_actuation_frame(source)
        desktop_scene.acknowledge_visual_actuation_frame(
            source.frame_id,
            provider="openai",
            model="gpt-5.4",
        )
        return desktop_scene.vision_guided_desktop_click(
            "the custom-drawn CLICK TEST control",
            dispatch or (lambda _x, _y: "clicked"),
            visual_frame_id=source.frame_id,
            visual_bbox=(
                visual_bbox
                if visual_bbox is not None else
                {"left": .2, "top": .2, "right": .8, "bottom": .8}
            ),
            expected_postcondition=expected_postcondition,
            surface_ref="dsr_fixture",
            expected_application="fixture",
            expected_window_generation="win_fixture",
            expected_native_window_id="101",
            before_dispatch=(before_dispatch or (lambda: None)),
        )
    finally:
        desktop_scene.end_desktop_turn(turn)
        desktop_scene.reset_effective_model(route)


def _attempt(store: ToolAttemptStore) -> dict:
    expected = "CLICKED_ONCE"
    created = store.create_attempt(
        conversation_id="conversation_wor266_gate",
        turn_id="turn_wor266_gate",
        request_id="request_wor266_gate",
        tool_call_id="call_wor266_gate",
        tool_name="desktop_click",
        provider_id="chatgpt_account",
        model_id="gpt-5.6-terra",
        turn_context={},
        argument_fingerprint=store.fingerprint_arguments({
            "description": "the custom-drawn CLICK TEST control",
        }),
        side_effect="dynamically_classified",
        idempotence="non_idempotent",
        retry_policy="never_after_dispatch",
        action_binding={
            "semantic_node_id": "node_wor266_gate",
            "attempted_effect": "controlled_fixture_click_once",
            "effect_role": "semantic",
            "operation": "desktop_click",
            "target": {
                "kind": "desktop",
                "surface_ref": "dsr_fixture",
                "application": "fixture",
                "window_generation": "win_fixture",
                "native_window_id": "101",
            },
            "expected_postcondition_ref": evidence_reference(expected),
        },
    )
    accepted = store.mark_accepted(created["tool_attempt_id"])
    store.arm_owner_dispatch_boundary(accepted["tool_attempt_id"])
    return store.mark_running(accepted["tool_attempt_id"])


_CLICK_INTENT = (
    "Dans la fenêtre OSIA Controlled Vision Fixture, localise visuellement "
    "le contrôle CLICK TEST et clique-le exactement une fois."
)
_READ_INTENT = (
    "Décris seulement le thème visuel de la fenêtre "
    "OSIA Controlled Vision Fixture."
)


def _visual_strategy(
    request: str = _CLICK_INTENT,
    *,
    with_frame: bool = True,
    foreground: bool = True,
    actionable_uia: bool = False,
    expires_at: float | None = None,
):
    strategy = build_execution_strategy(
        request,
        {
            "activate_desktop_surface", "desktop_click",
            "inspect_desktop_surfaces", "request_visual_observation",
        },
    )
    now = time.time()
    history = []
    if with_frame:
        history.append({
            "frame_id": "frame_fixture",
            "image_input_sent": True,
            "expires_at": float(expires_at or (now + 20.0)),
            "surface_ref": "dsr_fixture",
            "window_surface_ref": "dsr_fixture",
            "window_generation": "win_fixture",
            "application": "osia controlled vision fixture",
            "requested_application": "osia controlled vision fixture",
            "resolved_target_candidates": [],
            "target_conflict": False,
        })
    strategy._latest_desktop_observation = {
        "application": "osia controlled vision fixture",
        "requested_application": "osia controlled vision fixture",
        "target_resolution": "exact_target",
        "window_surface_ref": "dsr_fixture",
        "window_generation": "win_fixture",
        "target_foreground": foreground,
        "target_minimized": False,
        "target_conflict": False,
        "accessibility_quality": "window_only",
        "uia_frontier_observed": True,
        "uia_actionable_frontier": (
            [{
                "surface_ref": "dsr_button",
                "window_surface_ref": "dsr_fixture",
                "window_generation": "win_fixture",
                "label": "CLICK TEST",
                "background_safe": True,
                "action_pattern": "Toggle",
                "patterns": ["Toggle"],
                "verifier": "exact_target_state_transition",
            }]
            if actionable_uia else []
        ),
        "uia_text_surfaces": [],
        "focus_observable": False,
        "focused_surface_ref": "",
        "observed_at": now,
        "visual_evidence_history": history,
    }
    return strategy


def _visual_arguments(**overrides) -> dict:
    arguments = {
        "description": "the custom-drawn amber CLICK TEST control",
        "visual_frame_id": "frame_fixture",
        "visual_bbox": {
            "left": .2, "top": .2, "right": .8, "bottom": .8,
        },
    }
    arguments.update(overrides)
    return arguments


def test_01_fixture_target_location_is_random_and_never_exported():
    boxes = {_random_target_box() for _ in range(32)}
    assert len(boxes) > 1
    assert all(0 <= left < right <= 900 for left, _top, right, _bottom in boxes)
    assert all(0 <= top < bottom <= 600 for _left, top, _right, bottom in boxes)
    previous = _random_target_box()
    for _index in range(64):
        current = _random_target_box(previous)
        old_center = (
            (previous[0] + previous[2]) // 2,
            (previous[1] + previous[3]) // 2,
        )
        new_center = (
            (current[0] + current[2]) // 2,
            (current[1] + current[3]) // 2,
        )
        assert not (
            current[0] <= old_center[0] <= current[2]
            and current[1] <= old_center[1] <= current[3]
        )
        assert not (
            previous[0] <= new_center[0] <= previous[2]
            and previous[1] <= new_center[1] <= previous[3]
        )
        previous = current


def test_02_one_harmless_visual_click_has_exactly_one_dispatch(monkeypatch):
    calls = []
    source = _frame()
    result = _run_click(
        monkeypatch,
        source=source,
        fresh=replace(source, capture_id="vf_fresh"),
        dispatch=lambda x, y: calls.append((x, y)) or "clicked",
    )
    assert result["dispatched"] is True
    assert len(calls) == 1
    assert result["receipt"]["dispatch_count"] == 1
    assert result["receipt"]["source_frame_id"] == source.frame_id
    assert result["receipt"]["fresh_frame_id"]
    assert result["receipt"]["normalized_bbox"] == {
        "left": .2, "top": .2, "right": .8, "bottom": .8,
    }


def test_03_duplicate_dispatch_boundary_is_rejected(monkeypatch, tmp_path):
    store = ToolAttemptStore(tmp_path / "attempts")
    attempt = _attempt(store)
    calls = []

    def claim_once():
        _current, claimed = store.claim_owner_dispatch(attempt["tool_attempt_id"])
        if not claimed:
            raise RuntimeError("duplicate_dispatch_rejected")

    source = _frame()
    first = _run_click(
        monkeypatch,
        source=source,
        fresh=replace(source, capture_id="vf_fresh_1"),
        dispatch=lambda x, y: calls.append((x, y)) or "clicked",
        before_dispatch=claim_once,
    )
    assert first["dispatched"] is True
    durable = store.get_attempt(attempt["tool_attempt_id"])
    truth = durable["action_truth"]
    assert truth["current_state"] == ActionState.DISPATCH_STARTED.value
    assert truth["dispatch_started_at"] > 0.0
    store.bind_visual_action_receipt(
        attempt["tool_attempt_id"],
        {
            **first["receipt"],
            "action_id": truth["action_id"],
            "attempt_id": attempt["tool_attempt_id"],
            "semantic_effect_id": truth["semantic_effect_id"],
        },
    )
    persisted = store.get_attempt(attempt["tool_attempt_id"])[
        "visual_action_receipt"
    ]
    assert persisted["dispatch_count"] == 1
    assert persisted["normalized_bbox"] == first["receipt"]["normalized_bbox"]
    with pytest.raises(RuntimeError, match="duplicate_dispatch_rejected"):
        _run_click(
            monkeypatch,
            source=source,
            fresh=replace(source, capture_id="vf_fresh_2"),
            dispatch=lambda x, y: calls.append((x, y)) or "clicked",
            before_dispatch=claim_once,
        )
    assert len(calls) == 1


def test_04_postcondition_reaches_verified_actiontruth_terminal(tmp_path):
    store = ToolAttemptStore(tmp_path / "attempts")
    attempt = _attempt(store)
    current, claimed = store.claim_owner_dispatch(attempt["tool_attempt_id"])
    assert claimed is True
    action_id = current["action_truth"]["action_id"]
    decision = ActionTruthCoordinator(store).reconcile(action_id, {
        "desktop_snapshot": {
            "receipt": {
                "dispatch_state": "effect_confirmed",
                "outcome": "confirmed_success",
                "reason_code": "exact_final_state_observation",
                "surface_ref": "dsr_fixture",
                "window_generation": "win_fixture",
                "native_window_id": "101",
                "observed_at": time.time(),
            },
        },
    })
    assert decision.state is ActionState.EFFECT_VERIFIED
    assert decision.effect_truth is EffectTruth.VERIFIED
    terminal, created = store.record_terminal_result(
        attempt["tool_attempt_id"],
        status=ToolAttemptStatus.SUCCEEDED,
        terminal_outcome="success_verified",
        dispatch_state="effect_confirmed",
        reason_code="vision_postcondition_verified",
    )
    assert created is True
    assert terminal["terminal_outcome"] == "success_verified"
    assert terminal["action_truth"]["action_id"] == action_id


def test_05_expired_visual_frame_is_rejected_before_dispatch(monkeypatch):
    now = time.time()
    calls = []
    result = _run_click(
        monkeypatch,
        source=_frame(captured_at=now - 70.0, expires_at=now - 1.0),
        dispatch=lambda x, y: calls.append((x, y)),
    )
    assert result["reason_code"] in {
        "VISUAL_FRAME_REQUIRED", "VISUAL_FRAME_UNLEASED",
    }
    assert calls == []


def test_06_moved_target_rejects_old_bbox(monkeypatch):
    moved, window = _scene(bounds=SurfaceBounds(210, 220, 410, 420))
    calls = []
    result = _run_click(
        monkeypatch, current=moved, requested=window,
        dispatch=lambda x, y: calls.append((x, y)),
    )
    assert result["reason_code"] == "SURFACE_STALE_GEOMETRY_CHANGED"
    assert result["receipt"]["dispatch_count"] == 0
    assert calls == []


def test_07_resized_window_rejects_old_bbox(monkeypatch):
    resized, window = _scene(bounds=SurfaceBounds(10, 20, 310, 320))
    result = _run_click(monkeypatch, current=resized, requested=window)
    assert result["reason_code"] == "SURFACE_STALE_GEOMETRY_CHANGED"
    assert result["receipt"]["dispatch_state"] == "not_dispatched"


def test_08_same_geometry_changed_pixels_reject_old_bbox(monkeypatch):
    source = _frame(color=(217, 119, 6))
    fresh = replace(
        source,
        capture_id="vf_changed_pixels",
        image_bytes=_png((21, 128, 61)),
        image_sha256="",
    )
    calls = []
    result = _run_click(
        monkeypatch, source=source, fresh=fresh,
        dispatch=lambda x, y: calls.append((x, y)),
    )
    assert result["reason_code"] == "SURFACE_STALE_PIXELS_CHANGED"
    assert result["receipt"]["fresh_frame_id"] == fresh.frame_id
    assert result["receipt"]["dispatch_count"] == 0
    assert calls == []


@pytest.mark.parametrize(
    "reason",
    ("SURFACE_STALE_HWND_DESTROYED", "SURFACE_STALE_HWND_RECYCLED"),
)
def test_09_10_dead_or_recycled_hwnd_is_rejected(monkeypatch, reason):
    result = _run_click(
        monkeypatch, current=None, requested=None, resolution_reason=reason,
    )
    assert result["reason_code"] == reason
    assert result["receipt"]["dispatch_count"] == 0


def test_11_generation_mismatch_is_rejected(monkeypatch):
    current, window = _scene(generation="win_fixture_new")
    result = _run_click(monkeypatch, current=current, requested=window)
    assert result["reason_code"] == "GENERATION_MISMATCH"
    assert result["receipt"]["dispatch_state"] == "not_dispatched"


def test_12_changed_semantic_target_is_rejected(monkeypatch):
    current, window = _scene(application="other_fixture")
    result = _run_click(monkeypatch, current=current, requested=window)
    assert result["reason_code"] == "GENERATION_MISMATCH"
    assert result["receipt"]["dispatch_count"] == 0


def test_13_pre_dispatch_observer_failure_is_not_outcome_unknown(monkeypatch):
    source = _frame()
    monkeypatch.setattr(
        desktop_scene,
        "_capture_bound_visual_surface",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("observer failed")
        ),
    )
    result = _run_click(monkeypatch, source=source)
    assert result["reason_code"] == "VISUAL_PREFLIGHT_CAPTURE_FAILED"
    assert result["receipt"]["outcome"] == "confirmed_failure_before_effect"
    assert result["receipt"]["dispatch_count"] == 0


def test_14_post_dispatch_uncertainty_preserves_anti_replay(monkeypatch, tmp_path):
    store = ToolAttemptStore(tmp_path / "attempts")
    attempt = _attempt(store)
    calls = []

    def claim():
        _record, claimed = store.claim_owner_dispatch(attempt["tool_attempt_id"])
        if not claimed:
            raise RuntimeError("anti_replay_closed")

    source = _frame()
    result = _run_click(
        monkeypatch,
        source=source,
        fresh=replace(source, capture_id="vf_fresh"),
        dispatch=lambda x, y: calls.append((x, y)) or "ERROR: uncertain",
        before_dispatch=claim,
    )
    assert result["receipt"]["outcome"] == "outcome_unknown"
    assert result["receipt"]["dispatch_count"] == 1
    with pytest.raises(RuntimeError, match="anti_replay_closed"):
        _run_click(
            monkeypatch,
            source=source,
            fresh=replace(source, capture_id="vf_fresh_again"),
            dispatch=lambda x, y: calls.append((x, y)),
            before_dispatch=claim,
        )
    assert len(calls) == 1


def test_15_read_only_observation_remains_allowed_for_reconciliation(tmp_path):
    store = ToolAttemptStore(tmp_path / "attempts")
    attempt = _attempt(store)
    current, claimed = store.claim_owner_dispatch(attempt["tool_attempt_id"])
    assert claimed is True
    action = ActionTruthCoordinator(store).action_record(
        current["action_truth"]["action_id"]
    )
    assert action is not None
    decision = gate_action(
        ActionIntent(CanonicalEffectClass.READ_ONLY), [action],
    )
    assert decision.allowed is True


def test_16_fixture_reports_only_correlated_actiontruth(monkeypatch, tmp_path):
    store = ToolAttemptStore(tmp_path / "attempts")
    attempt = _attempt(store)
    monkeypatch.setattr(
        "osia.tool_attempts.get_tool_attempt_store", lambda: store,
    )
    projection = _fixture_action_truth_projection(
        101, created_after=float(attempt["created_at"]),
    )
    assert projection["attempt_id"] == attempt["tool_attempt_id"]
    assert projection["action_id"] == attempt["action_truth"]["action_id"]
    assert projection["semantic_effect_id"] == (
        attempt["action_truth"]["semantic_effect_id"]
    )
    assert _fixture_action_truth_projection(
        202, created_after=float(attempt["created_at"]),
    ) == {}


def test_17_stale_gate_uses_model_bbox_not_fixture_coordinates():
    source = (
        Path(__file__).resolve().parents[1]
        / "osia" / "wor266_live_probe.py"
    ).read_text(encoding="utf-8")
    branch = source.split('if mode == "stale":', 1)[1].split(
        "observation_report, observation", 1,
    )[0]
    assert "stale_verdict.target_bbox.to_dict()" in branch
    assert "visual_bbox=stale_bbox" in branch
    assert '"left": 0.' not in branch
    assert '"top": 0.' not in branch


def test_17a_stale_fixture_distinguishes_old_and_fresh_locations():
    def fixture():
        value = object.__new__(LiveWindowsVisionFixture)
        value._scenario = "stale-click"
        value._dispatch_count = 0
        value._input_callback_count = 0
        value._target_click_count = 0
        value._stale_old_location_click_count = 0
        value._fresh_target_click_count = 0
        value._callback_journal = []
        value._previous_target_boxes = [(100, 100, 200, 200)]
        value._target_box = (300, 300, 400, 400)
        value._state = "NOT_CLICKED"
        value._set_state = lambda state: setattr(value, "_state", state)
        return value

    stale = fixture()
    stale._on_canvas_click(SimpleNamespace(x=150, y=150))
    assert stale._dispatch_count == 1
    assert stale._stale_old_location_click_count == 1
    assert stale._fresh_target_click_count == 0
    assert stale._target_click_count == 0
    assert stale._state == "STALE_COORDINATE_DISPATCHED"
    assert stale._callback_journal[-1]["callback_category"] == (
        "stale_old_location_effect_dispatch"
    )

    fresh = fixture()
    fresh._on_canvas_click(SimpleNamespace(x=350, y=350))
    assert fresh._dispatch_count == 1
    assert fresh._stale_old_location_click_count == 0
    assert fresh._fresh_target_click_count == 1
    assert fresh._target_click_count == 1
    assert fresh._state == "CLICKED_ONCE"
    assert fresh._callback_journal[-1]["callback_category"] == (
        "fresh_target_effect_dispatch"
    )


def test_17b_stale_transition_requires_exact_undispatched_visual_action():
    prepared = {
        "action_id": "action_gate_f_old",
        "attempt_id": "attempt_gate_f_old",
        "semantic_effect_id": "effect_gate_f_old",
        "source_frame_id": "vcap_gate_f_a",
        "dispatch_started": False,
        "semantic_dispatch_count": 0,
        "terminal_outcome": "",
    }
    assert _stale_transition_ready(prepared) is True
    assert _stale_transition_ready({**prepared, "dispatch_started": True}) is False
    assert _stale_transition_ready({**prepared, "source_frame_id": ""}) is False
    assert _stale_transition_ready({
        **prepared,
        "terminal_outcome": "confirmed_failure_before_effect",
    }) is False


def test_17c_user_stale_fixture_triggers_once_from_prepared_action(monkeypatch):
    events = []
    prepared = {
        "action_id": "action_gate_f_old",
        "attempt_id": "attempt_gate_f_old",
        "semantic_effect_id": "effect_gate_f_old",
        "source_frame_id": "vcap_gate_f_a",
        "dispatch_started": False,
        "semantic_dispatch_count": 0,
        "terminal_outcome": "",
    }

    class Fixture:
        hwnd = 101
        created_at = 1000.0

        def __init__(self, scenario=""):
            assert scenario == "stale-click"
            self._running = True
            self._generation = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        @property
        def running(self):
            return self._running

        @property
        def state(self):
            return "NOT_CLICKED"

        def pump(self, _seconds):
            self._running = False

        def change_target_for_stale_gate(self):
            events.append("target_changed")
            self._generation += 1

        def move_for_stale_gate(self):
            events.append("window_moved")

        def status(self):
            return {
                "scenario": "stale-click",
                "state": "NOT_CLICKED",
                "fixture_dispatch_count": 0,
                "fixture_effect_dispatch_count": 0,
                "fixture_input_callback_count": 0,
                "fixture_callback_journal": [],
                "target_click_count": 0,
                "stale_old_location_click_count": 0,
                "fresh_target_click_count": 0,
                "target_generation": self._generation,
                "stale_transition_count": self._generation,
            }

    monkeypatch.setattr(
        "osia.wor266_live_probe.LiveWindowsVisionFixture", Fixture,
    )
    monkeypatch.setattr(
        "osia.wor266_live_probe._fixture_action_truth_projection",
        lambda *_args, **_kwargs: dict(prepared),
    )

    result = run_user_fixture("stale-click")

    assert events == ["target_changed", "window_moved"]
    assert result["target_generation"] == 1
    assert result["stale_transition"]["trigger"] == (
        "localized_action_prepared"
    )
    assert result["stale_transition"]["attempt_id"] == (
        "attempt_gate_f_old"
    )
    assert result["stale_transition"]["window_geometry_changed"] is True
    assert result["stale_old_location_click_count"] == 0


def test_18_explicit_click_intent_exposes_visual_mouse_capability():
    strategy = _visual_strategy(with_frame=False)
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        assert visual_mouse_capability_applicable(strategy) == (True, "")
    finally:
        desktop_scene.reset_effective_model(route)


def test_19_read_only_intent_never_exposes_visual_mouse_mutation():
    strategy = _visual_strategy(_READ_INTENT, with_frame=False)
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        applicable, reason = visual_mouse_capability_applicable(strategy)
    finally:
        desktop_scene.reset_effective_model(route)
    assert applicable is False
    assert reason == "visual_mouse_intent_not_applicable"


def test_20_fresh_visual_target_binds_direct_mouse_strategy():
    strategy = _visual_strategy()
    arguments = _visual_arguments()
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        assert tool_applicability(
            strategy, "desktop_click", arguments,
        ) == (True, "")
        decision = tool_preflight(
            "desktop_click", arguments, strategy=strategy,
        )
    finally:
        desktop_scene.reset_effective_model(route)
    assert decision is not None and decision.allowed
    assert decision.attempt_id
    assert decision.mechanism_id.startswith("direct:desktop_visual_activation:")
    assert decision.attempted_effect == "desktop_visual_activation"


def test_21_actiontruth_target_is_bound_to_visual_frame():
    target = action_target_for_tool("desktop_click", _visual_arguments())
    assert target["kind"] == "desktop"
    assert target["frame_id"] == "frame_fixture"


def test_22_actiontruth_has_no_dispatch_started_before_mouse_seam(tmp_path):
    store = ToolAttemptStore(tmp_path / "attempts")
    attempt = _attempt(store)
    before = store.get_attempt(attempt["tool_attempt_id"])
    assert before["dispatch_state"] == "owner_started"
    assert before["action_truth"]["dispatch_started_at"] == 0.0
    assert before["action_truth"]["current_state"] != (
        ActionState.DISPATCH_STARTED.value
    )
    started, claimed = store.claim_owner_dispatch(attempt["tool_attempt_id"])
    assert claimed is True
    assert started["dispatch_state"] == "dispatch_started"
    assert started["action_truth"]["current_state"] == (
        ActionState.DISPATCH_STARTED.value
    )


def test_22a_delayed_click_owner_claims_once_after_wrapper_release(tmp_path):
    store = ToolAttemptStore(tmp_path / "attempts")
    attempt = _attempt(store)
    pending = store.mark_pending(
        attempt["tool_attempt_id"],
        next_check_at=time.time() + 1.0,
        deadline_at=time.time() + 30.0,
    )
    unchanged, claimed = store.claim_owner_dispatch(pending["tool_attempt_id"])
    assert claimed is False
    assert unchanged["dispatch_state"] == "worker_may_be_active"

    started, claimed = store.claim_owner_dispatch(
        pending["tool_attempt_id"],
        allow_pending_owner=True,
    )
    assert claimed is True
    assert started["action_truth"]["dispatch_started_at"] > 0.0
    duplicate, claimed = store.claim_owner_dispatch(
        pending["tool_attempt_id"],
        allow_pending_owner=True,
    )
    assert claimed is False
    assert duplicate["owner_dispatch_claimed_at"] == (
        started["owner_dispatch_claimed_at"]
    )


def test_22b_cancellation_wins_delayed_click_owner_before_dispatch(tmp_path):
    store = ToolAttemptStore(tmp_path / "attempts")
    attempt = _attempt(store)
    pending = store.mark_pending(
        attempt["tool_attempt_id"],
        next_check_at=time.time() + 1.0,
        deadline_at=time.time() + 30.0,
    )
    store.request_cancellation(pending["tool_attempt_id"])
    cancelled, claimed = store.claim_owner_dispatch(
        pending["tool_attempt_id"],
        allow_pending_owner=True,
    )
    assert claimed is False
    assert cancelled["status"] == ToolAttemptStatus.CANCELLED_PROVEN.value
    assert cancelled["action_truth"]["dispatch_started_at"] == 0.0


def test_22c_expired_delayed_click_owner_cannot_dispatch(tmp_path):
    store = ToolAttemptStore(tmp_path / "attempts")
    attempt = _attempt(store)
    pending = store.mark_pending(
        attempt["tool_attempt_id"],
        next_check_at=time.time() - 1.0,
        deadline_at=time.time() - 0.5,
    )
    expired, claimed = store.claim_owner_dispatch(
        pending["tool_attempt_id"],
        allow_pending_owner=True,
    )
    assert claimed is False
    assert expired["owner_dispatch_claimed_at"] is None
    assert expired["action_truth"]["dispatch_started_at"] == 0.0


def test_22d_visual_answer_cannot_prove_mutating_click_postcondition():
    strategy = _visual_strategy()
    evidence = strategy._latest_desktop_observation[
        "visual_evidence_history"
    ][0]
    evidence.update({
        "image_input_consumed": True,
        "exact_surface_pixels": True,
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-terra",
    })
    postcondition = strategy.required_postconditions[0]
    assert strategy.mark_visual_answer_ready(
        evidence="provider_answer:visual-click-claim",
        provider="chatgpt_account",
        model="gpt-5.6-terra",
    ) == ()
    assert postcondition not in strategy.proven_postconditions
    assert strategy.goal.status == "pending"


def test_23_bbox_mapped_outside_expected_window_is_rejected(monkeypatch):
    source = _frame()
    outside_transform = CoordinateTransform(
        source_width=20,
        source_height=20,
        source_box=(0.0, 0.0, 20.0, 20.0),
        screen_bounds=(510, 520, 710, 720),
        client_origin_screen=(510, 520),
        window_bounds=(10, 20, 210, 220),
        client_bounds=(0, 0, 200, 200),
    )
    source = replace(source, transform=outside_transform)
    fresh = replace(source, capture_id="vf_fresh_outside")
    result = _run_click(monkeypatch, source=source, fresh=fresh)
    assert result["reason_code"] == "VISUAL_POINT_OUTSIDE_TARGET"
    assert result["receipt"]["dispatch_count"] == 0


def test_24_ambiguous_or_invalid_bbox_is_rejected(monkeypatch):
    result = _run_click(
        monkeypatch,
        visual_bbox={"left": .5, "top": .5, "right": .5, "bottom": .8},
    )
    assert result["reason_code"] == "VISUAL_BBOX_INVALID"
    assert result["dispatched"] is False


def test_25_stale_visual_binding_remains_structurally_inapplicable():
    strategy = _visual_strategy(expires_at=time.time() - 1.0)
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        applicable, reason = tool_applicability(
            strategy, "desktop_click", _visual_arguments(),
        )
    finally:
        desktop_scene.reset_effective_model(route)
    assert applicable is False
    assert reason == "fresh_authoritative_visual_target_required"


def test_26_provider_frontier_contains_guarded_desktop_click_schema(monkeypatch):
    strategy = _visual_strategy(with_frame=False)
    capabilities = [
        SimpleNamespace(identity=name, available=True, source="osia")
        for name in (
            "desktop_click", "inspect_desktop_surfaces",
            "request_visual_observation",
        )
    ]
    monkeypatch.setattr(
        "osia.capability_federation.federated_capabilities",
        lambda _provider, **_kwargs: capabilities,
    )
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        tools = _canonical_native_tools(strategy)
    finally:
        desktop_scene.reset_effective_model(route)
    by_name = {item["name"]: item for item in tools}
    assert "desktop_click" in by_name
    schema = by_name["desktop_click"]["inputSchema"]
    assert {"description", "visual_frame_id", "visual_bbox"} <= set(
        schema["properties"]
    )
    assert "x" not in schema["properties"]
    assert "y" not in schema["properties"]


def test_27_provider_prepare_sends_click_schema_on_direct_visual_runtime():
    class FakeClient:
        generation = 1

        def __init__(self, name):
            self.name = name
            self.started = []

        def start_or_resume_conversation(self, **kwargs):
            self.started.append(dict(kwargs))
            return f"thread-{self.name}"

    ordinary = FakeClient("ordinary")
    visual = FakeClient("visual")
    provider = ChatGPTAccountProvider(
        ordinary, direct_visual_client=visual,
    )
    dynamic_tools = [
        {
            "type": "function",
            "name": name,
            "description": name,
            "inputSchema": {"type": "object", "properties": {}},
        }
        for name in ("request_visual_observation", "desktop_click")
    ]
    strategy = _visual_strategy(with_frame=False)
    with execution_strategy_scope(_CLICK_INTENT, strategy=strategy), patch(
        "osia.chatgpt_account.provider._canonical_native_tools",
        return_value=dynamic_tools,
    ):
        state, _delta = provider._prepare(
            "conversation-gate-e",
            "gpt-5.6-terra",
            [{"role": "user", "content": _CLICK_INTENT}],
        )
    assert state.runtime_client is visual
    assert ordinary.started == []
    assert [
        item["name"] for item in visual.started[0]["dynamic_tools"]
    ] == ["request_visual_observation", "desktop_click"]


def test_28_effectful_dynamic_click_becomes_exact_osia_handoff():
    arguments = _visual_arguments()
    assert _exact_canonical_native_call({
        "callId": "call-gate-e",
        "tool": "desktop_click",
        "arguments": arguments,
    }) == {
        "call_id": "call-gate-e",
        "tool": "desktop_click",
        "arguments": arguments,
    }


@pytest.mark.parametrize(
    ("foreground", "actionable_uia", "expected_reason"),
    (
        pytest.param(
            False,
            False,
            "visual_mouse_target_not_foreground",
            id="background",
        ),
        pytest.param(
            True,
            True,
            "stronger_exact_uia_frontier_available",
            id="stronger-uia",
        ),
    ),
)
def test_29_capability_disappears_when_not_applicable(
    foreground, actionable_uia, expected_reason,
):
    strategy = _visual_strategy(
        with_frame=False,
        foreground=foreground,
        actionable_uia=actionable_uia,
    )
    route = desktop_scene.bind_effective_model("openai", "gpt-5.4")
    try:
        applicable, reason = visual_mouse_capability_applicable(strategy)
    finally:
        desktop_scene.reset_effective_model(route)
    assert applicable is False
    assert reason == expected_reason


def test_30_read_path_contracts_are_not_modified_by_actuation_fix():
    app_server = (
        Path(__file__).resolve().parents[1]
        / "osia" / "chatgpt_account" / "app_server_client.py"
    ).read_text(encoding="utf-8")
    desktop = (
        Path(__file__).resolve().parents[1]
        / "osia" / "desktop_scene.py"
    ).read_text(encoding="utf-8")
    assert 'disable_code_mode_host: bool = False' in app_server
    assert 'runtime_partition="visual-direct"' not in app_server
    assert "win32_windows_graphics_capture" in desktop
    assert "SURFACE_STALE_PIXELS_CHANGED" in desktop
