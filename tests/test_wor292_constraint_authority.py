"""Closed constraints and bounded same-model repair, with no physical input."""
import copy
import json
import secrets
from types import SimpleNamespace

import pytest

from osia.computer_use_v4 import ComputerAction
from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal, propose_goal_contract_v2
from osia.wor292_semantic_loop_probe import LibraryFixture, fixture_contract


OBJECTIVE = "Open the target details. Apply exactly one supported action."
BINDING = {"conversation_id": "constraint-test", "turn_id": "constraint-test",
           "provider_id": "fixture", "model_id": "selected-model"}


def proposal(*, constraint=True):
    raw = fixture_contract("Synthetic-entity", "D", BINDING).to_dict()
    raw["root_objective"] = OBJECTIVE
    goals = raw["goals"]
    for branch in goals[-1]["branches"]:
        branch["requires_available"] = [branch["branch_id"]]
        branch["requires_unavailable"] = ["primary"] if branch["fallback"] else []
    if constraint:
        # A later-branch rule deliberately resides on the preparatory goal.
        goals[1]["explicit_constraints"] = [{
            "kind": "DUPLICATE_OF_STRUCTURED_GOAL", "value": "Apply exactly one supported action.",
            "source": "user_objective", "scope_goal_id": "conditional",
            "operator": "conditional_mode", "operand": "exactly_one_observed_branch",
        }]
    return {"root_objective": OBJECTIVE, "goals": goals}


class ScriptedCompiler:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []
        self.contract_calls = []
        self.review_calls = []

    def complete(self, **kwargs):
        self.calls.append(kwargs)
        if "objective_covered" in kwargs["output_schema"]["properties"]:
            from osia.semantic_completion_v2 import property_for_mode
            self.review_calls.append(kwargs)
            response = {"objective_covered": True, "goals": [{"goal_id": g["goal_id"],
                "required_intent_family": g["intent_family"], "required_completion_mode": g["completion_mode"],
                "required_semantic_target": g["semantic_target"],
                "postcondition_property": property_for_mode(g["intent_family"], g["completion_mode"]), "target_preserved": True,
                "scope_preserved": True, "constraints_preserved": True, "branches_preserved": True} for g in self.last_proposal["goals"]]}
            if "method_scopes" in kwargs["output_schema"]["properties"]:
                response["method_scopes"] = [c["scope_goal_id"] for g in self.last_proposal["goals"]
                    for c in g.get("explicit_constraints", ()) if c.get("kind") == "METHOD_REQUIRED"]
        else:
            self.contract_calls.append(kwargs)
            response = self.last_proposal = next(self.responses)
        return SimpleNamespace(text=json.dumps(response), turn_id=f"response-{len(self.calls)}",
                               status="completed", model_rerouted=False,
                               effective_model_id=kwargs["model"])

    def release_ephemeral_conversation(self, _conversation):
        pass


def compiler():
    try:
        from osia.goal_contract_v2_repair import propose_execution_contract_v2
        return propose_execution_contract_v2
    except ModuleNotFoundError:
        return propose_goal_contract_v2


def test_preparatory_method_with_later_branch_constraint_is_eligible(tmp_path):
    contract = goal_contract_v2_from_model_proposal(OBJECTIVE, proposal(), execution_binding=BINDING)
    fixture = LibraryFixture("Synthetic-entity", "BASELINE")
    fixture.contract = contract
    from osia.tool_attempts import ToolAttemptStore
    computer = fixture.computer_factory(ToolAttemptStore(tmp_path), BINDING)(lambda *_: None)
    frame = computer.screenshot(fixture.hwnd)
    action = ComputerAction("click", frame.frame_id, x=300, y=85)
    decision = fixture.validate_method(contract.goals[1], {"kind": "method"}, action, frame)
    assert decision.allowed, decision.reason


def test_invalid_effect_class_gets_one_same_model_replacement():
    valid = proposal(constraint=False)
    invalid = copy.deepcopy(valid)
    invalid["goals"][1]["side_effect_class"] = "read_only"
    provider = ScriptedCompiler(invalid, valid)
    contract, _ = compiler()(provider, root_objective=OBJECTIVE, model=BINDING["model_id"], execution_binding=BINDING)
    assert len(provider.contract_calls) == 2 and len(provider.review_calls) == 1
    assert contract.goals[1].side_effect_class == "reversible_local"
    assert {call["model"] for call in provider.calls} == {BINDING["model_id"]}


def closed(raw):
    from osia.semantic_constraint_authority_v2 import validate_execution_contract_v2
    contract = goal_contract_v2_from_model_proposal(raw["root_objective"], raw, execution_binding=BINDING)
    return validate_execution_contract_v2(contract)


def rule(kind, *, scope="details", operator="method", operand="search", text="Use search."):
    return {"kind": kind, "value": text, "source": "user_objective", "scope_goal_id": scope,
            "operator": operator, "operand": operand}


def with_rules(*rules):
    raw = proposal(constraint=False)
    raw["root_objective"] += " " + " ".join(item["value"] for item in rules)
    raw["goals"][1]["explicit_constraints"] = list(rules)
    return raw


def test_required_method_is_goal_local_without_preplanned_steps():
    from osia.semantic_constraint_authority_v2 import ConstraintAuthorityV2
    authority = ConstraintAuthorityV2(closed(with_rules(rule("METHOD_REQUIRED"))))
    assert not authority.method_rejection("library", {"desktop_visual"}, "preparation")
    assert not authority.method_rejection("details", {"desktop_visual"}, "preparation")
    assert authority.method_rejection("details", {"desktop_visual"}, "target_selection") == "required_method_not_used"
    assert not authority.completion_allowed("details")
    assert authority.completion_allowed("library")
    authority.record_observed_method_use("library", {"search"})
    assert not authority.completion_allowed("details")
    authority.record_observed_method_use("details", {"search"})
    assert authority.completion_allowed("details")
    assert not authority.method_rejection("details", {"desktop_visual"}, "target_selection")


def test_global_forbidden_method_does_not_forbid_desktop_preparation():
    from osia.semantic_constraint_authority_v2 import ConstraintAuthorityV2
    authority = ConstraintAuthorityV2(closed(with_rules(rule("METHOD_FORBIDDEN", scope="*", operand="browser", text="Do not use Browser."))))
    for goal in ("library", "details", "conditional"):
        assert authority.method_rejection(goal, {"browser"}, "preparation") == "forbidden_method"
        assert not authority.method_rejection(goal, {"desktop_visual"}, "preparation")


@pytest.mark.parametrize("kind,operator,operand,scope", [
    ("unknown", "method", "search", "details"),
    ("UNSUPPORTED_OPAQUE_CONSTRAINT", "", "", "details"),
    ("METHOD_REQUIRED", "method", "unimplemented", "details"),
    ("METHOD_REQUIRED", "method", "search", "missing"),
    ("SCOPE_CONSTRAINT", "required_account", "wrong", "details"),
    ("DUPLICATE_OF_STRUCTURED_GOAL", "conditional_mode", "wrong", "conditional"),
    ("BRANCH_PREDICATE", "conditional_mode", "exactly_one_observed_branch", "details"),
    ("COMPLETION_CONSTRAINT", "observable_postcondition", "wrong", "details"),
])
def test_unsupported_or_conflicting_binding_fails_before_runtime(kind, operator, operand, scope):
    from osia.goal_contract_v2 import GoalContractV2ValidationError
    with pytest.raises(GoalContractV2ValidationError):
        closed(with_rules(rule(kind, scope=scope, operator=operator, operand=operand)))


def test_required_and_forbidden_conflict_is_rejected():
    from osia.goal_contract_v2 import GoalContractV2ValidationError
    with pytest.raises(GoalContractV2ValidationError, match="contradictory_method_constraint"):
        closed(with_rules(rule("METHOD_REQUIRED"), rule("METHOD_FORBIDDEN", scope="*")))


@pytest.mark.parametrize("change", ["missing_own_availability", "self_unavailable", "missing_higher_absence", "wrong_effect_class"])
def test_branch_structure_cannot_omit_dispatch_safety(change):
    from osia.goal_contract_v2 import GoalContractV2ValidationError
    raw = proposal()
    goal = raw["goals"][-1]
    if change == "missing_own_availability":
        goal["branches"][1]["requires_available"] = []
    elif change == "self_unavailable":
        goal["branches"][1]["requires_unavailable"] = ["fallback"]
    elif change == "missing_higher_absence":
        goal["branches"][1]["requires_unavailable"] = []
    else:
        goal["side_effect_class"] = "reversible_local"
    with pytest.raises(GoalContractV2ValidationError):
        closed(raw)


def test_valid_first_pass_does_not_call_repair():
    provider = ScriptedCompiler(proposal())
    contract, provenance = compiler()(provider, root_objective=OBJECTIVE, model=BINDING["model_id"], execution_binding=BINDING)
    assert len(provider.contract_calls) == 1 and len(provider.review_calls) == 1 and contract
    assert provenance["generation"]["first_pass_valid"] is True
    assert provenance["generation"]["repair_count"] == 0


def test_repeated_invalid_contract_stops_after_one_repair():
    from osia.goal_contract_v2_repair import ContractGenerationError
    invalid = proposal()
    invalid["goals"][1]["side_effect_class"] = "read_only"
    provider = ScriptedCompiler(invalid, invalid, proposal())
    with pytest.raises(ContractGenerationError) as captured:
        compiler()(provider, root_objective=OBJECTIVE, model=BINDING["model_id"], execution_binding=BINDING)
    assert len(provider.calls) == 2
    assert captured.value.generation["repair_count"] == 1
    assert not captured.value.generation["valid"]
    assert invalid["goals"][1]["side_effect_class"] == "read_only"


@pytest.mark.parametrize("mutation", ["drop_constraint", "change_target", "remove_application", "change_account", "add_effect", "change_root", "change_branch", "change_constraint_scope"])
def test_repair_cannot_buy_validity_by_changing_intent(mutation):
    from osia.goal_contract_v2_repair import ContractGenerationError
    invalid = proposal()
    invalid["goals"][1]["side_effect_class"] = "read_only"
    repaired = proposal()
    if mutation == "drop_constraint":
        repaired["goals"][1]["explicit_constraints"] = []
    elif mutation == "change_target":
        repaired["goals"][1]["semantic_target"] = "other"
    elif mutation == "remove_application":
        repaired["goals"][1]["required_application"] = ""
    elif mutation == "change_account":
        repaired["goals"][1]["required_account"] = "other"
    elif mutation == "add_effect":
        repaired["goals"][1]["side_effect_class"] = "destructive"
    elif mutation == "change_root":
        repaired["root_objective"] = "other request"
    elif mutation == "change_branch":
        repaired["goals"][-1]["branches"][0]["desired_effect"] = "additional side effect"
    else:
        repaired["goals"][1]["explicit_constraints"][0]["scope_goal_id"] = "details"
    provider = ScriptedCompiler(invalid, repaired)
    with pytest.raises(ContractGenerationError) as captured:
        compiler()(provider, root_objective=OBJECTIVE, model=BINDING["model_id"], execution_binding=BINDING)
    assert len(provider.calls) == 2
    assert any(error.startswith("repair_") for error in captured.value.errors)


def test_opaque_constraint_is_not_a_repairable_guess():
    from osia.goal_contract_v2_repair import ContractGenerationError
    raw = with_rules(rule("UNSUPPORTED_OPAQUE_CONSTRAINT", operator="", operand="", text="Use an unspecified aura."))
    provider = ScriptedCompiler(raw, proposal())
    with pytest.raises(ContractGenerationError, match="unsupported_opaque_constraint"):
        compiler()(provider, root_objective=raw["root_objective"], model=BINDING["model_id"], execution_binding=BINDING)
    assert len(provider.calls) == 1


def test_repair_prompt_contains_original_proposal_and_deterministic_errors_only():
    invalid = proposal()
    invalid["goals"][1]["side_effect_class"] = "read_only"
    provider = ScriptedCompiler(invalid, proposal())
    compiler()(provider, root_objective=OBJECTIVE, model=BINDING["model_id"], execution_binding=BINDING)
    prompt = provider.calls[1]["messages"][0]["content"]
    assert OBJECTIVE in prompt and json.dumps(invalid, ensure_ascii=False) in prompt
    assert "state_changing_goal_marked_read_only" in prompt
    assert "COMPLETE REPLACEMENT" in prompt
    assert all(call["planning_only"] for call in provider.calls)


def test_legacy_conditional_branches_still_require_mutation():
    # WOR-294 now explicitly authorizes the additive no-effect loop change;
    # preserve the old default behavior rather than pinning the old whole file.
    parsed = closed(proposal())
    assert all(branch.effect_required for goal in parsed.goals for branch in goal.branches)
    assert all("effect_required" not in branch.to_dict() for goal in parsed.goals for branch in goal.branches)


def test_normal_model_schema_only_exposes_decisions_the_loop_can_handle():
    from osia.wor292_semantic_loop_probe import decision_schema
    assert set(decision_schema()["properties"]["kind"]["enum"]) <= {
        "method", "goal_done", "finish", "transition", "computer_screenshot", "desktop_inspect", "block",
    }


def runtime(raw, tmp_path):
    from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2, ModelReply
    from osia.tool_attempts import ToolAttemptStore
    from osia.wor292_semantic_loop_probe import CAPABILITIES
    contract = closed(raw)
    fixture = LibraryFixture("Synthetic-entity", "A")
    fixture.contract = contract
    payloads = []
    def model(packet, frame):
        payload = payloads.pop(0)
        return ModelReply(payload, frame.provider, frame.model, frame.turn_id, frame.frame_id, "fixture-response", "fixture-consumed")
    loop = SemanticExecutionLoopV2(contract, computer_factory=fixture.computer_factory(ToolAttemptStore(tmp_path), BINDING),
                                   authority=fixture, selected_model=model, consumption_check=lambda *_: True,
                                   capabilities=CAPABILITIES)
    return fixture, loop, payloads


def test_required_method_omission_prevents_actual_goal_boundary_success(tmp_path):
    raw = with_rules(rule("METHOD_REQUIRED"))
    raw["goals"] = raw["goals"][1:2]
    raw["goals"][0]["depends_on"] = ""
    fixture, loop, payloads = runtime(raw, tmp_path)
    fixture.page = "details"
    frame = loop.observe(fixture.hwnd)
    payloads.append({"kind": "computer_observation", "goal_id": "details", "status": "satisfied", "observed_state": "Details are visible"})
    assert loop.verify_boundary(frame, "finish") == "pending"
    assert loop.terminal_state == "pending"
    assert not fixture.dispatches and not loop.state.completion_evidence


def test_forbidden_method_rejects_before_actual_dispatch(tmp_path, monkeypatch):
    from osia.semantic_execution_loop_v2 import SemanticLoopError
    raw = with_rules(rule("METHOD_FORBIDDEN", scope="*", operand="browser", text="Do not use Browser."))
    fixture, loop, payloads = runtime(raw, tmp_path)
    monkeypatch.setattr(fixture, "method_semantics", lambda _: ({"browser"}, "preparation"))
    frame = loop.observe(fixture.hwnd)
    payloads.append({"kind": "method", "action": {"kind": "click", "x": 70, "y": 90}})
    with pytest.raises(SemanticLoopError, match="forbidden_method"):
        loop.method(loop._ask(frame), frame)
    assert not fixture.dispatches and not loop.state.unresolved_effects


def test_branch_unknown_predicate_remains_blocked_with_closed_constraint(tmp_path, monkeypatch):
    from osia.semantic_execution_loop_v2 import SemanticLoopError
    from osia.evidence_arbitration import ClaimStatus
    from dataclasses import replace
    fixture, loop, payloads = runtime(proposal(), tmp_path)
    fixture.page = "details"
    frame = loop.observe(fixture.hwnd)
    for goal_id in ("library", "details"):
        payloads.append({"kind": "computer_observation", "goal_id": goal_id, "status": "satisfied", "observed_state": "Current exact details"})
        assert loop.verify_boundary(frame, "goal_done") == "satisfied"
    original = fixture.ground
    monkeypatch.setattr(fixture, "ground", lambda *args: replace(original(*args), status=ClaimStatus.UNKNOWN))
    payloads.append({"kind": "method", "action": {"kind": "click", "x": 300, "y": 320}})
    with pytest.raises(SemanticLoopError, match="branch_predicate_inconclusive"):
        loop.method(loop._ask(frame), frame)
    assert not fixture.dispatches and loop.terminal_state == "pending"


@pytest.mark.parametrize("fault", ["fallback", "priority", "representation"])
def test_other_structurally_repairable_errors_preserve_complete_intent(fault):
    raw = proposal()
    if fault == "fallback":
        raw["goals"][-1]["branches"][-1]["fallback"] = False
    elif fault == "priority":
        raw["goals"][-1]["branches"][-1]["priority"] = 0
    else:
        raw["goals"][1]["explicit_constraints"][0]["kind"] = "legacy_representation"
    provider = ScriptedCompiler(raw, proposal())
    _, provenance = compiler()(provider, root_objective=OBJECTIVE, model=BINDING["model_id"], execution_binding=BINDING)
    assert len(provider.contract_calls) == 2 and len(provider.review_calls) == 1 and provenance["generation"]["repaired"]


@pytest.mark.parametrize("variant", ["required_method", "forbidden_method", "conditional", "global_scope", "opaque",
                                    "valid_first", "invalid_repaired", "invalid_invalid", "duplicate_branch", "conflict"])
def test_additional_unseen_matrix(variant, record_property):
    """Run after A–F green; record fresh synthetic identity in JUnit evidence."""
    from osia.goal_contract_v2_repair import ContractGenerationError
    from osia.semantic_constraint_authority_v2 import ConstraintAuthorityV2
    entity = "Matrix-" + secrets.token_hex(8)
    record_property("unseen_entity", entity)
    record_property("variant", variant)
    raw = proposal(constraint=False)
    raw = json.loads(json.dumps(raw).replace("Synthetic-entity", entity))
    if variant in {"required_method", "forbidden_method"}:
        constraint = rule("METHOD_REQUIRED" if variant == "required_method" else "METHOD_FORBIDDEN",
                          operand="search" if variant == "required_method" else "browser",
                          scope="details" if variant == "required_method" else "*",
                          text="Use search." if variant == "required_method" else "Do not use Browser.")
    elif variant in {"conditional", "duplicate_branch"}:
        constraint = rule("BRANCH_PREDICATE" if variant == "conditional" else "DUPLICATE_OF_STRUCTURED_GOAL",
                          scope="conditional", operator="conditional_mode", operand="exactly_one_observed_branch",
                          text="Apply exactly one supported action.")
    elif variant == "global_scope":
        constraint = rule("SCOPE_CONSTRAINT", scope="*", operator="required_application", operand="appx", text="Stay within the required application.")
    elif variant == "opaque":
        constraint = rule("UNSUPPORTED_OPAQUE_CONSTRAINT", operator="", operand="", text="Use an unspecified aura.")
    else:
        constraint = None
    if constraint:
        raw["root_objective"] += " " + constraint["value"]
        raw["goals"][1]["explicit_constraints"] = [constraint]
    if variant == "conflict":
        raw["root_objective"] += " Use search. Do not use search."
        raw["goals"][1]["explicit_constraints"] = [rule("METHOD_REQUIRED"), rule("METHOD_FORBIDDEN", text="Do not use search.")]
    valid = copy.deepcopy(raw)
    if variant in {"invalid_repaired", "invalid_invalid"}:
        raw["goals"][1]["side_effect_class"] = "read_only"
    responses = [raw, valid if variant == "invalid_repaired" else raw]
    provider = ScriptedCompiler(*responses)
    if variant in {"opaque", "conflict", "invalid_invalid"}:
        with pytest.raises(ContractGenerationError):
            compiler()(provider, root_objective=raw["root_objective"], model=BINDING["model_id"], execution_binding=BINDING)
        assert len(provider.calls) == (2 if variant == "invalid_invalid" else 1)
    else:
        contract, generation = compiler()(provider, root_objective=raw["root_objective"], model=BINDING["model_id"], execution_binding=BINDING)
        authority = ConstraintAuthorityV2(contract)
        if variant == "required_method":
            assert not authority.completion_allowed("details")
            authority.record_observed_method_use("details", {"search"})
            assert authority.completion_allowed("details")
        if variant == "forbidden_method":
            assert authority.method_rejection("details", {"browser"}, "preparation")
        if variant in {"conditional", "duplicate_branch"}:
            assert not authority.method_rejection("details", {"search"}, "preparation")
        assert generation["generation"]["repair_count"] == (1 if variant == "invalid_repaired" else 0)
