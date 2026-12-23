"""Offline, frozen analysis of campaign artifacts; never a production gate."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from campaign import _load_plan_file, digest_value, source_hashes
from corpus import assess
from qualification_stats import project_unchanged_stop, selective_risk


def summarize(cases, episodes):
    """Keep missingness, references and both policies on the same planned cases."""
    by_id = {episode["case_id"]: episode for episode in episodes}
    if len(by_id) != len(episodes) or set(by_id) != {case["id"] for case in cases}:
        raise ValueError("missing, duplicated or unexpected episode")
    rows = []
    for case in cases:
        episode = by_id[case["id"]]
        generation = episode.get("generation") or {}
        admitted = episode["outcome"] == "completed"
        if admitted and (generation.get("valid") is not True or not episode.get("final_proposal")):
            raise ValueError("admission without complete provenance")
        final = assess(case, episode.get("final_proposal"))
        initial = assess(case, episode.get("initial_proposal"))
        projection = project_unchanged_stop(generation)
        # Incomplete provider failures cannot be counterfactually reconstructed
        # merely by assigning a guessed reviewer verdict.
        candidate_admitted = admitted and projection["projected_admitted"]
        rows.append({
            "case_id": case["id"], "track": case["track"], "stratum": case["stratum"],
            "outcome": episode["outcome"], "initial_reference": initial, "final_reference": final,
            "baseline_admitted": admitted, "candidate_admitted": candidate_admitted,
            "projection": projection, "logical_calls": episode.get("logical_calls", 0),
            "network_attempts": episode.get("network_attempts", 0),
            "started": episode.get("network_attempts", 0) > 0,
            "seconds": episode.get("timings", {}).get("seconds"),
        })
    tracks = {}
    for track in ("core", "challenge"):
        subset = [row for row in rows if row["track"] == track]
        outcomes = Counter(row["outcome"] for row in subset)
        truncated = any("not_run" in row["outcome"] or row["outcome"] in {"budget_exhausted", "infrastructure_interrupted"} for row in subset)
        policies = {}
        for policy in ("baseline", "candidate"):
            admitted = [row for row in subset if row[policy + "_admitted"]]
            labels = Counter(row["final_reference"]["status"] for row in admitted)
            risk = selective_risk(len(subset), len(admitted), labels["supported"], labels["contradiction"], labels["unresolved"])
            if track == "challenge" or truncated:
                risk["cp_interval"] = None
            risk["interpretation"] = (
                "descriptive_only_authored_challenge_or_truncated_campaign" if track == "challenge" or truncated
                else "nominal_sensitivity_only_iid_backend_and_oracle_soundness_not_established"
            )
            policies[policy] = risk
        removed = [row for row in subset if row["baseline_admitted"] and not row["candidate_admitted"]]
        tracks[track] = {
            "planned": len(subset), "started": sum(row["started"] for row in subset),
            "terminal_policy_outcomes": sum(row["outcome"] in {"completed", "semantic_rejected", "protocol_error"} for row in subset),
            "outcomes": dict(outcomes), "truncated": truncated, "policies": policies,
            "removed_admissions": dict(Counter(row["final_reference"]["status"] for row in removed)),
            "saved_logical_reviews": sum(row["projection"]["saved_review_calls"] for row in subset),
            "logical_calls": sum(row["logical_calls"] for row in subset),
            "network_attempts": sum(row["network_attempts"] for row in subset),
        }
    return {"tracks": tracks, "cases": rows, "production_qualified": False,
            "noninferiority_test_performed": False,
            "qualification_status": "experimental_feasibility_only_no_production_domain_qualified"}


def evaluate(directory):
    directory = Path(directory)
    plan, plan_sha = _load_plan_file(directory)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("phase") != "final" or manifest.get("plan_sha256") != plan_sha:
        raise ValueError("campaign not finalized or manifest mismatched")
    files = sorted((directory / "episodes").glob("*.json"))
    hashes = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
    if hashes != manifest.get("episode_sha256"):
        raise ValueError("episode file digest mismatch")
    episodes = [json.loads(path.read_text(encoding="utf-8")) for path in files]
    cases = {case["id"]: case for case in plan["cases"]}
    for episode in episodes:
        if episode.get("plan_sha256") != plan_sha or episode.get("policy_sha256") != plan["policy_sha256"]:
            raise ValueError("episode policy or plan mismatch")
        case = cases[episode["case_id"]]
        if episode.get("binding"):
            if episode["objective_sha256"] != hashlib.sha256(case["objective"].encode()).hexdigest():
                raise ValueError("objective mismatch")
            if episode["context_sha256"] != digest_value(case["context"]):
                raise ValueError("context mismatch")
    result = summarize(plan["cases"], episodes)
    integrity = {**manifest.get("integrity", {}), "sources_still_frozen": source_hashes() == plan["frozen_sources"],
                 "episode_hashes_match": True, "plan_hash_matches": True}
    result.update(plan_sha256=plan_sha, route=plan["route"], integrity=integrity,
                  evidence_valid=all(integrity.values()), manifest_status=manifest["status"],
                  infrastructure_stop=manifest.get("infrastructure_stop", False),
                  elapsed_seconds=manifest["finished_at"] - manifest["started_at"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.campaign)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2, ensure_ascii=True)
    print(json.dumps({key: value for key, value in result.items() if key != "cases"}, indent=2))


if __name__ == "__main__":
    main()
