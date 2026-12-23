"""Completion obligations against explicit synthetic world facts; no OS input."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
from osia.semantic_completion_v2 import FAMILY_PROPERTIES, completion_review_errors, property_for_mode
from osia.semantic_execution_loop_v2 import ModelReply, SemanticExecutionLoopV2
from osia.semantic_execution_loop_v2 import SemanticLoopError
from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2
from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
from osia.computer_use_v4 import ComputerUseV4
from test_wor292_visual_continuation import harness


MATRIX = [
    ("A_visible_not_open", "open_target_details", "state_result", "target_visible", False, False),
    ("B_already_open", "open_target_details", "state_result", "target_details_open", False, True),
    ("C_present_not_selected", "select_target", "state_result", "target_present", False, False),
    ("D_already_selected", "select_target", "state_result", "target_selected", False, True),
    ("E_launch_control", "launch_target", "transition_result", "control_available", False, False),
    ("F_already_running", "launch_target", "state_result", "target_running", False, True),
    ("G_install_control", "install_target", "state_result", "control_available", False, False),
    ("H_install_started", "install_target", "state_result", "installation_started", False, True),
    ("I_existing_not_created", "create_target", "effect_event", "target_present", False, False),
    ("J_created_after_event", "create_target", "effect_event", "new_target_created", True, True),
    ("K_composer_not_sent", "send_message", "effect_event", "input_contains_text", False, False),
    ("L_sent_after_event", "send_message", "effect_event", "message_sent", True, True),
    ("M_observation_only", "observe_state", "state_result", "requested_state_observed", False, True),
    ("N_exact_active_state", "reach_surface", "state_result", "surface_active", False, True),
]


def completion_world(tmp_path, monkeypatch, family, mode, observed_property, dispatch=False):
    world, previous, old_authority, store = harness(tmp_path, monkeypatch, "visual", "visible")
    previous.computer.close()
    raw = world.contract().to_dict()
    goal = raw["goals"][0]
    goal.update(intent_family=family, completion_mode=mode,
        desired_state=property_for_mode(family, mode), observable_postcondition=property_for_mode(family, mode),
        side_effect_class="read_only" if family == "observe_state" else "destructive" if family == "delete_target" else
        "external_mutation" if family in {"create_target", "send_message"} else "reversible_local")
    contract = goal_contract_v2_from_model_proposal(raw["root_objective"], raw, execution_binding=world.binding)
    bridge = SemanticV2PermissionBridge(world.binding, contract, store, cancelled=lambda: False)
    authority = ProductionSemanticAuthorityV2(contract, capabilities=previous.capabilities, action_store=store,
        cancelled=lambda: False, native_observer=world.native, native_target_check=world.hit,
        delivery_reader=old_authority.delivery_reader, lifecycle=bridge)
    world.event_applied = False
    from test_wor292_visual_continuation import fixture_verification
    authority.entailment.verifier = lambda request: fixture_verification(request, lambda query:
        True if query.purpose == "surface_scope" else (not dispatch or world.event_applied)
        if query.property_id == observed_property else "inconclusive")
    def effect(action, point):
        result = world.dispatch(action, point)
        world.event_applied = True
        return result
    def model(packet, frame):
        method = dispatch and not world.event_applied and not packet["boundary"]
        claims = []
        for ctx in packet["state"]["claim_contexts"]:
            purpose = ctx["purpose"]
            value = True
            if purpose == "surface":
                value = ["records"]
            elif purpose == "target_role":
                if not method or ctx["target_ref"] != "visual":
                    continue
                value = {"role": "goal_effect", "goal_id": goal["goal_id"], "relevant": True, "branch_id": "",
                    "destination_surface": "", "x": 200, "y": 238, "bounds": [45, 210, 380, 267],
                    "current_state_sufficient": True, "dependency_attempts": []}
            elif purpose == "goal_completion":
                value = not method
            claim = {"context_ref": ctx["context_ref"], "status": "satisfied" if value is not False else "not_satisfied",
                     "value": value, "basis": "visual", "coverage": "complete", "observed_state": "Explicit synthetic world fact",
                     "support": {"frame_id": frame.frame_id, "target_ref": "visual", "bbox": [0, 0, frame.image_width, frame.image_height]}}
            if ctx.get("expected_property"):
                claim.update(observed_property=observed_property, observed_target=world.entity, observed_value="",
                    event_attempt_ref=ctx["attempt_ref"] if world.event_applied else "")
            claims.append(claim)
        payload = {"kind": "method" if method else "computer_observation" if packet["boundary"] else "goal_done",
            "goal_id": goal["goal_id"], "status": "not_satisfied" if method else "satisfied",
            "observed_state": "Explicit synthetic world fact", "claims": claims,
            "actions": [{"kind": "click", "x": 200, "y": 238, "target_ref": "visual"}] if method else None}
        return ModelReply(payload, frame.provider, frame.model, frame.turn_id, frame.frame_id, "synthetic-response", "synthetic-delivery",
            packet.get("evidence_acquisition", {}).get("reference", ""))
    from test_wor292_visual_continuation import bounded_model
    loop = SemanticExecutionLoopV2(contract, authority=authority, selected_model=bounded_model(model), capabilities=previous.capabilities,
        consumption_check=lambda *_: True, computer_factory=lambda boundary: ComputerUseV4(world.binding["provider_id"],
            world.binding["model_id"], world.binding["turn_id"], action_store=store, window_state=lambda _: world.window,
            capture_window=world.capture, permission_check=bridge.permission, external_action_boundary=boundary,
            dispatchers={"click": effect}, dispatch_result_verifier=lambda r, *_: r == "applied"))
    return world, loop, authority, store


@pytest.mark.parametrize("name,family,mode,observed,dispatch,success", MATRIX, ids=[r[0] for r in MATRIX])
def test_semantic_obligation_matrix(tmp_path, monkeypatch, name, family, mode, observed, dispatch, success):
    world, loop, _, store = completion_world(tmp_path, monkeypatch, family, mode, observed, dispatch)
    try:
        result = loop.run(402)
        assert (result["terminal_state"] == "success_verified") is success, result
        assert len(world.dispatches) == int(dispatch)
        if not dispatch:
            assert not list(store.attempts_dir.glob("*.json"))
        else:
            attempt = store.get_attempt(next(iter(loop.state.unresolved_effects.values())))
            assert attempt["terminal_outcome"] == "outcome_unknown"
            assert attempt["action_truth"]["attempted_effect"] == "goal_effect:" + FAMILY_PROPERTIES[family]
    finally:
        loop.computer.close()


@pytest.mark.parametrize("name,condition,success", [("O_no_effect", False, True), ("P_unknown_predicate", None, False)])
def test_conditional_completion_matrix(tmp_path, monkeypatch, name, condition, success):
    world, loop, _, store = harness(tmp_path, monkeypatch, "visual", "no_effect" if condition is False else "unknown")
    assert (loop.run(402)["terminal_state"] == "success_verified") is success
    assert not world.dispatches and not list(store.attempts_dir.glob("*.json"))


@pytest.mark.parametrize("family", ["create_target", "send_message", "delete_target", "launch_target", "open_target_details"])
def test_result_without_same_goal_event_cannot_complete_event_or_transition(tmp_path, monkeypatch, family):
    mode = "effect_event" if family in {"create_target", "send_message", "delete_target"} else "transition_result"
    world, loop, _, _ = completion_world(tmp_path, monkeypatch, family, mode, FAMILY_PROPERTIES[family])
    try:
        assert loop.run(402)["terminal_state"] == "blocked"
        assert not loop.state.completion_evidence and not world.dispatches
    finally:
        loop.computer.close()


@pytest.mark.parametrize("fault", ["wrong_target", "old_context", "weaker_property", "prose_only", "foreign_event", "outcome_unknown"])
def test_completion_claim_adversarial_cases(tmp_path, monkeypatch, fault):
    world, loop, _, _ = completion_world(tmp_path, monkeypatch, "create_target", "effect_event", "new_target_created", True)
    original = loop.selected_model
    def corrupt(packet, frame):
        reply = original(packet, frame)
        if not world.event_applied:
            return reply
        ctx = next(c for c in packet["state"]["claim_contexts"] if c["purpose"] == "goal_completion")
        claim = next(c for c in reply.payload["claims"] if c["context_ref"] == ctx["context_ref"])
        if fault == "wrong_target": claim["observed_target"] = "other-target"
        elif fault == "old_context": claim["context_ref"] = "previous-goal-context"
        elif fault == "weaker_property": claim["observed_property"] = "target_present"
        elif fault == "prose_only": claim.pop("observed_property")
        elif fault == "foreign_event": claim["event_attempt_ref"] = "other-goal-attempt"
        else: claim.update(status="inconclusive", value=None)
        return reply
    loop.selected_model = corrupt
    try:
        assert loop.run(402)["terminal_state"] == "blocked"
        assert len(world.dispatches) == 1 and not loop.state.completion_evidence
    finally:
        loop.computer.close()


def proposal():
    return {"root_objective": "Open the visible record in the collection.", "goals": [{
        "goal_id": "record", "intent_family": "open_target_details", "completion_mode": "state_result",
        "semantic_target": "record", "required_application": "generic", "required_surface": "records", "required_account": "",
        "desired_state": "record details open", "observable_postcondition": "record details are open", "explicit_constraints": [],
        "side_effect_class": "reversible_local", "depends_on": "", "conditional_mode": "", "branches": []}]}


def review(raw, *, required_family=None, property_name=None, covered=True):
    result = {"objective_covered": covered, "goals": [{"goal_id": g["goal_id"],
        "required_semantic_target": g["semantic_target"],
        "required_intent_family": required_family or g["intent_family"], "required_completion_mode": g["completion_mode"],
        "postcondition_property": property_name or property_for_mode(g["intent_family"], g["completion_mode"]), "target_preserved": True,
        "scope_preserved": True, "constraints_preserved": True, "branches_preserved": True} for g in raw["goals"]]}
    scopes = [c["scope_goal_id"] for g in raw["goals"] for c in g.get("explicit_constraints", ()) if c.get("kind") == "METHOD_REQUIRED"]
    if scopes: result["method_scopes"] = scopes
    return result


class ExactCompiler:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def complete(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(text=json.dumps(next(self.responses)), status="completed", model_rerouted=False,
                               effective_model_id=kwargs["model"], turn_id="response-"+str(len(self.calls)))


def compile_with(provider, raw):
    from osia.goal_contract_v2_repair import propose_execution_contract_v2
    return propose_execution_contract_v2(provider, root_objective=raw["root_objective"], model="selected",
        execution_binding={"conversation_id": "synthetic", "provider_id": "fixture", "model_id": "selected"})


@pytest.mark.parametrize("weak_family", ["reach_surface", "observe_state"])
def test_independent_admission_review_rejects_and_repairs_root_semantic_weakening(weak_family):
    strong = proposal()
    weak = deepcopy(strong)
    weak["goals"][0].update(intent_family=weak_family, desired_state="record visible", observable_postcondition="record is visible",
                            side_effect_class="read_only" if weak_family == "observe_state" else "reversible_local")
    provider = ExactCompiler(weak, review(weak, required_family="open_target_details", property_name="target_visible", covered=False),
                             strong, review(strong))
    contract, provenance = compile_with(provider, strong)
    assert contract.goals[0].intent_family == "open_target_details"
    assert provenance["generation"]["repair_count"] == 1 and not provenance["generation"]["first_pass_valid"]
    assert len(provider.calls) == 4
    assert contract.compiler_provenance["completion_review_ref"]


@pytest.mark.parametrize("family", list(FAMILY_PROPERTIES))
def test_every_family_has_a_structural_minimum_completion_property(family):
    raw = proposal()
    raw["goals"][0]["intent_family"] = family
    if family in {"create_target", "send_message", "delete_target", "conditional_outcome"}:
        raw["goals"][0]["completion_mode"] = "effect_event"
    errors = completion_review_errors(raw, review(raw, property_name="target_visible"))
    assert "postcondition_strength_mismatch" in errors


def test_repair_cannot_make_create_new_valid_by_changing_to_observe_existing():
    from osia.goal_contract_v2_repair import ContractGenerationError
    raw = proposal()
    raw["goals"][0].update(intent_family="create_target", completion_mode="effect_event", side_effect_class="read_only")
    weakened = deepcopy(raw)
    weakened["goals"][0].update(intent_family="observe_state", completion_mode="state_result")
    with pytest.raises(ContractGenerationError, match="repair_changed_semantic_intent"):
        compile_with(ExactCompiler(raw, weakened), raw)


def test_exact_required_search_rejects_append_before_dispatch_and_accepts_bound_replacement(tmp_path, monkeypatch):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "required")
    world.query = "Existing value"
    world.script = [("input", ["click", "type", "keypress"])]
    try:
        frame = loop.observe(402)
        with pytest.raises(SemanticLoopError, match="exact_search_replacement_required"):
            loop.method(loop._ask(frame), frame)
        assert not world.dispatches and not list(store.attempts_dir.glob("*.json"))
        world.script = [("input", ["click", "keypress", "type"])]
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert world.query == world.entity
        assert [a["kind"] for a in world.dispatches] == ["click", "keypress", "type"]
        assert not authority.constraints.used_methods
        loop._ask(loop.observe(402))
        authority.authorize({"method_use"})
        assert ("details", "search") in authority.constraints.used_methods
        assert all(store.get_attempt(ref)["terminal_outcome"] == "outcome_unknown" for ref in loop.state.unresolved_effects.values())
    finally:
        loop.computer.close()


def test_inserted_token_without_replacement_cannot_mint_query_use_context(tmp_path, monkeypatch):
    world, loop, authority, _ = harness(tmp_path, monkeypatch, "visual", "search")
    world.query = "Existing value"
    world.script = [("input", ["click", "type"])]
    try:
        frame = loop.observe(402)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert world.query == "Existing value" + world.entity
        frame = loop.observe(402)
        authority.bind_goal(loop.active_goal, frame)
        assert not any(c["purpose"] == "method_use" for c in authority.state(frame)["claim_contexts"])
        assert not authority.constraints.used_methods
    finally:
        loop.computer.close()


@pytest.mark.parametrize("recover", [True, False])
def test_incomplete_boundary_scope_refresh_is_evidence_keyed_not_count_bounded(
    tmp_path, monkeypatch, recover,
):
    world, loop, _, _ = completion_world(tmp_path, monkeypatch, "open_target_details", "state_result", "target_details_open")
    original = loop.selected_model
    boundaries = []
    def omit_scope(packet, frame):
        reply = original(packet, frame)
        if packet["boundary"]:
            boundaries.append(frame.frame_id)
            if len(boundaries) == 1 or not recover:
                refs = {c["context_ref"] for c in packet["state"]["claim_contexts"] if c["purpose"] in {"surface", "surface_scope"}}
                reply.payload["claims"] = [c for c in reply.payload["claims"] if c["context_ref"] not in refs]
        return reply
    loop.selected_model = omit_scope
    try:
        result = loop.run(402)
        if recover:
            assert result["terminal_state"] == "success_verified"
            assert len(boundaries) == 2
            assert sum(e["event"] == "evidence_acquisition_requested" for e in loop.trace) == 1
            assert sum(e["event"] == "safe_method_selection_requested" for e in loop.trace) == 0
        else:
            # WOR-303: a persistently incomplete boundary scope keeps receiving
            # factual read-only refreshes (bounded only by the external harness
            # model); no retry/refresh count terminalizes it.
            assert result["terminal_state"] != "success_verified"
            assert result["reason"] != "bounded_boundary_no_progress"
            assert len(boundaries) > 5
            assert not world.dispatches
    finally:
        loop.computer.close()


@pytest.mark.parametrize("fault", ["weaker_property", "wrong_target"])
def test_negative_branch_evidence_also_requires_exact_property_and_target(tmp_path, monkeypatch, fault):
    world, loop, _, _ = harness(tmp_path, monkeypatch, "visual", "no_effect")
    original = loop.selected_model
    def corrupt(packet, frame):
        reply = original(packet, frame)
        # The single closed classification carries the negative premise now.
        refs = {c["context_ref"] for c in packet["state"]["claim_contexts"] if c["purpose"] == "branch_state"}
        for claim in reply.payload["claims"]:
            if claim["context_ref"] in refs:
                claim["observed_property" if fault == "weaker_property" else "observed_target"] = (
                    "control_available" if fault == "weaker_property" else "other-target")
        return reply
    loop.selected_model = corrupt
    assert loop.run(402)["terminal_state"] == "blocked"
    assert not world.dispatches and not loop.state.completion_evidence


def test_old_unreviewed_provider_contract_cannot_enter_production_authority(tmp_path, monkeypatch):
    world, loop, _, store = harness(tmp_path, monkeypatch, "visual", "visible")
    contract = goal_contract_v2_from_model_proposal(loop.contract.root_objective, loop.contract.to_dict(),
        execution_binding=world.binding, compiler_provenance={"compiler": "same_active_model_closed_contract"})
    try:
        with pytest.raises(SemanticLoopError, match="completion_review_required"):
            ProductionSemanticAuthorityV2(contract, capabilities=loop.capabilities, action_store=store, cancelled=lambda: False)
        assert not world.dispatches
    finally:
        loop.computer.close()


def test_exact_assignment_normalization_retains_per_primitive_permissions_and_effects(tmp_path, monkeypatch):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "required")
    world.query = "Prior content"
    world.script = [("input", ["click", "type"])]
    try:
        frame = loop.observe(402)
        reply = loop._ask(frame)
        assert len(reply.payload["actions"]) == 2
        assert loop.method(reply, frame) == "method_progress"
        assert world.query == world.entity
        assert [a["kind"] for a in world.dispatches] == ["click", "keypress", "type"]
        refs = list(loop.state.unresolved_effects.values())
        assert len(refs) == len(set(refs)) == 3
        assert {store.get_attempt(r)["tool_name"] for r in refs} == {"computer_click", "computer_keypress", "computer_type"}
        assert all(store.get_attempt(r)["action_truth"]["dispatch_started_at"] for r in refs)
        assert any(e["event"] == "method_input_assignment_prepared" and e["actual_primitives"] == 3 for e in loop.trace)
        assert not authority.constraints.used_methods and not loop.state.completion_evidence
        loop._ask(loop.observe(402))
        authority.authorize({"method_use"})
        assert ("details", "search") in authority.constraints.used_methods
    finally:
        loop.computer.close()


def test_evaluation_observation_schema_cannot_name_a_later_or_old_goal():
    import jsonschema
    from osia.semantic_v2_model import decision_schema
    schema = decision_schema(boundary=True, goal_id="active-goal")
    payload = {"kind": "computer_observation", "goal_id": "active-goal", "status": "satisfied", "observed_state": "Exact state"}
    assert jsonschema.Draft202012Validator(schema).is_valid(payload)
    for other in ("old-goal", "later-goal"):
        assert not jsonschema.Draft202012Validator(schema).is_valid({**payload, "goal_id": other})


def test_known_assignment_preparation_does_not_replay_select_all(tmp_path, monkeypatch):
    world, loop, authority, _ = harness(tmp_path, monkeypatch, "visual", "required")
    world.query = "Prior content"
    try:
        for kind in ("click", "keypress", "type"):
            world.script = [("input", [kind])]
            frame = loop.observe(402)
            reply = loop._ask(frame)
            if kind == "keypress":
                reply.payload["actions"][0]["key"] = "select_all"
            assert loop.method(reply, frame) == "method_progress"
        assert world.query == world.entity
        assert [a["kind"] for a in world.dispatches] == ["click", "keypress", "type"]
        loop._ask(loop.observe(402))
        authority.authorize({"method_use"})
        assert ("details", "search") in authority.constraints.used_methods
    finally:
        loop.computer.close()


def test_exact_scope_witness_does_not_require_a_duplicate_descriptive_path(tmp_path, monkeypatch):
    world, loop, _, _ = completion_world(tmp_path, monkeypatch, "open_target_details", "state_result", "target_details_open")
    original = loop.selected_model
    def without_path(packet, frame):
        reply = original(packet, frame)
        refs = {c["context_ref"] for c in packet["state"]["claim_contexts"] if c["purpose"] == "surface"}
        reply.payload["claims"] = [c for c in reply.payload["claims"] if c["context_ref"] not in refs]
        return reply
    loop.selected_model = without_path
    try:
        assert loop.run(402)["terminal_state"] == "success_verified"
        assert not world.dispatches
    finally:
        loop.computer.close()


def test_completion_constraint_strengthening_preserves_the_exact_user_excerpt():
    strong = proposal()
    strong["root_objective"] = "Create a new record; an existing record is not a substitute."
    goal = strong["goals"][0]
    goal.update(intent_family="create_target", completion_mode="effect_event", side_effect_class="external_mutation",
                desired_state="new record created", observable_postcondition="a new record has been created")
    goal["explicit_constraints"] = [{"kind": "COMPLETION_CONSTRAINT", "source": "user_objective",
        "value": "an existing record is not a substitute", "scope_goal_id": "record",
        "operator": "observable_postcondition", "operand": goal["observable_postcondition"]}]
    weak = deepcopy(strong)
    weak["goals"][0]["observable_postcondition"] = "a record exists"
    weak["goals"][0]["explicit_constraints"][0]["operand"] = "a record exists"
    rejected = review(weak, property_name="target_present", covered=False)
    rejected["goals"][0]["constraints_preserved"] = False
    contract, provenance = compile_with(ExactCompiler(weak, rejected, strong, review(strong)), strong)
    assert provenance["generation"]["repaired"]
    assert contract.goals[0].explicit_constraints[0].value == "an existing record is not a substitute"


def test_compiler_schema_echo_is_closed_without_weakening_runtime_root_validation():
    import jsonschema
    from osia.goal_contract_v2_repair import execution_contract_schema
    raw = proposal()
    schema = execution_contract_schema(root_objective=raw["root_objective"])
    assert jsonschema.Draft202012Validator(schema).is_valid(raw)
    assert not jsonschema.Draft202012Validator(schema).is_valid({**raw, "root_objective": "Different objective"})


def test_pending_search_use_gets_read_only_verification_without_completing_the_goal(tmp_path, monkeypatch):
    world, loop, _, _ = harness(tmp_path, monkeypatch, "visual", "required")
    original = loop.selected_model
    requested = []
    def only_explicit_verification(packet, frame):
        reply = original(packet, frame)
        if packet["boundary"] == "method_use_verification":
            requested.append(frame.frame_id)
        else:
            refs = {c["context_ref"] for c in packet["state"]["claim_contexts"] if c["purpose"] == "method_use"}
            for claim in reply.payload["claims"]:
                if claim["context_ref"] in refs:
                    claim.update(observed_property="input_contains_text", observed_target="search field")
        return reply
    loop.selected_model = only_explicit_verification
    result = loop.run(402)
    assert result["terminal_state"] == "success_verified", result
    assert len(requested) == 1
    assert world.stage == "details" and len(world.dispatches) == 4
    assert sum(e["event"] == "goal_satisfied" for e in loop.trace) == 1


def test_wrong_boundary_goal_cannot_partially_credit_a_current_method(tmp_path, monkeypatch):
    world, loop, authority, _ = harness(tmp_path, monkeypatch, "visual", "required")
    world.script = [("input", ["click", "type"])]
    try:
        frame = loop.observe(402)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        original = loop.selected_model
        def foreign_goal(packet, frame):
            reply = original(packet, frame)
            reply.payload["goal_id"] = "old-goal"
            return reply
        loop.selected_model = foreign_goal
        with pytest.raises(SemanticLoopError, match="observation_goal_mismatch"):
            loop._ask(loop.observe(402), boundary="method_use_verification")
        assert not authority.constraints.used_methods and not loop.state.completion_evidence
    finally:
        loop.computer.close()


def test_grounded_state_result_is_verified_before_a_proposed_extra_mutation(tmp_path, monkeypatch):
    world, loop, _, _ = completion_world(tmp_path, monkeypatch, "open_target_details", "state_result", "target_details_open")
    original = loop.selected_model
    def unnecessary_method(packet, frame):
        reply = original(packet, frame)
        if not packet["boundary"]:
            reply.payload.update(kind="method", actions=[{"kind": "click", "x": 200, "y": 238, "target_ref": "visual"}])
        return reply
    loop.selected_model = unnecessary_method
    try:
        assert loop.run(402)["terminal_state"] == "success_verified"
        assert not world.dispatches
        assert any(e["event"] == "grounded_result_before_new_method" for e in loop.trace)
    finally:
        loop.computer.close()


@pytest.mark.parametrize("mode", ["transition_result", "effect_event"])
def test_new_launch_property_can_complete_only_after_its_own_event(tmp_path, monkeypatch, mode):
    world, loop, _, store = completion_world(tmp_path, monkeypatch, "launch_target", mode, "target_launched", True)
    try:
        result = loop.run(402)
        assert result["terminal_state"] == "success_verified", result
        assert len(world.dispatches) == 1
        assert store.get_attempt(next(iter(loop.state.unresolved_effects.values())))["action_truth"]["attempted_effect"] == "goal_effect:target_launched"
    finally:
        loop.computer.close()


@pytest.mark.parametrize("complete", [True, False])
def test_complete_no_effect_condition_can_prove_its_closed_negative_premise(tmp_path, monkeypatch, complete):
    world, loop, _, _ = harness(tmp_path, monkeypatch, "visual", "no_effect")
    original = loop.selected_model
    def compound_only(packet, frame):
        reply = original(packet, frame)
        contexts = {c["context_ref"]: c for c in packet["state"]["claim_contexts"]}
        for claim in reply.payload["claims"]:
            if contexts[claim["context_ref"]]["purpose"] == "branch_state" and not complete:
                claim["coverage"] = "partial"
        return reply
    loop.selected_model = compound_only
    result = loop.run(402)
    assert (result["terminal_state"] == "success_verified") is complete, result
    assert not world.dispatches
