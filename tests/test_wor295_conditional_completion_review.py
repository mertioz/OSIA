"""Independent review types and guarded completion; no real application input."""
from copy import deepcopy
from types import SimpleNamespace

import jsonschema
import pytest

from osia.goal_contract_v2_repair import ContractGenerationError, execution_contract_schema
from osia.semantic_completion_v2 import (
    COMPLETION_MODES, FAMILY_PROPERTIES, completion_errors,
    completion_review_errors, completion_review_schema,
)
from test_wor294_conditional_no_effect import proposal as conditional_proposal
from test_wor295_semantic_completion import ExactCompiler, compile_with, proposal, review


def guarded(*, no_effect=False):
    raw = conditional_proposal("Unseen record", no_effect=no_effect)
    raw["goals"][0]["completion_mode"] = "effect_event"
    return raw


@pytest.mark.parametrize("family", list(FAMILY_PROPERTIES))
@pytest.mark.parametrize("mode", COMPLETION_MODES)
def test_compiler_review_and_host_agree_on_all_family_mode_pairs(family, mode):
    # Expected language is independent of the implementation's family helper.
    valid = (mode == "effect_event" if family in {
        "create_target", "send_message", "delete_target", "conditional_outcome"
    } else mode == "state_result" if family == "observe_state" else True)
    raw = guarded() if family == "conditional_outcome" else proposal()
    effect = ("read_only" if family == "observe_state" else "destructive" if family == "delete_target"
              else "external_mutation" if family in {"create_target", "send_message", "conditional_outcome"}
              else "reversible_local")
    raw["goals"][0].update(intent_family=family, completion_mode=mode, side_effect_class=effect)
    checked = review(raw)
    assert jsonschema.Draft202012Validator(execution_contract_schema()).is_valid(raw) is valid
    assert (not completion_errors(SimpleNamespace(**raw["goals"][0]))) is valid
    assert jsonschema.Draft202012Validator(completion_review_schema(raw["goals"])).is_valid(checked) is valid
    assert (not completion_review_errors(raw, checked)) is valid


@pytest.mark.parametrize("no_effect", [False, True])
def test_impossible_review_cannot_become_a_repair_instruction(no_effect):
    raw = guarded(no_effect=no_effect)
    bad = review(raw, covered=False)
    bad["goals"][0]["required_completion_mode"] = "state_result"
    provider = ExactCompiler(raw, bad, raw, bad)
    with pytest.raises(ContractGenerationError) as failed:
        compile_with(provider, raw)
    assert failed.value.errors == ("invalid_completion_review_obligation",)
    assert len(provider.calls) == 2
    assert failed.value.generation["repair_count"] == 0
    assert not failed.value.generation["valid"]
    assert raw["goals"][0]["completion_mode"] == "effect_event"


@pytest.mark.parametrize("no_effect", [False, True])
def test_valid_guarded_obligation_admits_without_repair(no_effect):
    raw = guarded(no_effect=no_effect)
    provider = ExactCompiler(raw, review(raw))
    contract, provenance = compile_with(provider, raw)
    assert contract.goals[0].completion_mode == "effect_event"
    assert contract.goals[0].branches[1].effect_required is not no_effect
    assert provenance["generation"]["first_pass_valid"]
    assert len(provider.calls) == 2 and contract.compiler_provenance["completion_review_ref"]


def test_review_can_independently_challenge_an_invented_conditional_family():
    raw = guarded(no_effect=True)
    checked = review(raw, required_family="install_target", property_name="installation_started")
    checked["goals"][0].update(required_completion_mode="state_result", branches_preserved=False)
    assert jsonschema.Draft202012Validator(completion_review_schema(raw["goals"])).is_valid(checked)
    errors = completion_review_errors(raw, checked)
    assert "completion_obligation_mismatch" in errors
    assert "completion_review_branches_preserved_failed" in errors
    assert "invalid_completion_review_obligation" not in errors


def test_conditional_postcondition_still_reports_and_repairs_a_weak_precondition():
    strong = guarded()
    weak = deepcopy(strong)
    weak["goals"][0]["observable_postcondition"] = "The action control is available"
    checked = review(weak, property_name="control_available", covered=False)
    assert jsonschema.Draft202012Validator(completion_review_schema(weak["goals"])).is_valid(checked)
    assert completion_review_errors(weak, checked) == (
        "postcondition_strength_mismatch", "root_completion_obligation_uncovered")
    contract, provenance = compile_with(ExactCompiler(weak, checked, strong, review(strong)), strong)
    assert provenance["generation"]["repaired"]
    assert contract.goals[0].completion_mode == "effect_event"
    assert contract.goals[0].observable_postcondition == strong["goals"][0]["observable_postcondition"]


def test_uncovered_objective_is_not_overridden_when_types_are_consistent():
    raw = guarded()
    provider = ExactCompiler(raw, review(raw, covered=False), raw, review(raw, covered=False))
    with pytest.raises(ContractGenerationError, match="root_completion_obligation_uncovered") as failed:
        compile_with(provider, raw)
    assert len(provider.calls) == 4 and failed.value.generation["repair_count"] == 1
    assert not failed.value.generation["valid"]


@pytest.mark.parametrize("field", ["target_preserved", "scope_preserved", "constraints_preserved", "branches_preserved"])
def test_typed_review_does_not_override_semantic_rejection(field):
    raw = guarded()
    checked = review(raw)
    checked["goals"][0][field] = False
    assert completion_review_errors(raw, checked) == ("completion_review_" + field + "_failed",)


@pytest.mark.parametrize("field", ["required_intent_family", "required_completion_mode", "postcondition_property"])
@pytest.mark.parametrize("value", [[], {}])
def test_malformed_review_discriminators_fail_closed(field, value):
    raw = guarded()
    checked = review(raw)
    checked["goals"][0][field] = value
    assert completion_review_errors(raw, checked) == ("invalid_completion_review",)


def test_event_requirement_can_still_be_restored_by_independent_review():
    strong = proposal()
    strong["root_objective"] = "Create a new record, not merely find an existing record."
    strong["goals"][0].update(intent_family="create_target", completion_mode="effect_event",
        side_effect_class="external_mutation", desired_state="new record created",
        observable_postcondition="A new record was created")
    weak = deepcopy(strong)
    weak["goals"][0].update(intent_family="observe_state", completion_mode="state_result",
        side_effect_class="read_only", desired_state="record present", observable_postcondition="A record is present")
    checked = review(weak, required_family="create_target", property_name="target_present", covered=False)
    checked["goals"][0]["required_completion_mode"] = "effect_event"
    assert jsonschema.Draft202012Validator(completion_review_schema(weak["goals"])).is_valid(checked)
    contract, provenance = compile_with(ExactCompiler(weak, checked, strong, review(strong)), strong)
    assert contract.goals[0].completion_mode == "effect_event" and provenance["generation"]["repaired"]


@pytest.mark.parametrize("mode", ["rich", "partial", "mixed", "visual"])
@pytest.mark.parametrize("outcome", ["primary", "fallback", "no_effect", "unknown"])
def test_reviewed_conditional_still_needs_branch_execution_and_fresh_proof(tmp_path, monkeypatch, mode, outcome):
    from osia.computer_use_v4 import ComputerUseV4
    from osia.goal_contract_v2_repair import propose_execution_contract_v2
    from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2
    from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2
    from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
    from test_wor292_visual_continuation import harness

    world, initial, previous_authority, store = harness(tmp_path, monkeypatch, mode, outcome)
    initial.computer.close()
    raw = {"root_objective": initial.contract.root_objective,
           "goals": [goal.to_dict() for goal in initial.contract.goals]}
    raw["goals"][0]["completion_mode"] = "effect_event"
    compiler = ExactCompiler(raw, review(raw))
    contract, provenance = propose_execution_contract_v2(compiler, root_objective=raw["root_objective"],
        model=world.binding["model_id"], execution_binding=world.binding)
    assert provenance["generation"]["first_pass_valid"]
    bridge = SemanticV2PermissionBridge(world.binding, contract, store, cancelled=lambda: False)
    authority = ProductionSemanticAuthorityV2(contract, capabilities=initial.capabilities,
        action_store=store, cancelled=lambda: False, native_observer=world.native,
        native_target_check=world.hit, lifecycle=bridge, delivery_reader=previous_authority.delivery_reader,
        entailment_verifier=world.verify_entailment)
    loop = SemanticExecutionLoopV2(contract, authority=authority, selected_model=world.model,
        consumption_check=lambda *_: True, capabilities=initial.capabilities,
        computer_factory=lambda boundary: ComputerUseV4(world.binding["provider_id"], world.binding["model_id"],
            world.binding["turn_id"], window_state=lambda _: world.window, capture_window=world.capture,
            permission_check=bridge.permission, action_store=store, external_action_boundary=boundary,
            dispatchers={"click": world.dispatch}, dispatch_result_verifier=lambda result, *_: result == "applied"))
    try:
        # A valid compiler/review receipt is not runtime completion evidence.
        assert not loop.state.completion_evidence and not world.dispatches
        result = loop.run(402)
        assert (result["terminal_state"] == "success_verified") is (outcome != "unknown")
        branch_inputs = [d for d in world.dispatches if d["target"] in {"primary", "fallback"}]
        if outcome in {"primary", "fallback"}:
            assert len(branch_inputs) == 1 and branch_inputs[0]["target"] == outcome
            assert world.outcome == outcome + " applied"
            assert len(loop.state.completion_evidence) == 1
        else:
            assert not world.dispatches and not list(store.attempts_dir.glob("attempt_*.json"))
            assert bool(loop.state.completion_evidence) is (outcome == "no_effect")
            assert any(e["event"] == "conditional_no_effect" for e in loop.trace) is (outcome == "no_effect")
    finally:
        loop.computer.close()
