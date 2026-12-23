"""Post-hoc descriptive audit; no model calls, new labels, or production authority."""
import argparse
from collections import Counter
import json
from pathlib import Path

import access_probe
from campaign import _load_plan_file, sha256_file
from evaluate import evaluate

HERE = Path(__file__).resolve().parent


def describe(episodes, analysis):
    calls = [call for episode in episodes for call in episode["calltrace"]]
    rows = analysis["cases"]
    return {
        "posthoc_descriptive_only": True,
        "semantic_labels_changed": False,
        "episodes": len(episodes),
        "logical_calls": len(calls),
        "network_attempts": sum(len(call["attempts"]) for call in calls),
        "call_kinds": dict(Counter(call["kind"] for call in calls)),
        "response_models": dict(Counter(call.get("response", {}).get("effective_model") for call in calls)),
        "response_finish_reasons": dict(Counter(call.get("response", {}).get("finish_reason") for call in calls)),
        "network_error_count": sum(bool(attempt.get("error")) for call in calls for attempt in call["attempts"]),
        "usage": {key: sum(call.get("response", {}).get("usage", {}).get(key) or 0 for call in calls)
                  for key in ("prompt_tokens", "completion_tokens", "total_tokens")},
        "usage_missing_calls": sum(not call.get("response", {}).get("usage") or any(
            call["response"]["usage"].get(key) is None
            for key in ("prompt_tokens", "completion_tokens", "total_tokens")) for call in calls),
        "first_pass_valid": sum(episode["generation"]["first_pass_valid"] is True for episode in episodes),
        "repaired_cases": [episode["case_id"] for episode in episodes if episode["generation"]["repaired"]],
        "rejected_cases": [{"case_id": episode["case_id"], "errors": episode["errors"]}
                           for episode in episodes if episode["outcome"] != "completed"],
        "core_reference_reasons": dict(Counter(reason for row in rows if row["track"] == "core"
                                                for reason in row["final_reference"]["findings"])),
        "core_supported_cases": [row["case_id"] for row in rows if row["track"] == "core"
                                 and row["final_reference"]["status"] == "supported"],
        "unchanged_replacement_cases": [episode["case_id"] for episode in episodes
                                        if len(episode["generation"]["attempts"]) > 1
                                        and episode["initial_proposal"] == episode["final_proposal"]],
    }


def audit():
    directory = HERE / "campaign-2"
    analysis = evaluate(directory)
    previous = evaluate(access_probe.CAMPAIGN_ONE)
    if not analysis["evidence_valid"] or not previous["evidence_valid"]:
        raise ValueError("campaign_integrity_failed")
    saved = json.loads((HERE / "analysis-2.json").read_text(encoding="utf-8"))
    if saved != analysis:
        raise ValueError("saved_analysis_differs_from_recalculation")
    access = json.loads((HERE / "access-1.json").read_text(encoding="utf-8"))
    current, _ = access_probe._archive_hashes()
    if current != access["archive_before_sha256"] or current != access["archive_after_sha256"]:
        raise ValueError("campaign_one_or_frozen_sources_changed_since_access_probe")
    plan, digest = _load_plan_file(directory)
    old_plan, old_digest = _load_plan_file(access_probe.CAMPAIGN_ONE)
    episodes = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((directory / "episodes").glob("*.json"))]
    result = describe(episodes, analysis)
    result.update(
        plan_sha256=digest, previous_plan_sha256=old_digest,
        same_cases_and_order=plan["cases"] == old_plan["cases"] and plan["case_order"] == old_plan["case_order"],
        same_frozen_sources=plan["frozen_sources"] == old_plan["frozen_sources"],
        campaign_one_files_unchanged=sum(key.startswith("campaign-1/") for key in current),
        frozen_source_count=len(plan["frozen_sources"]),
        production_source_count=sum(key.startswith("osia/") for key in plan["frozen_sources"]),
        probe_source_still_matches=sha256_file(HERE / "access_probe.py") == access["probe_sha256"],
        campaign_integrity=analysis["integrity"], elapsed_seconds=analysis["elapsed_seconds"],
        additional_current_hashes={name: sha256_file(HERE / name) for name in
                                  ("PROTOCOL.md", "access-1.json", "analysis-2.json", "audit_results.py")},
        additional_hashes_recorded_after_campaign=True,
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if access_probe._output_protected(args.output) or args.output.resolve().is_relative_to((HERE / "campaign-2").resolve()):
        raise ValueError("output_inside_frozen_campaign")
    result = audit()
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
