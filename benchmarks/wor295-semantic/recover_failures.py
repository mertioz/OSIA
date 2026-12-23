"""Recover preserved production failures without model calls or PC input."""
from dataclasses import asdict, replace
import json
import math
import hashlib
import types
import zipfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]


def main():
    # Reproducible after implementation: the historical validator is loaded in
    # this isolated audit process, never restored over the user's worktree.
    name = "osia.grounded_v4_claims"
    with zipfile.ZipFile(OUT / "source-before.zip") as archive:
        source = archive.read("osia/grounded_v4_claims.py")
    digest = json.loads((OUT / "starting-state.json").read_text(encoding="utf-8"))["source_files"]["osia/grounded_v4_claims.py"]
    assert hashlib.sha256(source).hexdigest() == digest
    module = types.ModuleType(name)
    module.__package__, module.__file__ = "osia", str(ROOT / "osia/grounded_v4_claims.py")
    sys.modules[name] = module
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    from osia.computer_use_v4 import _window_token
    from osia.grounded_v4_claims import GroundedClaimContext, validate_grounded_v4_claim
    from test_wor292_visual_continuation import Canvas
    campaign = json.loads((ROOT / "benchmarks/wor292-visual/metamorphic-development-4.json").read_text(encoding="utf-8"))
    report = {"physical_input": 0, "cases": {}}
    for name in ("en_visible_native", "en_query_then_result"):
        case = campaign["cases"][name]
        bindings = case["binding"]
        goals = {g["goal_id"]: g for g in case["contract"]["goals"]}
        token = _window_token(Canvas(case["mode"], case["family"]).window)
        claims = []
        for observation, reply_text in zip(case["observations"], case["exact_model_replies"]):
            reply = json.loads(reply_text)
            frame = observation["frame"]
            goal = goals[observation["goal_id"]]
            for summary in observation["claims"]:
                purpose = summary["purpose"]
                if purpose not in {"goal_completion", "method_use"}:
                    continue
                raw = next(c for c in reply["claims"] if c["context_ref"] == summary["context_ref"])
                attempt_ref = ""
                if purpose == "method_use":
                    attempt_ref = next(t["tool_attempt_ref"] for t in case["result"]["trace"]
                                       if t["event"] == "method_result" and t["tool"] == "computer_type")
                context = GroundedClaimContext(
                    bindings["conversation_id"], bindings["request_id"], bindings["turn_id"],
                    bindings["provider_id"], bindings["model_id"], case["contract"]["fingerprint"],
                    goal["goal_id"], "", purpose,
                    goal["observable_postcondition"] if purpose == "goal_completion" else
                    "this dispatched input interaction searched for the exact requested target",
                    goal["semantic_target"], goal["required_application"], goal["required_surface"], goal["required_account"],
                    frame["frame_id"], frame["loop_id"], frame["hwnd"], token, frame["captured_at"], frame["expires_at"],
                    summary["target_ref"], attempt_ref)
                if context.reference != raw["context_ref"]:
                    # safe_dict rounds timestamps to six decimals. Recover only
                    # the nearby IEEE values, requiring the original exact hash.
                    stamp = frame["captured_at"]
                    candidates = [stamp]
                    for direction in (-math.inf, math.inf):
                        value = stamp
                        for _ in range(3):
                            value = math.nextafter(value, direction)
                            candidates.append(value)
                    matches = [replace(context, captured_at=t, expires_at=t+120) for t in candidates
                               if round(t, 6) == stamp and round(t+120, 6) == frame["expires_at"]]
                    context = next((c for c in matches if c.reference == raw["context_ref"]), context)
                assert context.reference == raw["context_ref"], (name, purpose, context.reference)
                consumed = {**asdict(context), "image_input_sent": True, "image_input_consumed": True,
                            "consumption_ref": observation["consumption_ref"], "response_id": observation["response_id"],
                            "uia_coverage": observation["coverage"]}
                evidence = validate_grounded_v4_claim(context, raw, consumed, now=frame["captured_at"] + 0.1)
                assert evidence is not None and evidence.status.value == summary["status"]
                claims.append({"context": asdict(context), "raw_model_claim": raw,
                               "reconstructed_exact_evidence": asdict(evidence), "safe_evidence": evidence.safe_dict(),
                               "context_hash_matches_preserved": True})
        attempts_root = ROOT / "benchmarks/wor292-visual/metamorphic-development-4" / name / "attempts/attempts"
        attempts = [json.loads(p.read_text(encoding="utf-8")) for p in attempts_root.glob("*.json")]
        report["cases"][name] = {"objective": case["objective"], "generation": case["generation"],
            "contract": case["contract"], "claims": claims, "action_truth_attempts": attempts,
            "completion_evidence": case["result"]["state"]["completion_evidence"], "result": case["result"],
            "actual_world": case["oracle"], "first_loss": (
                "compiler proposal: requested opening replaced by reach_surface/record visible; admission has no root obligation check"
                if name == "en_visible_native" else
                "model method_use observation: entire effective query weakened to containing requested text; boolean admission credits METHOD_REQUIRED"),
            "goal_success_authority": "SemanticExecutionLoopV2.verify_boundary -> completion_evidence -> active_goal_index",
            "terminal_authority": "SemanticExecutionLoopV2.terminal_state: all goals advanced => success_verified"}
    native = json.loads((ROOT / "benchmarks/wor292-visual/native-session-2/native-chain-6ccb2349c8625c0e/report.json").read_text(encoding="utf-8"))
    report["native"] = {"preserved": native, "same_class": False,
        "first_divergence": "method target selection chose a plain caption; no completion admitted; same effect replay correctly blocked",
        "classification": "INDEPENDENT_TARGET_AFFORDANCE_SELECTION_FAILURE"}
    (OUT / "exact-failure-audit-before.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({name: {"first_loss": case["first_loss"], "grounded_claims": len(case["claims"]),
        "attempts": len(case["action_truth_attempts"])} for name, case in report["cases"].items()}, indent=2))


if __name__ == "__main__":
    main()
