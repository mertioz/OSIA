"""Desired continuation gate, intentionally records any still-red capability.

Injected read sources + selected-model stand-in: unit composition only. The
separate background WGC/Terra proof uses real native pixels and no mutation.
No LibraryFixture, app recipe, or physical input is used here.
"""
from dataclasses import replace
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from test_wor293_production_authority import install_authority


def setup_method(loop, mode, *, kind="click", x=40, role="search", ref=None):
    original = loop.selected_model
    def model(packet, frame):
        reply = original(packet, frame)
        target = ref or ("control-ref" if mode == "rich" else "visual")
        payload = dict(reply.payload)
        payload.update(kind="method", action={"kind": kind, "x": x, "y": 40, "target_ref": target,
            "text": loop.active_goal.semantic_target if kind == "type" else "", "direction": "down", "amount": 1})
        claims = []
        for claim in payload["claims"]:
            context = next(ctx for ctx in packet["state"]["claim_contexts"] if ctx["context_ref"] == claim["context_ref"])
            if context["purpose"] == "target_role":
                claim = {**claim, "value": {"role": role, "relevant": True, "goal_id": loop.active_goal.goal_id,
                         "branch_id": "", "destination_surface": "", "x": x, "y": 40}}
            elif context["purpose"] == "branch_predicate":
                # The eventual conditional branch is not observable yet. A
                # preparatory method must still be available.
                claim = {**claim, "status": "inconclusive", "value": None}
            claims.append(claim)
        payload["claims"] = claims
        return replace(reply, payload=payload)
    loop.selected_model = model


def scenario(tmp_path, mode):
    world, loop, authority, store, calls = install_authority(tmp_path, True,
        visual=mode in {"partial", "zero", "mixed"}, coverage="partial" if mode == "partial" else "complete")
    if mode == "partial":
        native = authority.native_observer
        def partial(frame):
            state = native(frame)
            state["controls"] = [{"ref": "unrelated-pane", "identity": "native_control_partial",
                "runtime_id": (9, 8), "label": "Toolbar", "enabled": True, "focused": False,
                "bounds": [0, 0, 10, 10], "native_role": "PaneControl"}]
            return state
        authority.native_observer = partial
    loop.capabilities = authority.capabilities = loop.capabilities | {"computer_type", "computer_scroll"}
    loop.computer._dispatchers.update(type=world.dispatch, scroll=world.dispatch)
    return world, loop, authority, store, calls


@pytest.mark.parametrize("mode", ["rich", "partial", "zero", "mixed"])
def test_first_visual_or_native_setup_does_not_require_final_predicate(tmp_path, mode):
    world, loop, authority, store, calls = scenario(tmp_path, mode)
    setup_method(loop, mode)
    try:
        frame = loop.observe(294)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert world.count == 1 and not loop.state.completion_evidence
        assert len(store.list_action_attempts(next(iter(loop.truth.unresolved_actions(turn_id=loop.state.turn_id))).action_id)) == 1
    finally:
        loop.computer.close()


@pytest.mark.parametrize("mode", ["rich", "partial", "zero", "mixed"])
def test_search_can_continue_from_click_to_type_without_native_identity(tmp_path, mode):
    world, loop, authority, store, calls = scenario(tmp_path, mode)
    setup_method(loop, mode)
    try:
        frame = loop.observe(294)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        setup_method(loop, mode, kind="type")
        frame = loop.observe(294)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert world.count == 2 and not loop.state.completion_evidence
    finally:
        loop.computer.close()


@pytest.mark.parametrize("mode", ["rich", "partial", "zero", "mixed"])
def test_scroll_is_a_preparatory_method_without_a_final_predicate(tmp_path, mode):
    world, loop, authority, store, calls = scenario(tmp_path, mode)
    setup_method(loop, mode, kind="scroll", role="scroll")
    try:
        frame = loop.observe(294)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert world.count == 1 and not loop.state.completion_evidence
    finally:
        loop.computer.close()


@pytest.mark.parametrize("mode", ["rich", "partial", "zero", "mixed"])
def test_new_target_after_navigation_can_use_fresh_authority(tmp_path, mode):
    world, loop, authority, store, calls = scenario(tmp_path, mode)
    setup_method(loop, mode, role="navigation")
    try:
        frame = loop.observe(294)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        native = authority.native_observer
        def next_scene(frame):
            result = native(frame)
            if mode in {"rich", "mixed"}:
                result["controls"] = [{"ref": "next-native-ref", "identity": "native_control_next",
                    "runtime_id": (3, 4), "label": "Next target", "enabled": True, "focused": False,
                    "bounds": [10, 10, 90, 90], "native_role": "ButtonControl"}]
            return result
        authority.native_observer = next_scene
        setup_method(loop, mode, x=75, role="content", ref="next-native-ref" if mode in {"rich", "mixed"} else "visual")
        frame = loop.observe(294)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert world.count == 2
    finally:
        loop.computer.close()
