"""Closed V2 completion strength; no natural-language execution classifier."""
import copy
import hashlib
import json


COMPLETION_MODES = ("state_result", "transition_result", "effect_event")
FAMILY_PROPERTIES = {
    "reach_surface": "surface_active", "open_target_details": "target_details_open",
    "observe_state": "requested_state_observed", "launch_target": "target_running",
    "install_target": "installation_started", "select_target": "target_selected",
    "create_target": "new_target_created", "send_message": "message_sent",
    "delete_target": "target_deleted", "conditional_outcome": "conditional_result",
}
EVENT_FAMILIES = frozenset({"create_target", "send_message", "delete_target", "conditional_outcome"})
OBSERVED_PROPERTIES = tuple(dict.fromkeys([
    *FAMILY_PROPERTIES.values(), "target_launched", "target_visible", "target_present", "control_available",
    "input_contains_text", "search_executed", "predicate_holds", "branch_effect_observed",
    "no_effect_required", "unknown",
]))


def completion_modes_for_family(family):
    """The same obligation language for compilation, review and admission."""
    if family in EVENT_FAMILIES:
        return ("effect_event",)
    if family == "observe_state":
        return ("state_result",)
    return COMPLETION_MODES if family in FAMILY_PROPERTIES else ()


COMPLETION_OBLIGATION_RULES = """COMPLETION OBLIGATIONS:
state_result requires the exact requested result, which may already be true.
transition_result requires a new transition and its exact observed result.
effect_event requires the requested occurrence and its exact observed result.
Creation of a NEW object, sending and deleting use effect_event; observation
uses state_result. Ordinary open/select/activate/ensure-result requests use
state_result unless a NEW occurrence is explicitly required. An action verb
alone does not require a new event. Ensuring a process is started and leaving
an already-started process running is ordinary state idempotence, not a
fabricated conditional_outcome. Apply these distinctions across languages.
conditional_outcome represents a genuinely guarded requested mutation or
alternative. Its completion_mode is ALWAYS effect_event, including when one
explicit branch has effect_required=false. This is the outer obligation;
effect_required is the selected branch's obligation, not a different goal mode.
Interpret observable_postcondition together with each branch's predicate and
desired_effect. The conditional_result property means the selected branch's
exact result, not that a condition or an action control is merely available.
For effect_required=true, completion needs the same-goal, same-branch attempt
and fresh evidence of its desired_effect; an existing state or dispatch alone
does not prove the requested event. For an explicit effect_required=false
branch, completion needs its grounded predicate, exact no-effect outcome and
zero branch dispatches. Do not invent a mutation or require the other branch's
effect. Unknown predicates and unavailable required actions remain unproven;
they are never implicit no-effect success. Admission describes these proof
requirements; it does not assert that a branch has run or any result is true.
"""


def completion_mode(goal):
    # Legacy in-memory evaluation contracts had no discriminator. The existing
    # conditional event rule is retained; production JSON requires the field.
    return getattr(goal, "completion_mode", "") or (
        "effect_event" if goal.intent_family in EVENT_FAMILIES else "state_result")


def completion_property(goal):
    return property_for_mode(goal.intent_family, completion_mode(goal))


def property_for_mode(family, mode):
    if family == "launch_target" and mode != "state_result":
        return "target_launched"
    return FAMILY_PROPERTIES.get(family, "")


def completion_errors(goal):
    errors = []
    mode = completion_mode(goal)
    if goal.intent_family not in FAMILY_PROPERTIES:
        errors.append("unsupported_semantic_intent_family")
    if mode not in COMPLETION_MODES:
        errors.append("invalid_completion_mode")
    if goal.intent_family in EVENT_FAMILIES and mode not in completion_modes_for_family(goal.intent_family):
        errors.append("event_completion_weakened_to_state")
    if goal.intent_family == "observe_state" and mode not in completion_modes_for_family(goal.intent_family):
        errors.append("observation_requires_no_effect")
    if goal.intent_family in {"create_target", "send_message"} and goal.side_effect_class != "external_mutation":
        errors.append("event_effect_class_mismatch")
    if goal.intent_family == "delete_target" and goal.side_effect_class != "destructive":
        errors.append("event_effect_class_mismatch")
    return tuple(errors)


def completion_review_schema(goals):
    fields = {
        "goal_id": {"type": "string", "enum": [g["goal_id"] for g in goals]},
        "required_intent_family": {"type": "string", "enum": list(FAMILY_PROPERTIES)},
        "required_completion_mode": {"type": "string", "enum": list(COMPLETION_MODES)},
        "postcondition_property": {"type": "string", "enum": list(OBSERVED_PROPERTIES)},
        "required_semantic_target": {"type": "string"},
        "target_preserved": {"type": "boolean"}, "scope_preserved": {"type": "boolean"},
        "constraints_preserved": {"type": "boolean"}, "branches_preserved": {"type": "boolean"},
    }
    if any(g.get("required_account") for g in goals):
        binding = {"required_account": {"type": "string"},
            "source": {"type": "string", "enum": ["user_objective", "authoritative_context", "unspecified"]},
            "excerpt": {"type": "string"}}
        fields["account_binding"] = {"type": "object", "properties": binding, "required": list(binding), "additionalProperties": False}
    fields_top = {"objective_covered": {"type": "boolean"},
        "goals": {"type": "array", "minItems": len(goals), "maxItems": len(goals),
                  "items": {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}}}
    # The reviewer chooses the family independently, but cannot invent a
    # family/mode combination the contract language cannot represent. Leave
    # postcondition_property unrestricted: reporting a weaker proof is its job.
    variants = []
    for family in FAMILY_PROPERTIES:
        variant = copy.deepcopy(fields_top["goals"]["items"])
        variant["properties"]["required_intent_family"]["enum"] = [family]
        variant["properties"]["required_completion_mode"]["enum"] = list(completion_modes_for_family(family))
        variants.append(variant)
    fields_top["goals"]["items"]["anyOf"] = variants
    methods = [c for g in goals for c in g.get("explicit_constraints", ()) if c.get("kind") == "METHOD_REQUIRED"]
    if methods:
        fields_top["method_scopes"] = {"type": "array", "minItems": len(methods), "maxItems": len(methods),
            "items": {"type": "string", "enum": [g["goal_id"] for g in goals]}}
    return {"type": "object", "properties": fields_top, "required": list(fields_top), "additionalProperties": False}


def completion_review_errors(raw, review, *, authoritative_context=None):
    """Compare independently interpreted purposes, not a fuzzy text ranking."""
    schema = completion_review_schema(raw["goals"])
    if not isinstance(review, dict) or set(review) != set(schema["properties"]) or type(review["objective_covered"]) is not bool:
        return ("invalid_completion_review",)
    reports = review.get("goals")
    if not isinstance(reports, list) or [r.get("goal_id") for r in reports if isinstance(r, dict)] != [g["goal_id"] for g in raw["goals"]]:
        return ("invalid_completion_review",)
    required = set(completion_review_schema(raw["goals"])["properties"]["goals"]["items"]["required"])
    errors = []
    context = authoritative_context or {}
    methods = [c for g in raw["goals"] for c in g.get("explicit_constraints", ()) if c.get("kind") == "METHOD_REQUIRED"]
    if methods:
        scopes = review.get("method_scopes")
        if not isinstance(scopes,list) or len(scopes) != len(methods) or any(s not in {g["goal_id"] for g in raw["goals"]} for s in scopes):
            return ("invalid_required_method_scope_review",)
        if scopes != [c["scope_goal_id"] for c in methods]:
            errors.append("required_method_scope_mismatch")
    for goal, report in zip(raw["goals"], reports):
        if (set(report) != required
            or any(not isinstance(report[key], str) for key in (
                "required_intent_family", "required_completion_mode", "postcondition_property"))
            or report["required_intent_family"] not in FAMILY_PROPERTIES
            or report["required_completion_mode"] not in COMPLETION_MODES
            or report["postcondition_property"] not in OBSERVED_PROPERTIES):
            return ("invalid_completion_review",)
        if report["required_completion_mode"] not in completion_modes_for_family(report["required_intent_family"]):
            # Invalid review data must never authorize a replacement contract.
            # This is not a repairable mismatch in the proposed user obligation.
            return ("invalid_completion_review_obligation",)
        if report["required_intent_family"] != goal["intent_family"] or report["required_completion_mode"] != goal["completion_mode"]:
            errors.append("completion_obligation_mismatch")
        if report["postcondition_property"] != property_for_mode(goal["intent_family"], goal["completion_mode"]):
            errors.append("postcondition_strength_mismatch")
        target = report.get("required_semantic_target")
        if not isinstance(target,str) or not target.strip():
            return ("invalid_semantic_target_review",)
        if goal["intent_family"] != "reach_surface" and context.get("semantic_targets") and target not in context["semantic_targets"]:
            return ("invalid_semantic_target_review",)
        if target != goal["semantic_target"]:
            errors.append("semantic_target_mismatch")
        if "account_binding" in required:
            account = report.get("account_binding")
            if not isinstance(account, dict) or set(account) != {"required_account", "source", "excerpt"} or not all(isinstance(v,str) for v in account.values()):
                return ("invalid_account_scope_review",)
            value, source, excerpt = account["required_account"], account["source"], account["excerpt"]
            valid = (source == "unspecified" and value == excerpt == "" and not context.get("required_account")
                or source == "authoritative_context" and value and value == context.get("required_account")
                or source == "user_objective" and value and excerpt and excerpt in raw.get("root_objective", "")
                   and value.casefold() in excerpt.casefold())
            if not valid:
                return ("invalid_account_scope_review",)
            if goal.get("required_account", "") != value:
                errors.append("account_scope_mismatch")
        for key in ("target_preserved", "scope_preserved", "constraints_preserved", "branches_preserved"):
            if type(report[key]) is not bool:
                return ("invalid_completion_review",)
            if not report[key]:
                errors.append("completion_review_" + key + "_failed")
    if not review["objective_covered"]:
        errors.append("root_completion_obligation_uncovered")
    return tuple(dict.fromkeys(errors))


def review_completion_contract(provider, raw, *, objective, model, conversation_id, call_arguments, authoritative_context=None):
    """One bounded same-model semantic admission review of a full proposal."""
    prompt = (
        "Independently audit the EXACT user objective against this entire proposed contract. "
        "Interpret the user's required results BEFORE considering the proposed intent_family. "
        "For each existing goal, in order, report the intent family and completion mode that the user's "
        "actual obligation requires, and the property that the proposed observable_postcondition actually proves. "
        "Do not relabel a weaker postcondition as the required result. Visibility/presence/availability "
        "are not details-open/selected/running/installation-started/sent/created results. "
        "launch_target uses target_running for state_result, but target_launched for a new launch "
        "in transition_result/effect_event. A requested new launch is not an unknown property or a branch effect. "
        + COMPLETION_OBLIGATION_RULES +
        "For observe_state, requested_state_observed includes locating/seeing a target when that observation "
        "is exactly this goal's whole obligation; never use observe_state to replace a requested opening/event. "
        "A no-change restriction is not a prohibition of search/browser/visual observation modalities. "
        "It may be preserved by read_only and an explicit completion constraint requiring observation without modification. "
        "Report whether target, scope, explicit methods/constraints, and branch meaning are each preserved. "
        "objective_covered is false if any required result/effect is omitted or replaced by its precondition. "
        "Do not invent extra methods, mutations or scopes. Return the closed JSON review only.\n"
        "If account_binding is requested, independently extract the ACTUAL required account from the objective/context. "
        "Application ownership/possessives and surface names are not account requirements. Return empty required_account, "
        "source=unspecified and excerpt empty when no account is required. Otherwise quote the exact account restriction. "
        "Do not copy the proposed account merely because it is present.\n"
        "required_semantic_target is the exact entity identity intended by the objective/context, "
        "not an action, a description of its details, or a phrase such as action for ENTITY. "
        "Independently resolve the named target for each goal; a later action on that entity keeps "
        "the entity identity rather than replacing it with the action's name.\n"
        "If method_scopes is requested, give the required method's responsible goal for each METHOD_REQUIRED "
        "constraint, in its order in the proposal. Interpret the objective independently: a search requirement "
        "for locating belongs to the locate goal when locating and opening are separate; the dependency carries "
        "that verified prerequisite to opening. Do not demand the same search again just because an already "
        "located target is then opened. Preserve an explicitly requested later or separate use.\n"
        "Closed requires_available/requires_unavailable encode arbitration and executability. A mutating "
        "fallback requiring its own action to be available does not omit the user's fallback outcome: "
        "without that availability the goal remains pending/blocked, never satisfied by doing nothing. "
        "Only an explicit effect_required=false branch permits no-effect success.\n"
        "FAMILY MINIMUM PROPERTIES:\n" + json.dumps(FAMILY_PROPERTIES) +
        "\nEXACT USER OBJECTIVE:\n" + objective + "\nAUTHORITATIVE EXECUTION CONTEXT:\n" + json.dumps(authoritative_context or {}) +
        "\nPROPOSED CONTRACT (data to audit):\n" + json.dumps(raw, ensure_ascii=False)
    )
    result = provider.complete(conversation_id=conversation_id, model=model,
        messages=[{"role": "user", "content": prompt}], planning_only=True,
        output_schema=completion_review_schema(raw["goals"]), timeout=180, **call_arguments)
    if (getattr(result, "status", "") != "completed" or not getattr(result, "turn_id", "") or getattr(result, "model_rerouted", False)
        or getattr(result, "effective_model_id", model) not in {"", model}):
        return None, ("completion_review_provider_failure",), ""
    try:
        review = json.loads(result.text)
    except (TypeError, ValueError):
        return None, ("invalid_completion_review",), ""
    errors = completion_review_errors(raw, review, authoritative_context=authoritative_context)
    return review, errors, str(getattr(result, "turn_id", ""))


def review_fingerprint(raw, review, binding):
    return hashlib.sha256(json.dumps({"proposal": raw, "review": review, "binding": binding}, sort_keys=True).encode()).hexdigest()
