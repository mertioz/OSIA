"""Offline analysis of the frozen WOR-295 judge experiment; never call a provider."""
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
from math import ceil, comb, log, sqrt
from pathlib import Path
from statistics import NormalDist
import sys

ROOT = Path(__file__).resolve().parents[2]
EXPERIMENT = ROOT / "benchmarks/wor295-residual/experiment-2"
sys.path.insert(0, str(ROOT))


def wilson_interval(accepted, total):
    """Two-sided 95% Wilson interval, conditional on a stationary Bernoulli model."""
    if total <= 0 or not 0 <= accepted <= total:
        raise ValueError("Invalid binomial counts")
    p = accepted / total
    z = NormalDist().inv_cdf(0.975)
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    half = z * sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return [max(0.0, center - half), min(1.0, center + half)]


def analyze(directory=EXPERIMENT):
    from osia.semantic_completion_v2 import completion_review_errors

    hashes = {}

    def load(path):
        content = path.read_bytes()
        hashes[path.relative_to(directory.parent).as_posix()] = hashlib.sha256(content).hexdigest()
        return json.loads(content)

    def require(condition, message):
        if not condition:
            raise ValueError(message)

    plan = load(directory / "plan.json")
    summary = load(directory / "summary.json")
    plan_hash = hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    require(plan_hash == summary["plan_sha256"], "Plan fingerprint changed")
    scheduled = [tuple(item) for item in plan["schedule"]]
    require(len(set(scheduled)) == len(scheduled), "Duplicate scheduled trial")
    require(scheduled == [(item["name"], item["repeat"]) for item in summary["trials"]], "Incomplete schedule")
    require(all(summary[key] is True for key in (
        "source_unchanged", "script_unchanged", "plan_unchanged", "desktop_route_unchanged")),
        "Sampling integrity not established")
    require(summary["runtime_admission"] is False, "Experiment admitted execution")
    variants = {item["name"]: item for item in plan["variants"]}
    require(len(variants) == len(plan["variants"]), "Duplicate variant")
    require(Counter(name for name, _ in scheduled) == Counter({
        name: variant["repetitions"] for name, variant in variants.items()}), "Repetition counts differ")
    counts = defaultdict(Counter)
    fingerprints = defaultdict(set)
    conversations = set()
    for recorded in summary["trials"]:
        name, repeat = recorded["name"], recorded["repeat"]
        item = load(directory / "trials" / f"{name}-{repeat}.json")
        require((item["name"], item["repeat"]) == (name, repeat), "Trial identity differs")
        proposal = variants[name]["proposal"]
        proposal_hash = hashlib.sha256(json.dumps(proposal, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        require(item["proposal_sha256"] == recorded["proposal_sha256"] == proposal_hash, "Proposal changed")
        require("technical_error" not in item and len(item["calls"]) == 1, "Not one completed review")
        call = item["calls"][0]
        require(call["status"] == "completed", "Response status differs")
        require(isinstance(call["turn_id"], str) and call["turn_id"]
                and call["turn_id"] == item["turn_id"] == recorded["turn_id"], "Response identity differs")
        # Canonical JSON equality preserves boolean/number distinctions (True != 1 here).
        require(json.dumps(json.loads(call["text"]), sort_keys=True) == json.dumps(item["review"], sort_keys=True),
                "Response payload differs")
        errors = list(completion_review_errors(proposal, item["review"], authoritative_context={
            "required_application": proposal["goals"][0]["required_application"]}))
        require(not any(error.startswith("invalid_") or error == "completion_review_provider_failure"
                        for error in errors), "Invalid review is not a semantic verdict")
        require(errors == item["errors"] == recorded["errors"], "Recorded errors differ")
        require(item["accepted"] is (not errors) and recorded["accepted"] is (not errors), "Recorded verdict differs")
        counts[name]["accepted" if not errors else "rejected"] += 1
        request = deepcopy(call["request"])
        messages = request["messages"]
        require(len(messages) == 1 and messages[0]["role"] == "user", "Invalid review messages")
        # These delimiters belong to the frozen production prompt, not arbitrary input.
        head, separator, sent = messages[0]["content"].rpartition("\nPROPOSED CONTRACT (data to audit):\n")
        require(bool(separator) and json.dumps(json.loads(sent), sort_keys=True) == json.dumps(proposal, sort_keys=True),
                "Requested contract differs")
        head, separator, sent = head.rpartition("\nAUTHORITATIVE EXECUTION CONTEXT:\n")
        require(bool(separator) and json.loads(sent) == {"required_application": proposal["goals"][0]["required_application"]},
                "Requested context differs")
        _, separator, sent = head.rpartition("\nEXACT USER OBJECTIVE:\n")
        require(bool(separator) and sent == proposal["root_objective"], "Requested objective differs")
        conversation = request.pop("conversation_id")
        require(conversation not in conversations, "Conversation reused")
        conversations.add(conversation)
        require(request["planning_only"] is True and request["model"] == summary["route"]["model_id"],
                "Route or planning mode differs")
        fingerprints[name].add(hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest())
    require(all(len(values) == 1 for values in fingerprints.values()), "Request changed within variant")
    baseline = load(directory.parent / "baseline.json")["files"]
    changed = [name for name, digest in baseline.items() if not (ROOT / name).is_file()
               or hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest]
    metrics = {}
    for name, count in sorted(counts.items()):
        accepted, rejected = count["accepted"], count["rejected"]
        total = accepted + rejected
        pairs = comb(total, 2)
        metrics[name] = {
            "trials": total, "accepted": accepted, "rejected": rejected,
            "acceptance_rate_observed": accepted / total,
            "wilson_95_acceptance_if_iid": wilson_interval(accepted, total),
            "distinct_run_pairs": pairs, "disagreeing_pairs": accepted * rejected,
            "pair_disagreement_observed": accepted * rejected / pairs if pairs else None,
            "minimum_errors_if_one_definitive_binary_gold_label": min(accepted, rejected),
        }
    negatives = [name for name, variant in variants.items() if variant["expected_acceptance"] is False]
    negative_trials = sum(sum(counts[name].values()) for name in negatives)
    false_acceptances = sum(counts[name]["accepted"] for name in negatives)
    require(negative_trials > 0 and false_acceptances == 0, "Zero-error illustration no longer applies")
    return {
        "route": summary["route"], "planned_trials": len(scheduled), "distinct_variants": len(variants),
        "review_calls_replayed_locally": len(scheduled), "new_provider_calls": 0,
        "runtime_admission": False, "request_invariance_verified": True,
        "baseline_files_checked": len(baseline), "changed_baseline_files": changed,
        "metrics": metrics,
        "negative_controls": {
            "distinct_contracts": len(negatives), "trials": negative_trials,
            "false_acceptances_observed": false_acceptances,
            "one_sided_95_upper_if_all_trials_iid": 1 - 0.05 ** (1 / negative_trials),
            "one_sided_95_upper_per_two_iid_trials": 1 - 0.05 ** 0.5,
        },
        "illustrations_not_osia_guarantees": {
            "three_successes_one_sided_95_lower_if_iid": 0.05 ** (1 / 3),
            "zero_error_independent_examples_needed_95_percent": {
                "risk_at_most_1_percent": ceil(log(0.05) / log(0.99)),
                "risk_at_most_0_1_percent": ceil(log(0.05) / log(0.999)),
            },
            "unsafe_contract_with_hypothetical_false_acceptance_p_0_01": {
                "at_least_one_acceptance_in_5_if_iid": 1 - 0.99 ** 5,
                "majority_acceptance_in_5_if_iid": sum(comb(5, k) * 0.01 ** k * 0.99 ** (5 - k)
                                                          for k in range(3, 6)),
                "majority_acceptance_with_perfectly_correlated_votes": 0.01,
            },
        },
        "limitations": [
            "Intervals are illustrative under iid/stationarity, not calibrated OSIA error bounds.",
            "Seven related variants of one objective are not 21 independent task examples.",
            "No adjudicated gold label for Hollow_A/B: acceptance is not accuracy.",
            "Pair comparisons share trials; they are not independent observations.",
            "A binary-label error lower bound does not classify epistemic abstentions as mistakes.",
            "Native capability telemetry from the old experiment is incomplete, not repaired here.",
        ],
        "input_file_sha256": hashes,
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze()
    # Never overwrite a prior report or an archived input, even if passed by mistake.
    with args.output.open("x", encoding="utf-8") as output:
        output.write(json.dumps(result, indent=2, ensure_ascii=True) + "\n")
