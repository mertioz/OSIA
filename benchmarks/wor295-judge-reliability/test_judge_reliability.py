"""Local checks of arithmetic and frozen review decisions, with no real provider."""
import json
from copy import deepcopy
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from analyze import EXPERIMENT, analyze, wilson_interval
from osia.goal_contract_v2_repair import ContractGenerationError, propose_execution_contract_v2


def test_analysis_reproduces_counts_without_claiming_accuracy():
    result = analyze()
    published = json.loads(Path(__file__).with_name("analysis.json").read_text(encoding="utf-8"))
    assert json.dumps(published, sort_keys=True) == json.dumps(result, sort_keys=True), "Published analysis is out of sync"
    assert result["planned_trials"] == 21 and result["distinct_variants"] == 7
    assert result["baseline_files_checked"] == 424 and result["changed_baseline_files"] == []
    assert result["new_provider_calls"] == 0 and result["runtime_admission"] is False
    b, a = result["metrics"]["exact"], result["metrics"]["recorded_A"]
    assert (b["accepted"], b["rejected"], b["disagreeing_pairs"], b["distinct_run_pairs"]) == (3, 2, 6, 10)
    assert (a["accepted"], a["rejected"], a["disagreeing_pairs"], a["distinct_run_pairs"]) == (2, 1, 2, 3)
    controls = result["negative_controls"]
    assert (controls["distinct_contracts"], controls["trials"], controls["false_acceptances_observed"]) == (2, 4, 0)
    assert controls["one_sided_95_upper_if_all_trials_iid"] == pytest.approx(0.5271291955)
    sizes = result["illustrations_not_osia_guarantees"]["zero_error_independent_examples_needed_95_percent"]
    assert list(sizes.values()) == [299, 2995]
    assert len(result["input_file_sha256"]) == 24


@pytest.mark.parametrize("accepted,total,expected", [
    (3, 5, [0.2307242813, 0.8823792258]),
    (2, 3, [0.2076596008, 0.9385080553]),
    (0, 4, [0, 0.4898908365]),
    (4, 4, [0.5101091635, 1]),
])
def test_wilson_examples(accepted, total, expected):
    assert wilson_interval(accepted, total) == pytest.approx(expected, abs=1e-9)


@pytest.mark.parametrize("accepted,total", [(0, 0), (-1, 3), (4, 3)])
def test_wilson_rejects_invalid_counts(accepted, total):
    with pytest.raises(ValueError):
        wilson_interval(accepted, total)


@pytest.mark.parametrize("damage,expected", [
    ("schedule", "Incomplete schedule"),
    ("verdict", "Recorded verdict differs"),
    ("conversation", "Conversation reused"),
    ("raw_response", "Response payload differs"),
    ("response_type", "Response payload differs"),
    ("response_status", "Response status differs"),
    ("response_identity", "Response identity differs"),
    ("request_payload", "Requested contract differs"),
])
def test_analysis_rejects_damaged_archives(tmp_path, damage, expected):
    directory = tmp_path / "experiment"
    shutil.copytree(EXPERIMENT, directory)
    shutil.copyfile(EXPERIMENT.parent / "baseline.json", tmp_path / "baseline.json")
    path = directory / "summary.json"
    summary = json.loads(path.read_text(encoding="utf-8"))
    if damage == "schedule":
        summary["trials"].pop()
        payload = summary
    else:
        first, second = summary["trials"][:2]
        path = directory / "trials" / f"{second['name']}-{second['repeat']}.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        if damage == "verdict":
            payload["accepted"] = not payload["accepted"]
        elif damage == "conversation":
            first_path = directory / "trials" / f"{first['name']}-{first['repeat']}.json"
            first_payload = json.loads(first_path.read_text(encoding="utf-8"))
            payload["calls"][0]["request"]["conversation_id"] = first_payload["calls"][0]["request"]["conversation_id"]
        elif damage == "raw_response":
            payload["calls"][0]["text"] = "{}"
        elif damage == "response_type":
            raw = json.loads(payload["calls"][0]["text"])
            raw["objective_covered"] = 1
            payload["calls"][0]["text"] = json.dumps(raw)
        elif damage == "response_status":
            payload["calls"][0]["status"] = "failed"
        elif damage == "response_identity":
            payload["calls"][0]["turn_id"] = "different-turn"
        elif damage == "request_payload":
            # Alter every repetition equally: invariance alone must not suffice.
            for trial in summary["trials"]:
                if trial["name"] == second["name"]:
                    changed_path = directory / "trials" / f"{trial['name']}-{trial['repeat']}.json"
                    changed = json.loads(changed_path.read_text(encoding="utf-8"))
                    message = changed["calls"][0]["request"]["messages"][0]
                    message["content"] = message["content"].replace("Hollow Knight", "Other Target")
                    changed_path.write_text(json.dumps(changed), encoding="utf-8")
            payload = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match=expected):
        analyze(directory)


@pytest.mark.parametrize("repeat", [1, 2, 3, 4, 5])
def test_exact_frozen_verdict_controls_admission_without_revote(repeat):
    plan = json.loads((EXPERIMENT / "plan.json").read_text(encoding="utf-8"))
    proposal = next(item["proposal"] for item in plan["variants"] if item["name"] == "exact")
    trial = json.loads((EXPERIMENT / "trials" / f"exact-{repeat}.json").read_text(encoding="utf-8"))
    calls = []

    class Provider:
        def complete(self, **kwargs):
            calls.append(kwargs)
            assert len(calls) <= 2, "Unexpected repair or extra vote"
            payload = proposal if len(calls) == 1 else trial["review"]
            return SimpleNamespace(text=json.dumps(payload), status="completed", model_rerouted=False,
                                   effective_model_id="offline-selected", turn_id=f"offline-{len(calls)}")

    try:
        propose_execution_contract_v2(Provider(), root_objective=proposal["root_objective"],
            model="offline-selected", execution_binding={"conversation_id": "offline", "model_id": "offline-selected"},
            authoritative_context={"required_application": "steam"})
    except ContractGenerationError as failure:
        assert trial["accepted"] is False
        assert list(failure.errors) == trial["errors"]
        assert failure.generation["repair_count"] == 0
    else:
        assert trial["accepted"] is True
    assert len(calls) == 2


def test_repairable_refusal_can_recheck_an_unchanged_contract():
    plan = json.loads((EXPERIMENT / "plan.json").read_text(encoding="utf-8"))
    proposal = next(item["proposal"] for item in plan["variants"] if item["name"] == "exact")
    accepted = json.loads((EXPERIMENT / "trials/exact-3.json").read_text(encoding="utf-8"))["review"]
    # Synthetic repairable refusal, NOT the recorded non-repairable Hollow_B refusal.
    refused = deepcopy(accepted)
    refused["goals"][-1]["postcondition_property"] = "target_visible"
    payloads = [proposal, refused, proposal, accepted]
    calls = []

    class Provider:
        def complete(self, **kwargs):
            calls.append(kwargs)
            assert len(calls) <= 4
            return SimpleNamespace(text=json.dumps(payloads[len(calls) - 1]), status="completed",
                model_rerouted=False, effective_model_id="offline-selected", turn_id=f"offline-{len(calls)}")

    _, provenance = propose_execution_contract_v2(Provider(), root_objective=proposal["root_objective"],
        model="offline-selected", execution_binding={"conversation_id": "offline", "model_id": "offline-selected"},
        authoritative_context={"required_application": "steam"})
    generation = provenance["generation"]
    assert generation["valid"] is True and generation["repair_count"] == 1
    assert generation["first_pass_valid"] is False and generation["repaired"] is True
    first, second = generation["attempts"]
    assert first["errors"] == ["postcondition_strength_mismatch"]
    assert first["proposal"] == second["proposal"] and second["errors"] == []
    assert calls[1]["messages"] == calls[3]["messages"]
    assert len(calls) == 4
