"""Closed, phase-applicable constraint authority for V2 evaluation admission.

This does not parse user/provider prose. The planning model proposes a closed
binding; the host checks its exact operands and structured goal references.
Legacy V2→V1 compilation remains readable but opaque constraints cannot enter
this authority. No mutation or completion is authorized by a model boolean.
"""
from __future__ import annotations

from osia.goal_contract_v2 import GoalContractV2ValidationError, validate_goal_contract_v2
from osia.semantic_completion_v2 import FAMILY_PROPERTIES

CONSTRAINT_KINDS = frozenset({
    "SCOPE_CONSTRAINT", "METHOD_REQUIRED", "METHOD_FORBIDDEN", "BRANCH_PREDICATE",
    "COMPLETION_CONSTRAINT", "DUPLICATE_OF_STRUCTURED_GOAL", "UNSUPPORTED_OPAQUE_CONSTRAINT",
})
METHODS = frozenset({"search", "browser", "desktop_visual"})
SCOPE_FIELDS = frozenset({"required_application", "required_surface", "required_account"})


def closed_constraint_errors(contract, *, authoritative_context=None):
    errors = []
    goals = {goal.goal_id: goal for goal in contract.goals}
    context = dict(authoritative_context or {})
    known_targets = {str(item).casefold() for item in context.get("semantic_targets", ())}
    for goal in contract.goals:
        if goal.intent_family not in FAMILY_PROPERTIES:
            errors.append("unsupported_semantic_goal_family")
        if goal.intent_family == "conditional_outcome" and not goal.conditional_mode:
            errors.append("conditional_mode_missing")
        if not goal.conditional_mode and goal.intent_family in {"reach_surface", "open_target_details", "select_target"} and goal.side_effect_class != "reversible_local":
            errors.append("local_effect_class_mismatch")
        if known_targets and goal.intent_family != "reach_surface" and goal.semantic_target.casefold() not in known_targets:
            errors.append("authoritative_target_conflict")
        if goal.conditional_mode:
            if goal.side_effect_class != "external_mutation":
                errors.append("conditional_effect_class_mismatch")
            branches = sorted(goal.branches, key=lambda item: item.priority)
            if not branches or not branches[-1].fallback or any(item.fallback for item in branches[:-1]):
                errors.append("conditional_fallback_priority_conflict")
            if len({item.predicate for item in branches}) != len(branches):
                errors.append("duplicate_branch_predicate")
            for index, branch in enumerate(branches):
                higher = {item.branch_id for item in branches[:index]}
                expected_positive = (branch.branch_id,) if branch.effect_required else ()
                if (branch.requires_available != expected_positive
                    or set(branch.requires_unavailable) != higher
                    or len(branch.requires_unavailable) != len(higher)):
                    errors.append("incomplete_structured_branch_predicate")
                if not branch.effect_required and (
                    not higher or not branch.fallback or index != len(branches) - 1
                    or branch.desired_effect != "no_effect_required"
                    or any(not prior.effect_required for prior in branches[:index])
                ):
                    errors.append("invalid_no_effect_alternative")
                if branch.effect_required and branch.desired_effect == "no_effect_required":
                    errors.append("mutation_branch_claims_no_effect")
        for constraint in goal.explicit_constraints:
            if constraint.kind not in CONSTRAINT_KINDS:
                errors.append("unsupported_constraint_kind")
                continue
            if constraint.kind == "UNSUPPORTED_OPAQUE_CONSTRAINT":
                errors.append("unsupported_opaque_constraint")
                continue
            if constraint.source == "user_objective" and constraint.value not in contract.root_objective:
                errors.append("constraint_source_not_bound")
            if constraint.source == "authoritative_context" and constraint.value not in context.get("constraint_sources", ()):
                # Scope fields themselves are host-owned authoritative bindings.
                if constraint.operator not in SCOPE_FIELDS or constraint.operand != context.get(constraint.operator):
                    errors.append("constraint_source_not_bound")
            target = goals.get(constraint.scope_goal_id)
            global_scope = constraint.scope_goal_id == "*"
            if not target and not (global_scope and constraint.kind in {"METHOD_FORBIDDEN", "SCOPE_CONSTRAINT"}):
                errors.append("constraint_goal_reference_invalid")
                continue
            kind, operator, operand = constraint.kind, constraint.operator, constraint.operand
            targets = tuple(goals.values()) if global_scope else (target,)
            if kind in {"METHOD_REQUIRED", "METHOD_FORBIDDEN"}:
                if operator != "method" or operand not in METHODS:
                    errors.append("unsupported_constraint_operand")
            elif kind == "SCOPE_CONSTRAINT":
                if operator not in SCOPE_FIELDS or not operand or any(getattr(item, operator, None) != operand for item in targets):
                    errors.append("constraint_scope_conflict")
            elif kind == "BRANCH_PREDICATE":
                if operator != "conditional_mode" or operand != "exactly_one_observed_branch" or target.conditional_mode != operand:
                    errors.append("constraint_branch_conflict")
            elif kind == "COMPLETION_CONSTRAINT":
                if operator != "observable_postcondition" or target.observable_postcondition != operand:
                    errors.append("constraint_completion_conflict")
            elif kind == "DUPLICATE_OF_STRUCTURED_GOAL":
                if operator not in SCOPE_FIELDS | {"conditional_mode", "observable_postcondition"} or not operand or getattr(target, operator, None) != operand:
                    errors.append("constraint_duplicate_conflict")
                elif operator == "conditional_mode" and operand != "exactly_one_observed_branch":
                    errors.append("constraint_duplicate_conflict")
    constraints = [item for goal in contract.goals for item in goal.explicit_constraints]
    for required in constraints:
        if required.kind == "METHOD_REQUIRED" and any(
            forbidden.kind == "METHOD_FORBIDDEN" and forbidden.operand == required.operand
            and forbidden.scope_goal_id in {"*", required.scope_goal_id}
            for forbidden in constraints
        ):
            errors.append("contradictory_method_constraint")
    return tuple(dict.fromkeys(errors))


def validate_execution_contract_v2(contract, *, authoritative_context=None):
    validate_goal_contract_v2(contract, authoritative_context=authoritative_context)
    errors = closed_constraint_errors(contract, authoritative_context=authoritative_context)
    if errors:
        raise GoalContractV2ValidationError(errors)
    return contract


class ConstraintAuthorityV2:
    """Small goal-local method-use set; branch/evidence truth stays in the loop.

    method tags and dispatch notifications are trusted adapter data, never
    deserialized from a method proposal or inferred from a caption.
    """
    def __init__(self, contract, *, authoritative_context=None):
        validate_execution_contract_v2(contract, authoritative_context=authoritative_context)
        self.contract = contract
        self.used_methods: set[tuple[str, str]] = set()

    def method_rejection(self, goal_id, method_tags, phase):
        tags = frozenset(method_tags)
        for goal in self.contract.goals:
            for constraint in goal.explicit_constraints:
                if constraint.scope_goal_id not in {goal_id, "*"}:
                    continue
                if constraint.kind == "METHOD_FORBIDDEN" and constraint.operand in tags:
                    return "forbidden_method"
                if (constraint.kind == "METHOD_REQUIRED" and phase in {"target_selection", "branch_effect"}
                    and constraint.operand not in tags
                    and (goal_id, constraint.operand) not in self.used_methods):
                    return "required_method_not_used"
        return ""

    def record_observed_method_use(self, goal_id, method_tags):
        # The adapter calls only after actual dispatch and a trusted local state
        # witness. This is method-use bookkeeping, not ActionTruth verification.
        for tag in frozenset(method_tags) & METHODS:
            self.used_methods.add((goal_id, tag))

    def completion_allowed(self, goal_id):
        return all(
            constraint.kind != "METHOD_REQUIRED"
            or constraint.scope_goal_id != goal_id
            or (goal_id, constraint.operand) in self.used_methods
            for goal in self.contract.goals for constraint in goal.explicit_constraints
        )
