"""Offline shape/binding tests. Synthetic audit declarations exist only in tmp_path."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import uuid

import pytest

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("_v3_adjudication_test_" + uuid.uuid4().hex, HERE / "adjudication.py")
a = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = a
_previous = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    _spec.loader.exec_module(a)
finally:
    sys.dont_write_bytecode = _previous


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("network forbidden in V3 bookkeeping tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)


def save(path, value):
    path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")


def synthetic_record(index=0, status="supported"):
    objective = f"Select R in test record {index}."
    case = {"id": f"test-case-{index}", "objective": objective,
            "context": {"required_application": "Test App"},
            "reference": {"obligations": [{"id": "o1", "text": "Select R"}],
                          "target_resolution": "unique", "notes": "PRIVATE AUTHOR LABEL"}}
    return {"id": f"test-control-{index}", "case": case,
            "proposal": {"root_objective": objective, "goals": [{"semantic_target": "R"}]},
            "expected_status": status}


def witness(cell="o1"):
    return {"cell": cell, "source_quote": "Select R", "interpretation": "R denotes the requested target.",
            "counterexample": "Synthetic shape-only witness, not a semantic certification.",
            "paths": ["/goals/0/semantic_target"]}


def review_for(module, packet, records, reviewer="fresh-A"):
    rows = []
    for record in records:
        status = record["expected_status"]
        evidence = {"status": status, "paths": ["/goals/0/semantic_target"],
                    "reason": "Synthetic shape-only evidence for this test."}
        rows.append({"item_id": module.item_for(record["case"], record["proposal"])["item_id"],
                     "status": status, "obligations": [{"id": "o1", **evidence}],
                     "extra_semantics": {**evidence, "status": "supported"},
                     "reviewed_goal_indices": [0], "reference_issue": "",
                     "proof_adequacy": {**evidence, "status": "insufficient"},
                     "witnesses": [witness()] if status == "contradiction" else []})
    return {"reviewer": reviewer, "packet_sha256": module.digest(packet), "assessments": rows}


def bind_audits(module, root, packet, reviews, frozen):
    audit = {"approved": True, "blocking_findings": [], "auditor": "test-auditor", "read_only": True,
             "packet_sha256": module.digest(packet), "rubric_sha256": packet["rubric_sha256"],
             "review_sha256": {r["reviewer"]: module.digest(r) for r in reviews},
             "reviewers": [r["reviewer"] for r in reviews], "item_ids": [i["item_id"] for i in packet["items"]],
             "positive_entailments_checked": True, "negative_witnesses_checked": True,
             "unresolved_alternatives_checked": True}
    provenance = {"packet_sha256": module.digest(packet), "freeze_sha256": module.digest(frozen),
                  "declaration_only": True, "reviews": [{"reviewer": r["reviewer"],
                      "session_id": "test-session-" + str(i), "attempt": 1, "outputs_seen": False,
                      "prior_cd_session": False, "review_sha256": module.digest(r)} for i, r in enumerate(reviews)]}
    save(root / "witness-audit.json", audit)
    save(root / "provenance.json", provenance)
    return audit, provenance


def evidence_env(module, tmp_path, monkeypatch, *, before_freeze=None):
    """Mock factory, never creates or qualifies actual benchmark artifacts."""
    root = tmp_path / "project" / "benchmarks" / "wor295-reference-v3"
    root.mkdir(parents=True)
    monkeypatch.setattr(module, "HERE", root)
    for name in ("fixtures.py", "adjudication.py", "acquire.py", "integrity.py", "semantics.py",
                 "test_adjudication.py", "test_acquire.py", "PROTOCOL.md", "RUBRIC.md"):
        (root / name).write_text("# synthetic test source\n", encoding="utf-8")
    cases = module.load_private(module.V2 / "fixtures.py").evaluation_cases()
    # A synthetic pre-freeze ledger repair must not change the reserved public payload.
    guard = next(case for case in cases if case["id"] == "eval-guard-03")
    next(cell for cell in guard["reference"]["obligations"] if cell["id"] == "o4")["text"] = (
        "Synthetic source-only ledger repair for missing or out-of-range readings.")
    records = [synthetic_record(i, status) for i, status in enumerate(
        ["supported"] * 15 + ["contradiction"] * 13 + ["unresolved"] * 4)]
    fixtures = SimpleNamespace(evaluation_cases=lambda: copy.deepcopy(cases),
                              calibration_records=lambda: copy.deepcopy(records), validate_case=lambda case: None,
                              public_case=lambda case: {key: copy.deepcopy(case[key]) for key in
                                  ("id", "track", "stratum", "objective", "context")})
    monkeypatch.setattr(module, "_fixtures", lambda root: fixtures)
    history = {f"synthetic-history/{i}": str(i) for i in range(665)}
    save(root / "historical-baseline.json", history)
    monkeypatch.setattr(module, "historical_snapshot", lambda root: copy.deepcopy(history))
    semantics = {"all_passed": True, "check_count": 14,
                 "cases": [{"passed": True, "id": f"test-check-{i}"} for i in range(14)]}
    monkeypatch.setattr(module, "_semantics_evidence", lambda root: copy.deepcopy(semantics))
    save(root / "semantics-evidence.json", semantics)
    packet = module._adapter(root).calibration_packet(records)
    save(root / "calibration-packet.json", packet)
    source = {"approved": True, "fixture_sha256": module.file_hash(root / "fixtures.py"),
              "rubric_sha256": module.file_hash(root / "RUBRIC.md"), "blocking_findings": [],
              "semantics_sha256": module.file_hash(root / "semantics.py"),
              "case_ids": [c["id"] for c in cases], "calibration_ids": [r["id"] for r in records],
              "novelty_confirmed": True, "semantics_reviewed": True}
    save(root / "source-review.json", source)
    if before_freeze is not None:
        before_freeze(root, semantics)
    frozen = module.freeze(root)
    reviews = [review_for(module, packet, records, label) for label in ("fresh-A", "fresh-B")]
    for name, review in zip(("calibration-a.json", "calibration-b.json"), reviews):
        save(root / name, review)
    audit, provenance = bind_audits(module, root, packet, reviews, frozen)
    readiness = module.build_readiness(root)
    assert readiness["ready_for_acquisition"], readiness
    save(root / "readiness.json", readiness)
    return SimpleNamespace(root=root, records=records, cases=cases, fixtures=fixtures,
                           packet=packet, reviews=reviews, source=source, frozen=frozen,
                           audit=audit, provenance=provenance, readiness=readiness, semantics=semantics)


def reseal_old_pool(module, env, *, replace_active=False):
    """Forge coherent 40-control evidence in a test root, never actual approval."""
    pool = copy.deepcopy(env.records) + [synthetic_record(32 + i, status) for i, status in enumerate(
        ["supported"] * 3 + ["contradiction"] * 5)]
    assert len(pool) == 40
    if replace_active:
        env.records[:] = copy.deepcopy(pool)
    packet = module._adapter(env.root).calibration_packet(pool)
    reviews = [review_for(module, packet, pool, label) for label in ("fresh-A", "fresh-B")]
    source = {**env.source, "calibration_ids": [record["id"] for record in pool]}
    for name, value in (("calibration-packet.json", packet), ("calibration-a.json", reviews[0]),
                        ("calibration-b.json", reviews[1]), ("source-review.json", source)):
        save(env.root / name, value)
    frozen = copy.deepcopy(env.frozen)
    frozen.update(packet_sha256=module.digest(packet), calibration_records_sha256=module.digest(pool))
    for name in ("calibration-packet.json", "source-review.json"):
        frozen["files"][name] = module.file_hash(env.root / name)
    save(env.root / "freeze.json", frozen)
    bind_audits(module, env.root, packet, reviews, frozen)
    readiness = copy.deepcopy(env.readiness)
    readiness["calibration"] = module._adapter(env.root).calibration_summary(pool, packet, *reviews)
    assert readiness["calibration"]["passed"] is True
    readiness["calibration_records_sha256"] = module.digest(pool)
    for key, name in module.EVIDENCE_FILES.items():
        readiness["evidence_sha256"][key] = module.digest(module.read_json(env.root / name))
        readiness["evidence_file_sha256"][key] = module.file_hash(env.root / name)
    save(env.root / "readiness.json", readiness)


@pytest.fixture
def env(tmp_path, monkeypatch):
    return evidence_env(a, tmp_path, monkeypatch)


@pytest.fixture
def sample(tmp_path, monkeypatch):
    (tmp_path / "RUBRIC.md").write_text("Synthetic rubric", encoding="utf-8")
    monkeypatch.setattr(a, "HERE", tmp_path)
    records = [synthetic_record()]
    packet = a.calibration_packet(records)
    return records, packet, review_for(a, packet, records)


def test_private_globals_and_v2_projection_unchanged(sample):
    records, packet, left = sample
    old = a.load_private(a.V2 / "adjudication.py")
    old_here, old_validate = old.HERE, old.validate_review
    assert packet["kind"] == a.KIND
    assert packet["items"][0] == old.item_for(records[0]["case"], records[0]["proposal"])
    assert "PRIVATE AUTHOR" not in str(packet)
    right = copy.deepcopy(left)
    right["reviewer"] = "fresh-B"
    assert next(iter(a.consensus(packet, left, right).values()))["status"] == "supported"
    assert a.calibration_summary(records, packet, left, right)["passed"]
    assert old.HERE == old_here and old.validate_review is old_validate
    old_packet = old.calibration_packet(records)
    old_review = copy.deepcopy(left)
    old_review["packet_sha256"] = old.digest(old_packet)
    old_review["assessments"][0].pop("proof_adequacy")
    old_review["assessments"][0].pop("witnesses")
    old.validate_review(old_packet, old_review)
    assert old_packet["kind"] == "wor295-blind-reference-v2"


@pytest.mark.parametrize("proof", sorted(a.PROOF_STATUSES))
def test_proof_diagnostic_never_flips_fidelity_or_gate(sample, proof):
    records, packet, left = sample
    left["assessments"][0]["proof_adequacy"]["status"] = proof
    right = copy.deepcopy(left)
    right["reviewer"] = "fresh-B"
    right["assessments"][0]["proof_adequacy"]["status"] = "insufficient"
    assert a.calibration_summary(records, packet, left, right)["passed"]
    assert next(iter(a.consensus(packet, left, right).values()))["status"] == "supported"


@pytest.mark.parametrize("mutation", ["missing", "extra", "duplicate", "source", "short", "path", "empty_quote"])
def test_contradiction_requires_exact_witness_inventory_and_source(sample, mutation):
    _, packet, review = sample
    row = review["assessments"][0]
    row["status"] = row["obligations"][0]["status"] = "contradiction"
    row["witnesses"] = [witness()]
    if mutation == "missing":
        row["witnesses"] = []
    elif mutation == "extra":
        row["witnesses"].append(witness("extra_semantics"))
    elif mutation == "duplicate":
        row["witnesses"].append(witness())
    elif mutation == "source":
        row["witnesses"][0]["source_quote"] = "invented source quote"
    elif mutation == "empty_quote":
        row["witnesses"][0]["source_quote"] = " "
    elif mutation == "short":
        row["witnesses"][0]["counterexample"] = "wrong"
    else:
        row["witnesses"][0]["paths"] = ["/root_objective"]
    with pytest.raises(ValueError):
        a.validate_review(packet, review)


def test_witness_not_allowed_for_supported_or_unresolved(sample):
    _, packet, review = sample
    for status in ("supported", "unresolved"):
        row = review["assessments"][0]
        row["status"] = row["obligations"][0]["status"] = status
        row["witnesses"] = [witness()]
        with pytest.raises(ValueError, match="witness_inventory"):
            a.validate_review(packet, review)


@pytest.mark.parametrize("mutation", ["missing", "status", "reason", "paths", "pointer"])
def test_proof_shape_required(sample, mutation):
    _, packet, review = sample
    row = review["assessments"][0]
    if mutation == "missing":
        row.pop("proof_adequacy")
    else:
        key, value = {"status": ("status", "supported"), "reason": ("reason", "yes"),
                      "paths": ("paths", []), "pointer": ("paths", ["/goals/0/missing"])}[mutation]
        row["proof_adequacy"][key] = value
    with pytest.raises((ValueError, KeyError)):
        a.validate_review(packet, review)


def test_consensus_failure_even_when_individual_labels_match(sample):
    records, packet, left = sample
    records[0]["expected_status"] = "contradiction"
    right = copy.deepcopy(left)
    right["reviewer"] = "fresh-B"
    left["assessments"][0]["obligations"][0]["status"] = "contradiction"
    right["assessments"][0]["extra_semantics"]["status"] = "contradiction"
    for review, cell in ((left, "o1"), (right, "extra_semantics")):
        review["assessments"][0]["status"] = "contradiction"
        review["assessments"][0]["witnesses"] = [witness(cell)]
    summary = a.calibration_summary(records, packet, left, right)
    assert summary["mismatches"] == []
    assert summary["consensus_counts"] == {"unresolved": 1}
    assert summary["passed"] is False


@pytest.mark.parametrize("goals", [None, [], "bad", [{}], ["bad"]])
def test_unreadable_proposals_preserve_v2_unresolved_convention(sample, goals):
    _, packet, review = sample
    packet["items"][0]["proposal"]["goals"] = goals
    review["packet_sha256"] = a.digest(packet)
    row = review["assessments"][0]
    row.update(status="unresolved", reviewed_goal_indices=[])
    for evidence in [*row["obligations"], row["extra_semantics"], row["proof_adequacy"]]:
        evidence.update(status="unresolved", paths=[""])
    a.validate_review(packet, review)


def test_evaluation_packet_and_summary_use_v3_validator(sample):
    records, packet, left = sample
    case = {**records[0]["case"], "stratum": "test"}
    proposal = records[0]["proposal"]
    plan = {"cases": [case]}
    episodes = [{"case_id": case["id"], "outcome": "completed", "initial_proposal": proposal,
                 "final_proposal": proposal, "contract": {**proposal, "fingerprint": "PRIVATE"}}]
    produced, mapping = a.evaluation_packet(plan, episodes)
    assert produced == packet and len(set(mapping[case["id"]].values())) == 1
    right = copy.deepcopy(left)
    right["reviewer"] = "fresh-B"
    assert a.summarize(plan, episodes, produced, left, right)["admitted_labels"] == {"supported": 1}
    right["assessments"][0].pop("witnesses")
    with pytest.raises(ValueError, match="witnesses_required"):
        a.summarize(plan, episodes, produced, left, right)


@pytest.mark.parametrize("mode", ["coverage", "quarantine", "qualified", "pack"])
def test_evaluation_cli_exit_code_and_archived_result(tmp_path, monkeypatch, capsys, mode):
    monkeypatch.setattr(a, "HERE", tmp_path)
    (tmp_path / "RUBRIC.md").write_text("Synthetic CLI rubric", encoding="utf-8")
    records = [synthetic_record(i) for i in range(24)]
    for i, record in enumerate(records):
        record["case"]["stratum"] = f"stratum-{i // 3}"
    plan = {"cases": [record["case"] for record in records]}
    episodes = [{"case_id": record["case"]["id"], "outcome": "completed",
                 "initial_proposal": record["proposal"], "final_proposal": record["proposal"],
                 "contract": record["proposal"]} for record in records]
    packet, _ = a.evaluation_packet(plan, episodes)
    reviews = [review_for(a, packet, records, label) for label in ("fresh-A", "fresh-B")]
    if mode == "coverage":
        for review in reviews:
            for row in review["assessments"][:5]:
                row["status"] = row["obligations"][0]["status"] = "unresolved"
    elif mode == "quarantine":
        reviews[0]["assessments"][0]["reference_issue"] = "Synthetic material reference defect."
    manifest = {"started_at": 0, "finished_at": 1, "frozen_before": True, "frozen_after": True,
                "route_drift": False, "plan_sha256": a.digest(plan)}
    original_load = a.load_private

    def load(path):
        if Path(path) == tmp_path / "acquire.py":
            return SimpleNamespace(load_campaign=lambda output, *, root: (plan, episodes, manifest))
        return original_load(path)

    monkeypatch.setattr(a, "load_private", load)
    original_write = a.write_new
    monkeypatch.setattr(a, "write_new", lambda path, value, **kwargs:
                        original_write(path, value, root=tmp_path, **kwargs))
    directory = tmp_path / "judgments"
    directory.mkdir()
    arguments = ["pack-evaluation" if mode == "pack" else "evaluate",
                 "--campaign", "reserved24", "--output", "judgments/result.json"]
    if mode != "pack":
        for flag, name, value in (("packet", "packet.json", packet),
                                  ("a", "a.json", reviews[0]), ("b", "b.json", reviews[1])):
            save(directory / name, value)
            arguments.extend(["--" + flag, "judgments/" + name])
    assert a.main(arguments) == (1 if mode in {"coverage", "quarantine"} else 0)
    result = a.read_json(directory / "result.json")
    assert json.loads(capsys.readouterr().out)["sha256"] == a.digest(result)
    if mode == "pack":
        assert result == packet and "reference_gate_passed" not in result
    else:
        assert result["reference_gate_passed"] is (mode == "qualified")
        assert result["acquisition_integrity"]["verified_load"] is True
        if mode == "coverage":
            assert result["resolved"] == 19 and result["quarantined_strata"] == []
        elif mode == "quarantine":
            assert result["resolved"] == 21 and result["quarantined_strata"] == ["stratum-0"]
        else:
            assert result["resolved"] == 24


def test_readiness_recomputed_and_bound(env):
    assert a.build_readiness(env.root) == env.readiness
    assert env.readiness["calibration"]["controls"] == 32
    assert env.readiness["calibration"]["expected_counts"] == {
        "supported": 15, "contradiction": 13, "unresolved": 4}
    assert env.readiness["human_validated"] is env.readiness["production_qualified"] is False
    assert env.frozen["historical_file_count"] == 665
    assert not set(env.frozen["files"]) & a.AFTER_FREEZE


@pytest.mark.parametrize("replace_active", [False, True], ids=["old40_packet", "old40_pool"])
def test_old_forty_controls_cannot_qualify_active_thirty_two_even_resealed(env, replace_active):
    reseal_old_pool(a, env, replace_active=replace_active)
    stored = a.read_json(env.root / "readiness.json")
    assert stored["ready_for_acquisition"] is True and stored["calibration"]["controls"] == 40
    code = "fixture_inventory_invalid" if replace_active else "calibration_packet_changed"
    with pytest.raises(a.EvidenceError, match="^" + code + "$"):
        a._freeze_payload(env.root)
    result = a.build_readiness(env.root)
    assert result["ready_for_acquisition"] is False
    assert result["refusal"] == {"stage": "freeze", "code": code}


@pytest.mark.parametrize("mutation", ["drop", "extra", "change", "relabel"])
def test_selected_record_inventory_and_contents_cannot_drift_after_freeze(env, mutation):
    if mutation == "drop":
        env.records.pop()
    elif mutation == "extra":
        env.records.append(synthetic_record(32))
    elif mutation == "change":
        env.records[0]["proposal"]["goals"][0]["semantic_target"] = "Changed after selection"
    else:
        env.records[0]["expected_status"], env.records[15]["expected_status"] = (
            env.records[15]["expected_status"], env.records[0]["expected_status"])
    # Rebuild the packet to ensure the frozen records, not a stale packet, enforce this boundary.
    save(env.root / "calibration-packet.json", a.calibration_packet(env.records))
    result = a.build_readiness(env.root)
    assert result["ready_for_acquisition"] is False
    assert result["refusal"]["stage"] == "freeze"
    assert result["refusal"]["code"] == (
        "fixture_inventory_invalid" if mutation in {"drop", "extra"} else "freeze_changed")


def test_prefreeze_hidden_ledger_repair_preserves_reservation_and_is_frozen(env):
    original = a.load_private(a.V2 / "fixtures.py")
    assert env.cases != original.evaluation_cases()
    assert [original.public_case(case) for case in env.cases] == [
        original.public_case(case) for case in original.evaluation_cases()]
    assert a._fixture_data(env.root)[0] == env.cases
    assert env.frozen["evaluation_cases_sha256"] == a.digest(env.cases)
    assert env.readiness["evaluation_cases_sha256"] == a.digest(env.cases)
    assert a.build_readiness(env.root)["ready_for_acquisition"] is True


@pytest.mark.parametrize("field", ["id", "track", "stratum", "objective", "context"])
def test_every_reserved_public_field_remains_exact(env, field):
    env.cases[0][field] = {"required_application": "Changed app"} if field == "context" else "changed"
    with pytest.raises(ValueError, match="reserved24_changed"):
        a._fixture_data(env.root)


def test_postfreeze_hidden_ledger_change_still_blocks_readiness(env):
    env.cases[0]["reference"]["obligations"][0]["text"] += " Later hidden edit."
    assert a._reserved_public_matches(env.cases)
    result = a.build_readiness(env.root)
    assert result["ready_for_acquisition"] is False
    assert result["refusal"] == {"stage": "freeze", "code": "freeze_changed"}


def test_archived_source_refusal_does_not_replace_missing_final_audit(env):
    save(env.root / "source-review-initial.json", {**env.source, "approved": False})
    save(env.root / "development-initial.json", {"stage": "synthetic blocked development"})
    (env.root / "source-review.json").unlink()
    result = a.build_readiness(env.root)
    assert result["ready_for_acquisition"] is False
    assert result["refusal"] == {"stage": "evidence", "code": "evidence_missing"}


@pytest.mark.parametrize("name", ["fixtures.py", "adjudication.py", "acquire.py", "RUBRIC.md", "PROTOCOL.md",
                                  "source-review.json", "semantics-evidence.json", "new-source.py"])
def test_frozen_source_and_evidence_changes_block(env, name):
    (env.root / name).write_text("changed after freeze", encoding="utf-8")
    result = a.build_readiness(env.root)
    assert result["ready_for_acquisition"] is False
    assert "changed after freeze" not in json.dumps(result)


@pytest.mark.parametrize("mutation", ["fixture_data", "reserved", "history", "finite_failed", "finite_row_failed"])
def test_current_data_and_history_recomputed(env, monkeypatch, mutation):
    if mutation == "fixture_data":
        env.records[0]["proposal"]["goals"][0]["semantic_target"] = "other"
    elif mutation == "reserved":
        env.cases[0]["objective"] += " changed"
    elif mutation == "history":
        monkeypatch.setattr(a, "historical_snapshot", lambda root: {"changed": "history"})
    elif mutation == "finite_failed":
        env.semantics["all_passed"] = False
    else:
        env.semantics["cases"][0]["passed"] = False
    assert a.build_readiness(env.root)["ready_for_acquisition"] is False


@pytest.mark.parametrize("count", [1, 13, 15])
def test_prefreeze_requires_exactly_fourteen_recomputed_checks(tmp_path, monkeypatch, count):
    def change_checks(root, semantics):
        semantics.update(check_count=count,
                         cases=[{"passed": True, "id": f"test-check-{i}"} for i in range(count)])
        save(root / "semantics-evidence.json", semantics)

    with pytest.raises(a.EvidenceError, match="^finite_semantics_not_passed$"):
        evidence_env(a, tmp_path, monkeypatch, before_freeze=change_checks)
    assert not (a.HERE / "freeze.json").exists()


def test_prefreeze_requires_exact_current_evidence_not_just_fourteen_passes(tmp_path, monkeypatch):
    def change_stored(root, semantics):
        stored = copy.deepcopy(semantics)
        stored["cases"][0]["id"] = "not-the-current-check"
        save(root / "semantics-evidence.json", stored)

    with pytest.raises(a.EvidenceError, match="^finite_semantics_not_passed$"):
        evidence_env(a, tmp_path, monkeypatch, before_freeze=change_stored)
    assert not (a.HERE / "freeze.json").exists()


@pytest.mark.parametrize("mutation", ["missing_hash", "replaced_checker"])
def test_prefreeze_source_approval_requires_current_semantics_hash(tmp_path, monkeypatch, mutation):
    def change_source(root, semantics):
        if mutation == "missing_hash":
            source = a.read_json(root / "source-review.json")
            source.pop("semantics_sha256")
            save(root / "source-review.json", source)
        else:
            (root / "semantics.py").write_text("# checker replaced after source approval\n", encoding="utf-8")

    with pytest.raises(a.EvidenceError, match="^source_review_invalid$"):
        evidence_env(a, tmp_path, monkeypatch, before_freeze=change_source)
    assert not (a.HERE / "freeze.json").exists()


@pytest.mark.parametrize("field", ["fixture_sha256", "rubric_sha256", "semantics_sha256", "case_ids", "calibration_ids",
                                   "blocking_findings", "novelty_confirmed", "semantics_reviewed", "approved"])
def test_source_audit_binding_schema(env, field):
    env.source[field] = False if isinstance(env.source[field], bool) else ["changed"] if isinstance(env.source[field], list) else "changed"
    with pytest.raises(ValueError, match="source_review_invalid"):
        a._source_review(env.source, env.cases, env.records, env.root)


@pytest.mark.parametrize("field", ["case_ids", "calibration_ids"])
def test_source_audit_rejects_mapping_in_place_of_inventory(env, field):
    env.source[field] = {key: True for key in env.source[field]}
    with pytest.raises(ValueError, match="source_review_invalid"):
        a._source_review(env.source, env.cases, env.records, env.root)


@pytest.mark.parametrize("field", ["reviewers", "item_ids"])
def test_witness_audit_rejects_mapping_in_place_of_inventory(env, field):
    env.audit[field] = {key: True for key in env.audit[field]}
    with pytest.raises(ValueError, match="witness_audit_invalid"):
        a._witness_audit(env.audit, env.packet, env.reviews)


@pytest.mark.parametrize("field", ["packet_sha256", "rubric_sha256", "review_sha256", "reviewers", "item_ids",
                                   "approved", "blocking_findings", "read_only", "auditor",
                                   "positive_entailments_checked", "negative_witnesses_checked", "unresolved_alternatives_checked"])
def test_separate_readonly_witness_audit_binding(env, field):
    env.audit[field] = False if isinstance(env.audit[field], bool) else [] if isinstance(env.audit[field], list) else "changed"
    if field == "blocking_findings":
        env.audit[field] = ["blocking"]
    if field == "auditor":
        env.audit[field] = env.reviews[0]["reviewer"]
    save(env.root / "witness-audit.json", env.audit)
    assert a.build_readiness(env.root)["ready_for_acquisition"] is False


@pytest.mark.parametrize("mutation", ["same_session", "prior_c", "prior_session", "attempt", "outputs", "undeclared"])
def test_fresh_provenance_is_required_but_not_attestation(env, mutation):
    row = env.provenance["reviews"][0]
    if mutation == "same_session":
        row["session_id"] = env.provenance["reviews"][1]["session_id"]
    elif mutation == "prior_c":
        row["reviewer"] = "C"
    elif mutation == "prior_session":
        row["prior_cd_session"] = True
    elif mutation == "attempt":
        row["attempt"] = 2
    elif mutation == "outputs":
        row["outputs_seen"] = True
    else:
        env.provenance.pop("declaration_only")
    save(env.root / "provenance.json", env.provenance)
    assert a.build_readiness(env.root)["ready_for_acquisition"] is False


def test_invented_reviews_cannot_qualify_despite_forged_booleans_and_resealed_audits(env):
    env.reviews[0].pop("assessments")
    env.reviews[0].update(passed=True, ready_for_acquisition=True)
    save(env.root / "calibration-a.json", env.reviews[0])
    bind_audits(a, env.root, env.packet, env.reviews, env.frozen)
    result = a.build_readiness(env.root)
    assert result["ready_for_acquisition"] is False
    assert result["refusal"]["stage"] == "calibration"


def test_consensus_failure_blocks_readiness_after_review_hashes_resealed(env):
    index = 15
    row = env.reviews[1]["assessments"][index]
    row["obligations"][0]["status"] = "supported"
    row["extra_semantics"]["status"] = "contradiction"
    row["witnesses"] = [witness("extra_semantics")]
    save(env.root / "calibration-b.json", env.reviews[1])
    bind_audits(a, env.root, env.packet, env.reviews, env.frozen)
    result = a.build_readiness(env.root)
    assert result["calibration"]["mismatches"] == []
    assert result["calibration"]["consensus_mismatches"]
    assert result["ready_for_acquisition"] is False


def test_freeze_cannot_be_created_after_reviews_or_repeated(env):
    with pytest.raises(ValueError, match="freeze_must_precede"):
        a.freeze(env.root)


def test_freeze_refuses_existing_derived_judgments(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "HERE", tmp_path)
    (tmp_path / "judgments").mkdir()
    with pytest.raises(ValueError, match="freeze_must_precede"):
        a.freeze(tmp_path)
    assert not (tmp_path / "freeze.json").exists()


def test_real_fixture_and_finite_semantics_apis_are_compatible():
    cases, records = a._fixture_data(HERE)
    assert len(cases) == 24 and len(records) == 32
    fixtures = a._fixtures(HERE)
    development = {record["id"]: record for record in fixtures.development_records()}
    assert len(development) == 40
    assert all(record == development[record["id"]] for record in records)
    active_ids = {record["id"] for record in records}
    assert set(development) - active_ids == fixtures.CALIBRATION_EXCLUDED_IDS
    assert len(fixtures.CALIBRATION_EXCLUDED_IDS) == 8
    assert set(fixtures.witness_manifest()) == active_ids
    assert len(fixtures.development_witness_manifest()) == 40
    packet = a._adapter(HERE).calibration_packet(records)
    assert packet["kind"] == a.KIND and len(packet["items"]) == 32
    evidence = a._semantics_evidence(HERE)
    assert evidence["all_passed"] is True
    assert evidence["check_count"] == len(evidence["cases"]) == 14
    assert evidence["cases"] == a.load_private(HERE / "semantics.py").witness_checks()
    assert all(case["passed"] is True for case in evidence["cases"])


def test_missing_evidence_typed_refusal_without_sensitive_text(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(a, "HERE", tmp_path)
    result = a.build_readiness(tmp_path)
    assert result["status"] == "not_ready"
    assert result["refusal"] == {"stage": "evidence", "code": "evidence_missing"}
    monkeypatch.setattr(a, "build_readiness", lambda: result)
    original_write = a.write_new
    monkeypatch.setattr(a, "write_new", lambda path, value: original_write(path, value, root=tmp_path))
    assert a.main(["readiness"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "not_ready"
    assert (tmp_path / "readiness.json").is_file()
    assert (tmp_path / "calibration-summary.json").is_file()
    assert a.main(["readiness"]) == 1


def test_exclusive_outputs_and_judgments_only_after_acquisition(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "HERE", tmp_path)
    a.write_new("new.json", {}, root=tmp_path)
    with pytest.raises(FileExistsError):
        a.write_new("new.json", {}, root=tmp_path)
    with pytest.raises(ValueError):
        a.write_new("../escape.json", {}, root=tmp_path)
    with pytest.raises(ValueError, match="post_acquisition"):
        a.write_new("analysis.json", {}, post_acquisition=True, root=tmp_path)
    a.write_new("judgments/analysis.json", {}, post_acquisition=True, root=tmp_path)
    assert not (tmp_path / "analysis.json").exists()
