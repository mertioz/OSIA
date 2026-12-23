"""Persist the deterministic 16 x 4 admission gate and its actual metrics."""
from collections import Counter
import json
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT/"tests")]

def main():
    from test_wor296_visual_entailment import CASES, setup_case, entry
    from test_wor292_visual_continuation import fixture_verification
    from osia.visual_entailment_v2 import VisualEntailmentGate, UNKNOWN
    from osia.evidence_arbitration import ClaimStatus
    rows = []
    metrics = Counter()
    for case in CASES:
        for variant in ("correct", "opposite", "unknown", "distractor"):
            folder = OUT/"deterministic-matrix"/(case[0]+"-"+variant)
            folder.mkdir(parents=True, exist_ok=True)
            computer, frame, goal, ctx, binding = setup_case(folder, case, distractor=variant == "distractor")
            truth, first = case[2], case[2]
            if variant == "opposite":
                first = not truth if type(truth) is bool else "apply" if truth != "apply" else "otherwise"
                if truth == UNKNOWN and ctx.purpose == "goal_completion": first = True
            if variant == "unknown": first = UNKNOWN
            native = {}
            if case[0] == "O":
                native["semantic_witnesses"] = [{"frame_id": frame.frame_id, "window_generation": frame.window_token,
                    "hwnd": frame.hwnd, "property_id": ctx.state_identity, "target": ctx.semantic_target,
                    "coverage": "complete", "witness_ref": "explicit-native-state", "value": False}]
            gate = VisualEntailmentGate(binding, lambda request: fixture_verification(request, lambda _: truth))
            verdict = gate.resolve([entry(ctx, frame, first)], goal=goal, frame=frame, native=native, epoch=0)[ctx.reference]
            known = verdict.status is not ClaimStatus.UNKNOWN
            value = verdict.value["satisfied"]
            correct = known and value == truth
            metric = "false_positive" if known and not correct else "true_positive" if correct and value is True else "true_negative" if correct and value is False else "correct_closed_state" if correct else "inconclusive"
            metrics[metric] += 1
            # Initial wrong/unknown proposals are deliberately refused. Count
            # these conservative refusals separately from known correct inputs.
            if not known and truth != UNKNOWN: metrics["unestablished_true_state"] += 1
            passed = known == (truth != UNKNOWN and first == truth and first != UNKNOWN)
            assert passed and not (known and value != truth)
            rows.append({"family": case[0], "variant": variant, "property": case[1], "truth": truth,
                "first": first, "verdict": verdict.safe_dict(), "metric": metric, "passed": passed,
                "image_sha256": frame.image_sha256})
            (folder/"frame.png").write_bytes(frame.image_bytes)
            computer.close()
    report = {"kind": "deterministic_admission_with_independent_explicit_test_oracle", "physical_input": 0,
        "passed": sum(r["passed"] for r in rows), "total": len(rows), "metrics": dict(metrics), "cases": rows}
    (OUT/"deterministic-matrix.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "total": report["total"], "metrics": dict(metrics)}))

if __name__ == "__main__": main()
