"""Closed V2 planning with one same-selected-model replacement, no V1 fallback."""
from __future__ import annotations

import copy
import json
import secrets
import time

from osia.goal_contract_v2 import (
    GoalContractV2ValidationError, goal_contract_v2_from_model_proposal,
    goal_contract_v2_output_schema,
)
from osia.semantic_constraint_authority_v2 import CONSTRAINT_KINDS, validate_execution_contract_v2
from osia.semantic_completion_v2 import (
    COMPLETION_OBLIGATION_RULES, completion_modes_for_family,
    review_completion_contract, review_fingerprint,
)


REPAIRABLE_ERRORS = frozenset({
    "state_changing_goal_marked_read_only", "conditional_effect_class_mismatch",
    "conditional_fallback_invalid", "conditional_fallback_priority_conflict",
    "invalid_branch_priority", "incomplete_structured_branch_predicate",
    "unsupported_constraint_kind",
    "completion_obligation_mismatch", "postcondition_strength_mismatch", "root_completion_obligation_uncovered",
    "event_completion_weakened_to_state", "event_effect_class_mismatch",
    "account_scope_mismatch",
    "required_method_scope_mismatch",
    "invalid_goal_dependency", "root_goal_has_dependency",
    "semantic_target_mismatch",
})


class ContractGenerationError(GoalContractV2ValidationError):
    def __init__(self, errors, generation):
        super().__init__(errors)
        self.generation = generation


def execution_contract_schema(*, root_objective=None, authoritative_context=None):
    schema = copy.deepcopy(goal_contract_v2_output_schema())
    schema["properties"]["root_objective"] = {"type": "string"}
    if root_objective is not None:
        schema["properties"]["root_objective"]["enum"] = [root_objective]
    schema["required"].append("root_objective")
    goal = schema["properties"]["goals"]["items"]
    context = authoritative_context or {}
    for field in ("required_application", "required_surface", "required_account"):
        if context.get(field):
            goal["properties"][field]["enum"] = [str(context[field])]
    constraint = goal["properties"]["explicit_constraints"]["items"]
    constraint["properties"]["kind"]["enum"] = sorted(CONSTRAINT_KINDS)
    constraint["properties"].update({
        "scope_goal_id": {"type": "string"},
        "operator": {"type": "string", "enum": ["", "required_application", "required_surface", "required_account", "method", "conditional_mode", "observable_postcondition"]},
        "operand": {"type": "string"},
    })
    constraint["required"] += ["scope_goal_id", "operator", "operand"]
    branch = goal["properties"]["branches"]["items"]
    branch["properties"]["effect_required"] = {"type": "boolean"}
    branch["required"].append("effect_required")
    for name in ("requires_available", "requires_unavailable"):
        branch["properties"][name] = {"type": "array", "items": {"type": "string"}, "maxItems": 8}
        branch["required"].append(name)
    # These combinations are already required by the host validator. Closing
    # them at generation also prevents a family repair retaining an old effect.
    from osia.semantic_completion_v2 import FAMILY_PROPERTIES
    variants = []
    for family in FAMILY_PROPERTIES:
        variant = copy.deepcopy(goal)
        variant["properties"]["intent_family"]["enum"] = [family]
        if family != "reach_surface" and context.get("semantic_targets"):
            variant["properties"]["semantic_target"]["enum"] = [str(value) for value in context["semantic_targets"]]
        effect = (["read_only"] if family == "observe_state" else ["destructive"] if family == "delete_target"
            else ["external_mutation"] if family in {"create_target", "send_message", "conditional_outcome"}
            else ["reversible_local"] if family in {"reach_surface", "open_target_details", "select_target"}
            else [value for value in variant["properties"]["side_effect_class"]["enum"] if value != "read_only"])
        variant["properties"]["side_effect_class"]["enum"] = effect
        variant["properties"]["completion_mode"]["enum"] = list(completion_modes_for_family(family))
        variant["properties"]["conditional_mode"]["enum"] = ["exactly_one_observed_branch"] if family == "conditional_outcome" else [""]
        if family == "conditional_outcome":
            variant["properties"]["branches"]["minItems"] = 2
        else:
            variant["properties"]["branches"]["maxItems"] = 0
        variants.append(variant)
    goal["anyOf"] = variants
    return schema


_RULES = """Return a complete semantic GoalContractV2 for the EXACT objective.
required_account stays empty unless the user explicitly requires an account or
the authoritative context supplies one. An application name or possessive is
not an account requirement. Preserve genuine account restrictions exactly.
Keep coarse desired states, never click/type/search/focus/scroll micro-goals.
semantic_target is the exact entity identity, not a description of its details.
Use the authoritative context's semantic_targets when provided. Keep navigation,
details and external conditional outcomes separate when each is explicitly requested.
Every state-changing local goal uses reversible_local. A conditional outcome uses
external_mutation. read_only is only for observing, never changing a state.
Preserve the complete requested RESULT, not its enabling precondition. A visible
target does not mean its details are open; present does not mean selected; an
available action does not mean running/installation/creation/sending occurred.
""" + COMPLETION_OBLIGATION_RULES + """
select_target requires target selected, create_target requires a
new target created, send_message requires message sent, delete_target requires
target deleted. Creation/sending use external_mutation; deletion uses destructive.
Keep observable_postcondition at least as strong as the intent family's result.
For observe_state, an observation such as locating/seeing the target can itself
be the required result; it is never a substitute for a later requested opening.
Do not turn “without modification” into invented METHOD_FORBIDDEN modalities.
Keep the no-change excerpt as a completion constraint if explicit, with a
postcondition describing observation without modifying the target; read_only
also preserves that result's effect class. Search/browser/visual can observe.

Explicit constraints have CLOSED bindings, classified during planning, not by
runtime prose matching. Keep value as the exact verbatim constraint excerpt from
the original objective, source=user_objective, and reference an exact goal_id in
scope_goal_id (a later goal is allowed). Do not invent additional user constraints.
Bind a required method to the goal responsible for its actual requested purpose.
If locating and opening the same target are separate goals, search required for
locating belongs to the locate goal, not a redundant second search at opening.
Preserve an explicitly requested later/separate use. Dependencies preserve the
fulfilled prerequisite; never schedule unnecessary repetition across goal IDs.
Only restrictions on scope, methods, branch choice or completion are constraints.
Delegation of method choice and general requests for useful intermediate steps
are advisory execution guidance, already covered by active-goal relevance. Keep
that guidance in root_objective; do not invent an opaque restriction for it.
This does not exempt an actual required or forbidden method: an unsupported
required method must still be represented as UNSUPPORTED_OPAQUE_CONSTRAINT.
Use:
SCOPE_CONSTRAINT: operator=required_application|required_surface|required_account;
operand must equal that exact field on the referenced goal. Global scope uses *.
METHOD_REQUIRED: operator=method, operand=search|browser|desktop_visual; scope is
one exact goal. Preparatory work is allowed; the method must have been used before
target selection and completion. Never make the method a separate goal.
METHOD_FORBIDDEN: same method operands, with a goal or * for the whole objective.
BRANCH_PREDICATE: operator=conditional_mode, operand=exactly_one_observed_branch,
scope is the conditional goal. It constrains branch dispatch, not preparation.
COMPLETION_CONSTRAINT: operator=observable_postcondition, operand copies that exact
field of the referenced goal; it applies at completion.
DUPLICATE_OF_STRUCTURED_GOAL: the exact rule is already represented by a referenced
scope field, observable_postcondition or conditional_mode. Copy the field name to
operator and its exact value to operand. Retain the user's excerpt; don't drop it.
An exactly-one available-branch rule belongs to conditional_mode and branches;
represent its repeated explicit constraint as DUPLICATE_OF_STRUCTURED_GOAL.
If user intent cannot be fully represented by these rules, use
UNSUPPORTED_OPAQUE_CONSTRAINT, operator and operand empty. Never guess a binding.

ConditionalBranchV2 is the sole branch authority. Each branch requires_available
contains exactly its own branch_id when effect_required=true. requires_unavailable contains every higher
priority branch_id. Priorities are distinct, lower numbers first. Exactly one
fallback is last. Thus fallback requires BOTH its own availability and absence of
all higher priority choices. Keep predicate descriptions distinct and faithful to
these structured conditions, and desired_effect faithful to the requested effect.
For a guarded mutation with no requested alternative action, the last fallback
has effect_required=false, requires_available=[], requires_unavailable containing
all higher-priority branch IDs, and desired_effect="no_effect_required". It means
the condition is grounded false and no mutation is required. Never invent another
action for that alternative. Ordinary mutating branches have effect_required=true.
Do not add side effects, omit user constraints or change scope to obtain validity.
Echo root_objective exactly. Return only the schema's complete JSON object.
"""


def _dependency_order(goals):
    """Stable topological order, only for an already valid named DAG."""
    ids = [g.get("goal_id") for g in goals]
    if not all(isinstance(value,str) and value for value in ids) or len(set(ids)) != len(ids):
        return None
    if any(g.get("depends_on") and g["depends_on"] not in ids for g in goals):
        return None
    ordered, remaining = [], list(goals)
    while remaining:
        ready = next((g for g in remaining if not g.get("depends_on") or g["depends_on"] in ordered), None)
        if ready is None:
            return None
        ordered.append(ready["goal_id"])
        remaining.remove(ready)
    return ordered


def repair_preservation_errors(previous, replacement, errors, *, completion_review=None):
    """Conservative identity comparison, never merges or fixes proposed fields."""
    failures = []
    if previous.get("root_objective") != replacement.get("root_objective"):
        failures.append("repair_changed_root_objective")
    before, after = previous.get("goals") or [], replacement.get("goals") or []
    if set(errors).intersection({"invalid_goal_dependency", "root_goal_has_dependency"}):
        order = _dependency_order(before)
        if order and [g.get("goal_id") for g in after] == order:
            before = sorted(before,key=lambda g:order.index(g["goal_id"]))
    if [g.get("goal_id") for g in before] != [g.get("goal_id") for g in after]:
        return tuple(failures + ["repair_changed_goal_identity"])
    immutable = ("intent_family", "semantic_target", "required_application", "required_surface",
                 "required_account", "desired_state", "observable_postcondition", "depends_on", "conditional_mode")
    method_index = 0
    for old, new in zip(before, after):
        reviewed = next((g for g in (completion_review or {}).get("goals", ()) if g.get("goal_id") == old.get("goal_id")), None)
        strengthening = bool(reviewed and set(errors) & {
            "completion_obligation_mismatch", "postcondition_strength_mismatch", "root_completion_obligation_uncovered"}
            and new.get("intent_family") == reviewed["required_intent_family"]
            and new.get("completion_mode") == reviewed["required_completion_mode"])
        immutable_now = tuple(k for k in immutable if not strengthening or k not in {"intent_family", "desired_state", "observable_postcondition"})
        if ("semantic_target_mismatch" in errors and reviewed
            and new.get("semantic_target") == reviewed.get("required_semantic_target")):
            immutable_now = tuple(k for k in immutable_now if k != "semantic_target")
        reviewed_account = (reviewed or {}).get("account_binding", {})
        if ("account_scope_mismatch" in errors and reviewed_account
            and new.get("required_account", "") == reviewed_account.get("required_account")):
            immutable_now = tuple(k for k in immutable_now if k != "required_account")
        if any(old.get(key) != new.get(key) for key in immutable_now):
            failures.append("repair_changed_semantic_intent")
        if old.get("completion_mode") != new.get("completion_mode") and not (strengthening or
            "event_completion_weakened_to_state" in errors and new.get("completion_mode") == "effect_event"):
            failures.append("repair_weakened_completion_mode")
        if old.get("side_effect_class") != new.get("side_effect_class"):
            reviewed_class = ("read_only" if new.get("intent_family") == "observe_state" else "reversible_local"
                if new.get("intent_family") in {"reach_surface", "open_target_details", "select_target"} else "destructive"
                if new.get("intent_family") == "delete_target" else "external_mutation")
            root_effect_restored = strengthening and new.get("side_effect_class") == reviewed_class
            expected = ("destructive" if old.get("intent_family") == "delete_target" else "external_mutation"
                        if old.get("conditional_mode") or old.get("intent_family") in {"create_target", "send_message"} else "reversible_local")
            if not root_effect_restored and not (set(errors) & {"state_changing_goal_marked_read_only", "conditional_effect_class_mismatch", "event_effect_class_mismatch"}
                    and old.get("side_effect_class") in {"read_only", "reversible_local"}
                    and new.get("side_effect_class") == expected):
                failures.append("repair_added_side_effects")
        oc, nc = old.get("explicit_constraints") or [], new.get("explicit_constraints") or []
        if len(oc) != len(nc):
            failures.append("repair_dropped_or_added_constraint")
        else:
            for a, b in zip(oc, nc):
                scope_update = False
                if a.get("kind") == "METHOD_REQUIRED":
                    scopes = (completion_review or {}).get("method_scopes", ())
                    scope_update = ("required_method_scope_mismatch" in errors and method_index < len(scopes)
                        and b.get("scope_goal_id") == scopes[method_index])
                    method_index += 1
                semantic_operand_update = (strengthening and a.get("operator") == "observable_postcondition"
                    and a.get("kind") in {"COMPLETION_CONSTRAINT", "DUPLICATE_OF_STRUCTURED_GOAL"}
                    and a.get("operand") == old.get("observable_postcondition") and b.get("operand") == new.get("observable_postcondition"))
                if any(a.get(key) != b.get(key) for key in ("value", "source", "scope_goal_id", "operator", "operand")
                       if not (key == "operand" and semantic_operand_update or key == "scope_goal_id" and scope_update)):
                    failures.append("repair_changed_constraint")
                if a.get("kind") != b.get("kind") and not (
                    "unsupported_constraint_kind" in errors and a.get("kind") not in CONSTRAINT_KINDS
                ):
                    failures.append("repair_changed_constraint")
        ob, nb = old.get("branches") or [], new.get("branches") or []
        if [b.get("branch_id") for b in ob] != [b.get("branch_id") for b in nb]:
            failures.append("repair_added_or_dropped_branch")
            continue
        for index, (a, b) in enumerate(zip(ob, nb)):
            if a.get("effect_required", True) != b.get("effect_required", True):
                failures.append("repair_changed_branch_effect_requirement")
            if any(a.get(key) != b.get(key) for key in ("predicate", "desired_effect")):
                failures.append("repair_changed_branch_semantics")
            if a.get("priority") != b.get("priority") and "invalid_branch_priority" not in errors:
                failures.append("repair_changed_branch_priority")
            if a.get("fallback") != b.get("fallback") and not (
                set(errors) & {"conditional_fallback_invalid", "conditional_fallback_priority_conflict"}
                and b.get("fallback") is (index == len(nb) - 1)
            ):
                failures.append("repair_changed_branch_fallback")
            for key in ("requires_available", "requires_unavailable"):
                if a.get(key, []) != b.get(key, []) and not (
                    "incomplete_structured_branch_predicate" in errors
                    and set(a.get(key) or []).issubset(b.get(key) or [])
                ):
                    failures.append("repair_weakened_branch_predicate")
        if "invalid_branch_priority" in errors and any(
            nb[index].get("priority", -1) >= nb[index + 1].get("priority", -1)
            for index in range(len(nb) - 1)
        ):
            failures.append("repair_changed_branch_order")
    return tuple(dict.fromkeys(failures))


def _parse_and_validate(raw, objective, binding, context, provenance):
    if not isinstance(raw, dict) or raw.get("root_objective") != objective:
        raise GoalContractV2ValidationError(("changed_root_objective",))
    for goal in raw.get("goals") or []:
        for branch in goal.get("branches") or []:
            if any(not isinstance(branch.get(key), list) for key in ("requires_available", "requires_unavailable")):
                raise GoalContractV2ValidationError(("invalid_branch_predicate_shape",))
    contract = goal_contract_v2_from_model_proposal(
        objective, raw, execution_binding=binding, compiler_provenance=provenance,
        authoritative_context=context,
    )
    return validate_execution_contract_v2(contract, authoritative_context=context)


def _closed_shape(raw):
    """Reject extra authority fields or coercible malformed JSON at admission."""
    schema = execution_contract_schema()
    def check(value, node):
        kind = node.get("type")
        if kind == "object":
            required = set(node["required"])
            # Additive legacy compatibility: absent discriminator means the
            # existing mutating branch, never a no-effect repair or guess.
            if isinstance(value, dict) and "effect_required" in required and "effect_required" not in value:
                required.remove("effect_required")
            if not isinstance(value, dict) or set(value) != required:
                return False
            return all(check(value[key], node["properties"][key]) for key in value)
        if kind == "array":
            return isinstance(value, list) and node.get("minItems", 0) <= len(value) <= node.get("maxItems", 100) and all(check(item, node["items"]) for item in value)
        if kind == "string":
            # Unknown constraint kinds get the deterministic unsupported-kind
            # path, rather than a silent projection onto an allowed enum.
            enum = node.get("enum")
            return (isinstance(value, str) and node.get("minLength", 0) <= len(value) <= node.get("maxLength", 32000)
                    and (not enum or enum == sorted(CONSTRAINT_KINDS) or value in enum))
        if kind == "integer":
            return type(value) is int and node.get("minimum", -100) <= value <= node.get("maximum", 100)
        return type(value) is bool if kind == "boolean" else False
    if not check(raw, schema):
        raise GoalContractV2ValidationError(("invalid_closed_contract_shape",))


def propose_execution_contract_v2(provider, *, root_objective, model, execution_binding,
                                  authoritative_context=None, shared_turn=False, cancelled=None):
    """At most two planning calls to the exact same selected model."""
    context = dict(authoritative_context or {})
    generation = {"first_pass_valid": False, "repair_count": 0, "repaired": False,
                  "valid": False, "attempts": []}
    if execution_binding.get("model_id") != model:
        raise ContractGenerationError(("compiler_execution_route_mismatch",), generation)
    previous, errors, previous_review = None, (), None
    conversation = execution_binding["conversation_id"] if shared_turn else "v2-contract-" + secrets.token_hex(10)
    started = time.monotonic()
    try:
        for index in range(2):
            if callable(cancelled) and cancelled():
                raise ContractGenerationError(("turn_cancelled",), generation)
            prompt = _RULES + "\nEXACT USER OBJECTIVE:\n" + root_objective + "\nAUTHORITATIVE CONTEXT:\n" + json.dumps(context)
            if index:
                generation["repair_count"] = 1
                prompt += ("\nYour previous full proposal was rejected. Return one COMPLETE REPLACEMENT; "
                           "preserve all goal IDs, targets, scope, desired states, constraint excerpts and branch effects. "
                           "Correct only these deterministic errors. Do not delete difficult constraints.\nPREVIOUS PROPOSAL:\n"
                           + json.dumps(previous, ensure_ascii=False) + "\nVALIDATION ERRORS:\n" + json.dumps(errors))
                if set(errors).intersection({"invalid_goal_dependency", "root_goal_has_dependency"}):
                    prompt += ("\nThe named dependency graph is valid but was serialized out of order. "
                        "Reorder the EXISTING complete goal objects to this order, changing NO goal fields or dependency edges: "
                        + json.dumps(_dependency_order(previous["goals"])))
                if previous_review:
                    prompt += ("\nINDEPENDENT COMPLETION REVIEW:\n" + json.dumps(previous_review) +
                               "\nCorrect only the rejected completion fields to these required root obligations. "
                               "Remove an unnecessary event requirement if the original request only required the exact state; "
                               "never weaken a required user result/event. The full replacement will be reviewed again.")
                    if "account_scope_mismatch" in errors:
                        prompt += ("\nThe independent account_binding is the permitted correction for required_account. "
                                   "Remove an invented account when that binding is unspecified; preserve all real account restrictions and all other fields.")
                    if "required_method_scope_mismatch" in errors:
                        prompt += ("\nFor METHOD_REQUIRED, correct only scope_goal_id to the independent method_scopes "
                                   "in original constraint order. Keep each constraint in its current containing goal array; "
                                   "storage location need not equal execution scope. Do not change its kind, excerpt, source, operator or operand.")
                    if "semantic_target_mismatch" in errors:
                        prompt += ("\nCorrect semantic_target only to the independent required_semantic_target for that goal. "
                                   "Keep its goal ID, scope, constraints, dependency and branch effects unchanged.")
            result = provider.complete(conversation_id=conversation, model=model,
                                       messages=[{"role": "user", "content": prompt}],
                                       output_schema=execution_contract_schema(root_objective=root_objective, authoritative_context=context), planning_only=True, timeout=180,
                                       **(_shared_turn_arguments(execution_binding) if shared_turn else {}))
            if callable(cancelled) and cancelled():
                raise ContractGenerationError(("turn_cancelled",), generation)
            provenance = {"compiler": "same_active_model_closed_contract", "provider_id": str(execution_binding.get("provider_id", "")),
                          "model_id": model, "provider_turn_id": str(getattr(result, "turn_id", "")),
                          "provider_status": str(getattr(result, "status", "")), "repair_count": str(index)}
            if (getattr(result, "status", "") != "completed" or getattr(result, "model_rerouted", False)
                or getattr(result, "effective_model_id", model) not in {"", model}):
                raise ContractGenerationError(("compiler_provider_or_model_failure",), generation)
            try:
                raw = json.loads(result.text)
            except (TypeError, ValueError):
                raise ContractGenerationError(("invalid_model_json",), generation)
            attempt = {"index": index + 1, "provider_turn_id": provenance["provider_turn_id"], "proposal": raw, "errors": []}
            generation["attempts"].append(attempt)
            try:
                _closed_shape(raw)
                if index:
                    drift = repair_preservation_errors(previous, raw, errors, completion_review=previous_review)
                    if drift:
                        raise GoalContractV2ValidationError(drift)
                contract = _parse_and_validate(raw, root_objective, execution_binding, context, provenance)
                review, review_errors, review_turn = review_completion_contract(provider, raw,
                    objective=root_objective, model=model, conversation_id=conversation,
                    call_arguments=_shared_turn_arguments(execution_binding) if shared_turn else {}, authoritative_context=context)
                attempt["completion_review"] = {"response": review, "provider_turn_id": review_turn, "errors": list(review_errors)}
                if callable(cancelled) and cancelled():
                    raise ContractGenerationError(("turn_cancelled",), generation)
                if review_errors:
                    previous_review = review
                    raise GoalContractV2ValidationError(review_errors)
                provenance.update(completion_review_ref=review_fingerprint(raw, review, execution_binding),
                                  completion_review_turn_id=review_turn)
                contract = _parse_and_validate(raw, root_objective, execution_binding, context, provenance)
            except GoalContractV2ValidationError as exc:
                attempt["errors"] = list(exc.errors)
                errors = exc.errors
                repair_errors = set(errors)
                # A completion constraint bound to a weak postcondition is the
                # same repairable loss. Excerpts/counts/bindings still cannot be
                # dropped; preservation and the replacement review enforce it.
                if "postcondition_strength_mismatch" in repair_errors:
                    repair_errors.discard("completion_review_constraints_preserved_failed")
                if "account_scope_mismatch" in repair_errors:
                    repair_errors.discard("completion_review_scope_preserved_failed")
                if "required_method_scope_mismatch" in repair_errors:
                    repair_errors.discard("completion_review_constraints_preserved_failed")
                if "semantic_target_mismatch" in repair_errors:
                    repair_errors.discard("completion_review_target_preserved_failed")
                repairable = bool(errors) and repair_errors.issubset(REPAIRABLE_ERRORS)
                if repair_errors.intersection({"invalid_goal_dependency", "root_goal_has_dependency"}):
                    repairable = repairable and _dependency_order(raw.get("goals", [])) is not None
                # An opaque kind can only be repaired when an existing closed
                # operator/operand already states the intent; never guess prose.
                if "unsupported_constraint_kind" in errors:
                    repairable = repairable and all(c.get("operator") and c.get("operand") and c.get("scope_goal_id")
                                                   for g in raw.get("goals", []) for c in g.get("explicit_constraints", []))
                if index or not repairable:
                    raise ContractGenerationError(errors, generation) from exc
                previous = raw
                continue
            generation.update(first_pass_valid=index == 0, repaired=index == 1, valid=True,
                              seconds=time.monotonic() - started)
            return contract, {**provenance, "generation": generation}
    finally:
        generation["seconds"] = time.monotonic() - started
        release = getattr(provider, "release_ephemeral_conversation", None)
        if callable(release) and not shared_turn:
            release(conversation)


def _shared_turn_arguments(binding):
    from osia.semantic_v2_model import selected_reasoning_effort
    return {"osia_turn_id": binding["turn_id"], "client_request_id": binding["request_id"],
            "effort": selected_reasoning_effort(binding)}
