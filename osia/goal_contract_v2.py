"""Internal Semantic GoalContract V2 evaluation authority.

V2 stores desired semantic states and explicit constraints.  It deliberately
does not encode the mouse/keyboard method used to reach those states.  The
module is side-by-side with the procedural V1 compiler and is fail-closed: an
active V2 evaluation scope never falls back to V1.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterable, Mapping
from osia.semantic_completion_v2 import COMPLETION_MODES, FAMILY_PROPERTIES, completion_errors, completion_mode


GOAL_CONTRACT_V2_SCHEMA_VERSION = "2.0-eval"
NOT_SPECIFIED = "not_specified"
_PROCEDURAL_INTENT_FAMILIES = frozenset({
    "click", "double_click", "type", "keypress", "scroll",
    "focus_control", "search_field_focus",
})
_STATE_CHANGING_INTENT_FAMILIES = frozenset({
    "reach_surface", "open_target_details", "conditional_outcome",
    "launch_target", "install_target",
})
_ACTIVE_V2_CONTRACT: contextvars.ContextVar["GoalContractV2 | None"] = (
    contextvars.ContextVar("osia_goal_contract_v2_eval", default=None)
)


def _clean(value: object, maximum: int = 500) -> str:
    return " ".join(str(value or "").split())[:maximum]


def _normal(value: object) -> str:
    return _clean(value).casefold()


def _fingerprint(value: object) -> str:
    return hashlib.sha256(json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8", errors="replace")).hexdigest()


@dataclass(frozen=True)
class SemanticConstraintV2:
    kind: str
    value: str
    source: str = "user_objective"
    scope_goal_id: str = ""
    operator: str = ""
    operand: str = ""

    def to_dict(self) -> dict[str, str]:
        result = {
            "kind": self.kind,
            "value": self.value,
            "source": self.source,
        }
        if self.scope_goal_id or self.operator or self.operand:
            result.update(scope_goal_id=self.scope_goal_id, operator=self.operator, operand=self.operand)
        return result


@dataclass(frozen=True)
class ConditionalBranchV2:
    branch_id: str
    predicate: str
    desired_effect: str
    priority: int
    fallback: bool = False
    requires_available: tuple[str, ...] = ()
    requires_unavailable: tuple[str, ...] = ()
    effect_required: bool = True

    def to_dict(self) -> dict[str, Any]:
        result = {
            "branch_id": self.branch_id,
            "predicate": self.predicate,
            "desired_effect": self.desired_effect,
            "priority": self.priority,
            "fallback": self.fallback,
        }
        if self.requires_available or self.requires_unavailable:
            result.update(requires_available=list(self.requires_available),
                          requires_unavailable=list(self.requires_unavailable))
        if self.effect_required is not True:
            result["effect_required"] = self.effect_required
        return result


@dataclass(frozen=True)
class SemanticGoalV2:
    goal_id: str
    intent_family: str
    semantic_target: str
    required_application: str
    required_surface: str
    required_account: str
    desired_state: str
    observable_postcondition: str
    explicit_constraints: tuple[SemanticConstraintV2, ...]
    side_effect_class: str
    depends_on: str = ""
    conditional_mode: str = ""
    branches: tuple[ConditionalBranchV2, ...] = ()
    completion_mode: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal_id": self.goal_id,
            "intent_family": self.intent_family,
            "semantic_target": self.semantic_target,
            "required_application": self.required_application,
            "required_surface": self.required_surface,
            "required_account": self.required_account,
            "desired_state": self.desired_state,
            "observable_postcondition": self.observable_postcondition,
            "explicit_constraints": [
                item.to_dict() for item in self.explicit_constraints
            ],
            "side_effect_class": self.side_effect_class,
            "depends_on": self.depends_on,
            "conditional_mode": self.conditional_mode,
            "branches": [item.to_dict() for item in self.branches],
            "completion_mode": completion_mode(self),
        }


@dataclass(frozen=True)
class GoalContractV2:
    schema_version: str
    root_objective: str
    goals: tuple[SemanticGoalV2, ...]
    execution_binding: dict[str, str]
    compiler_provenance: dict[str, str]
    fingerprint: str

    def semantic_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "root_objective": self.root_objective,
            "goals": [item.to_dict() for item in self.goals],
            "execution_binding": dict(self.execution_binding),
            "compiler_provenance": dict(self.compiler_provenance),
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.semantic_dict(), "fingerprint": self.fingerprint}


class GoalContractV2ValidationError(ValueError):
    def __init__(self, errors: Iterable[str]):
        self.errors = tuple(dict.fromkeys(
            str(item) for item in errors if str(item)
        ))
        super().__init__(self.errors[0] if self.errors else "invalid_v2_contract")


def goal_contract_v2_output_schema() -> dict[str, Any]:
    constraint = {
        "type": "object",
        "additionalProperties": False,
        "required": ["kind", "value", "source"],
        "properties": {
            "kind": {
                "type": "string",
                "enum": [
                    "explicit_method_constraint", "negative_constraint",
                    "account_constraint", "safety_constraint",
                ],
            },
            "value": {"type": "string", "minLength": 1, "maxLength": 500},
            "source": {
                "type": "string",
                "enum": ["user_objective", "authoritative_context"],
            },
        },
    }
    branch = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "branch_id", "predicate", "desired_effect", "priority", "fallback",
        ],
        "properties": {
            "branch_id": {"type": "string", "minLength": 1, "maxLength": 80},
            "predicate": {"type": "string", "minLength": 1, "maxLength": 240},
            "desired_effect": {
                "type": "string", "minLength": 1, "maxLength": 160,
            },
            "priority": {"type": "integer", "minimum": 0, "maximum": 32},
            "fallback": {"type": "boolean"},
        },
    }
    goal = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "goal_id", "intent_family", "semantic_target",
            "required_application", "required_surface", "required_account",
            "desired_state", "observable_postcondition",
            "explicit_constraints", "side_effect_class", "depends_on",
            "conditional_mode", "branches", "completion_mode",
        ],
        "properties": {
            "goal_id": {"type": "string", "minLength": 1, "maxLength": 80},
            "intent_family": {
                "type": "string",
                "enum": list(FAMILY_PROPERTIES),
            },
            "semantic_target": {
                "type": "string", "minLength": 1, "maxLength": 240,
            },
            "required_application": {"type": "string", "maxLength": 120},
            "required_surface": {"type": "string", "maxLength": 120},
            "required_account": {"type": "string", "maxLength": 120},
            "desired_state": {
                "type": "string", "minLength": 1, "maxLength": 240,
            },
            "observable_postcondition": {
                "type": "string", "minLength": 1, "maxLength": 500,
            },
            "explicit_constraints": {
                "type": "array", "maxItems": 16, "items": constraint,
            },
            "side_effect_class": {
                "type": "string",
                "enum": [
                    "read_only", "reversible_local", "external_mutation",
                    "destructive", "unknown_high_risk",
                ],
            },
            "depends_on": {"type": "string", "maxLength": 80},
            "completion_mode": {"type": "string", "enum": list(COMPLETION_MODES)},
            "conditional_mode": {
                "type": "string",
                "enum": ["", "exactly_one_observed_branch"],
            },
            "branches": {"type": "array", "maxItems": 8, "items": branch},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["goals"],
        "properties": {
            "goals": {
                "type": "array", "minItems": 1, "maxItems": 16,
                "items": goal,
            },
        },
    }


def _parse_constraint(value: object) -> SemanticConstraintV2:
    raw = value if isinstance(value, Mapping) else {}
    return SemanticConstraintV2(
        kind=_clean(raw.get("kind"), 80),
        value=_clean(raw.get("value"), 500),
        source=_clean(raw.get("source"), 80),
        scope_goal_id=_clean(raw.get("scope_goal_id"), 80),
        operator=_clean(raw.get("operator"), 80),
        operand=_clean(raw.get("operand"), 500),
    )


def _parse_branch(value: object) -> ConditionalBranchV2:
    raw = value if isinstance(value, Mapping) else {}
    try:
        priority = int(raw.get("priority") or 0)
    except (TypeError, ValueError, OverflowError):
        priority = -1
    return ConditionalBranchV2(
        branch_id=_clean(raw.get("branch_id"), 80),
        predicate=_clean(raw.get("predicate"), 240),
        desired_effect=_clean(raw.get("desired_effect"), 160),
        priority=priority,
        fallback=raw.get("fallback") is True,
        requires_available=tuple(_clean(item, 80) for item in raw.get("requires_available") or ()),
        requires_unavailable=tuple(_clean(item, 80) for item in raw.get("requires_unavailable") or ()),
        effect_required=raw.get("effect_required", True),
    )


def goal_contract_v2_from_model_proposal(
    root_objective: str,
    proposal: Mapping[str, Any] | str,
    *,
    execution_binding: Mapping[str, object] | None = None,
    compiler_provenance: Mapping[str, object] | None = None,
    authoritative_context: Mapping[str, object] | None = None,
) -> GoalContractV2:
    """Validate one same-model semantic proposal without parsing user wording."""

    if isinstance(proposal, str):
        try:
            proposal = json.loads(proposal)
        except json.JSONDecodeError as exc:
            raise GoalContractV2ValidationError(("invalid_model_json",)) from exc
    raw = proposal if isinstance(proposal, Mapping) else {}
    goals = []
    for item in raw.get("goals") or ():
        value = item if isinstance(item, Mapping) else {}
        goals.append(SemanticGoalV2(
            goal_id=_clean(value.get("goal_id"), 80),
            intent_family=_clean(value.get("intent_family"), 80),
            semantic_target=_clean(value.get("semantic_target"), 240),
            required_application=_clean(value.get("required_application"), 120),
            required_surface=_clean(value.get("required_surface"), 120),
            required_account=_clean(value.get("required_account"), 120),
            desired_state=_clean(value.get("desired_state"), 240),
            observable_postcondition=_clean(
                value.get("observable_postcondition"), 500,
            ),
            explicit_constraints=tuple(
                _parse_constraint(entry)
                for entry in value.get("explicit_constraints") or ()
            ),
            side_effect_class=_clean(value.get("side_effect_class"), 80),
            depends_on=_clean(value.get("depends_on"), 80),
            conditional_mode=_clean(value.get("conditional_mode"), 80),
            branches=tuple(
                _parse_branch(entry) for entry in value.get("branches") or ()
            ),
            completion_mode=_clean(value.get("completion_mode"), 80),
        ))
    binding = {
        str(key): _clean(value, 160)
        for key, value in dict(execution_binding or {}).items()
    }
    provenance = {
        str(key): _clean(value, 160)
        for key, value in dict(compiler_provenance or {}).items()
    }
    provisional = GoalContractV2(
        schema_version=GOAL_CONTRACT_V2_SCHEMA_VERSION,
        root_objective=_clean(root_objective, 32_000),
        goals=tuple(goals),
        execution_binding=binding,
        compiler_provenance=provenance,
        fingerprint="",
    )
    validate_goal_contract_v2(
        provisional, authoritative_context=authoritative_context,
    )
    contract = GoalContractV2(
        **{
            **provisional.__dict__,
            "fingerprint": _fingerprint(provisional.semantic_dict()),
        }
    )
    return validate_goal_contract_v2(
        contract, authoritative_context=authoritative_context,
    )


def validate_goal_contract_v2(
    contract: GoalContractV2,
    *,
    authoritative_context: Mapping[str, object] | None = None,
) -> GoalContractV2:
    errors: list[str] = []
    if not isinstance(contract, GoalContractV2):
        raise GoalContractV2ValidationError(("invalid_contract_type",))
    if contract.schema_version != GOAL_CONTRACT_V2_SCHEMA_VERSION:
        errors.append("invalid_schema_version")
    if not contract.root_objective:
        errors.append("missing_root_objective")
    if not contract.goals:
        errors.append("missing_semantic_goals")
    seen: set[str] = set()
    context = dict(authoritative_context or {})
    authoritative_application = _normal(context.get("required_application"))
    authoritative_surface = _normal(context.get("required_surface"))
    for index, goal in enumerate(contract.goals):
        errors.extend(completion_errors(goal))
        if not goal.goal_id or goal.goal_id in seen:
            errors.append("invalid_goal_identity")
        seen.add(goal.goal_id)
        if _normal(goal.intent_family) in _PROCEDURAL_INTENT_FAMILIES:
            errors.append("procedural_intent_family_forbidden")
        if not all((
            goal.intent_family, goal.semantic_target,
            goal.desired_state, goal.observable_postcondition,
            goal.side_effect_class,
        )):
            errors.append("incomplete_semantic_goal")
        if (
            goal.intent_family in _STATE_CHANGING_INTENT_FAMILIES
            and goal.side_effect_class == "read_only"
        ):
            errors.append("state_changing_goal_marked_read_only")
        if (
            goal.intent_family == "observe_state"
            and goal.side_effect_class != "read_only"
        ):
            errors.append("observation_goal_not_read_only")
        if goal.depends_on and (
            goal.depends_on not in seen or goal.depends_on == goal.goal_id
        ):
            errors.append("invalid_goal_dependency")
        if authoritative_application and goal.required_application and (
            _normal(goal.required_application) != authoritative_application
        ):
            errors.append("authoritative_application_conflict")
        if authoritative_application and not goal.required_application:
            errors.append("authoritative_application_missing")
        if authoritative_surface and goal.required_surface and (
            _normal(goal.required_surface) != authoritative_surface
        ):
            errors.append("authoritative_surface_conflict")
        if authoritative_surface and not goal.required_surface:
            errors.append("authoritative_surface_missing")
        if goal.conditional_mode:
            if any(type(item.effect_required) is not bool for item in goal.branches):
                errors.append("invalid_branch_effect_requirement")
            if goal.conditional_mode != "exactly_one_observed_branch":
                errors.append("invalid_conditional_mode")
            if len(goal.branches) < 2:
                errors.append("conditional_branches_missing")
            branch_ids = {item.branch_id for item in goal.branches}
            if "" in branch_ids or len(branch_ids) != len(goal.branches):
                errors.append("invalid_branch_identity")
            priorities = [item.priority for item in goal.branches]
            if any(value < 0 for value in priorities) or len(set(priorities)) != len(
                priorities
            ):
                errors.append("invalid_branch_priority")
            if any(
                not item.predicate or not item.desired_effect
                for item in goal.branches
            ):
                errors.append("incomplete_conditional_branch")
            if sum(item.fallback for item in goal.branches) != 1:
                errors.append("conditional_fallback_invalid")
        elif goal.branches:
            errors.append("conditional_mode_missing")
        if any(
            item.source not in {"user_objective", "authoritative_context"}
            or not item.kind or not item.value
            for item in goal.explicit_constraints
        ):
            errors.append("invalid_explicit_constraint")
        if index == 0 and goal.depends_on:
            errors.append("root_goal_has_dependency")
    if contract.fingerprint and contract.fingerprint != _fingerprint(
        contract.semantic_dict()
    ):
        errors.append("fingerprint_mismatch")
    if errors:
        raise GoalContractV2ValidationError(errors)
    return contract


def semantic_mission_from_goal_contract_v2(contract: GoalContractV2):
    """Adapt semantic states to the existing validator without micro-actions."""

    validate_goal_contract_v2(contract)
    if any(not branch.effect_required for goal in contract.goals for branch in goal.branches):
        raise GoalContractV2ValidationError(("no_effect_branch_requires_v2_loop",))
    from osia.execution_strategy import SemanticActionNode, SemanticMission

    action_family = {
        "reach_surface": "navigate",
        "open_target_details": "open",
        "conditional_outcome": "activate",
        "observe_state": "observe",
        "launch_target": "activate",
        "install_target": "activate",
    }
    nodes = []
    for order, goal in enumerate(contract.goals):
        requested_action = action_family.get(goal.intent_family, "activate")
        execution_target = (
            goal.required_surface
            if goal.intent_family == "reach_surface" and goal.required_surface
            else goal.semantic_target
        )
        branches = tuple({
            "branch_id": item.branch_id,
            "priority": item.priority,
            "condition": item.predicate,
            "requested_action": "activate",
            "target": item.desired_effect,
            "fallback": item.fallback,
        } for item in goal.branches)
        material = goal.to_dict()
        nodes.append(SemanticActionNode(
            target_object=execution_target,
            required_application=(
                "" if goal.required_application == NOT_SPECIFIED
                else goal.required_application
            ),
            required_surface=(
                "" if goal.required_surface == NOT_SPECIFIED
                else goal.required_surface
            ),
            required_account=(
                "" if goal.required_account == NOT_SPECIFIED
                else goal.required_account
            ),
            requested_action=requested_action,
            observable_success_postcondition=goal.observable_postcondition,
            fingerprint=_fingerprint(material)[:24],
            requires_execution=goal.side_effect_class != "read_only" or (
                requested_action == "observe"
            ),
            required_postconditions=(goal.observable_postcondition,),
            node_id=goal.goal_id,
            order=order,
            source_clause=goal.desired_state,
            conditional_mode=goal.conditional_mode,
            conditional_branches=branches,
            requires_observation_before_execution=bool(goal.conditional_mode),
        ))
    return SemanticMission(
        objective=contract.root_objective,
        action_nodes=tuple(nodes),
        fingerprint=contract.fingerprint[:24],
    )


@contextmanager
def goal_contract_v2_evaluation_scope(contract: GoalContractV2):
    validate_goal_contract_v2(contract)
    token = _ACTIVE_V2_CONTRACT.set(contract)
    try:
        yield contract
    finally:
        _ACTIVE_V2_CONTRACT.reset(token)


def current_goal_contract_v2(root_objective: str) -> GoalContractV2 | None:
    contract = _ACTIVE_V2_CONTRACT.get()
    if contract is None:
        return None
    if _clean(root_objective, 32_000) != contract.root_objective:
        raise GoalContractV2ValidationError(("v2_objective_binding_mismatch",))
    return validate_goal_contract_v2(contract)


def propose_goal_contract_v2(
    provider,
    *,
    root_objective: str,
    model: str,
    execution_binding: Mapping[str, object],
    authoritative_context: Mapping[str, object] | None = None,
) -> tuple[GoalContractV2, dict[str, str]]:
    """Ask the same selected model for semantic states in a planning-only turn."""

    conversation_id = "wor291-v2-compile-" + secrets.token_urlsafe(12)
    prompt = (
        "Convert the exact user objective below into a small ordered list of "
        "coarse semantic states. Describe WHAT must become observably true. "
        "Never create goals for clicks, typing, key presses, scrolling, focus, "
        "or search-field manipulation; those are execution methods. Preserve "
        "only explicit user constraints. Conditional alternatives use grounded "
        "predicates and exactly_one_observed_branch when mutually exclusive, "
        "with exactly one fallback branch. Use reversible_local for UI states "
        "that must change; read_only is reserved for observe_state.\n\n"
        "EXACT USER OBJECTIVE:\n" + _clean(root_objective, 32_000)
        + "\n\nAUTHORITATIVE EXECUTION CONTEXT:\n"
        + json.dumps(
            dict(authoritative_context or {}),
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        )
    )
    result = provider.complete(
        conversation_id=conversation_id,
        model=model,
        messages=[{"role": "user", "content": prompt}],
        output_schema=goal_contract_v2_output_schema(),
        planning_only=True,
        timeout=300.0,
    )
    provenance = {
        "compiler": "same_active_model_structured_output",
        "provider_id": _clean(execution_binding.get("provider_id"), 80),
        "model_id": _clean(model, 160),
        "provider_turn_id": _clean(getattr(result, "turn_id", ""), 160),
        "provider_status": _clean(getattr(result, "status", ""), 80),
    }
    return goal_contract_v2_from_model_proposal(
        root_objective,
        result.text,
        execution_binding=execution_binding,
        compiler_provenance=provenance,
        authoritative_context=authoritative_context,
    ), provenance


def compare_v1_v2_contracts(v1_contract: object, v2_contract: GoalContractV2) -> dict:
    """Return bounded structural comparison metrics for the evaluation gate."""

    v1_nodes = tuple(getattr(v1_contract, "nodes", ()) or ())
    malformed_v1 = any(
        not getattr(item, "objective", "")
        or not getattr(item, "observable_postconditions", ())
        for item in v1_nodes
    )
    malformed_v2 = False
    try:
        validate_goal_contract_v2(v2_contract)
    except GoalContractV2ValidationError:
        malformed_v2 = True
    return {
        "v1_node_count": len(v1_nodes),
        "v2_goal_count": len(v2_contract.goals),
        "v1_malformed": malformed_v1,
        "v2_malformed": malformed_v2,
        "v2_procedural_goal_count": sum(
            _normal(item.intent_family) in _PROCEDURAL_INTENT_FAMILIES
            for item in v2_contract.goals
        ),
        "v2_conditional_goal_count": sum(
            item.conditional_mode == "exactly_one_observed_branch"
            for item in v2_contract.goals
        ),
        "v2_constraints_preserved": all(
            constraint.source in {"user_objective", "authoritative_context"}
            for goal in v2_contract.goals
            for constraint in goal.explicit_constraints
        ),
    }


def semantic_v2_equivalence_score(
    contract: GoalContractV2,
    expected: GoalContractV2,
) -> float:
    """Compare semantic state fields while ignoring wording and provenance."""

    validate_goal_contract_v2(contract)
    validate_goal_contract_v2(expected)
    if len(contract.goals) != len(expected.goals):
        return 0.0
    total = 0
    matched = 0
    actual_ids = {goal.goal_id: index for index, goal in enumerate(contract.goals)}
    wanted_ids = {goal.goal_id: index for index, goal in enumerate(expected.goals)}
    for actual, wanted in zip(contract.goals, expected.goals):
        fields = (
            "intent_family", "semantic_target", "required_application",
            "required_surface", "required_account",
            "side_effect_class", "conditional_mode",
        )
        for field in fields:
            total += 1
            matched += _normal(getattr(actual, field)) == _normal(
                getattr(wanted, field)
            )
        total += 1
        matched += tuple(
            (item.priority, item.fallback)
            for item in actual.branches
        ) == tuple(
            (item.priority, item.fallback)
            for item in wanted.branches
        )
        total += 1
        matched += tuple(
            (_normal(item.kind), item.source)
            for item in actual.explicit_constraints
        ) == tuple(
            (_normal(item.kind), item.source)
            for item in wanted.explicit_constraints
        )
        total += 1
        matched += (
            actual_ids.get(actual.depends_on, -1) if actual.depends_on else -1
        ) == (
            wanted_ids.get(wanted.depends_on, -1) if wanted.depends_on else -1
        )
    return round(matched / total, 6) if total else 0.0


__all__ = [
    "ConditionalBranchV2", "GOAL_CONTRACT_V2_SCHEMA_VERSION",
    "GoalContractV2", "GoalContractV2ValidationError", "SemanticConstraintV2",
    "SemanticGoalV2", "compare_v1_v2_contracts", "current_goal_contract_v2",
    "goal_contract_v2_evaluation_scope", "goal_contract_v2_from_model_proposal",
    "goal_contract_v2_output_schema", "propose_goal_contract_v2",
    "semantic_mission_from_goal_contract_v2", "semantic_v2_equivalence_score",
    "validate_goal_contract_v2",
]
