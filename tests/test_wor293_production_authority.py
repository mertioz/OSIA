"""Production authority tests with explicitly injected observation sources.

These unit tests are not the native-capture/real-Chat acceptance proof.
"""
from dataclasses import replace
from types import SimpleNamespace
import time

import pytest

from osia.evidence_arbitration import ClaimStatus
from osia.grounded_v4_claims import GroundedClaimContext, validate_grounded_v4_claim
from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2
from osia.semantic_execution_loop_v2 import ModelReply
from test_wor294_conditional_no_effect import harness


def install_authority(tmp_path, condition, *, coverage="complete", visual=False, lifecycle=None, control_role="ButtonControl"):
    world, loop, store = harness(tmp_path, condition)
    binding = loop.contract.execution_binding
    def native(frame):
        return {"application": "generic", "hwnd": frame.hwnd, "pid": frame.pid,
                "window_generation": frame.window_token, "window_title": frame.window_title,
                "process_started_at": frame.process_started_at, "coverage": coverage,
                "controls": [] if visual else [{"ref": "control-ref", "identity": "native_control_X",
                    "runtime_id": (1, 2), "label": "Action", "enabled": True, "focused": True,
                    "bounds": [10, 10, 70, 70], "native_role": control_role}]}
    def delivery(_binding, reply, frame):
        return {**binding, "frame_id": frame.frame_id, "v4_loop_id": frame.loop_id,
                "native_window_id": str(frame.hwnd), "window_generation": frame.window_token,
                "captured_at": frame.captured_at, "expires_at": frame.expires_at,
                "image_input_sent": True, "image_input_consumed": True,
                "consumption_ref": reply.consumption_ref, "response_id": reply.response_id}
    authority = ProductionSemanticAuthorityV2(loop.contract, capabilities=loop.capabilities, action_store=store,
        cancelled=lambda: False, native_observer=native, delivery_reader=delivery,
        native_target_check=lambda *_: True, lifecycle=lifecycle)
    from test_wor292_visual_continuation import fixture_verification
    authority.entailment.verifier = lambda request: fixture_verification(request, lambda query:
        True if query.purpose == "surface_scope" else
        ("inconclusive" if world.condition is None else "apply" if world.condition else "otherwise") if query.purpose == "branch_state" else
        ("apply" if world.count else "none_applied") if query.purpose == "branch_result" else "inconclusive")
    loop.authority = authority
    if lifecycle is not None:
        loop.computer._permission_check = lifecycle.permission
    calls = []
    def model(packet, frame):
        calls.append(packet)
        payload = world.model(packet, frame).payload
        if payload["kind"] == "method":
            payload["action"]["target_ref"] = "visual" if visual else "control-ref"
        claims = []
        for ctx in packet["state"]["claim_contexts"]:
            purpose = ctx["purpose"]
            value = True
            status = "satisfied"
            if purpose == "surface":
                value = "records"
            elif purpose == "surface_scope":
                value = True
            elif purpose == "branch_state":
                value = "inconclusive" if world.condition is None else "apply" if world.condition else "otherwise"
                status = "inconclusive" if value == "inconclusive" else "satisfied"
            elif purpose == "branch_result":
                value = "apply" if world.count else "none_applied"
            elif purpose == "target_role":
                value = {"role": "branch_effect", "relevant": True, "goal_id": "conditional",
                         "branch_id": world.branch, "destination_surface": "", "x": 40, "y": 40,
                         "bounds": [10, 10, 70, 70], "current_state_sufficient": True, "dependency_attempts": []}
            else:
                evidence = world.ground(loop.active_goal, ctx["postcondition"], SimpleNamespace(), frame)
                status = {ClaimStatus.PRESENT: "satisfied", ClaimStatus.ABSENT_VERIFIED: "not_satisfied", ClaimStatus.UNKNOWN: "inconclusive"}[evidence.status]
                value = {"satisfied": True, "not_satisfied": False, "inconclusive": None}[status]
            claims.append({"context_ref": ctx["context_ref"], "status": status, "value": value,
                           "coverage": "complete", "basis": "visual" if visual else "uia", "observed_state": "Controlled observed fact",
                           "support": {"frame_id": frame.frame_id, "target_ref": "visual", "bbox": [0, 0, frame.image_width, frame.image_height]}})
            if ctx.get("expected_property"):
                claims[-1].update(observed_property=ctx["expected_property"], observed_target=loop.active_goal.semantic_target,
                    observed_value="", event_attempt_ref=ctx["attempt_ref"] if value is True or purpose == "branch_result" and world.count else "")
        return ModelReply({**payload, "claims": claims}, frame.provider, frame.model,
                          frame.turn_id, frame.frame_id, "response", "consumed", packet.get("evidence_acquisition", {}).get("reference", ""))
    loop.selected_model = model
    return world, loop, authority, store, calls


@pytest.mark.parametrize("condition", [True, False, None])
def test_production_authority_uses_grounded_branches_and_no_effect(tmp_path, condition):
    world, loop, authority, store, _ = install_authority(tmp_path, condition)
    result = loop.run(294)
    assert result["evaluation_only"] is False
    assert (result["terminal_state"] == "success_verified") is (condition is not None), result
    assert world.count == int(condition is True)
    assert len(list(store.attempts_dir.glob("attempt_*.json"))) == int(condition is True)


def test_partial_uia_cannot_be_promoted_to_negative_branch_truth(tmp_path):
    world, loop, _, _, _ = install_authority(tmp_path, False, coverage="partial")
    assert loop.run(294)["terminal_state"] == "blocked"
    assert world.count == 0


def test_visual_negative_is_separate_from_partial_uia(tmp_path):
    world, loop, _, _, _ = install_authority(tmp_path, False, coverage="partial", visual=True)
    assert loop.run(294)["terminal_state"] == "success_verified"
    assert world.count == 0


def test_wrong_native_scope_stops_before_model(tmp_path):
    _, loop, authority, _, calls = install_authority(tmp_path, True)
    original = authority.native_observer
    authority.native_observer = lambda frame: {**original(frame), "application": "other"}
    assert loop.run(294)["reason"] == "native_application_scope_mismatch"
    assert not calls


@pytest.mark.parametrize("key,value", [("request_id", "other"), ("turn_id", "other"), ("provider_id", "other"),
                                      ("window_generation", "other"), ("frame_id", "old"), ("image_input_consumed", False)])
def test_wrong_delivery_cannot_ground_claims(tmp_path, key, value):
    world, loop, authority, _, _ = install_authority(tmp_path, True)
    original = authority.delivery_reader
    authority.delivery_reader = lambda *args: {**original(*args), key: value}
    assert loop.run(294)["terminal_state"] == "blocked"
    assert not world.count


def test_model_cannot_supply_foreign_claim_or_partial_commit(tmp_path):
    world, loop, authority, _, _ = install_authority(tmp_path, True)
    original = loop.selected_model
    def bad(*args):
        reply = original(*args)
        return replace(reply, payload={**reply.payload, "claims": [*reply.payload["claims"], {"context_ref": "foreign"}]})
    loop.selected_model = bad
    assert loop.run(294)["reason"] == "foreign_or_duplicate_claim_context"
    assert not authority._claims and not world.count


def test_no_plain_prose_or_contract_scope_as_observation(tmp_path):
    world, loop, _, _, _ = install_authority(tmp_path, True)
    original = loop.selected_model
    loop.selected_model = lambda *args: replace(original(*args), payload={"kind": "goal_done", "claims": [], "observed_state": "all done"})
    assert loop.run(294)["terminal_state"] == "blocked"
    assert not world.count


@pytest.mark.parametrize("status,value", [("satisfied", False), ("not_satisfied", True),
                                        ("satisfied", "true"), ("inconclusive", True)])
def test_contradictory_boolean_claim_is_not_authority(tmp_path, status, value):
    world, loop, _, _, _ = install_authority(tmp_path, True)
    original = loop.selected_model
    def contradictory(packet, frame):
        reply = original(packet, frame)
        predicate_refs = {ctx["context_ref"] for ctx in packet["state"]["claim_contexts"]
                          if ctx["purpose"] == "branch_state"}
        for claim in reply.payload["claims"]:
            if claim["context_ref"] in predicate_refs:
                claim.update(status=status, value=value)
                break
        return reply
    loop.selected_model = contradictory
    assert loop.run(294)["reason"] == "grounded_claim_binding_invalid"
    assert world.count == 0


@pytest.mark.parametrize("status,value,valid", [("satisfied", True, True), ("not_satisfied", False, True),
    ("inconclusive", None, True), ("not_satisfied", None, False), ("satisfied", False, False)])
def test_provider_schema_closes_boolean_claim_context(status, value, valid):
    import jsonschema
    from osia.semantic_v2_model import production_decision_schema
    schema = production_decision_schema(boundary=True, claim_contexts=[
        {"context_ref": "predicate-ref", "purpose": "branch_predicate"},
        {"context_ref": "surface-ref", "purpose": "surface"}])
    payload = {"kind": "computer_observation", "goal_id": "goal", "status": "inconclusive",
               "observed_state": "Observed state", "claims": [{"context_ref": "predicate-ref",
               "status": status, "value": value, "basis": "visual", "coverage": "complete", "observed_state": "Observed predicate"}]}
    assert jsonschema.Draft202012Validator(schema).is_valid(payload) is valid


def test_unrequested_no_effect_alternative_cannot_mutate(tmp_path):
    world, loop, _, _, _ = install_authority(tmp_path, True)
    world.branch = "otherwise"
    assert loop.run(294)["reason"] == "unrequested_branch_mutation"
    assert not world.count


def test_native_hit_test_is_required(tmp_path):
    world, loop, authority, _, _ = install_authority(tmp_path, True)
    authority.native_target_check = lambda *_: False
    assert loop.run(294)["reason"] == "native_hit_or_focus_unproven"
    assert not world.count


@pytest.mark.parametrize("target_ref", ["visual", "control-ref"])
def test_search_claim_on_unused_control_or_focus_click_is_not_search_use(tmp_path, target_ref):
    world, loop, authority, _, _ = install_authority(tmp_path, True)
    original = loop.selected_model
    def extra_search_role(packet, frame):
        reply = original(packet, frame)
        refs = {ctx["context_ref"] for ctx in packet["state"]["claim_contexts"]
                if ctx["purpose"] == "target_role" and ctx["target_ref"] == target_ref}
        for claim in reply.payload["claims"]:
            if claim["context_ref"] in refs:
                claim["value"] = {**claim["value"], "role": "search", "branch_id": ""}
        return reply
    loop.selected_model = extra_search_role
    loop.run(294)
    assert world.count == 1
    assert ("conditional", "search") not in authority.constraints.used_methods


@pytest.mark.parametrize("focused_after", [True, False])
def test_search_query_dispatch_and_fresh_native_focus_do_not_prove_effective_query(tmp_path, focused_after):
    world, loop, authority, _, _ = install_authority(tmp_path, True, control_role="EditControl")
    loop.capabilities = authority.capabilities = loop.capabilities | {"computer_type"}
    loop.computer._dispatchers["type"] = world.dispatch
    original = loop.selected_model
    def search(packet, frame):
        reply = original(packet, frame)
        reply.payload["action"] = {"kind": "type", "text": loop.active_goal.semantic_target,
                                    "target_ref": "control-ref"}
        refs = {ctx["context_ref"] for ctx in packet["state"]["claim_contexts"]
                if ctx["purpose"] == "target_role" and ctx["target_ref"] == "control-ref"}
        for claim in reply.payload["claims"]:
            if claim["context_ref"] in refs:
                claim["value"] = {**claim["value"], "role": "search", "branch_id": ""}
        return reply
    loop.selected_model = search
    try:
        frame = loop.observe(294)
        reply = loop._ask(frame)
        assert not authority.constraints.used_methods
        assert loop.method(reply, frame) == "method_progress"
        assert world.count == 1 and not authority.constraints.used_methods
        original_native = authority.native_observer
        def native(frame):
            state = original_native(frame)
            state["controls"][0]["focused"] = focused_after
            return state
        authority.native_observer = native
        loop._ask(loop.observe(294))
        assert ("conditional", "search") not in authority.constraints.used_methods
    finally:
        loop.computer.close()


def test_visual_target_jitter_cannot_mint_a_replayable_effect(tmp_path):
    world, loop, authority, _, _ = install_authority(tmp_path, True, visual=True)
    original = loop.selected_model
    def another(packet, frame):
        reply = original(packet, frame)
        x, y = (42, 42) if world.count else (40, 40)
        payload = {**reply.payload, "kind": "method", "action": {"kind": "click", "x": x, "y": y, "target_ref": "visual"}}
        for claim in payload["claims"]:
            if isinstance(claim["value"], dict):
                claim["value"] = {**claim["value"], "role": "content", "branch_id": "", "x": x, "y": y}
        return replace(reply, payload=payload)
    loop.selected_model = another
    loop.run(294)
    # WOR-303: no retry cap; the factual replay block keeps rejecting the
    # duplicate semantic effect while the objective continues (bounded here by
    # the external harness model).  Exactly one dispatch happened: coordinate
    # jitter never minted a replayable second effect.
    assert world.count == 1
    assert any(
        event.get("reason") == "same_semantic_effect_replay_blocked"
        for event in loop.trace
    )


def test_permission_bridge_keeps_envelope_before_approval_and_boundary_after(tmp_path):
    from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
    world, loop, authority, store, _ = install_authority(tmp_path / "attempts", True)
    events = []
    def event(name, ref):
        events.append((name, bool((store.get_attempt(ref)["action_truth"]).get("dispatch_started_at"))))
    bridge = SemanticV2PermissionBridge(loop.contract.execution_binding, loop.contract, store, cancelled=lambda: False, event=event)
    authority.lifecycle = bridge
    loop.computer._permission_check = bridge.permission
    result = loop.run(294)
    assert result["terminal_state"] == "success_verified", result
    assert events == [("method_prepared", False), ("permission_allowed", False), ("dispatch_claimed", True), ("method_finished", True)]
    attempt = store.get_attempt(next(iter(loop.state.unresolved_effects.values())))
    assert attempt["request_id"] == loop.contract.execution_binding["request_id"]
    assert attempt["conversation_id"] == loop.contract.execution_binding["conversation_id"]
    assert world.count == 1


def test_cancelled_dispatch_creates_no_effect(tmp_path, monkeypatch):
    from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
    world, loop, authority, store, _ = install_authority(tmp_path / "attempts", True)
    bridge = SemanticV2PermissionBridge(
        loop.contract.execution_binding, loop.contract, store,
        cancelled=lambda: True,
    )
    authority.lifecycle = bridge
    loop.computer._permission_check = bridge.permission
    result = loop.run(294)
    assert result["terminal_state"] == "blocked"
    assert world.count == 0 and not loop.state.unresolved_effects
    for path in store.attempts_dir.glob("attempt_*.json"):
        assert not (store.get_attempt(path.stem)["action_truth"]).get("dispatch_started_at")
