"""Closed target/claim namespaces and the irreducible input data boundary."""
from copy import deepcopy
from types import SimpleNamespace

import jsonschema
import pytest


def schema_and_payload():
    from osia.semantic_v2_model import production_decision_schema
    schema = production_decision_schema(goal_id="goal", active_goal={"required_surface": "Records", "branches": []},
        claim_contexts=[{"context_ref": "claim-context", "purpose": "target_role", "target_ref": "visual"}])
    role = {"role": "content", "relevant": True, "goal_id": "goal", "branch_id": "", "destination_surface": "",
        "x": 15, "y": 15, "bounds": {"left": 0, "top": 0, "right": 30, "bottom": 30},
        "current_state_sufficient": True, "dependency_attempts": []}
    action = {"kind": "click", "x": 15, "y": 15, "text": "", "direction": "down", "amount": 0, "key": "", "target_ref": "visual"}
    payload = {"kind": "method", "goal_id": "goal", "status": "pending", "observed_state": "Current target",
        "actions": [action], "claims": [{"context_ref": "claim-context", "status": "satisfied", "basis": "visual",
            "coverage": "complete", "observed_state": "Visible region", "value": role}]}
    return schema, payload


@pytest.mark.parametrize("change", ["claim_as_target", "label_as_target", "role_boolean", "role_irrelevant", "role_insufficient", "invented_branch", "xywh"])
def test_structured_protocol_cannot_conflate_target_role_or_goal(change):
    schema, payload = schema_and_payload()
    assert jsonschema.Draft202012Validator(schema).is_valid(payload)
    role = payload["claims"][0]["value"]
    if change == "claim_as_target":
        payload["actions"][0]["target_ref"] = "claim-context"
    elif change == "label_as_target":
        payload["actions"][0]["target_ref"] = "Search records"
    elif change == "role_boolean":
        payload["claims"][0]["value"] = True
    elif change == "role_irrelevant":
        role["relevant"] = False
    elif change == "role_insufficient":
        role["current_state_sufficient"] = False
    elif change == "invented_branch":
        role["branch_id"] = "viewport_scroll"
    else:
        role["bounds"] = {"x": 0, "y": 0, "width": 30, "height": 30}
    assert not jsonschema.Draft202012Validator(schema).is_valid(payload)


def test_native_container_is_not_advertised_as_an_input_or_click_target():
    from osia.semantic_v2_model import production_decision_schema
    schema, payload = schema_and_payload()
    schema = production_decision_schema(goal_id="goal", claim_contexts=[
        {"context_ref": "claim-context", "purpose": "target_role", "target_ref": "visual"},
        {"context_ref": "pane-claim", "purpose": "target_role", "target_ref": "pane"}],
        native_controls=[{"ref": "pane", "allowed_target_operations": []}])
    payload["actions"][0]["target_ref"] = "pane"
    assert not jsonschema.Draft202012Validator(schema).is_valid(payload)
    payload["actions"][0]["target_ref"] = "visual"
    assert jsonschema.Draft202012Validator(schema).is_valid(payload)


def test_sendinput_marshalling_is_fixed_width_and_count_bound(monkeypatch):
    import ctypes
    from osia import semantic_v2_input as native
    calls = []
    class Boundary:
        def __call__(self, count, array, size):
            calls.append({"count": count, "size": size,
                "mouse": (array[0].value.mouse.dx, array[0].value.mouse.dy, array[0].value.mouse.flags),
                "key": (array[1].value.key.vk, array[1].value.key.scan, array[1].value.key.flags)})
            return count
    monkeypatch.setattr(native.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(SendInput=Boundary())), raising=False)
    assert native._send_events((("mouse", 10, 20, 0, 0xC001), ("key", 0, 0xE9, 0x0004))) == 2
    assert calls == [{"count": 2, "size": 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28,
                      "mouse": (10, 20, 0xC001), "key": (0, 0xE9, 0x0004)}]


def test_conflicting_current_scope_claims_cannot_authorize_input(tmp_path, monkeypatch):
    from test_wor292_visual_continuation import harness
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "visible")
    original = loop.selected_model
    def model(packet, frame):
        reply = original(packet, frame)
        refs = {c["context_ref"] for c in packet["state"]["claim_contexts"] if c["purpose"] == "surface_scope"}
        for claim in reply.payload["claims"]:
            if claim["context_ref"] in refs:
                claim.update(status="not_satisfied", value=False)
        return reply
    loop.selected_model = model
    result = loop.run(402)
    # WOR-303: no retry cap; a conflicting scope claim keeps being rejected and
    # the objective continues (bounded here by the external harness model).
    # The safety property holds: the conflict never authorizes input.
    assert result["terminal_state"] != "success_verified"
    assert any(
        event.get("reason") == "semantic_scope_claim_conflict"
        for event in loop.trace
    )
    assert not world.dispatches


def test_explicit_batch_observation_barrier_is_not_ignored(tmp_path, monkeypatch):
    from test_wor292_visual_continuation import harness
    from osia.semantic_execution_loop_v2 import SemanticLoopError
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "click_type")
    try:
        frame = loop.observe(402)
        reply = loop._ask(frame)
        reply.payload["actions"][0]["observe_after"] = True
        with pytest.raises(SemanticLoopError, match="batch_requires_intermediate_observation"):
            loop.method(reply, frame)
        assert not world.dispatches
    finally:
        loop.computer.close()


@pytest.mark.parametrize("delivered,expected", [(True, True), (False, False)])
def test_fresh_input_role_can_refine_only_a_delivered_same_target_click(tmp_path, monkeypatch, delivered, expected):
    from test_wor292_visual_continuation import harness
    from osia.semantic_execution_loop_v2 import SemanticLoopError
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "click_type")
    world.query = "Old query"
    world.script = [("input", ["click"]), ("input", ["keypress", "type"])]
    original = loop.selected_model
    calls = []
    def model(packet, frame):
        reply = original(packet, frame)
        calls.append(frame.frame_id)
        if len(calls) == 1:
            for claim in reply.payload["claims"]:
                if isinstance(claim["value"], dict):
                    claim["value"].update(role="navigation", destination_surface="records")
        return reply
    loop.selected_model = model
    world.ambiguous = not delivered
    try:
        frame = loop.observe(402)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert authority._input_lease is None
        world.ambiguous = False
        frame = loop.observe(402)
        if expected:
            assert loop.method(loop._ask(frame), frame) == "method_progress"
            assert world.query == world.entity
            assert [a["kind"] for a in world.dispatches] == ["click", "keypress", "type"]
        else:
            with pytest.raises(SemanticLoopError, match="visual_input_dependency_unproven"):
                loop.method(loop._ask(frame), frame)
            assert len(world.dispatches) == 1
    finally:
        loop.computer.close()


def test_partial_uia_negative_must_use_a_conclusive_visual_witness_in_schema():
    from osia.semantic_v2_model import production_decision_schema
    schema = production_decision_schema(boundary=True, native_coverage="partial", goal_id="goal",
        claim_contexts=[{"context_ref": "predicate", "purpose": "branch_predicate"}])
    payload = {"kind": "computer_observation", "goal_id": "goal", "status": "inconclusive", "observed_state": "view",
        "claims": [{"context_ref": "predicate", "status": "not_satisfied", "basis": "uia", "coverage": "complete",
                    "observed_state": "negative condition", "value": False}]}
    assert not jsonschema.Draft202012Validator(schema).is_valid(payload)
    payload["claims"][0]["basis"] = "visual"
    assert jsonschema.Draft202012Validator(schema).is_valid(payload)
