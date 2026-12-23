"""Independent deterministic audit of fixed experiments and the recorded refusal."""
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit(directory):
    from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
    from osia.goal_contract_v2_repair import repair_preservation_errors
    from osia.semantic_completion_v2 import completion_review_errors
    from osia.semantic_constraint_authority_v2 import validate_execution_contract_v2

    report = load(ROOT / "benchmarks/wor295-conditional-review/full-campaign-1/Hollow_B/report.json")
    attempt = report["contract_generation"]["attempts"][0]
    raw, review = attempt["proposal"], attempt["completion_review"]["response"]
    context = {"required_application": "steam"}
    contract = goal_contract_v2_from_model_proposal(raw["root_objective"], raw, authoritative_context=context)
    validate_execution_contract_v2(contract, authoritative_context=context)
    errors = completion_review_errors(raw, review, authoritative_context=context)
    assert list(errors) == attempt["errors"]
    plan, summary = load(directory / "plan.json"), load(directory / "summary.json")
    assert hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False).encode()).hexdigest() == summary["plan_sha256"]
    scheduled = [(name, repeat) for name, repeat in plan["schedule"]]
    observed = [(trial["name"], trial["repeat"]) for trial in summary["trials"]]
    assert scheduled == observed, "Missing, extra or reordered trials"
    variants = {variant["name"]: variant for variant in plan["variants"]}
    counts, fingerprints = {}, {}
    reviewed_count = 0
    for trial in summary["trials"]:
        item = load(directory / "trials" / f"{trial['name']}-{trial['repeat']}.json")
        proposed = variants[trial["name"]]["proposal"]
        assert item["proposal_sha256"] == hashlib.sha256(json.dumps(proposed, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        counter = counts.setdefault(trial["name"], Counter())
        if "technical_error" in item:
            counter["technical_failures"] += 1
            continue
        if "completion_review_provider_failure" in item["errors"]:
            counter["provider_failures"] += 1
            assert item["accepted"] is False
            continue
        actual = completion_review_errors(proposed, item["review"], authoritative_context={
            "required_application": proposed["goals"][0]["required_application"]})
        assert list(actual) == item["errors"] and item["accepted"] is (not actual)
        assert item["accepted"] == trial["accepted"] and len(item["calls"]) == 1
        if any(error.startswith("invalid_") for error in actual):
            counter["invalid_reviews"] += 1
        else:
            reviewed_count += 1
            counter["accepted" if item["accepted"] else "semantic_rejections"] += 1
        request = deepcopy(item["calls"][0]["request"])
        assert request["planning_only"] is True
        assert request["model"] == summary["route"]["model_id"]
        request.pop("conversation_id")
        fingerprint = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        fingerprints.setdefault(trial["name"], set()).add(fingerprint)
    assert all(len(values) == 1 for values in fingerprints.values()), "Prompt/schema varied within a variant"
    baseline = load(OUT / "baseline.json")["files"]
    changed = [name for name, value in baseline.items()
               if not (ROOT / name).exists() or hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != value]
    neutral = variants["neutral_ids"]["proposal"]
    normalized = deepcopy(neutral)
    names = {"branch_a": "play_unavailable", "branch_b": "play_available"}
    for branch in normalized["goals"][-1]["branches"]:
        branch["branch_id"] = names[branch["branch_id"]]
        for key in ("requires_available", "requires_unavailable"):
            branch[key] = [names[ref] for ref in branch[key]]
    assert normalized == raw
    weakened = variants["started_not_installed"]["proposal"]
    drift = repair_preservation_errors(raw, weakened, errors, completion_review=review)
    assert "repair_changed_branch_semantics" in drift
    conclusions = {"recorded_errors_reproduced": errors, "recorded_repair_count": report["contract_generation"]["repair_count"],
        "recorded_observations": len(report["frame_states"]), "recorded_dispatches": len(report["dispatches"]),
        "counts": counts, "planned_trials": len(scheduled), "valid_reviews": reviewed_count,
        "same_request_within_variant_except_conversation": True, "branch_alpha_renaming_reversible": True,
        "completed_to_started_repair_rejected": drift, "changed_baseline_files": changed,
        "negative_control_acceptances": sum(counts[name]["accepted"] for name in ("forbidden_else_effect", "weak_result")),
        "source_unchanged_during_sampling": summary["source_unchanged"],
        "script_unchanged_during_sampling": summary["script_unchanged"],
        "sampling_script_sha256": summary["script_sha256"],
        "current_script_sha256": hashlib.sha256((OUT / "probe.py").read_bytes()).hexdigest(),
        "native_capability_telemetry_recorded_for_all_trials": bool(summary["trials"]) and all(
            len(calls) == 1 and calls[0].get("capability_telemetry_available", False)
            and calls[0].get("response_telemetry_available", False)
            for calls in (load(directory / "trials" / f"{trial['name']}-{trial['repeat']}.json")["calls"]
                          for trial in summary["trials"])),
        "plan_unchanged_during_sampling": summary["plan_unchanged"],
        "desktop_unchanged_during_sampling": summary["desktop_route_unchanged"],
        "limits": "Same route, fresh conversations; provider backend/sampling not controlled. Descriptive, not causal proof or vote."}
    assert all(conclusions[key] for key in (
        "source_unchanged_during_sampling", "script_unchanged_during_sampling",
        "plan_unchanged_during_sampling", "desktop_unchanged_during_sampling"))
    (directory / "audit.json").write_text(json.dumps(conclusions, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(conclusions, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    audit(parser.parse_args().directory)
