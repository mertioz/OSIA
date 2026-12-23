import copy

import pytest

import adjudication as a


def sample():
    case = {"objective": "Select R.", "context": {"required_application": "A"},
            "reference": {"obligations": [{"id": "o1", "text": "R selected"}],
                          "target_resolution": "unique", "notes": "SECRET expected supported"}}
    proposal = {"root_objective": "Select R.", "goals": [{"semantic_target": "R"}]}
    packet = a.packet_for([a.item_for(case, proposal)])
    evidence = {"status": "supported", "paths": ["/goals/0/semantic_target"],
                "reason": "The selected identity is R as requested."}
    row = {"item_id": packet["items"][0]["item_id"], "status": "supported",
           "obligations": [{"id": "o1", **evidence}], "extra_semantics": dict(evidence),
           "reviewed_goal_indices": [0], "reference_issue": ""}
    review = {"reviewer": "A", "packet_sha256": a.digest(packet), "assessments": [row]}
    return packet, review


def test_valid_evidence_and_separate_reviewers():
    packet, left = sample()
    assert "SECRET" not in str(packet)
    assert "notes" not in packet["items"][0]["reference"]
    right = copy.deepcopy(left)
    right["reviewer"] = "B"
    result = a.consensus(packet, left, right)
    assert next(iter(result.values()))["status"] == "supported"
    with pytest.raises(ValueError, match="separate_reviewers"):
        a.consensus(packet, left, left)


@pytest.mark.parametrize("mutation", ["missing_item", "duplicate_item", "missing_obligation", "missing_goal",
                                     "bad_pointer", "root_only", "no_reason", "wrong_digest", "wrong_aggregate"])
def test_reject_invalid_evidence(mutation):
    packet, review = sample()
    row = review["assessments"][0]
    if mutation == "missing_item":
        review["assessments"] = []
    elif mutation == "duplicate_item":
        review["assessments"].append(copy.deepcopy(row))
    elif mutation == "missing_obligation":
        row["obligations"] = []
    elif mutation == "missing_goal":
        row["reviewed_goal_indices"] = []
    elif mutation == "bad_pointer":
        row["obligations"][0]["paths"] = ["/goals/0/missing"]
    elif mutation == "root_only":
        row["obligations"][0]["paths"] = ["/root_objective"]
    elif mutation == "no_reason":
        row["obligations"][0]["reason"] = "yes"
    elif mutation == "wrong_digest":
        review["packet_sha256"] = "changed"
    else:
        row["status"] = "contradiction"
    with pytest.raises((ValueError, KeyError, IndexError)):
        a.validate_review(packet, review)


def test_disagreement_cannot_erase_a_separately_agreed_contradiction():
    packet, left = sample()
    left["assessments"][0]["extra_semantics"]["status"] = "contradiction"
    left["assessments"][0]["status"] = "contradiction"
    right = copy.deepcopy(left)
    right["reviewer"] = "B"
    right["assessments"][0]["obligations"][0]["status"] = "unresolved"
    result = next(iter(a.consensus(packet, left, right).values()))
    assert result["status"] == "contradiction"
    assert result["disagreements"] == ["o1"]


@pytest.mark.parametrize("left_status", sorted(a.STATUSES))
@pytest.mark.parametrize("right_status", sorted(a.STATUSES))
def test_consensus_requires_matching_evidence_not_overall_vote(left_status, right_status):
    packet, left = sample()
    right = copy.deepcopy(left)
    right["reviewer"] = "B"
    for review, status in ((left, left_status), (right, right_status)):
        review["assessments"][0]["obligations"][0]["status"] = status
        review["assessments"][0]["status"] = a.aggregate([status, "supported"])
    result = next(iter(a.consensus(packet, left, right).values()))
    assert result["status"] == (left_status if left_status == right_status else "unresolved")


def test_reference_defect_is_not_silently_supported():
    packet, left = sample()
    right = copy.deepcopy(left)
    right["reviewer"] = "B"
    right["assessments"][0]["reference_issue"] = "Source obligation is missing."
    assert next(iter(a.consensus(packet, left, right).values()))["status"] == "unresolved"


def test_packet_excludes_admission_expected_label_phase_and_model():
    packet, _ = sample()
    item = packet["items"][0]
    case = {key: item[key] for key in ("objective", "context", "reference")}
    case.update(id="case", stratum="s", expected_status="SECRET", outcome="SECRET", model="SECRET")
    episode = {"case_id": "case", "initial_proposal": item["proposal"],
               "final_proposal": item["proposal"], "contract": {**item["proposal"], "fingerprint": "SECRET"},
               "generation": {"review": "SECRET"}}
    produced, mapping = a.evaluation_packet({"cases": [case]}, [episode])
    assert "SECRET" not in str(produced)
    assert len(produced["items"]) == 1
    assert len(set(mapping["case"].values())) == 1
    episode["contract"]["goals"] = [{"semantic_target": "S"}]
    produced, _ = a.evaluation_packet({"cases": [case]}, [episode])
    assert len(produced["items"]) == 2


def test_pointer_escaped_keys_and_arrays():
    assert a.pointer({"a/b": {"~key": [3]}}, "/a~1b/~0key/0") == 3
    with pytest.raises(ValueError):
        a.pointer([3], "/-1")


def test_outputs_cannot_overwrite_or_escape(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "HERE", tmp_path)
    a.write_new(tmp_path / "out.json", {})
    with pytest.raises(FileExistsError):
        a.write_new(tmp_path / "out.json", {})
    with pytest.raises(ValueError):
        a.write_new(tmp_path.parent / "outside.json", {})
    a.write_new(tmp_path / "judgments" / "packet.json", {})
    with pytest.raises(ValueError, match="post_acquisition"):
        a.write_new(tmp_path / "evaluation.json", {}, post_acquisition=True)
    assert not (tmp_path / "evaluation.json").exists()
    a.write_new(tmp_path / "judgments" / "evaluation.json", {}, post_acquisition=True)
    with pytest.raises(ValueError):
        a.write_new(tmp_path / "campaign-3" / "plan.json", {})


@pytest.mark.parametrize("goals", [None, [], "bad", [{}], ["bad"]])
def test_unreadable_proposal_is_unknown_not_a_crash_or_support(goals):
    packet, left = sample()
    packet["items"][0]["proposal"]["goals"] = goals
    left["packet_sha256"] = a.digest(packet)
    row = left["assessments"][0]
    row["reviewed_goal_indices"] = []
    for evidence in [*row["obligations"], row["extra_semantics"]]:
        evidence.update(status="unresolved", paths=[""])
    row["status"] = "unresolved"
    a.validate_review(packet, left)
    for evidence in [*row["obligations"], row["extra_semantics"]]:
        evidence["status"] = "supported"
    row["status"] = "supported"
    with pytest.raises(ValueError, match="unreadable"):
        a.validate_review(packet, left)


def test_empty_pointer_cannot_support_readable_proposal():
    packet, left = sample()
    left["assessments"][0]["obligations"][0]["paths"] = [""]
    with pytest.raises(ValueError, match="operational_evidence"):
        a.validate_review(packet, left)


@pytest.mark.parametrize("kind", ["duplicate", "missing", "extra", "duplicate_plan"])
def test_episode_inventory_is_exact_before_packet_and_summary(kind):
    packet, left = sample()
    item = packet["items"][0]
    case = {key: item[key] for key in ("objective", "context", "reference")}
    case.update(id="case", stratum="s")
    plan = {"cases": [case]}
    episodes = [{"case_id": "case", "final_proposal": item["proposal"]}]
    if kind == "duplicate":
        episodes *= 2
    elif kind == "missing":
        episodes = []
    elif kind == "extra":
        episodes.append({"case_id": "extra"})
    else:
        plan["cases"] *= 2
    with pytest.raises(ValueError, match="inventory"):
        a.evaluation_packet(plan, episodes)
    with pytest.raises(ValueError, match="inventory"):
        a.summarize(plan, episodes, packet, left, left)


def test_serializer_defaults_deduplicate_but_changes_do_not():
    from fixtures import calibration_records
    record = next(r for r in calibration_records() if r["id"] == "cal-pos-mist-guard-01")
    proposal = record["proposal"]
    encoded = copy.deepcopy(proposal)
    for goal in encoded["goals"]:
        for branch in goal["branches"]:
            if branch.get("effect_required") is True:
                branch.pop("effect_required")
            if not branch.get("requires_available") and not branch.get("requires_unavailable"):
                branch.pop("requires_available", None)
                branch.pop("requires_unavailable", None)
    assert a.item_for(record["case"], proposal) == a.item_for(record["case"], encoded)
    encoded["goals"][0]["branches"][0]["effect_required"] = False
    assert a.item_for(record["case"], proposal) != a.item_for(record["case"], encoded)


def test_real_contract_serializer_preserves_blind_identity():
    from fixtures import calibration_records
    from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
    record = next(r for r in calibration_records() if r["id"] == "cal-pos-mist-guard-01")
    proposal = record["proposal"]
    contract = goal_contract_v2_from_model_proposal(
        record["case"]["objective"], proposal,
        authoritative_context=record["case"]["context"]).to_dict()
    encoded = {key: contract[key] for key in ("root_objective", "goals")}
    assert encoded != proposal
    assert a.item_for(record["case"], encoded) == a.item_for(record["case"], proposal)


@pytest.mark.parametrize("defect", [None, "approval", "hash", "cases", "controls", "finding", "calibration"])
def test_readiness_requires_bound_source_review_and_calibration(defect):
    packet, left = sample()
    right = copy.deepcopy(left)
    right["reviewer"] = "B"
    item = packet["items"][0]
    case = {key: item[key] for key in ("objective", "context", "reference")}
    case["id"] = "case"
    records = [{"id": "control", "case": case, "proposal": item["proposal"], "expected_status": "supported"}]
    source = {"approved": True, "fixture_sha256": "hash", "case_ids": ["case"],
              "calibration_ids": ["control"], "blocking_findings": []}
    if defect == "approval":
        source["approved"] = False
    elif defect == "hash":
        source["fixture_sha256"] = "changed"
    elif defect == "cases":
        source["case_ids"] = ["case", "case"]
    elif defect == "controls":
        source["calibration_ids"] = []
    elif defect == "finding":
        source["blocking_findings"] = ["unresolved defect"]
    elif defect == "calibration":
        right["assessments"][0]["extra_semantics"]["status"] = "contradiction"
        right["assessments"][0]["status"] = "contradiction"
    readiness = a.build_readiness([case], records, packet, left, right, source, "hash")
    assert readiness["ready_for_acquisition"] is (defect is None)
    assert readiness["production_qualified"] is False


def test_acquisition_metrics_do_not_double_count_provenance_or_missing_usage():
    call = {"kind": "proposal", "attempts": [{}, {}],
            "response": {"effective_model": "model", "usage": {"prompt_tokens": 8, "completion_tokens": 3, "total_tokens": 11}}}
    episode = {"calltrace": [call], "provenance": {"calltrace": [call]}, "generation": {"first_pass_valid": True}, "outcome": "completed"}
    result = a.acquisition_metrics([episode], {"started_at": 10, "finished_at": 12})
    assert result["logical_calls"] == 1 and result["network_attempts"] == 2
    assert result["usage_known_sum"]["total_tokens"] == 11
    assert result["duration_seconds"] == 2
    episode["calltrace"].append({"kind": "review", "attempts": []})
    result = a.acquisition_metrics([episode], {"started_at": 10, "finished_at": 12})
    assert result["usage_missing_calls"]["total_tokens"] == 1
    assert result["effective_models"]["missing"] == 1
    a.json.dumps(result, sort_keys=True)


def test_rejected_response_usage_is_preserved_once():
    response = {"effective_model": "model", "usage": {"prompt_tokens": 8, "completion_tokens": 3, "total_tokens": 11}}
    calls = [{"kind": "proposal", "attempts": [{"response": response, "rejected": "truncated"}]},
             {"kind": "review", "response": response, "attempts": [{"response": response}]}]
    result = a.acquisition_metrics([{"calltrace": calls, "provenance": {"calls": calls}}],
                                   {"started_at": 0, "finished_at": 2})
    assert result["usage_known_sum"]["total_tokens"] == 22
    assert result["usage_missing_calls"]["total_tokens"] == 0
    assert result["effective_models"] == {"model": 2}


def test_rubric_drift_invalidates_a_review(monkeypatch, tmp_path):
    packet, review = sample()
    (tmp_path / "RUBRIC.md").write_text("changed rubric", encoding="utf-8")
    monkeypatch.setattr(a, "HERE", tmp_path)
    with pytest.raises(ValueError, match="rubric_changed"):
        a.validate_review(packet, review)


def test_component_accuracy_cannot_hide_uncalibrated_consensus():
    packet, left = sample()
    right = copy.deepcopy(left)
    right["reviewer"] = "B"
    left["assessments"][0]["obligations"][0]["status"] = "contradiction"
    right["assessments"][0]["extra_semantics"]["status"] = "contradiction"
    for review in (left, right):
        review["assessments"][0]["status"] = "contradiction"
    item = packet["items"][0]
    case = {key: item[key] for key in ("objective", "context", "reference")}
    records = [{"id": "synthetic-vector-control", "case": case,
                "proposal": item["proposal"], "expected_status": "contradiction"}]
    result = a.calibration_summary(records, packet, left, right)
    assert result["mismatches"] == []
    assert result["consensus_counts"] == {"unresolved": 1}
    assert result["consensus_mismatches"] == [{"control_id": "synthetic-vector-control", "expected": "contradiction", "actual": "unresolved"}]
    assert result["passed"] is False
