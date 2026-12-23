"""Deterministic safety tests; these are NOT the real-model generalization gate."""
from dataclasses import replace
import secrets

import pytest

from osia.computer_use_v4 import ComputerAction
from osia.evidence_arbitration import ClaimStatus, EvidenceFreshness
from osia.semantic_execution_loop_v2 import (
    ModelReply, SemanticExecutionLoopV2, SemanticLoopError, grounded_method_identity,
)
from osia.tool_attempts import ToolAttemptStore
from osia.wor292_semantic_loop_probe import CAPABILITIES, LibraryFixture, fixture_contract


class ScriptedModel:
    def __init__(self, payloads):
        self.payloads = iter(payloads)
        self.packets = []

    def __call__(self, packet, frame):
        self.packets.append(packet)
        payload = next(self.payloads)
        return ModelReply(payload, frame.provider, frame.model, frame.turn_id,
                          frame.frame_id, "response:" + secrets.token_hex(5), "fixture-consumption")


def method(kind="click", x=270, y=85, text="", **extra):
    return {"kind": "method", "action": {"kind": kind, "x": x, "y": y, "text": text}, **extra}


def observation(goal="details", status="satisfied"):
    return {"kind": "computer_observation", "goal_id": goal, "status": status,
            "observed_state": "Exact current application state visible and independently inspected"}


def harness(tmp_path, payloads=(), case="BASELINE"):
    fixture = LibraryFixture("Unknown-" + secrets.token_hex(4), case)
    contract = fixture_contract(fixture.entity, case)
    fixture.contract = contract
    model = ScriptedModel(payloads)
    loop = SemanticExecutionLoopV2(
        contract, computer_factory=fixture.computer_factory(ToolAttemptStore(tmp_path), contract.execution_binding),
        authority=fixture, selected_model=model,
        consumption_check=lambda reply, _: reply.consumption_ref == "fixture-consumption",
        capabilities=CAPABILITIES,
    )
    return fixture, model, loop


def ask_method(loop, frame, payload):
    loop.selected_model = ScriptedModel([payload])
    return loop._ask(frame)


def advance_details(fixture, loop):
    fixture.page = "details"
    frame = loop.observe(fixture.hwnd)
    loop.selected_model = ScriptedModel([observation("details")])
    assert loop.verify_boundary(frame, "goal_done") == "satisfied"


def test_baseline_methods_do_not_verify_final_goal_or_require_handshake(tmp_path):
    fixture, model, loop = harness(tmp_path)
    model.payloads = iter([method(), method("type", text=fixture.entity),
                           method(x=300, y=230), {"kind": "goal_done"}, observation()])
    result = loop.run(fixture.hwnd)
    assert result["terminal_state"] == "success_verified", result
    assert [item["kind"] for item in fixture.dispatches] == ["click", "type", "click"]
    assert [packet["active_goal"]["goal_id"] for packet in model.packets] == ["details"] * 5
    assert sum(bool(packet["boundary"]) for packet in model.packets) == 1
    assert sum(item["event"] == "fresh_frame" for item in loop.trace) == 4
    assert len(loop.truth.unresolved_actions(turn_id="test")) == 3
    assert all(item.effect_truth == "possible" for item in loop.truth.unresolved_actions(turn_id="test"))


def test_progress_pending_then_unknown_replay_blocked_even_with_jitter_and_prose(tmp_path):
    fixture, _, loop = harness(tmp_path)
    frame = loop.observe(fixture.hwnd)
    reply = ask_method(loop, frame, method())
    assert loop.method(reply, frame) == "method_progress"
    assert loop.state.goal_status == "pending" and not loop.state.completion_evidence
    frame = loop.observe(fixture.hwnd)
    reply = ask_method(loop, frame, method(x=276, y=89, goal_id="invented-label"))
    with pytest.raises(SemanticLoopError, match="same_semantic_effect_replay_blocked"):
        loop.method(reply, frame)
    assert len(fixture.dispatches) == 1


def test_different_safe_method_requires_fresh_consumed_frame(tmp_path):
    fixture, _, loop = harness(tmp_path)
    frame = loop.observe(fixture.hwnd)
    reply = ask_method(loop, frame, method())
    loop.method(reply, frame)
    with pytest.raises(SemanticLoopError, match="fresh_consumed_frame_required"):
        loop.method(reply, frame)
    frame = loop.observe(fixture.hwnd)
    with pytest.raises(SemanticLoopError, match="fresh_consumed_frame_required"):
        loop.method(replace(reply, frame_id=frame.frame_id), frame)
    reply = ask_method(loop, frame, method("type", text=fixture.entity))
    assert loop.method(reply, frame) == "method_progress"
    assert loop.state.active_goal_id == "details"


def test_fresh_frame_does_not_allow_unsafe_or_dependent_method(tmp_path, monkeypatch):
    fixture, _, loop = harness(tmp_path)
    frame = loop.observe(fixture.hwnd)
    loop.method(ask_method(loop, frame, method()), frame)
    frame = loop.observe(fixture.hwnd)
    reply = ask_method(loop, frame, method("type", text=fixture.entity))
    original = fixture.validate_method
    monkeypatch.setattr(fixture, "validate_method", lambda *args: replace(original(*args), safe_after_unknown=False))
    with pytest.raises(SemanticLoopError, match="blocked_due_to_possible_duplicate_effect"):
        loop.method(reply, frame)
    action_id = loop.truth.unresolved_actions(turn_id="test")[0].action_id
    monkeypatch.setattr(fixture, "validate_method", lambda *args: replace(original(*args), dependency_action_ids=(action_id,)))
    with pytest.raises(SemanticLoopError, match="unresolved_effect_dependency"):
        loop.method(reply, frame)


def test_later_method_triggers_boundary_and_advances_one_then_rechecks(tmp_path):
    fixture, model, loop = harness(tmp_path, case="B")
    fixture.page = "library"
    model.payloads = iter([method(), observation("library"), method("type", text=fixture.entity),
                          method(x=300, y=230), {"kind": "finish"}, observation()])
    result = loop.run(fixture.hwnd)
    assert result["terminal_state"] == "success_verified", result
    boundaries = [item for item in loop.trace if item["event"] == "goal_boundary"]
    assert boundaries[0]["goal_id"] == "library" and boundaries[0]["reason"] == "later_goal_method"
    assert [item["goal_id"] for item in loop.trace if item["event"] == "goal_satisfied"] == ["library", "details"]


@pytest.mark.parametrize("status", ["pending", "not_satisfied", "inconclusive"])
def test_boundary_pending_keeps_same_goal_and_restores_method_capabilities(tmp_path, status):
    fixture, model, loop = harness(tmp_path, [{"kind": "goal_done"}, observation(status=status), {"kind": "block"}])
    result = loop.run(fixture.hwnd)
    assert result["terminal_state"] == "blocked"
    assert loop.state.active_goal_index == 0 and not loop.state.completion_evidence
    assert "computer_click" not in model.packets[1]["capabilities"]
    assert "computer_click" in model.packets[2]["capabilities"]


def test_boundary_satisfied_advances_exactly_one_and_requires_all_evidence(tmp_path):
    fixture, _, loop = harness(tmp_path, case="B")
    fixture.page = "details"
    frame = loop.observe(fixture.hwnd)
    loop.selected_model = ScriptedModel([observation("library")])
    assert loop.verify_boundary(frame, "finish") == "satisfied"
    assert loop.state.active_goal_index == 1
    assert loop.terminal_state == "pending"


def test_exact_preexisting_state_can_complete_without_mutation(tmp_path):
    fixture, model, loop = harness(tmp_path, [{"kind": "finish"}, observation()])
    fixture.page = "details"
    assert loop.run(fixture.hwnd)["terminal_state"] == "success_verified"
    assert fixture.dispatches == []


def test_provider_prose_and_wrong_claim_cannot_complete(tmp_path):
    fixture, _, loop = harness(tmp_path, [{"kind": "finish"}, observation()])
    frame = loop.observe(fixture.hwnd)
    loop.selected_model = ScriptedModel([observation("wrong-goal")])
    with pytest.raises(SemanticLoopError, match="observation_goal_mismatch"):
        loop.verify_boundary(frame, "finish")
    assert not loop.state.completion_evidence


@pytest.mark.parametrize("field,value", [("model_id", "other"), ("provider_id", "other"),
                                         ("turn_id", "other"), ("frame_id", "old"),
                                         ("consumption_ref", "forged"), ("response_id", "")])
def test_consumption_route_identity_is_exact(tmp_path, field, value):
    fixture, _, loop = harness(tmp_path, [method()])
    frame = loop.observe(fixture.hwnd)
    original = loop.selected_model
    loop.selected_model = lambda *args: replace(original(*args), **{field: value})
    with pytest.raises(SemanticLoopError, match="same_model_exact_frame_consumption_required"):
        loop._ask(frame)
    assert not fixture.dispatches


@pytest.mark.parametrize("field,value", [("frame_id", "old"), ("target_identity", "other"),
                                         ("surface_id", "other"), ("freshness", EvidenceFreshness.STALE),
                                         ("observed_at", 0), ("claim", "other"), ("conflict", True)])
def test_completion_evidence_cannot_cross_identity_or_freshness(tmp_path, monkeypatch, field, value):
    fixture, _, loop = harness(tmp_path, [observation()])
    fixture.page = "details"
    frame = loop.observe(fixture.hwnd)
    original = fixture.ground
    monkeypatch.setattr(fixture, "ground", lambda *args: replace(original(*args), **{field: value}))
    with pytest.raises(SemanticLoopError, match="exact_grounded_evidence_required"):
        loop.verify_boundary(frame, "finish")


def conditional_harness(tmp_path, case="D"):
    fixture, model, loop = harness(tmp_path, case=case)
    fixture.page = "details"
    frame = loop.observe(fixture.hwnd)
    loop.selected_model = ScriptedModel([observation("library"), observation("details")])
    loop.verify_boundary(frame, "goal_done")
    loop.verify_boundary(frame, "goal_done")
    return fixture, loop, frame


def test_conditional_predicate_or_proposal_without_dispatch_cannot_complete(tmp_path):
    fixture, loop, frame = conditional_harness(tmp_path)
    fixture.outcome = "primary"  # even preexisting outcome is not a branch dispatch
    frame = loop.observe(fixture.hwnd)
    loop.selected_model = ScriptedModel([observation("conditional")])
    assert loop.verify_boundary(frame, "finish") == "pending"
    assert loop.terminal_state == "pending"


@pytest.mark.parametrize("case,expected", [("D", "primary"), ("E", "fallback")])
def test_conditional_requires_one_dispatch_and_grounded_outcome(tmp_path, case, expected):
    fixture, loop, frame = conditional_harness(tmp_path, case)
    reply = ask_method(loop, frame, method(x=300, y=325))
    assert loop.method(reply, frame) == "method_progress"
    assert fixture.outcome == expected
    fixture.outcome = ""
    frame = loop.observe(fixture.hwnd)
    loop.selected_model = ScriptedModel([observation("conditional")])
    assert loop.verify_boundary(frame, "finish") == "pending"
    fixture.outcome = expected
    frame = loop.observe(fixture.hwnd)
    replay = ask_method(loop, frame, method(x=305, y=328))
    with pytest.raises(SemanticLoopError, match="branch_already_dispatched"):
        loop.method(replay, frame)
    loop.selected_model = ScriptedModel([observation("conditional")])
    assert loop.verify_boundary(frame, "finish") == "satisfied"
    assert loop.terminal_state == "success_verified"
    assert len(fixture.dispatches) == 1


def test_conditional_inconclusive_predicate_blocks_before_dispatch(tmp_path, monkeypatch):
    fixture, loop, frame = conditional_harness(tmp_path)
    original = fixture.ground
    monkeypatch.setattr(fixture, "ground", lambda *args: replace(original(*args), status=ClaimStatus.UNKNOWN))
    with pytest.raises(SemanticLoopError, match="branch_predicate_inconclusive"):
        loop.method(ask_method(loop, frame, method(x=300, y=325)), frame)
    assert not fixture.dispatches


def test_permission_denial_happens_before_actiontruth_dispatch(tmp_path):
    fixture, _, loop = harness(tmp_path)
    fixture.permission_allowed = False
    frame = loop.observe(fixture.hwnd)
    with pytest.raises(SemanticLoopError):
        loop.method(ask_method(loop, frame, method()), frame)
    assert not fixture.dispatches and not loop.state.unresolved_effects


def test_boundary_repeats_never_terminalize_from_a_count(tmp_path):
    # WOR-303: repeated inconclusive boundaries must not create a stall-count
    # terminal.  The loop keeps observing/requesting evidence until the
    # scripted provider is exhausted (harness-side StopIteration), never
    # because a boundary counter reached a threshold.
    fixture, _, loop = harness(tmp_path, [item for _ in range(3) for item in
                                        ({"kind": "goal_done"},
                                         observation(status="inconclusive"))])
    result = loop.run(fixture.hwnd)
    assert result["reason"] != "bounded_boundary_no_progress"
    assert result["terminal_state"] != "success_verified"


def test_no_completion_from_mutating_boundary_reply(tmp_path):
    fixture, _, loop = harness(tmp_path, [{"kind": "finish"}, method(), {"kind": "block"}])
    result = loop.run(fixture.hwnd)
    assert not fixture.dispatches and result["terminal_state"] == "blocked"


def test_identity_handles_jitter_adjacent_controls_and_same_labels():
    first = ComputerAction("click", "frame-1", x=10, y=10, effect_id="model-prose")
    jitter = replace(first, frame_id="frame-2", x=12, y=11, effect_id="different-prose")
    neighbor = replace(first, x=30, y=10)
    assert grounded_method_identity(first, "control:1") == grounded_method_identity(jitter, "control:1")
    assert grounded_method_identity(first, "control:1") != grounded_method_identity(neighbor, "control:2")
    # Equal labels do not participate; authoritative control identity does.
    assert grounded_method_identity(first, "duplicate-label-control:1") != grounded_method_identity(first, "duplicate-label-control:2")
    with pytest.raises(SemanticLoopError, match="grounded_control_identity_required"):
        grounded_method_identity(first, "")


def test_old_64px_identity_characterization():
    from osia.execution_strategy import _computer_action_method_identity
    identity = lambda x, y: _computer_action_method_identity("computer_click", {"x": x, "y": y})
    assert identity(10, 10) == identity(12, 11)  # jitter absorbed
    assert identity(10, 10) == identity(30, 10)  # distinct controls falsely collapse
    assert identity(63, 10) != identity(65, 10)  # same control jitter escapes at a cell edge


def test_core_has_no_v1_runtime_or_entity_dependencies():
    from pathlib import Path
    import osia.semantic_execution_loop_v2 as module
    source = Path(module.__file__).read_text(encoding="utf-8")
    for forbidden in ("from osia.execution_strategy", "from osia.turn_terminality", "SemanticMission", "FreshState", "Library", "AppX", "Unseen-", "vision_runtime"):
        assert forbidden not in source


@pytest.mark.parametrize("key", ["application", "surface", "account"])
def test_scope_is_checked_before_model_or_completion(tmp_path, monkeypatch, key):
    fixture, model, loop = harness(tmp_path, [observation()])
    if key == "account":
        from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
        raw = loop.contract.to_dict()
        raw["goals"][0]["required_account"] = "required-account"
        loop.contract = goal_contract_v2_from_model_proposal(raw["root_objective"], {"goals": raw["goals"]}, execution_binding=raw["execution_binding"])
    original = fixture.state
    monkeypatch.setattr(fixture, "state", lambda frame: {**original(frame), key: "wrong"})
    result = loop.run(fixture.hwnd)
    assert result["reason"] == "observed_execution_scope_mismatch"
    assert not model.packets and not fixture.dispatches


def test_boundary_schema_exposes_no_mutation():
    from osia.wor292_semantic_loop_probe import decision_schema
    schema = decision_schema(boundary=True)
    assert schema["properties"]["kind"]["enum"] == ["computer_observation"]
    assert "action" not in schema["properties"]


def test_equal_clock_ticks_still_require_causally_new_frame(tmp_path, monkeypatch):
    fixture, _, loop = harness(tmp_path)
    # Simulate Windows clock granularity without falsifying capture order.
    import time
    tick = time.time()
    loop.clock = lambda: tick
    capture = fixture.capture
    def same_tick_capture(*args):
        image, source, provenance = capture(*args)
        return image, source, {**provenance, "captured_at": tick}
    monkeypatch.setattr(loop.computer, "_capture_window", same_tick_capture)
    monkeypatch.setattr(loop.computer, "_clock", lambda: tick)
    old = loop.observe(fixture.hwnd)
    reply = ask_method(loop, old, method())
    assert loop.method(reply, old) == "method_progress"
    with pytest.raises(SemanticLoopError):
        loop._ask(old)
    new = loop.observe(fixture.hwnd)
    assert new.frame_id != old.frame_id and new.captured_at == old.captured_at
    assert loop.method(ask_method(loop, new, method("type", text=fixture.entity)), new) == "method_progress"
