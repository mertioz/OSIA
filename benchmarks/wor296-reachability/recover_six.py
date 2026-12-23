"""Recover recorded failures without interpreting missing evidence as truth."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
PRIOR = ROOT/"benchmarks/wor296-entailment"

def main():
    source = PRIOR/"metamorphic-3.json"
    campaign = json.loads(source.read_text(encoding="utf-8"))
    assert campaign["source_unchanged"] and len(campaign["cases"]) == 12
    failures = {name: case for name, case in campaign["cases"].items() if not case["passed"]}
    assert len(failures) == 6
    rows = []
    for name, case in failures.items():
        folder = OUT/"six-before"/name
        folder.mkdir(parents=True, exist_ok=True)
        (folder/"recorded-case.json").write_text(json.dumps(case, indent=2, ensure_ascii=False), encoding="utf-8")
        attempts = [json.loads(p.read_text(encoding="utf-8")) for p in (PRIOR/"metamorphic-3"/name/"attempts"/"attempts").glob("*.json")]
        (folder/"action-truth.json").write_text(json.dumps(attempts, indent=2, ensure_ascii=False), encoding="utf-8")
        calls = [c for c in case["model_calls"] if c.get("kind") != "visual_entailment"]
        replies = [json.loads(c) for c in case["exact_model_replies"]]
        assert len(calls) == len(replies)
        observations = {o["response_id"]: o for o in case["observations"]}
        query_reports = []
        for response in case["verifier_replies"]:
            for query in response["queries"]:
                chosen = response["raw_answers"].get(query["query_id"])
                answer = next(c for c in query["choices"] if c["choice_id"] == chosen)
                query_reports.append({"request_ref": response["request_ref"], "frame_hash": response["frame_hash"],
                    "query": query, "selected": answer, "response_id": response["response_id"],
                    "consumption_ref": response["consumption_ref"]})
        timeline = []
        for index, (call, reply) in enumerate(zip(calls, replies)):
            observation = observations.get(call["response_id"])
            frame_id = observation["frame"]["frame_id"] if observation else None
            summaries = {c["context_ref"]: c for c in observation["claims"]} if observation else {}
            claims = [{"raw": c, "recorded_context": summaries.get(c["context_ref"]),
                "admission": [d for d in case["entailment"] if d["context_ref"] == c["context_ref"]],
                "known_admitted_claims": [a for a in case["admitted_claim_checks"] if a["context_ref"] == c["context_ref"]]}
                for c in reply.get("claims", ())]
            timeline.append({"index": index, "call": call, "first_observer": reply,
                "observation": observation, "claims": claims,
                "trace_events_on_frame": [e for e in case["result"]["trace"] if e.get("frame_id") == frame_id],
                "verifier_queries_on_frame": [q for q in query_reports if observation and q["frame_hash"] == observation["frame"]["image_sha256"]]})
        unavailable = ["Original model user packets/context objects were not persisted in the campaign.",
            "Full native control projection was not persisted; only application, count and coverage were recorded.",
            "Raw ClaimEvidence objects for UNKNOWN results and cached verdicts were not persisted; use recorded admission reasons without inventing fields.",
            "Original PNG files were not persisted by this driver; reconstruction, if used, must match recorded hashes and be labeled as such."]
        recovered = {"name": name, "objective": case["objective"], "entity": case["entity"],
            "binding": case["binding"], "contract": case["contract"], "repair": case["generation"],
            "active_goal_sequence": list(dict.fromkeys(e.get("goal_id") for e in case["result"]["trace"] if e.get("goal_id"))),
            "action_truth": attempts, "timeline": timeline, "trace": case["result"]["trace"],
            "terminal_reason": case["result"]["reason"], "unavailable": unavailable}
        (folder/"aligned-trace.json").write_text(json.dumps(recovered, indent=2, ensure_ascii=False), encoding="utf-8")
        refused = [e for e in case["result"]["trace"] if e["event"] in {"candidate_rejected", "blocked", "boundary_evidence_incomplete"}]
        rows.append({"case": name, "objective": case["objective"], "entity": case["entity"],
            "reason": case["result"]["reason"], "methods": len(case["dispatches"]),
            "first_recorded_rejection": refused[0] if refused else None,
            "unknown_admissions": [d for d in case["entailment"] if d["decision"] == "unknown"],
            "verifier_choices": [{"purpose": q["query"]["purpose"], "property": q["query"]["property_id"],
                "state": q["selected"]["state"], "description": q["selected"]["description"], "frame_hash": q["frame_hash"]}
                for q in query_reports]})
    report = {"source": str(source), "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "case_count": len(rows), "all_six_recovered_before_production_edits": True, "rows": rows}
    (OUT/"six-failures-before.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(rows, indent=2, ensure_ascii=False))

if __name__ == "__main__": main()
