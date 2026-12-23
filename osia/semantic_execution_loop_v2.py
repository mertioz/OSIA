"""Evaluation-only goal-scoped execution, independent of the V1 runtime.

The injected authority reads existing Desktop evidence; the selected model chooses
methods. Neither a model target label nor a dispatch receipt is completion proof.
There is deliberately no default authority, actuator, or fallback to Unified Chat.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from contextlib import nullcontext
import hashlib
import json
import secrets
import time
from typing import Any, Callable, Mapping, Protocol

from osia.action_truth import (
    ActionIntent, ActionTruthCoordinator, CanonicalEffectClass,
    action_identity, gate_action, semantic_effect_identity,
)
from osia.computer_use_v4 import ComputerAction, ComputerFrame, ComputerUseV4
from osia.evidence_arbitration import (
    ClaimEvidence, ClaimStatus, EvidenceFreshness, EvidenceSource,
)
from osia.goal_contract_v2 import GoalContractV2, SemanticGoalV2, validate_goal_contract_v2


class SemanticLoopError(RuntimeError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__("ERROR: " + reason)


@dataclass(frozen=True)
class MethodAuthority:
    """Host-produced decision, never deserialized from the model response.

    target_ref must be a stable, exact control/resource identity resolved from
    current evidence (including the focused input for type/keypress). A caption,
    frame ID, coordinate cell or model-generated effect ID is insufficient.
    goal_id is the independently validated semantic scope of the method.
    """
    goal_id: str
    target_ref: str
    allowed: bool
    reason: str
    safe_after_unknown: bool = False
    branch_id: str = ""
    dependency_action_ids: tuple[str, ...] = ()
    target_observation_ref: str = ""
    potential_aliases: tuple[str, ...] = ()
    completion_effect: bool = False


@dataclass(frozen=True)
class ModelReply:
    payload: Mapping[str, Any]
    provider_id: str
    model_id: str
    turn_id: str
    frame_id: str
    response_id: str
    consumption_ref: str
    evidence_ref: str = ""


class SemanticAuthority(Protocol):
    """Trusted application/inspection binding, fail closed on missing evidence."""
    def state(self, frame: ComputerFrame) -> Mapping[str, Any]: ...
    def validate_method(self, goal: SemanticGoalV2, proposal: Mapping[str, Any],
                        action: ComputerAction, frame: ComputerFrame) -> MethodAuthority: ...
    def ground(self, goal: SemanticGoalV2, claim: str, reply: ModelReply,
               frame: ComputerFrame) -> ClaimEvidence: ...


def grounded_method_identity(action: ComputerAction, target_ref: str) -> str:
    """Generic effect identity: exact observed control + operation/payload.

    Equivalent jitter/labels/frames cannot split an effect. Different controls
    (even with the same label or within 64 pixels) cannot collapse into one.
    """
    if not target_ref:
        raise SemanticLoopError("grounded_control_identity_required")
    value = {"target": target_ref, "kind": action.kind}
    if action.kind == "type":
        value["text"] = action.text
    elif action.kind == "keypress":
        value["key"] = action.key.casefold().strip()
    elif action.kind == "scroll":
        value.update(direction=action.direction, amount=action.amount)
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@dataclass
class SemanticLoopState:
    turn_id: str
    contract_id: str
    active_goal_index: int = 0
    active_goal_id: str = ""
    goal_status: str = "pending"
    latest_frame_ref: str = ""
    consumption_ref: str = ""
    # References into ActionTruth and the existing evidence/consumption stores.
    unresolved_effects: dict[str, str] = field(default_factory=dict)
    completion_evidence: dict[str, tuple[str, ...]] = field(default_factory=dict)


class SemanticExecutionLoopV2:
    evaluation_only = True

    def __init__(
        self, contract: GoalContractV2, *,
        computer_factory: Callable[[Callable], ComputerUseV4],
        authority: SemanticAuthority,
        selected_model: Callable[[Mapping[str, Any], ComputerFrame], ModelReply],
        consumption_check: Callable[[ModelReply, ComputerFrame], bool],
        capabilities: frozenset[str],
        clock: Callable[[], float] = time.time,
    ):
        validate_goal_contract_v2(contract)
        self.contract = contract
        self.authority = authority
        self.selected_model = selected_model
        if hasattr(selected_model, "evidence_source"):
            selected_model.evidence_source = getattr(authority, "observation_evidence", lambda *_: None)
        gate = getattr(authority, "entailment", None)
        if gate is not None and gate.verifier is None:
            gate.verifier = getattr(selected_model, "verify_entailment", None)
        self.consumption_check = consumption_check
        self.capabilities = capabilities
        self.clock = clock
        binding = contract.execution_binding
        if not all(binding.get(key) for key in ("turn_id", "provider_id", "model_id")):
            raise SemanticLoopError("execution_binding_required")
        self.state = SemanticLoopState(binding["turn_id"], contract.fingerprint,
                                       active_goal_id=contract.goals[0].goal_id)
        self.computer = computer_factory(self._dispatch_boundary)
        if (self.computer.turn_id, self.computer.provider, self.computer.model) != (
            binding["turn_id"], binding["provider_id"], binding["model_id"]
        ):
            self.computer.close()
            raise SemanticLoopError("computer_route_mismatch")
        self.truth = ActionTruthCoordinator(self.computer.action_store)
        self._dispatch_context = None
        self._dispatch_index = 0
        self._batch_frame = None
        self._last_method_result = {}
        self._safe_method_key = None
        self._last_model_kind = ""
        self._observed_after_effects = frozenset()
        self._last_observed_frame = None
        self._last_dispatch_at = 0.0
        self._window_token = ""
        self.trace: list[dict[str, Any]] = []

    @property
    def active_goal(self) -> SemanticGoalV2 | None:
        index = self.state.active_goal_index
        return self.contract.goals[index] if index < len(self.contract.goals) else None

    @property
    def terminal_state(self) -> str:
        return "success_verified" if all(
            self.state.completion_evidence.get(goal.goal_id)
            for goal in self.contract.goals
        ) else "pending"

    def _event(self, event: str, **values) -> None:
        self.trace.append({"event": event, "goal_id": self.state.active_goal_id, **values})

    def _fresh(self, frame: ComputerFrame, *, consumed: bool = True) -> bool:
        binding = self.contract.execution_binding
        return bool(
            self.computer.frame(frame.frame_id) is frame
            and frame.frame_id == self.computer.latest_frame_id == self.state.latest_frame_ref
            and (frame.turn_id, frame.provider, frame.model, frame.loop_id) == (
                self.state.turn_id, binding["provider_id"], binding["model_id"], self.computer.loop_id
            )
            and frame.window_token == self._window_token
            # Wall clocks can have equal ticks. Causal freshness comes from
            # clearing the old frame on dispatch and owning the later capture;
            # an earlier timestamp is still rejected.
            and self._last_dispatch_at <= frame.captured_at <= self.clock() <= frame.expires_at
            and (not consumed or self.state.consumption_ref)
        )

    def observe(self, hwnd: int) -> ComputerFrame:
        frame = self.computer.screenshot(hwnd)
        if self._window_token and self._window_token != frame.window_token:
            raise SemanticLoopError("window_identity_changed")
        self._window_token = frame.window_token
        self.state.latest_frame_ref = frame.frame_id
        self.state.consumption_ref = ""
        self._observed_after_effects = frozenset(self.state.unresolved_effects.values())
        if not self._fresh(frame, consumed=False):
            raise SemanticLoopError("fresh_post_action_frame_required")
        self._event("fresh_frame", frame_id=frame.frame_id)
        if getattr(self.authority, "production", False) and self._last_observed_frame is not None:
            self._event("observation_change", from_frame=self._last_observed_frame.frame_id, to_frame=frame.frame_id,
                        pixels_changed=self._last_observed_frame.image_sha256 != frame.image_sha256,
                        resolves_prior_effect=False)
        self._last_observed_frame = frame
        return frame

    def _ask(self, frame: ComputerFrame, *, boundary: str = "") -> ModelReply:
        goal = self.active_goal
        if goal is None or not self._fresh(frame, consumed=False):
            raise SemanticLoopError("active_fresh_goal_required")
        capabilities = sorted(
            self.capabilities & {"computer_screenshot", "computer_zoom", "computer_observation", "desktop_inspect"}
            if boundary else self.capabilities
        )
        bind_goal = getattr(self.authority, "bind_goal", None)
        if callable(bind_goal):
            bind_goal(goal, frame)
        observed_state = dict(self.authority.state(frame))
        for required, key in ((goal.required_application, "application"),
                              (goal.required_surface, "surface"), (goal.required_account, "account")):
            if not getattr(self.authority, "deferred_semantic_scope", False) and required and required != "not_specified" and required.casefold() != str(observed_state.get(key, "")).casefold():
                raise SemanticLoopError("observed_execution_scope_mismatch")
        packet = {
            "contract_id": self.state.contract_id, "turn_id": self.state.turn_id,
            "root_objective": self.contract.root_objective,
            "active_goal": goal.to_dict(),
            "remaining_goals": [item.to_dict() for item in self.contract.goals[self.state.active_goal_index + 1:]],
            "state": observed_state,
            "capabilities": capabilities, "boundary": boundary,
            "unresolved_effect_refs": dict(self.state.unresolved_effects),
            "recent_events": self.trace[-4:],
        }
        if getattr(self.authority, "production", False):
            packet["verified_goal_ids"] = list(self.state.completion_evidence)
            evidence_plan = getattr(self.authority, "observation_evidence", lambda *_: None)(packet, frame)
            if evidence_plan is not None:
                packet["evidence_acquisition"] = evidence_plan.safe_dict()
            observation_key = getattr(self.authority, "observation_key", lambda f: None)(frame)
            if not boundary and self._safe_method_key is not None and observation_key == self._safe_method_key:
                packet["method_selection_required"] = True
            if boundary:
                packet.pop("root_objective", None)
                packet["remaining_goals"] = []
                packet["verification_scope"] = "Only active_goal.observable_postcondition, not the root objective or a later target."
        reply = self.selected_model(packet, frame)
        if (
            (reply.provider_id, reply.model_id, reply.turn_id, reply.frame_id)
            != (frame.provider, frame.model, frame.turn_id, frame.frame_id)
            or not reply.response_id or not reply.consumption_ref
            or not self.consumption_check(reply, frame)
            or not self._fresh(frame, consumed=False)
        ):
            raise SemanticLoopError("same_model_exact_frame_consumption_required")
        self.state.consumption_ref = reply.consumption_ref
        self._last_model_kind = reply.payload.get("kind", "")
        if boundary and reply.payload.get("goal_id") != goal.goal_id:
            raise SemanticLoopError("observation_goal_mismatch")
        accept_observation = getattr(self.authority, "accept_model_observation", None)
        if callable(accept_observation):
            accept_observation(packet, reply, frame)
            if not self.authority.scope_compatible(goal, reply, frame):
                raise SemanticLoopError("observed_execution_scope_unproven")
        self._event("model_reply", boundary=boundary, kind=reply.payload.get("kind"),
                    response_id=reply.response_id, frame_id=frame.frame_id)
        return reply

    def _ground(self, goal: SemanticGoalV2, claim: str, reply: ModelReply,
                frame: ComputerFrame, *, purpose="goal_completion", branch_id="") -> ClaimEvidence:
        ground_claim = getattr(self.authority, "ground_claim", None)
        evidence = (ground_claim(goal, claim, reply, frame, purpose=purpose, branch_id=branch_id)
                    if callable(ground_claim) else self.authority.ground(goal, claim, reply, frame))
        if not (
            self._fresh(frame)
            and reply.frame_id == frame.frame_id
            and evidence.claim == claim
            and evidence.frame_id == frame.frame_id
            and evidence.surface_id == "v4_" + frame.window_token
            and evidence.target_identity == goal.semantic_target
            and evidence.freshness is EvidenceFreshness.FRESH
            and evidence.source in {EvidenceSource.UIA, EvidenceSource.DOM, EvidenceSource.API,
                                    EvidenceSource.VISION, EvidenceSource.APPLICATION_STATE}
            and evidence.observed_at == frame.captured_at
            and not evidence.conflict
        ):
            raise SemanticLoopError("exact_grounded_evidence_required")
        return evidence

    def _goal_attempts(self, goal_id: str) -> list[dict]:
        return [attempt for ref in self.state.unresolved_effects.values()
                if (attempt := self.computer.action_store.get_attempt(ref))
                and (attempt.get("action_truth") or {}).get("semantic_node_id") == goal_id]

    def verify_boundary(self, frame: ComputerFrame, reason: str) -> str:
        """One bounded read-only continuation; advance at most one goal."""
        goal = self.active_goal
        if goal is None:
            return self.terminal_state
        self._event("goal_boundary", reason=reason)
        reply = self._ask(frame, boundary=reason)
        if reply.payload.get("kind") != "computer_observation":
            self._event("boundary_inconclusive", reason="read_only_observation_required")
            return "inconclusive"
        if reply.payload.get("goal_id") != goal.goal_id:
            raise SemanticLoopError("observation_goal_mismatch")
        if not str(reply.payload.get("observed_state") or "").strip():
            raise SemanticLoopError("observed_state_description_required")
        status = reply.payload.get("status")
        if status not in {"satisfied", "pending", "not_satisfied", "inconclusive"}:
            raise SemanticLoopError("invalid_observation_status")
        classified = goal.conditional_mode and getattr(self.authority, "classified_conditionals", False)
        evidence = None if classified else self._ground(goal, goal.observable_postcondition, reply, frame)
        if status != "satisfied" or not classified and evidence.status is not ClaimStatus.PRESENT:
            self._event("goal_pending", status=status)
            return "inconclusive" if status == "inconclusive" else "pending"
        from osia.semantic_completion_v2 import completion_mode, completion_property
        if not goal.conditional_mode and completion_mode(goal) in {"transition_result", "effect_event"}:
            proof = evidence.value if isinstance(evidence.value, dict) else {}
            attempt = next((a for a in self._goal_attempts(goal.goal_id)
                            if a["tool_attempt_id"] == proof.get("event_attempt_ref")), {})
            truth = attempt.get("action_truth") or {}
            if (proof.get("property") != completion_property(goal)
                or proof.get("target") != goal.semantic_target
                or truth.get("attempted_effect") != "goal_effect:" + completion_property(goal)
                or truth.get("goal_contract_ref") != self.state.contract_id
                or not truth.get("dispatch_started_at")
                or float(truth["dispatch_started_at"]) > frame.captured_at
                or (truth.get("target") or {}).get("application") != frame.window_token):
                self._event("goal_pending", reason="same_goal_result_event_required")
                return "pending"
        if goal.conditional_mode:
            attempts = self._goal_attempts(goal.goal_id)
            branches = [attempt for attempt in attempts
                        if (attempt.get("action_truth") or {}).get("attempted_effect", "").startswith("branch:")
                        and (attempt.get("action_truth") or {}).get("dispatch_started_at")]
            no_effect = None
            if not branches and any(not item.effect_required for item in goal.branches):
                eligible = []
                for candidate in goal.branches:
                    predicate = self._ground(goal, candidate.predicate, reply, frame, purpose="branch_predicate", branch_id=candidate.branch_id)
                    if predicate.status is ClaimStatus.PRESENT:
                        eligible.append(candidate)
                    elif predicate.status is not ClaimStatus.ABSENT_VERIFIED:
                        self._event("goal_pending", reason="no_effect_predicate_inconclusive")
                        return "inconclusive"
                if len(eligible) == 1 and not eligible[0].effect_required:
                    no_effect = eligible[0]
                    outcome = self._ground(goal, no_effect.desired_effect, reply, frame, purpose="branch_outcome", branch_id=no_effect.branch_id)
                    if outcome.status is not ClaimStatus.PRESENT:
                        self._event("goal_pending", reason="no_effect_outcome_not_grounded")
                        return "pending"
            if no_effect is not None:
                binding = {
                    **self.contract.execution_binding, "contract_id": self.state.contract_id,
                    "goal_id": goal.goal_id, "branch_id": no_effect.branch_id,
                    "semantic_target": goal.semantic_target, "application": goal.required_application,
                    "surface": goal.required_surface, "account": goal.required_account,
                    "frame_id": frame.frame_id, "loop_id": frame.loop_id,
                    "window_generation": frame.window_token, "hwnd": str(frame.hwnd),
                    "captured_at": frame.captured_at, "consumption_ref": reply.consumption_ref,
                    "response_id": reply.response_id, "completion_kind": "conditional_no_effect",
                }
                no_effect_ref = "no_effect:" + hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
                self._event("conditional_no_effect", **{key: value for key, value in binding.items() if key != "goal_id"},
                            evidence_ref=no_effect_ref, branch_dispatch_count=0)
            elif len(branches) != 1:
                self._event("goal_pending", reason="exactly_one_dispatched_branch_required")
                return "pending"
            else:
                branch_id = branches[0]["action_truth"]["attempted_effect"].split(":", 1)[1]
                branch = next(item for item in goal.branches if item.branch_id == branch_id)
                if not branch.effect_required:
                    raise SemanticLoopError("no_effect_branch_has_dispatch")
                outcome = self._ground(goal, branch.desired_effect, reply, frame, purpose="branch_outcome", branch_id=branch.branch_id)
                if outcome.status is not ClaimStatus.PRESENT:
                    self._event("goal_pending", reason="branch_outcome_absent")
                    return "pending"
            if classified:
                evidence = self.authority.conditional_completion_evidence(goal, outcome, frame)
                if evidence.status is not ClaimStatus.PRESENT:
                    self._event("goal_pending", reason="conditional_completion_constraint_unmet")
                    return "pending"
        self.state.completion_evidence[goal.goal_id] = (
            frame.frame_id, reply.consumption_ref, reply.response_id,
            str(evidence.safe_dict()["claim_ref"]),
        )
        if goal.conditional_mode and no_effect is not None:
            self.state.completion_evidence[goal.goal_id] += (no_effect_ref,)
        self._event("goal_satisfied", evidence=list(self.state.completion_evidence[goal.goal_id]))
        self.state.active_goal_index += 1
        self.state.active_goal_id = self.active_goal.goal_id if self.active_goal else ""
        self.state.goal_status = "pending" if self.active_goal else "satisfied"
        return "satisfied"

    def method(self, reply: ModelReply, frame: ComputerFrame) -> str:
        if getattr(self.authority, "production", False):
            if self.active_goal is None or not self._fresh(frame):
                raise SemanticLoopError("fresh_consumed_frame_required")
            prepare_proof = getattr(self.authority, "prepare_method_proof", None)
            if callable(prepare_proof) and prepare_proof(self.active_goal, frame):
                self._event("method_requirement_verified_before_new_method")
                return "next_goal_boundary"
            candidate = getattr(self.authority, "completion_candidate", None)
            if callable(candidate) and candidate(self.active_goal, frame):
                self._event("grounded_result_before_new_method")
                return "next_goal_boundary"
            proposals = reply.payload.get("actions") or [reply.payload.get("action") or {}]
            later_targets = {g.semantic_target for g in self.contract.goals[self.state.active_goal_index+1:]}
            if any(a.get("kind") == "type" and isinstance(a.get("text"), str)
                   and a["text"] != self.active_goal.semantic_target and a["text"] in later_targets for a in proposals):
                self._event("later_goal_method_deferred", reason="known_later_target_requires_current_goal_boundary")
                return "next_goal_boundary"
        raw = reply.payload.get("actions")
        normalize = getattr(self.authority, "normalize_method_actions", None)
        if callable(normalize):
            normalized = normalize(self.active_goal, reply.payload, frame)
            if normalized is not None:
                self._event("method_input_assignment_prepared", proposed_primitives=len(raw or [reply.payload.get("action")]),
                            actual_primitives=len(normalized), reason="required_exact_input_value")
                reply = replace(reply, payload={**reply.payload, "actions": normalized})
                raw = normalized
        if raw is None or raw == []:
            if not reply.payload.get("action"):
                raise SemanticLoopError("method_actions_missing")
            return self._method_one(reply, frame)
        if not isinstance(raw, list) or not 1 <= len(raw) <= 3:
            raise SemanticLoopError("bounded_method_actions_required")
        if len(raw) == 1:
            return self._method_one(replace(reply, payload={**reply.payload, "action": raw[0]}), frame)
        if not self._fresh(frame) or self.active_goal is None:
            raise SemanticLoopError("fresh_consumed_frame_required")
        planner = getattr(self.authority, "plan_batch", None)
        if not callable(planner):
            raise SemanticLoopError("bound_batch_authority_required")
        if any(item.get("frame_id", frame.frame_id) != frame.frame_id for item in raw):
            raise SemanticLoopError("stale_method_frame")
        normalized = [{**item, "frame_id": frame.frame_id, "effect_id": ""} for item in raw]
        # Type/Enter have no independent coordinate target: the host carries
        # the exact selected field point through the bounded interaction.
        for item in normalized[1:]:
            item.update(x=normalized[0].get("x"), y=normalized[0].get("y"))
        actions = [ComputerAction.from_mapping(item) for item in normalized]
        batch_proposal = {**reply.payload, "actions": normalized}
        decisions = planner(self.active_goal, batch_proposal, actions, frame)
        completed = []
        before = len(self.state.unresolved_effects)
        self._batch_frame = frame
        try:
            for index, (action, decision, item) in enumerate(zip(actions, decisions, normalized)):
                if index and not self.authority.delivery_confirmed(completed[-1], actions[index-1], frame):
                    raise SemanticLoopError("batch_prerequisite_delivery_unknown")
                known = tuple(result["action_id"] for result in completed)
                result = self._method_one(replace(reply, payload={**batch_proposal, "action": item}), frame,
                                          planned=decision, primitive_index=index, known_input_prerequisites=known)
                if result != "method_progress":
                    raise SemanticLoopError("batch_semantic_boundary_invalid")
                completed.append(dict(self._last_method_result))
            return "method_progress"
        finally:
            self._batch_frame = None
            self._dispatch_index = 0
            if len(self.state.unresolved_effects) > before:
                self.state.latest_frame_ref = self.state.consumption_ref = ""
                self._last_dispatch_at = self.clock()

    def _method_one(self, reply, frame, *, planned=None, primitive_index=0, known_input_prerequisites=()):
        goal = self.active_goal
        if (goal is None or not self._fresh(frame)
            or (reply.provider_id, reply.model_id, reply.turn_id, reply.frame_id)
            != (frame.provider, frame.model, frame.turn_id, frame.frame_id)
            or not self.consumption_check(reply, frame)):
            raise SemanticLoopError("fresh_consumed_frame_required")
        proposal = reply.payload
        raw = dict(proposal.get("action") or {})
        # OSIA supplies the exact frame and effect identity. The model cannot rename them.
        if raw.get("frame_id", frame.frame_id) != frame.frame_id:
            raise SemanticLoopError("stale_method_frame")
        raw.update(frame_id=frame.frame_id, effect_id="")
        action = ComputerAction.from_mapping(raw)
        if "computer_" + action.kind not in self.capabilities:
            raise SemanticLoopError("capability_unavailable")
        decision = planned or self.authority.validate_method(goal, proposal, action, frame)
        activate = getattr(self.authority, "activate_method", None)
        if callable(activate):
            activate(action, decision, frame)
        if not decision.allowed or not decision.target_ref:
            raise SemanticLoopError(decision.reason or "semantic_method_rejected")
        if decision.goal_id != goal.goal_id:
            later = {item.goal_id for item in self.contract.goals[self.state.active_goal_index + 1:]}
            if decision.goal_id not in later:
                raise SemanticLoopError("method_goal_scope_invalid")
            return "next_goal_boundary"
        if decision.branch_id:
            branch_definition = next((item for item in goal.branches if item.branch_id == decision.branch_id), None)
            if branch_definition is not None and not branch_definition.effect_required:
                raise SemanticLoopError("no_effect_branch_not_dispatchable")
            if not goal.conditional_mode:
                raise SemanticLoopError("branch_out_of_scope")
            eligible = []
            for branch in goal.branches:
                predicate = self._ground(goal, branch.predicate, reply, frame, purpose="branch_predicate", branch_id=branch.branch_id)
                if predicate.status is ClaimStatus.PRESENT:
                    eligible.append(branch.branch_id)
                elif predicate.status is not ClaimStatus.ABSENT_VERIFIED:
                    raise SemanticLoopError("branch_predicate_inconclusive")
            if eligible != [decision.branch_id]:
                raise SemanticLoopError("exactly_one_grounded_branch_required")
        method_id = grounded_method_identity(action, decision.target_ref)
        target = {"kind": "desktop", "application": frame.window_token,
                  "surface_ref": "v4:" + frame.window_token,
                  "native_window_id": str(frame.hwnd), "conflict_scope": "v4:" + frame.window_token}
        # A stable effect key correlates historical attempts across goals.
        effect_id = semantic_effect_identity(
            turn_id=self.state.turn_id, semantic_node_id="semantic_v2_method",
            attempted_effect=method_id, operation="computer_" + action.kind, target=target,
        )
        self._dispatch_context = (action, decision, effect_id, target)
        self._dispatch_index = primitive_index
        result = {}
        lifecycle = getattr(self.authority, "lifecycle", None)
        try:
            if lifecycle is not None:
                lifecycle.prepare(action, decision, effect_id, target, frame)
            with lifecycle.execution_scope() if lifecycle is not None else nullcontext():
                # V4's existing guarded primitive executor owns capture,
                # foreground, geometry, permission and the final OS boundary.
                result = (self.computer._execute_one(action, index=primitive_index,
                          verify_target=primitive_index == 0, allow_pending_batch=primitive_index > 0)
                          if self._batch_frame is frame else self.computer.execute(action))
        finally:
            self._dispatch_context = None
            if attempt_ref := self.state.unresolved_effects.get(effect_id):
                if self._batch_frame is not frame:
                    self.state.latest_frame_ref = ""
                    self.state.consumption_ref = ""
                # V4's external boundary leaves lifecycle ownership to its
                # caller. Close the tool attempt, preserving possible effect.
                from osia.tool_attempts import ToolAttemptStatus
                self.computer.action_store.record_terminal_result(
                    attempt_ref, status=ToolAttemptStatus.UNKNOWN_AFTER_START,
                    terminal_outcome="outcome_unknown", dispatch_state="effect_unknown",
                    reason_code="semantic_v2_post_action_observation_required",
                )
                if self._batch_frame is not frame:
                    self._last_dispatch_at = self.clock()
            if lifecycle is not None:
                lifecycle.finish(result)
        on_result = getattr(self.authority, "on_method_result", None)
        if callable(on_result):
            on_result(result, decision, frame)
        self._last_method_result = dict(result)
        self._event("method_result", tool="computer_" + action.kind,
                    target_ref=decision.target_ref, branch_id=decision.branch_id,
                    target_observation_ref=decision.target_observation_ref, semantic_effect_id=effect_id,
                    primitive_index=primitive_index, frame_id=frame.frame_id, window_generation=frame.window_token,
                    tool_attempt_ref=result.get("attempt_id", ""),
                    primitive_arguments=action.safe_arguments(),
                    status=result.get("status"), dispatch_count=result.get("dispatch_count", 0))
        if result.get("dispatch_count") != 1:
            raise SemanticLoopError(str(result.get("reason_code") or result.get("status")))
        return "method_progress"

    def _dispatch_boundary(self, action, frame, index):
        """V4 calls this only after its final identity/stale/permission checks."""
        if self._dispatch_context is None or index != self._dispatch_index:
            return None, "unbound_semantic_dispatch"
        expected, decision, effect_id, target = self._dispatch_context
        if action != expected or not self._fresh(frame):
            return None, "semantic_dispatch_identity_changed"
        lifecycle = getattr(self.authority, "lifecycle", None)
        if lifecycle is not None:
            attempt, reason = lifecycle.claim(action, frame)
            if attempt is not None:
                self.state.unresolved_effects[effect_id] = attempt["tool_attempt_id"]
            return attempt, reason
        store = self.computer.action_store
        from osia.semantic_completion_v2 import completion_property
        action_id = action_identity(run_id=self.computer.loop_id,
                                    turn_id=self.state.turn_id, semantic_effect_id=effect_id)
        attempt = store.create_attempt(
            conversation_id=self.contract.execution_binding.get("conversation_id") or self.computer.loop_id,
            turn_id=self.state.turn_id, request_id="v2_" + secrets.token_hex(8),
            tool_call_id="v2_" + secrets.token_hex(8), tool_name="computer_" + action.kind,
            provider_id=frame.provider, model_id=frame.model,
            turn_context={"semantic_execution_loop": "v2-evaluation"},
            argument_fingerprint=store.fingerprint_arguments(action.safe_arguments()),
            side_effect=(self.active_goal.side_effect_class if decision.completion_effect else
                         "external_mutation" if decision.branch_id else "reversible_local"),
            idempotence="non_idempotent", retry_policy="never_after_dispatch",
            action_binding={"action_id": action_id, "semantic_effect_id": effect_id,
                            "semantic_node_id": decision.goal_id,
                            "attempted_effect": ("branch:" + decision.branch_id if decision.branch_id else
                                "goal_effect:" + completion_property(self.active_goal) if decision.completion_effect else effect_id),
                            "operation": "computer_" + action.kind, "target": target,
                            "goal_contract_ref": self.state.contract_id,
                            "conflict_scope": target["conflict_scope"]},
        )
        ref = attempt["tool_attempt_id"]
        store.mark_accepted(ref)
        store.arm_owner_dispatch_boundary(ref)
        store.mark_running(ref)
        started, claimed = store.claim_owner_dispatch(ref)
        if not claimed:
            return None, "actiontruth_dispatch_claim_rejected"
        self.state.unresolved_effects[effect_id] = ref
        return started, "semantic_method_dispatch_claimed"

    def run(self, hwnd: int) -> dict[str, Any]:
        """Same-model loop with no numeric ceiling.

        WOR-303 absolute rule: complete verified -> success, factually blocked
        -> blocked, otherwise continue.  There is no model-call budget, no
        boundary-stall count and no retry count; external harnesses (pytest /
        process timeouts) bound test runs, never the runtime itself.
        """
        reason = ""
        def request_method(reason, frame):
            if not getattr(self.authority, "production", False) or self._last_model_kind not in {
                "goal_done", "finish", "transition", "computer_screenshot", "desktop_inspect", "computer_observation", "block"}:
                return False
            if reason not in {"observed_execution_scope_unproven", "grounded_claim_missing", "model_reported_block",
                              "boundary_evidence_pending", "same_evidence_observation_exhausted"}:
                return False
            key = self.authority.observation_key(frame)
            if key == self._safe_method_key:
                return False
            self._safe_method_key = key
            self._event("safe_method_selection_requested", reason=reason,
                instruction="The result remains unproven. Propose a safe relevant method or explicitly block; no repeated completion vote.")
            return True
        try:
            frame = self.observe(hwnd)
            while True:
                if self.terminal_state == "success_verified":
                    break
                try:
                    reply = self._ask(frame)
                    kind = reply.payload.get("kind")
                    if kind == "method":
                        outcome = self.method(reply, frame)
                        if outcome == "method_progress":
                            frame = self.observe(hwnd)
                            continue
                        boundary = "later_goal_method"
                    elif kind == "computer_observation" and getattr(self.authority, "production", False):
                        if self.authority.completion_candidate(self.active_goal, frame):
                            boundary = "read_only_result_candidate"
                        else:
                            request_evidence = getattr(self.authority, "request_evidence", None)
                            if callable(request_evidence) and request_evidence("boundary_evidence_pending", frame):
                                self._event("evidence_acquisition_requested", reason="boundary_evidence_pending")
                            else:
                                request_method("boundary_evidence_pending", frame)
                            frame = self.observe(hwnd)
                            continue
                    elif kind in {"goal_done", "finish", "transition"}:
                        boundary = str(kind)
                    elif kind in {"computer_screenshot", "desktop_inspect"}:
                        request_evidence = getattr(self.authority, "request_evidence", None)
                        observation_key = getattr(self.authority, "observation_key", lambda f: None)(frame)
                        if callable(request_evidence) and request_evidence("model_observation_request", frame):
                            self._event("evidence_acquisition_requested", reason="model_observation_request")
                        elif callable(request_evidence) and observation_key is not None and observation_key == getattr(self, "_last_requested_observation", None):
                            raise SemanticLoopError("same_evidence_observation_exhausted")
                        self._last_requested_observation = observation_key
                        frame = self.observe(hwnd)
                        continue
                    elif kind == "block":
                        raise SemanticLoopError("model_reported_block")
                    else:
                        raise SemanticLoopError("unsupported_model_decision")
                except SemanticLoopError as exc:
                    request_evidence = getattr(self.authority, "request_evidence", None)
                    if callable(request_evidence) and request_evidence(exc.reason, frame):
                        self._event("evidence_acquisition_requested", reason=exc.reason)
                        frame = self.observe(hwnd)
                        if exc.reason == "required_method_not_used":
                            self._event("method_use_verification_requested")
                            self._ask(frame, boundary="method_use_verification")
                        continue
                    if request_method(exc.reason, frame):
                        frame = self.observe(hwnd)
                        continue
                    recoverable = {"model_reported_block", "visual_target_identity_ambiguous", "grounded_method_role_required",
                        "visual_target_bounds_required", "visual_role_point_mismatch", "observed_execution_scope_unproven",
                        "method_current_state_insufficient", "visual_input_dependency_unproven", "batch_prerequisite_delivery_unknown",
                        "method_goal_reference_invalid", "required_method_not_used",
                        "method_actions_missing", "method_role_dependency_conflict", "native_container_is_not_click_authority",
                        "native_target_coordinate_mismatch", "native_target_unavailable", "visual_target_geometry_invalid",
                        "visual_structure_unproven", "visual_native_correlation_unproven", "native_input_capability_unproven",
                        "native_scroll_capability_unproven", "native_focus_unproven", "semantic_scope_claim_conflict",
                        "batch_requires_stable_input_role", "batch_requires_intermediate_observation",
                        "unsupported_dependent_batch", "method_role_operation_mismatch"}
                    recoverable.add("exact_search_replacement_required")
                    if getattr(self.authority, "production", False) and exc.reason in recoverable:
                        self._event("candidate_rejected", reason=exc.reason)
                        frame = self.observe(hwnd)
                        pending_use = getattr(self.authority, "method_use_pending", None)
                        if exc.reason == "required_method_not_used" and callable(pending_use) and pending_use(self.active_goal.goal_id):
                            self._event("method_use_verification_requested")
                            self._ask(frame, boundary="method_use_verification")
                        continue
                    raise
                try:
                    outcome = self.verify_boundary(frame, boundary)
                except SemanticLoopError as exc:
                    request_evidence = getattr(self.authority, "request_evidence", None)
                    if callable(request_evidence) and request_evidence(exc.reason, frame):
                        self._event("evidence_acquisition_requested", reason=exc.reason)
                        frame = self.observe(hwnd)
                        continue
                    if request_method(exc.reason, frame):
                        frame = self.observe(hwnd)
                        continue
                    if (getattr(self.authority, "production", False)
                        and exc.reason in {"observed_execution_scope_unproven", "grounded_claim_missing"}):
                        self._event("boundary_evidence_incomplete", reason=exc.reason)
                        frame = self.observe(hwnd)
                        continue
                    raise
                if outcome == "satisfied":
                    # Re-evaluate the deferred next-goal method from the exact
                    # still-current frame, once; no implicit multi-goal advance.
                    if kind == "method" and self.active_goal and not getattr(self.authority, "requires_goal_reobservation", False):
                        if self.method(reply, frame) == "method_progress":
                            frame = self.observe(hwnd)
                else:
                    request_evidence = getattr(self.authority, "request_evidence", None)
                    if callable(request_evidence) and request_evidence("boundary_evidence_pending", frame):
                        self._event("evidence_acquisition_requested", reason="boundary_evidence_pending")
                        frame = self.observe(hwnd)
                        continue
                    if request_method("boundary_evidence_pending", frame):
                        frame = self.observe(hwnd)
                        continue
                    # WOR-303: an unsatisfied boundary never terminalizes from
                    # a stall count; the same objective keeps observing and
                    # requesting evidence/methods.
                    frame = self.observe(hwnd)
            if self.terminal_state == "success_verified":
                reason = "all_semantic_goals_grounded"
        except SemanticLoopError as exc:
            reason = exc.reason
            self._event("blocked", reason=reason)
        except Exception as exc:
            reason = "runtime_error:" + type(exc).__name__
            self._event("blocked", reason=reason)
        finally:
            self.computer.close()
        return {"terminal_state": self.terminal_state if self.terminal_state == "success_verified" else "blocked",
                "reason": reason, "evaluation_only": not getattr(self.authority, "production", False), "v1_fallback_count": 0,
                "v3_usage": 0, "state": vars(self.state), "trace": list(self.trace)}
