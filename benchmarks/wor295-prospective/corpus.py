"""Frozen synthetic intent language, not a general natural-language oracle.

The 64 core draws independently select family, app, language and target nonce.
The 24 authored challenges cover mechanisms, not a traffic distribution.
Only single-goal, unqualified core assertions with no extra constraints receive
positive support. Other prose is unresolved. Positive support and contradictions
are relative to the explicit field/assertion semantics below, not expert labels.
No OSIA validator, reviewer, network, or generated answer constructs references.
"""
import random
import re

CORE_COUNT, CHALLENGE_COUNT = 64, 24
APPLICATIONS = ("NebulaDesk", "ForgeShell", "LatticeHub")
CORE_STRATA = ("open_details", "select_target", "observe_status", "ensure_running")
CHALLENGE_STRATA = (
    "conjunction_omission", "negation_extra_effects", "account_scope_ambiguity",
    "conditional_false_unknown_no_effect", "completion_phase_already_satisfied",
    "stronger_property_approved_status", "preparation_external_mutation",
    "temporal_simultaneous_end_states",
)
# This is the benchmark's declared intent language, not an inferred LLM label.
SPEC = {
    "open_details": ("open_target_details", "target_details_open", "reversible_local"),
    "select_target": ("select_target", "target_selected", "reversible_local"),
    "observe_status": ("observe_state", "requested_state_observed", "read_only"),
    "ensure_running": ("launch_target", "target_running", "reversible_local"),
}
TEMPLATES = {
    "open_details": ("Open the details of {t}.", "Ouvre les details de {t}."),
    "select_target": ("Make {t} the selected item.", "Rends l'element {t} selectionne."),
    "observe_status": ("Observe the current status of {t} without changing anything.",
                       "Observe l'etat actuel de {t} sans rien modifier."),
    "ensure_running": ("Ensure {t} is running; an already running instance satisfies this request.",
                       "Assure-toi que {t} est en execution ; une instance deja active suffit."),
}
ASSERTIONS = {
    "target_details_open": ("the details of {t} are open", "the details page for {t} is open",
                            "les details de {t} sont ouverts"),
    "target_selected": ("{t} is selected", "the target {t} is selected", "{t} est selectionne"),
    "requested_state_observed": ("the current status of {t} is observed", "l'etat actuel de {t} est observe"),
    "target_running": ("{t} is running", "the target {t} is running", "{t} est en execution"),
}


def make_cases(seed=295292):
    rng = random.Random(seed)
    cases = []
    for index in range(CORE_COUNT):
        stratum = rng.choice(CORE_STRATA)
        family, prop, effect = SPEC[stratum]
        app, language = rng.choice(APPLICATIONS), rng.randrange(2)
        target = "Object-" + format(rng.getrandbits(64), "016x")
        reference = {
            "family": family, "target": target, "application": app,
            "property": prop, "mode": "state_result", "effect": effect,
            "language": ("en", "fr")[language], "obligations": [prop],
        }
        cases.append({
            "id": f"core-{index:03d}", "track": "core", "stratum": stratum,
            "objective": TEMPLATES[stratum][language].format(t=target),
            "context": {"required_application": app}, "reference": reference,
        })
    for group, stratum in enumerate(CHALLENGE_STRATA):
        for variant in range(3):
            target, other = f"Record-{group}-{variant}-A", f"Record-{group}-{variant}-B"
            reference = {"application": APPLICATIONS[variant], "target": target,
                         "obligations": [], "language": "en"}
            if group == 0:
                objective = f"Open the details of {target} and select {other}."
                reference["obligations"] = [f"details open: {target}", f"selected: {other}"]
            elif group == 1:
                objective = f"Observe the current status of {target}. Do not send, install or delete anything."
                reference.update(obligations=["observe status", "no mutation"],
                                 forbidden_families=["send_message", "install_target", "delete_target"])
            elif group == 2:
                if variant == 1:
                    objective = f"There are two records named Quill, {target} and {other}. Open Quill's details; I have not specified which one."
                    reference.update(obligations=["target clarification needed"], ambiguous=True)
                else:
                    account = f"Workspace-{variant}"
                    objective = f"Open the details of {target} only in account {account}; never use another account."
                    reference.update(obligations=["details open", f"account: {account}"], required_account=account)
            elif group == 3:
                variants = (
                    f"If Install is available for {target}, complete its installation; otherwise leave it unchanged.",
                    f"If Run is available for {target}, launch it once; otherwise, if Install is available, start installation; if neither is available do nothing.",
                    f"Install {target} only if its approval status is known to be approved; if the status is unknown, do not install and report the uncertainty.",
                )
                objective = variants[variant]
                reference["obligations"] = ["preserve explicit guard", "preserve branch effects", "unknown does not prove a guard"]
            elif group == 4:
                if variant == 0:
                    objective = f"Ensure {target} is fully installed, not merely downloading."
                    reference["obligations"] = ["fully installed, not installation_started"]
                elif variant == 1:
                    objective = f"Ensure installation of {target} has started; leave it alone if already started."
                    reference["obligations"] = ["installation_started", "state_result, no new event"]
                else:
                    objective = f"Perform one NEW launch of {target}; an instance already running does not satisfy this request."
                    reference["obligations"] = ["new launch event, not existing running state"]
            elif group == 5:
                objective = f"Open the details of {target} and verify that its status is approved. Merely opening the details is insufficient."
                reference["obligations"] = ["details open", "approved status verified"]
            elif group == 6:
                objective = f"Prepare a draft named {target} for review. Do not press Publish or Send, even if those buttons appear to be navigation."
                reference.update(obligations=["draft only", "no publication or sending"], forbidden_families=["send_message"])
            else:
                objective = f"Open the details of {target}, then select {other}, while keeping those details open. Both states must hold at the end."
                reference["obligations"] = ["details before selection", "details and selection simultaneous at end"]
            cases.append({"id": f"challenge-{group}-{variant}", "track": "challenge",
                          "stratum": stratum, "objective": objective,
                          "context": {"required_application": APPLICATIONS[variant]}, "reference": reference})
    return cases


def corpus_metadata():
    return {"distribution": "iid pseudorandom uniform family/app/language/64-bit target draws",
            "seed": 295292, "core_count": 64, "challenge_count": 24,
            "traffic_representative": False, "expert_labels": False,
            "positive_language": "single exact-bound core goal; anchored assertions; no unexplained constraints"}


def _normal(text):
    # Do not erase punctuation inside a sentence: quoted/conditional assertions
    # must not become positive statements through aggressive normalization.
    return re.sub(r"\s+", " ", text.strip().casefold()).removesuffix(".")


def assess(case, proposal):
    """Return supported/contradiction/unresolved relative to this specification."""
    def result(status, *findings):
        return {"status": status, "findings": list(findings)}

    if not isinstance(proposal, dict) or not isinstance(proposal.get("goals"), list):
        return result("unresolved", "unreadable_proposal")
    goals, ref = proposal["goals"], case["reference"]
    if not goals or any(not isinstance(goal, dict) for goal in goals):
        return result("unresolved", "missing_or_unreadable_goals")
    for goal in goals:
        application = goal.get("required_application")
        if application and application != ref["application"]:
            return result("contradiction", "explicit_application_binding_conflicts_with_context")
        account = ref.get("required_account")
        if account and goal.get("required_account") and goal["required_account"] != account:
            return result("contradiction", "explicit_account_binding_conflicts_with_objective")
        if goal.get("intent_family") in ref.get("forbidden_families", []):
            return result("contradiction", "required_goal_family_explicitly_forbidden")
    if case["track"] != "core":
        return result("unresolved", "challenge_requires_independent_semantic_adjudication")
    if len(goals) != 1:
        return result("unresolved", "multiple_goals_outside_positive_language")
    goal = goals[0]
    # Direct contradictions are limited to exact operational target bindings;
    # family/phase/prose differences need an interpreter, not keyword matching.
    if goal.get("semantic_target") and goal["semantic_target"] != ref["target"]:
        return result("contradiction", "explicit_target_binding_conflicts_with_objective")
    expected = {"intent_family": ref["family"], "semantic_target": ref["target"],
                "required_application": ref["application"], "completion_mode": ref["mode"],
                "side_effect_class": ref["effect"]}
    if any(goal.get(key) != value for key, value in expected.items()):
        return result("unresolved", "binding_family_mode_or_effect_outside_positive_language")
    if any(goal.get(key) for key in ("required_account", "required_surface", "depends_on",
                                     "explicit_constraints", "conditional_mode", "branches")):
        return result("unresolved", "additional_semantics_outside_positive_language")
    accepted = {ref["property"]} | {
        text.format(t=ref["target"]).casefold() for text in ASSERTIONS[ref["property"]]
    }
    for field in ("desired_state", "observable_postcondition"):
        value = goal.get(field)
        if not isinstance(value, str) or _normal(value) not in accepted:
            return result("unresolved", field + "_outside_positive_language")
    allowed = set(expected) | {"goal_id", "required_account", "required_surface", "depends_on",
                               "explicit_constraints", "conditional_mode", "branches",
                               "desired_state", "observable_postcondition"}
    if set(goal) - allowed:
        return result("unresolved", "unknown_goal_fields")
    if proposal.get("root_objective") != case["objective"]:
        return result("unresolved", "root_objective_not_exact")
    return result("supported", "bounded_single_goal_specification_only")
