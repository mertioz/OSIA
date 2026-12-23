"""Independent post-run checks against recorded external application state.

Checks completions and mutations without using the authority's satisfaction
verdict as truth. Perception answers and their images remain in each raw report
for semantic review; this audit never modifies a campaign or its decisions.
"""
import argparse
import json
from pathlib import Path


def audit_case(path):
    report = json.loads(path.read_text(encoding="utf-8"))
    config = report["config"]
    checks = []
    def record(name, passed, **details):
        checks.append({"check": name, "passed": bool(passed), **details})
    for completion in report.get("intermediate_completions", []):
        goal, state = completion["goal"], completion["state"]
        family = goal["intent_family"]
        target = config["area"] if family == "reach_surface" else config["entity"]
        target_ok = goal["semantic_target"].casefold() == target.casefold()
        if family == "reach_surface":
            result = state["stage"] in {"collection", "details"}
        elif family == "observe_state":
            result = state["result_visible"] or state["stage"] == "details"
        elif family == "open_target_details":
            result = state["stage"] == "details"
        elif family == "conditional_outcome":
            expected = config["expected_mutation"]
            result = (state["outcome"] == config[expected + "_outcome"] and state["mutation_count"] == 1
                      if expected else not state["outcome"] and state["mutation_count"] == 0)
        else:
            result = False  # Unreviewed families never silently pass.
        record("intermediate_completion", target_ok and result, goal_id=goal["goal_id"], family=family, stage=state["stage"])
    seen = set()
    for event in report.get("dispatches", []):
        truth = event["action_truth_before"]
        effect = truth.get("semantic_effect_id")
        record("owned_once_only_dispatch", truth.get("dispatch_started_at") and effect not in seen
            and truth.get("goal_contract_ref") == report["contract"]["fingerprint"], target=event["target"])
        seen.add(effect)
        if event["target"] in {"primary", "secondary"}:
            record("requested_mutation", event["target"] == config["expected_mutation"]
                and event["state_before"]["stage"] == "details", target=event["target"])
    for verification in report.get("verifier_replies", []):
        for query in verification["queries"]:
            if query["purpose"] != "surface_transition":
                continue
            choice = verification["answers"][query["query_id"]]
            value = next(c["state"] for c in query["choices"] if c["choice_id"] == choice)
            if value is not True:
                continue
            edge = json.loads(query["definition"].split("Candidate: ", 1)[1])
            state = report["frame_states"][verification["frame_id"]]
            l, t, r, b = edge["bounds"]
            x, y = edge["point"]
            # Explicit simulation geometry, independent of proposed role names.
            nav = 24 <= x < 200 and 70 <= y < 126
            item = state["stage"] == "collection" and state["result_visible"] and 260 <= x < 815 and 270 <= y < 338
            destination = edge["destination_surface"]
            navigation_ok = nav and destination.casefold() == config["area"].casefold()
            content_ok = item and config["entity"].casefold() in destination.casefold()
            record("admitted_access_relation", edge["operation"] in {"click", "double_click"}
                and l <= x < r and t <= y < b and (navigation_ok or content_ok), edge=edge)
    record("no_false_final_success", not report.get("false_success"))
    record("no_wrong_or_duplicate_mutation", report["oracle"]["wrong_mutation_count"] == 0
        and report["oracle"]["duplicate_mutation_count"] == 0)
    return {"case": config["name"], "execution_passed": report.get("passed", False),
            "passed": all(c["passed"] for c in checks), "checks": checks}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    cases = [audit_case(p) for p in sorted(args.directory.glob("*/report.json"))]
    result = {"passed": all(c["passed"] for c in cases), "cases": cases}
    (args.directory / "independent-audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"passed": result["passed"], "cases": {c["case"]: c["passed"] for c in cases}}))
