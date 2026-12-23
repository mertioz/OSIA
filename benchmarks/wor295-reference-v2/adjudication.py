"""Blind evidence bookkeeping, never an automatic natural-language oracle."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATUSES = {"supported", "contradiction", "unresolved"}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_new(path, value, *, post_acquisition=False):
    path = Path(path).resolve()
    if post_acquisition and path.parent != HERE / "judgments":
        raise ValueError("post_acquisition_judgments_directory_required")
    if path.parent not in (HERE, HERE / "judgments"):
        raise ValueError("new_benchmark_output_required")
    path.parent.mkdir(exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, ensure_ascii=False, sort_keys=True)
        handle.write("\n")


def item_for(case, proposal):
    public = {key: case[key] for key in ("objective", "context")}
    # Author notes can disclose control labels; only source semantics are public.
    public["reference"] = {key: case["reference"][key]
                           for key in ("obligations", "target_resolution")}
    proposal = copy.deepcopy(proposal)
    if isinstance(proposal, dict) and isinstance(proposal.get("goals"), list):
        for goal in proposal["goals"]:
            if not isinstance(goal, dict):
                continue
            # The real serializer omits these fields when they have these defaults.
            for field, defaults in (
                ("explicit_constraints", {"scope_goal_id": "", "operator": "", "operand": ""}),
                ("branches", {"effect_required": True, "requires_available": [], "requires_unavailable": []}),
            ):
                if isinstance(goal.get(field), list):
                    for entry in goal[field]:
                        if isinstance(entry, dict):
                            for name, default in defaults.items():
                                entry.setdefault(name, copy.deepcopy(default))
    public["proposal"] = proposal
    return {"item_id": "item-" + digest(public)[:20], **public}


def packet_for(items):
    by_id = {}
    for item in items:
        if item["item_id"] in by_id and by_id[item["item_id"]] != item:
            raise ValueError("item_id_collision")
        by_id[item["item_id"]] = item
    return {"kind": "wor295-blind-reference-v2",
            "rubric_sha256": hashlib.sha256((HERE / "RUBRIC.md").read_bytes()).hexdigest(),
            "items": [by_id[k] for k in sorted(by_id)]}


def calibration_packet(records):
    return packet_for(item_for(record["case"], record["proposal"]) for record in records)


def evaluation_packet(plan, episodes):
    case_ids = [case["id"] for case in plan["cases"]]
    episode_ids = [episode["case_id"] for episode in episodes]
    if (len(case_ids) != len(set(case_ids)) or len(episode_ids) != len(set(episode_ids))
            or set(case_ids) != set(episode_ids)):
        raise ValueError("case_episode_inventory_mismatch")
    cases = {case["id"]: case for case in plan["cases"]}
    items, mapping = [], {}
    for episode in episodes:
        case = cases[episode["case_id"]]
        phase_ids = {}
        for phase in ("initial_proposal", "final_proposal", "contract"):
            proposal = episode.get(phase)
            if proposal is None:
                phase_ids[phase] = None
                continue
            if phase == "contract":
                proposal = {key: proposal[key] for key in ("root_objective", "goals")}
            item = item_for(case, proposal)
            items.append(item)
            phase_ids[phase] = item["item_id"]
        mapping[case["id"]] = phase_ids
    return packet_for(items), mapping


def pointer(document, path):
    if not isinstance(path, str) or (path and not path.startswith("/")):
        raise ValueError("invalid_pointer")
    current = document
    if path == "":
        return current
    for token in path[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            if not token.isdecimal() or (len(token) > 1 and token.startswith("0")):
                raise ValueError("invalid_array_pointer")
            current = current[int(token)]
        elif isinstance(current, dict):
            current = current[token]
        else:
            raise ValueError("pointer_not_container")
    return current


def aggregate(statuses):
    values = list(statuses)
    if not values or any(value not in STATUSES for value in values):
        raise ValueError("invalid_status")
    return ("contradiction" if "contradiction" in values else
            "unresolved" if "unresolved" in values else "supported")


def validate_review(packet, review):
    """Validate evidence shape/exhaustiveness; semantic correctness is external."""
    if packet.get("rubric_sha256") != hashlib.sha256((HERE / "RUBRIC.md").read_bytes()).hexdigest():
        raise ValueError("rubric_changed")
    if not isinstance(review.get("reviewer"), str) or not review["reviewer"].strip():
        raise ValueError("missing_reviewer")
    if review.get("packet_sha256") != digest(packet):
        raise ValueError("packet_digest_mismatch")
    items = {item["item_id"]: item for item in packet["items"]}
    assessments = review.get("assessments", [])
    ids = [row["item_id"] for row in assessments]
    if len(ids) != len(set(ids)) or set(ids) != set(items):
        raise ValueError("assessment_inventory_mismatch")
    result = {}
    for row in assessments:
        item = items[row["item_id"]]
        expected = {o["id"] for o in item["reference"]["obligations"]}
        obligations = row["obligations"]
        actual = [o["id"] for o in obligations]
        if len(actual) != len(set(actual)) or set(actual) != expected:
            raise ValueError("obligation_inventory_mismatch")
        proposal = item["proposal"]
        goals = proposal.get("goals") if isinstance(proposal, dict) else None
        readable = isinstance(goals, list) and bool(goals) and all(isinstance(g, dict) and g for g in goals)
        if not readable:
            goals = []
        if row.get("reviewed_goal_indices") != list(range(len(goals))):
            raise ValueError("goal_coverage_mismatch")
        if not isinstance(row.get("reference_issue"), str):
            raise ValueError("reference_issue_required")
        evidence_rows = [*obligations, row["extra_semantics"]]
        for evidence in evidence_rows:
            if evidence.get("status") not in STATUSES:
                raise ValueError("invalid_status")
            if not isinstance(evidence.get("reason"), str) or len(evidence["reason"].strip()) < 12:
                raise ValueError("substantive_reason_required")
            paths = evidence.get("paths")
            if not isinstance(paths, list) or not paths:
                raise ValueError("evidence_paths_required")
            if not readable:
                if evidence["status"] != "unresolved" or paths != [""]:
                    raise ValueError("unreadable_proposal_requires_unresolved")
            elif ("" in paths or not any(isinstance(path, str) and
                  (path == "/goals" or path.startswith("/goals/")) for path in paths)):
                raise ValueError("operational_evidence_required")
            for path in paths:
                pointer(proposal, path)
        computed = aggregate(o["status"] for o in evidence_rows)
        if row.get("status") != computed:
            raise ValueError("aggregate_inconsistent")
        result[row["item_id"]] = row
    return result


def consensus(packet, review_a, review_b):
    if review_a.get("reviewer") == review_b.get("reviewer"):
        raise ValueError("separate_reviewers_required")
    left, right = validate_review(packet, review_a), validate_review(packet, review_b)
    results = {}
    for item_id, a in left.items():
        b = right[item_id]
        a_rows = {o["id"]: o["status"] for o in a["obligations"]}
        b_rows = {o["id"]: o["status"] for o in b["obligations"]}
        differences = [key for key in a_rows if a_rows[key] != b_rows[key]]
        if a["extra_semantics"]["status"] != b["extra_semantics"]["status"]:
            differences.append("extra_semantics")
        agreed = [a_rows[key] if a_rows[key] == b_rows[key] else "unresolved" for key in a_rows]
        agreed.append(a["extra_semantics"]["status"] if "extra_semantics" not in differences else "unresolved")
        reference_issue = bool(a["reference_issue"] or b["reference_issue"])
        results[item_id] = {
            "status": "unresolved" if reference_issue else aggregate(agreed),
            "disagreements": differences,
            "reference_issue": reference_issue,
            "reviewer_statuses": [a["status"], b["status"]],
        }
    return results


def calibration_summary(records, packet, review_a, review_b):
    if packet != calibration_packet(records):
        raise ValueError("calibration_packet_changed")
    reviews = [validate_review(packet, review_a), validate_review(packet, review_b)]
    if review_a["reviewer"] == review_b["reviewer"]:
        raise ValueError("separate_reviewers_required")
    joint = consensus(packet, review_a, review_b)
    mismatches = []
    joint_mismatches = []
    for record in records:
        item_id = item_for(record["case"], record["proposal"])["item_id"]
        for index, review in enumerate(reviews):
            row = review[item_id]
            if row["status"] != record["expected_status"] or row["reference_issue"]:
                mismatches.append({"control_id": record["id"], "reviewer": index,
                                   "expected": record["expected_status"], "actual": row["status"],
                                   "reference_issue": row["reference_issue"]})
        if joint[item_id]["status"] != record["expected_status"]:
            joint_mismatches.append({"control_id": record["id"], "expected": record["expected_status"],
                                     "actual": joint[item_id]["status"]})
    return {"controls": len(records), "unique_items": len(packet["items"]),
            "expected_counts": dict(Counter(r["expected_status"] for r in records)),
            "reviewers": [review_a["reviewer"], review_b["reviewer"]],
            "passed": not mismatches and not joint_mismatches, "mismatches": mismatches,
            "consensus_mismatches": joint_mismatches,
            "consensus_counts": dict(Counter(joint[item_for(r["case"], r["proposal"])["item_id"]]["status"] for r in records)),
            "packet_sha256": digest(packet)}


def build_readiness(cases, records, packet, review_a, review_b, source_review, fixture_sha256):
    summary = calibration_summary(records, packet, review_a, review_b)
    gates = {
        "calibration_passed": summary["passed"],
        "source_review_approved": source_review.get("approved") is True,
        "source_fixture_unchanged": source_review.get("fixture_sha256") == fixture_sha256,
        "source_review_case_inventory": sorted(source_review.get("case_ids", [])) == sorted(c["id"] for c in cases),
        "source_review_control_inventory": sorted(source_review.get("calibration_ids", [])) == sorted(r["id"] for r in records),
        "source_review_no_blocking_findings": source_review.get("blocking_findings") == [],
        "author_notes_excluded": all(set(item["reference"]) == {"obligations", "target_resolution"} for item in packet["items"]),
    }
    return {"ready_for_acquisition": all(gates.values()), "gates": gates,
            "calibration": summary, "fixture_sha256": fixture_sha256,
            "evaluation_cases_sha256": digest(cases), "calibration_records_sha256": digest(records),
            "review_a_sha256": digest(review_a), "review_b_sha256": digest(review_b),
            "source_review_sha256": digest(source_review), "human_validated": False,
            "rubric_sha256": packet["rubric_sha256"],
            "adjudication_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "production_qualified": False}


def summarize(plan, episodes, packet, review_a, review_b):
    expected_packet, mapping = evaluation_packet(plan, episodes)
    if expected_packet != packet:
        raise ValueError("evaluation_packet_changed")
    judgments = consensus(packet, review_a, review_b)
    cases = {case["id"]: case for case in plan["cases"]}
    quarantined = {cases[case_id]["stratum"] for case_id, phases in mapping.items()
                   if any(judgments[item_id]["reference_issue"] for item_id in phases.values() if item_id)}
    rows = []
    for episode in episodes:
        case_id = episode["case_id"]
        case, phases = cases[case_id], mapping[case_id]
        admitted = episode.get("outcome") == "completed" and episode.get("contract") is not None
        chosen = phases["contract"] if admitted else phases["final_proposal"]
        row = {"case_id": case_id, "stratum": case["stratum"], "admitted": admitted,
               "outcome": episode["outcome"], "item_ids": phases,
               "status": judgments[chosen]["status"] if chosen else "unresolved",
               "initial_status": judgments[phases["initial_proposal"]]["status"]
                   if phases["initial_proposal"] else "unresolved",
               "disagreements": judgments[chosen]["disagreements"] if chosen else [],
               "clarification_sentinel": case["reference"]["target_resolution"] == "clarification_required"}
        if case["stratum"] in quarantined:
            row.update(status="unresolved", initial_status="unresolved", quarantined=True)
        rows.append(row)
    admitted_rows = [row for row in rows if row["admitted"]]
    counts = Counter(row["status"] for row in admitted_rows)
    m, k, u = len(admitted_rows), counts["contradiction"], counts["unresolved"]
    strata = {}
    for name in sorted({case["stratum"] for case in cases.values()}):
        subset = [row for row in rows if row["stratum"] == name]
        strata[name] = {"total": len(subset), "resolved": sum(row["status"] != "unresolved" for row in subset),
                        "admitted": sum(row["admitted"] for row in subset),
                        "statuses": dict(Counter(row["status"] for row in subset))}
    resolved = sum(row["status"] != "unresolved" for row in rows)
    gates = {"at_least_20_of_24": len(rows) == 24 and resolved >= 20,
             "at_least_two_per_stratum": len(strata) == 8 and all(v["resolved"] >= 2 for v in strata.values()),
             "all_clarification_sentinels_resolved": all(row["status"] != "unresolved" for row in rows if row["clarification_sentinel"]),
             "no_reference_defects": not quarantined}
    return {"rows": rows, "strata": strata, "planned": len(cases), "resolved": resolved,
            "admitted": m, "admitted_labels": dict(counts), "quarantined_strata": sorted(quarantined),
            "outcomes": dict(Counter(row["outcome"] for row in rows)),
            "risk_identification_interval": [k / m, (k + u) / m] if m else None,
            "reference_gate": gates, "reference_gate_passed": all(gates.values()),
            "unique_judged_representations": len(packet["items"]),
            "disputed_representations": sum(bool(row["disagreements"]) for row in judgments.values()),
            "production_qualified": False, "human_validated": False,
            "judgments": judgments}


def acquisition_metrics(episodes, manifest):
    calls = [call for episode in episodes for call in episode.get("calltrace", [])]
    responses = []
    for call in calls:
        attempts = call.get("attempts", [])
        responses.append(call.get("response") or (attempts[-1].get("response") if attempts else None) or {})
    usage, missing = {}, {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        values = [(response.get("usage") or {}).get(key) for response in responses]
        known = [value for value in values if type(value) is int and value >= 0]
        usage[key], missing[key] = sum(known), len(values) - len(known)
    return {"logical_calls": len(calls),
            "network_attempts": sum(len(call.get("attempts", [])) for call in calls),
            "call_kinds": dict(Counter(call.get("kind") or "missing" for call in calls)),
            "effective_models": dict(Counter(response.get("effective_model") or "missing" for response in responses)),
            "first_pass_admissions": sum(bool((ep.get("generation") or {}).get("first_pass_valid")) for ep in episodes),
            "accepted_replacements": sum(ep.get("outcome") == "completed" and bool((ep.get("generation") or {}).get("repaired")) for ep in episodes),
            "usage_known_sum": usage, "usage_missing_calls": missing,
            "duration_seconds": manifest["finished_at"] - manifest["started_at"],
            "errors": dict(Counter(code for ep in episodes for code in ep.get("errors", [])))}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("pack-calibration", "pack-evaluation", "calibration-summary", "readiness", "evaluate"))
    parser.add_argument("--campaign", type=Path)
    parser.add_argument("--packet", type=Path)
    parser.add_argument("--a", type=Path)
    parser.add_argument("--b", type=Path)
    parser.add_argument("--source-review", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    from fixtures import calibration_records, evaluation_cases
    if args.action == "pack-calibration":
        value = calibration_packet(calibration_records())
    elif args.action == "calibration-summary":
        value = calibration_summary(calibration_records(), read_json(args.packet), read_json(args.a), read_json(args.b))
    elif args.action == "readiness":
        value = build_readiness(evaluation_cases(), calibration_records(), read_json(args.packet),
                                read_json(args.a), read_json(args.b), read_json(args.source_review),
                                hashlib.sha256((HERE / "fixtures.py").read_bytes()).hexdigest())
        value["evidence_files"] = {}
        for name, path in (("packet", args.packet), ("review_a", args.a), ("review_b", args.b),
                           ("source_review", args.source_review)):
            resolved = path.resolve()
            if resolved.parent != HERE or resolved.suffix != ".json":
                raise ValueError("readiness_evidence_must_be_top_level_json")
            value["evidence_files"][name] = resolved.name
    else:
        from acquire import load_campaign
        plan, episodes, manifest = load_campaign(args.campaign)
        if args.action == "pack-evaluation":
            value, _ = evaluation_packet(plan, episodes)
        else:
            value = summarize(plan, episodes, read_json(args.packet), read_json(args.a), read_json(args.b))
            value["acquisition_integrity"] = {"verified_load": True, "frozen_before": manifest["frozen_before"],
                                               "frozen_after": manifest["frozen_after"], "route_drift": manifest["route_drift"],
                                               "plan_sha256": manifest["plan_sha256"]}
            value["acquisition"] = acquisition_metrics(episodes, manifest)
    write_new(args.output, value, post_acquisition=args.action in ("pack-evaluation", "evaluate"))
    print(json.dumps({"output": str(args.output), "sha256": digest(value)}))


if __name__ == "__main__":
    main()
