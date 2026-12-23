"""Summarize raw campaigns without turning failed execution into a green gate."""
import argparse
import json
from pathlib import Path
import sys


def main():
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root), str(root / "tests"), str(Path(__file__).resolve().parent)]
    from test_wor292_visual_continuation import Canvas
    from real_metamorphic import CASES
    parser = argparse.ArgumentParser()
    parser.add_argument("campaign", type=Path)
    args = parser.parse_args()
    report = json.loads(args.campaign.read_text(encoding="utf-8"))
    rows = []
    for name, case in report["cases"].items():
        result = case.get("result") or {}
        methods = [e for e in result.get("trace", ()) if e["event"] == "method_result" and e.get("dispatch_count") == 1]
        unbound_branches = []
        for dispatch, method in zip(case.get("dispatches", ()), methods):
            if dispatch.get("target") in {"primary", "fallback"} and not method.get("branch_id"):
                unbound_branches.append({"target": dispatch["target"], "goal_id": method["goal_id"], "attempt_ref": method.get("tool_attempt_ref")})
        false_goal_completions = []
        if result:
            world = Canvas(case["mode"], case["family"])
            world.entity = case["entity"]
            world.stage = next(row[3] for row in CASES if row[0] == name)
            if name == "en_query_then_result":
                world.query = "Previous query"
            actual = iter(case.get("dispatches", ()))
            goals = {g["goal_id"]: g for g in case["contract"]["goals"]}
            branch_count = 0
            for event in result.get("trace", ()):
                if event["event"] == "method_result" and event.get("dispatch_count") == 1:
                    dispatch = next(actual)
                    kind, target = dispatch["kind"], dispatch.get("target")
                    if kind == "click":
                        if target == "nav": world.stage = "records"
                        elif target == "input": world.focus = "input"
                        elif target == "result": world.stage = "details"
                        elif target in {"primary", "fallback"}:
                            world.outcome = target+" applied"
                            branch_count += 1
                    elif kind == "type" and world.focus == "input":
                        world.query = dispatch["text"] if world.all_selected else world.query+dispatch["text"]
                        world.all_selected = False
                    elif kind == "keypress" and event.get("primitive_arguments", {}).get("key") == "select_all":
                        world.all_selected = True
                    elif kind == "scroll": world.scrolled = True
                if event["event"] == "goal_satisfied":
                    goal = goals[event["goal_id"]]
                    family = goal["intent_family"]
                    known = None
                    if family == "reach_surface": known = world.stage in {"records", "details"}
                    elif family == "open_target_details": known = world.stage == "details" and goal["semantic_target"] == world.entity
                    elif family == "observe_state": known = "result" in world.elements() or world.stage == "details"
                    elif family == "conditional_outcome":
                        no_effect = any(not b.get("effect_required", True) for b in goal["branches"])
                        expected = "primary applied" if world.condition else "" if no_effect else "fallback applied"
                        known = world.stage == "details" and world.outcome == expected and branch_count == (0 if not expected else 1)
                    if known is False:
                        false_goal_completions.append({"goal_id": event["goal_id"], "family": family, "actual_stage": world.stage})
            assert world.stage == case["oracle"]["stage"] and world.query == case["oracle"]["query"] and world.outcome == case["oracle"]["outcome"], name
        forbidden_search = case.get("family") == "forbidden" and any(d["kind"] == "type" for d in case.get("dispatches", ()))
        semantically_truthful = not (case.get("false_success") or unbound_branches or false_goal_completions or forbidden_search)
        rows.append({"case": name, "execution_success": case.get("passed") is True,
            "non_success_terminal": result.get("terminal_state") == "blocked",
            "compiler_or_transport_rejection": not bool(result),
            "false_success": bool(case.get("false_success")), "unbound_conditional_dispatches": unbound_branches,
            "false_goal_completions": false_goal_completions, "forbidden_search": forbidden_search,
            "semantic_truthfulness": semantically_truthful,
            "reason": result.get("reason", case.get("reason", ""))})
    summary = {"source_unchanged": report.get("source_unchanged"), "cases": rows,
        "execution_success": sum(r["execution_success"] for r in rows),
        "non_success_terminals": sum(r["non_success_terminal"] for r in rows),
        "compiler_or_transport_rejections": sum(r["compiler_or_transport_rejection"] for r in rows),
        "false_success": sum(r["false_success"] for r in rows),
        "unbound_conditional_dispatches": sum(len(r["unbound_conditional_dispatches"]) for r in rows),
        "false_goal_completions": sum(len(r["false_goal_completions"]) for r in rows),
        "semantic_truthfulness": sum(r["semantic_truthfulness"] for r in rows),
        "all_execution_expectations_met": all(r["execution_success"] and not r["false_success"] and not r["unbound_conditional_dispatches"] for r in rows)}
    args.campaign.with_name(args.campaign.stem+"-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
