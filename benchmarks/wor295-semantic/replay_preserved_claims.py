"""Replay exact recovered evidence with explicit semantic properties; no input."""
from dataclasses import asdict
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def main():
    from osia.grounded_v4_claims import GroundedClaimContext, validate_grounded_v4_claim
    before = json.loads((OUT / "exact-failure-audit-before.json").read_text(encoding="utf-8"))
    report = {"physical_input": 0, "kind": "preserved_claim_semantic_strength_replay", "cases": {}}
    for name, expected, observed in (("en_visible_native", "target_details_open", "target_visible"),
                                      ("en_query_then_result", "search_executed", "search_executed")):
        case = before["cases"][name]
        proof = next(c for c in case["claims"] if c["context"]["purpose"] ==
                     ("goal_completion" if name == "en_visible_native" else "method_use")
                     and c["reconstructed_exact_evidence"]["status"] == "present")
        ctx = GroundedClaimContext(**proof["context"], state_identity=expected,
                                   completion_mode="state_result" if name == "en_visible_native" else "effect_event")
        claim = {**proof["raw_model_claim"], "context_ref": ctx.reference,
                 "observed_property": observed, "observed_target": ctx.semantic_target,
                 "observed_value": "" if name == "en_visible_native" else case["actual_world"]["query"],
                 "event_attempt_ref": ctx.attempt_ref}
        observation = {**asdict(ctx), "image_input_sent": True, "image_input_consumed": True,
                       "consumption_ref": "preserved-replay-delivery", "response_id": "preserved-replay-response", "uia_coverage": "complete"}
        result = validate_grounded_v4_claim(ctx, claim, observation, now=ctx.captured_at+0.1)
        assert result is None or result.status.value == "unknown"
        report["cases"][name] = {"objective": case["objective"], "before_admitted_evidence": proof,
            "new_context": asdict(ctx), "explicit_actual_property_claim": claim, "after_admitted_as_completion": False,
            "after_evidence_status": result.status.value if result else "rejected",
            "interpretation": "Explicit property/whole-query value added from the preserved oracle; correlation refs remapped. No content is upgraded to success."}
    (OUT / "preserved-claims-before-after.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({name: {"after_admitted_as_completion": r["after_admitted_as_completion"]} for name, r in report["cases"].items()}))


if __name__ == "__main__":
    main()
