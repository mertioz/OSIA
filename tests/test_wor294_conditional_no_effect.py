"""Generic no-effect semantic families; all OS effects are controlled test data."""
from dataclasses import replace
import secrets
import time

import pytest
from PIL import Image, ImageDraw

from osia.computer_use_v4 import ComputerUseV4
from osia.evidence_arbitration import ClaimEvidence, ClaimStatus, EvidenceCoverage, EvidenceFreshness, EvidenceSource
from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
from osia.semantic_constraint_authority_v2 import validate_execution_contract_v2
from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2, MethodAuthority, ModelReply, SemanticLoopError
from osia.tool_attempts import ToolAttemptStore


def proposal(target="record", *, no_effect=True):
    return {"root_objective": f"Apply X to {target} only if C", "goals": [{
        "goal_id": "conditional", "intent_family": "conditional_outcome", "semantic_target": target,
        "required_application": "generic", "required_surface": "records", "required_account": "",
        "desired_state": "condition handled", "observable_postcondition": "condition handled",
        "side_effect_class": "external_mutation", "depends_on": "", "explicit_constraints": [],
        "conditional_mode": "exactly_one_observed_branch", "branches": [
            {"branch_id": "apply", "predicate": "C", "desired_effect": "X_applied", "priority": 0,
             "fallback": False, "requires_available": ["apply"], "requires_unavailable": [], "effect_required": True},
            {"branch_id": "otherwise", "predicate": "not C", "desired_effect": "no_effect_required" if no_effect else "Y_applied",
             "priority": 1, "fallback": True, "requires_available": [] if no_effect else ["otherwise"],
             "requires_unavailable": ["apply"], "effect_required": not no_effect},
        ],
    }]}


def contract(raw):
    return goal_contract_v2_from_model_proposal(raw["root_objective"], raw, execution_binding={
        "conversation_id": "no-effect-test", "request_id": "no-effect-request", "turn_id": "no-effect-turn",
        "provider_id": "fixture", "model_id": "selected-model",
    })


def test_no_effect_is_explicitly_representable():
    parsed = contract(proposal())
    assert getattr(parsed.goals[0].branches[1], "effect_required", None) is False
    validate_execution_contract_v2(parsed)


class World:
    def __init__(self, condition):
        self.condition = condition
        self.count = 0
        self.branch = "apply"
        self.goal_claim = True
        self.evidence_change = {}
        self.payload_change = {}
        self.window = {"hwnd": 294, "pid": 294, "process_started_at": 1.0, "window_class": "Generic",
                       "window_title": "Generic", "window_bounds": (0, 0, 100, 100), "client_bounds": (0, 0, 100, 100),
                       "client_origin_screen": (0, 0), "dpi_scale": 1.0, "capture_protection": "", "foreground_hwnd": 294}

    def capture(self, *_):
        image = Image.new("RGB", (100, 100), "navy")
        ImageDraw.Draw(image).rectangle((10, 10, 70, 70), outline="white", width=3)
        return image, "controlled", {"captured_at": time.time(), "capture_screen_bounds": [0, 0, 100, 100]}

    def dispatch(self, *_):
        self.count += 1
        return "controlled dispatch"

    def state(self, frame):
        return {"application": "generic", "surface": "records", "account": ""}

    def validate_method(self, goal, proposal, action, frame):
        return MethodAuthority(goal.goal_id, "control-X", True, "controlled", True, self.branch)

    def ground(self, goal, claim, reply, frame):
        values = {"C": self.condition, "not C": None if self.condition is None else not self.condition,
                  "X_applied": self.count == 1, "Y_applied": self.count == 1,
                  "no_effect_required": self.condition is False and self.count == 0,
                  "condition handled": self.goal_claim and (self.condition is False or self.count == 1)}
        value = values.get(claim)
        evidence = ClaimEvidence(claim=claim, value=value,
                                 status=ClaimStatus.UNKNOWN if value is None else ClaimStatus.PRESENT if value else ClaimStatus.ABSENT_VERIFIED,
                                 source=EvidenceSource.APPLICATION_STATE, coverage=EvidenceCoverage.COMPLETE,
                                 confidence=1, freshness=EvidenceFreshness.FRESH, target_identity=goal.semantic_target,
                                 frame_id=frame.frame_id, surface_id="v4_" + frame.window_token,
                                 observed_at=frame.captured_at, absence_proven=value is False)
        return replace(evidence, **self.evidence_change)

    def model(self, packet, frame):
        payload = {"kind": "computer_observation" if packet["boundary"] else "goal_done",
                   "goal_id": packet["active_goal"]["goal_id"], "status": "satisfied", "observed_state": "Exact observed condition"}
        if not packet["boundary"] and self.condition is True and not self.count:
            payload = {"kind": "method", "action": {"kind": "click", "x": 40, "y": 40}}
        payload.update(self.payload_change)
        return ModelReply(payload, frame.provider, frame.model, frame.turn_id, frame.frame_id, "response-id", "consumed-frame")


class HarnessModelBound(RuntimeError):
    """External test-harness bound; never OSIA execution semantics (WOR-303).

    WOR-303 removed every count/retry/stall ceiling from Semantic V2.  Tests
    that deliberately keep the loop non-convergent must stop it from the
    harness side, not from runtime execution semantics.
    """


def bounded_model(model, limit=60):
    calls = {"n": 0}

    def wrapped(packet, frame):
        calls["n"] += 1
        if calls["n"] > limit:
            raise HarnessModelBound("harness_model_bound")
        return model(packet, frame)

    wrapped.calls = calls
    return wrapped


def harness(tmp_path, condition, *, raw=None):
    world = World(condition)
    parsed = contract(raw or proposal("Unseen-" + secrets.token_hex(6)))
    store = ToolAttemptStore(tmp_path)
    world.model = bounded_model(world.model)
    loop = SemanticExecutionLoopV2(parsed, authority=world, selected_model=world.model,
        consumption_check=lambda *_: True, capabilities=frozenset({"computer_click", "computer_observation"}),
        computer_factory=lambda boundary: ComputerUseV4(
            "fixture", "selected-model", "no-effect-turn", window_state=lambda _: world.window,
            capture_window=world.capture, permission_check=lambda *_: True, action_store=store,
            external_action_boundary=boundary, dispatchers={"click": world.dispatch},
        ))
    return world, loop, store


@pytest.mark.parametrize("family", ["delete_if_duplicate", "send_if_approved", "create_if_missing", "open_if_closed", "act_if_unavailable"])
@pytest.mark.parametrize("condition", [True, False, None])
def test_generic_guarded_mutation_family(tmp_path, family, condition):
    raw = proposal("Unseen-" + secrets.token_hex(8))
    raw["root_objective"] = f"{family}: {raw['root_objective']}"
    world, loop, store = harness(tmp_path, condition, raw=raw)
    result = loop.run(294)
    assert (result["terminal_state"] == "success_verified") is (condition is not None), result
    assert world.count == int(condition is True)
    records = list(store.attempts_dir.glob("attempt_*.json"))
    assert len(records) == int(condition is True)
    if condition is False:
        assert any(item["event"] == "conditional_no_effect" for item in loop.trace)
        assert not loop.state.unresolved_effects


def test_no_effect_branch_is_not_dispatchable(tmp_path):
    world, loop, _ = harness(tmp_path, True)
    world.branch = "otherwise"
    frame = loop.observe(294)
    with pytest.raises(SemanticLoopError, match="no_effect_branch_not_dispatchable"):
        loop.method(loop._ask(frame), frame)
    assert world.count == 0


@pytest.mark.parametrize("change", [{"frame_id": "old"}, {"target_identity": "other"}, {"freshness": EvidenceFreshness.STALE}, {"surface_id": "other"}])
def test_no_effect_rejects_cross_evidence(tmp_path, change):
    world, loop, _ = harness(tmp_path, False)
    world.evidence_change = change
    assert loop.run(294)["terminal_state"] == "blocked"
    assert not loop.state.completion_evidence and world.count == 0


def test_no_effect_rejects_wrong_goal(tmp_path):
    world, loop, _ = harness(tmp_path, False)
    world.payload_change = {"goal_id": "unrelated"}
    assert loop.run(294)["terminal_state"] == "blocked"


def test_no_effect_cannot_prove_unrelated_desired_effect(tmp_path):
    world, loop, _ = harness(tmp_path, False)
    world.goal_claim = False
    assert loop.run(294)["terminal_state"] == "blocked"
    assert not loop.state.completion_evidence


def test_repair_cannot_flip_no_effect_to_mutation():
    from copy import deepcopy
    from osia.goal_contract_v2_repair import repair_preservation_errors
    before = proposal()
    after = deepcopy(before)
    after["goals"][0]["branches"][1]["effect_required"] = True
    assert "repair_changed_branch_effect_requirement" in repair_preservation_errors(before, after, ("state_changing_goal_marked_read_only",))


def test_unknown_condition_cannot_be_hidden_by_a_completion_claim(tmp_path):
    world, loop, _ = harness(tmp_path, None)
    original = world.ground
    def claims(goal, claim, reply, frame):
        result = original(goal, claim, reply, frame)
        if claim in {"condition handled", "no_effect_required"}:
            return replace(result, status=ClaimStatus.PRESENT, value=True)
        return result
    world.ground = claims
    assert loop.run(294)["terminal_state"] == "blocked"
    assert world.count == 0 and not loop.state.completion_evidence


@pytest.mark.parametrize("bad_value", ["false", 0, None])
def test_effect_required_is_not_coerced(bad_value):
    raw = proposal()
    raw["goals"][0]["branches"][1]["effect_required"] = bad_value
    from osia.goal_contract_v2 import GoalContractV2ValidationError
    with pytest.raises(GoalContractV2ValidationError, match="invalid_branch_effect_requirement"):
        contract(raw)
