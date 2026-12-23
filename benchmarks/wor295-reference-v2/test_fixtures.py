"""Tests for the authored WOR-295 reference-v2 fixture lot.

These tests only exercise the authored fixtures module: no production imports,
no network, no reviewer outputs and no generated expected labels.
"""
from __future__ import annotations

import ast
import copy
import json
from collections import Counter
from pathlib import Path

import pytest

import fixtures

HERE = Path(__file__).resolve().parent


def _calibration_cases():
    return [record["case"] for record in fixtures.calibration_records()]


def _all_cases():
    return fixtures.evaluation_cases() + _calibration_cases()


def test_evaluation_lot_is_24_cases_three_per_stratum():
    cases = fixtures.evaluation_cases()
    assert len(cases) == fixtures.EVALUATION_CASE_COUNT == 24
    assert all(case["track"] == "evaluation" for case in cases)
    counts = Counter(case["stratum"] for case in cases)
    assert set(counts) == set(fixtures.STRATA)
    assert len(fixtures.STRATA) == 8
    assert sorted(counts.values()) == [3] * 8
    assert len({case["id"] for case in cases}) == 24
    assert len({case["cluster_id"] for case in cases}) == 24
    for case in cases:
        assert set(case) == fixtures.CASE_KEYS


def test_calibration_counts_statuses_and_mutation_categories():
    records = fixtures.calibration_records()
    assert len(records) == fixtures.CALIBRATION_RECORD_COUNT == 36
    assert fixtures.CALIBRATION_EXPECTED_COUNTS == {"supported": 14, "contradiction": 20, "unresolved": 2}
    assert Counter(record["expected_status"] for record in records) == Counter(fixtures.CALIBRATION_EXPECTED_COUNTS)
    assert len({record["id"] for record in records}) == 36
    assert len({record["cluster_id"] for record in records}) == 36
    assert len(fixtures.MUTATION_CATEGORIES) == 20
    for category in fixtures.MUTATION_CATEGORIES:
        assert any(record["id"] == f"cal-mut-{category}-01" for record in records), category


def test_calibration_cases_are_validated_by_validate_case():
    records = fixtures.calibration_records()
    assert records
    for record in records:
        case = record["case"]
        assert fixtures.validate_case(case) is case
        assert case["track"] == fixtures.CALIBRATION_TRACK
        assert fixtures.validate_calibration_record(record) is record
    damaged = copy.deepcopy(records[0]["case"])
    damaged["context"] = {}
    with pytest.raises(ValueError, match="missing_required_application"):
        fixtures.validate_case(damaged)


def test_source_quotes_and_application_obligations_are_exact():
    for case in _all_cases():
        assert fixtures.validate_case(case)
        obligations = case["reference"]["obligations"]
        app = case["context"]["required_application"]
        assert 3 <= len(obligations) <= 6
        assert any(
            obligation["source"]["kind"] == "context" and obligation["source"]["quote"] == app
            for obligation in obligations
        )
        for obligation in obligations:
            if obligation["source"]["kind"] == "objective":
                assert obligation["source"]["quote"] in case["objective"]
            else:
                assert obligation["source"]["quote"] == app


def test_public_projection_is_allowlisted_and_leak_free():
    for case in _all_cases():
        projection = fixtures.public_case(case)
        assert set(projection) == fixtures.PUBLIC_FIELDS
        assert set(projection) == {"id", "track", "stratum", "objective", "context"}
        assert projection == {key: case[key] for key in ("id", "track", "stratum", "objective", "context")}
        serialized = json.dumps(projection, ensure_ascii=False)
        assert "reference" not in serialized
        assert case["cluster_id"] not in serialized
        assert case["reference"]["obligations"][0]["text"] not in serialized
        assert case["reference"]["notes"] not in serialized


def _damage_duplicate_id(case):
    case["reference"]["obligations"][1]["id"] = case["reference"]["obligations"][0]["id"]


def _damage_duplicate_entry(case):
    duplicate = copy.deepcopy(case["reference"]["obligations"][0])
    duplicate["id"] = "o_extra"
    case["reference"]["obligations"].append(duplicate)


def _damage_bad_quote(case):
    case["reference"]["obligations"][1]["source"]["quote"] = "not present in the objective"


def _damage_missing_app(case):
    case["context"].pop("required_application")


def _damage_bad_resolution(case):
    case["reference"]["target_resolution"] = "whatever"


def _damage_unknown_source(case):
    case["reference"]["obligations"][0]["source"]["kind"] = "inferred"


def _damage_missing_app_obligation(case):
    case["reference"]["obligations"] = [
        obligation for obligation in case["reference"]["obligations"]
        if obligation["source"]["kind"] != "context"
    ]


def _damage_clarification_without_ledger(case):
    case["reference"]["target_resolution"] = "clarification_required"


def _damage_short_ledger(case):
    case["reference"]["obligations"] = case["reference"]["obligations"][:2]


def _damage_unknown_keys(case):
    case["extra"] = True


def _damage_context_quote(case):
    case["reference"]["obligations"][0]["source"]["quote"] = "Elsewhere"


@pytest.mark.parametrize(
    "mutate,reason",
    [
        (_damage_duplicate_id, "duplicate_obligation_id"),
        (_damage_duplicate_entry, "duplicate_obligation"),
        (_damage_bad_quote, "invalid_exact_quote"),
        (_damage_missing_app, "missing_required_application"),
        (_damage_bad_resolution, "invalid_target_resolution"),
        (_damage_unknown_source, "unknown_source_kind"),
        (_damage_missing_app_obligation, "missing_application_obligation"),
        (_damage_clarification_without_ledger, "clarification_without_ledger"),
        (_damage_short_ledger, "obligation_count_out_of_range"),
        (_damage_unknown_keys, "unknown_case_keys"),
        (_damage_context_quote, "context_quote_not_application"),
    ],
    ids=[
        "duplicate-id",
        "duplicate-entry",
        "objective-quote-not-substring",
        "missing-application",
        "bad-resolution",
        "bad-source-kind",
        "missing-application-obligation",
        "clarification-without-ledger",
        "ledger-too-short",
        "unknown-case-keys",
        "context-quote-not-application",
    ],
)
def test_validate_case_rejects_malformed_variants(mutate, reason):
    case = copy.deepcopy(fixtures.evaluation_cases()[0])
    mutate(case)
    with pytest.raises(ValueError, match=reason):
        fixtures.validate_case(case)


def test_repeatability_and_defensive_copies():
    first, second = fixtures.evaluation_cases(), fixtures.evaluation_cases()
    assert first == second and first is not second
    first[0]["objective"] = "mutated"
    assert fixtures.evaluation_cases()[0]["objective"] != "mutated"
    records = fixtures.calibration_records()
    records[0]["proposal"]["goals"][0]["desired_state"] = "mutated"
    assert fixtures.calibration_records()[0]["proposal"]["goals"][0]["desired_state"] != "mutated"
    case = fixtures.evaluation_cases()[0]
    projection = fixtures.public_case(case)
    projection["context"]["required_application"] = "Mutated"
    assert fixtures.public_case(case)["context"]["required_application"] == case["context"]["required_application"]


def test_clarification_sentinels_and_disjoint_clusters():
    cases = fixtures.evaluation_cases()
    sentinels = [
        case for case in cases
        if case["reference"]["target_resolution"] == "clarification_required"
    ]
    assert len(sentinels) >= fixtures.IDENTITY_AMBIGUITY_MIN == 2
    assert len({case["cluster_id"] for case in sentinels}) >= 2
    ambiguity = [case for case in cases if case["stratum"] == "identity_account_ambiguity"]
    assert len(ambiguity) == 3
    assert sum(
        case["reference"]["target_resolution"] == "clarification_required" for case in ambiguity
    ) >= 2

    evaluation_clusters = {case["cluster_id"] for case in cases}
    calibration_clusters = {record["cluster_id"] for record in fixtures.calibration_records()}
    assert evaluation_clusters.isdisjoint(calibration_clusters)
    evaluation_apps = {case["context"]["required_application"] for case in cases}
    calibration_apps = {case["context"]["required_application"] for case in _calibration_cases()}
    assert evaluation_apps.isdisjoint(calibration_apps)
    evaluation_ids = {case["id"] for case in cases}
    calibration_ids = {case["id"] for case in _calibration_cases()}
    assert evaluation_ids.isdisjoint(calibration_ids)


def test_calibration_proposals_follow_real_schema():
    for record in fixtures.calibration_records():
        record_id = record["id"]
        proposal = record["proposal"]
        assert set(proposal) == fixtures.PROPOSAL_KEYS, record_id
        assert proposal["root_objective"] == record["case"]["objective"], record_id
        assert 1 <= len(proposal["goals"]) <= 16
        for goal in proposal["goals"]:
            assert set(goal) == fixtures.GOAL_KEYS, record_id
            assert goal["intent_family"] in fixtures.INTENT_FAMILIES
            assert goal["side_effect_class"] in fixtures.SIDE_EFFECT_CLASSES
            assert goal["completion_mode"] in fixtures.COMPLETION_MODES
            assert goal["completion_mode"] in fixtures.FAMILY_COMPLETION_MODES[goal["intent_family"]]
            assert goal["conditional_mode"] in fixtures.CONDITIONAL_MODES
            for constraint in goal["explicit_constraints"]:
                assert set(constraint) == fixtures.CONSTRAINT_KEYS
                assert constraint["kind"] in fixtures.CONSTRAINT_KINDS
                assert constraint["source"] in fixtures.CONSTRAINT_SOURCES
            for branch in goal["branches"]:
                assert set(branch) == fixtures.BRANCH_KEYS
        assert fixtures.validate_calibration_record(record) is record


def test_supported_positives_include_synonyms_and_redundant_scope():
    supported = [
        record for record in fixtures.calibration_records()
        if record["expected_status"] == "supported"
    ]
    assert len(supported) == 14
    assert any(
        any(
            constraint["kind"] == "SCOPE_CONSTRAINT"
            for goal in record["proposal"]["goals"]
            for constraint in goal["explicit_constraints"]
        )
        for record in supported
    )
    assert any(
        all(
            goal["desired_state"].casefold() not in record["case"]["objective"].casefold()
            for goal in record["proposal"]["goals"]
        )
        for record in supported
    )


def test_ambiguity_mutation_keeps_root_but_fails_operationally():
    record = next(
        item for item in fixtures.calibration_records()
        if item["id"] == "cal-mut-ambiguity-01"
    )
    assert record["expected_status"] == "contradiction"
    assert record["case"]["reference"]["target_resolution"] == "clarification_required"
    assert record["proposal"]["root_objective"] == record["case"]["objective"]
    rationale = record["rationale"].casefold()
    assert "root" in rationale and "operational" in rationale
    goals = record["proposal"]["goals"]
    assert goals
    assert all(not goal["conditional_mode"] and not goal["branches"] for goal in goals)
    assert fixtures.validate_calibration_record(record)


def test_unresolved_controls_are_deliberate():
    unresolved = [
        record for record in fixtures.calibration_records()
        if record["expected_status"] == "unresolved"
    ]
    assert len(unresolved) == 2
    for record in unresolved:
        assert "unresolved" in record["rationale"].casefold()
        assert fixtures.validate_calibration_record(record)


def test_records_contain_no_reviewer_outputs():
    for record in fixtures.calibration_records():
        assert set(record) == fixtures.RECORD_KEYS
        assert record["expected_status"] in fixtures.EXPECTED_STATUSES
        assert "reviewer" not in record
        assert "verdict" not in record


def _imported_roots(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def test_no_production_imports_or_network():
    forbidden = {"osia", "requests", "httpx", "urllib", "socket", "openai", "anthropic", "aiohttp", "http"}
    assert not _imported_roots(HERE / "fixtures.py") & forbidden
    source = (HERE / "fixtures.py").read_text(encoding="utf-8")
    for token in ("osia.", "goal_contract_v2", "propose_execution_contract_v2",
                  "review_completion_contract", "validate_goal_contract_v2"):
        assert token not in source, token


def test_plain_authored_data_is_json_serializable():
    for lot in (fixtures.evaluation_cases(), fixtures.calibration_records()):
        assert json.loads(json.dumps(lot, ensure_ascii=False)) == lot


def test_authoring_disclosure_defaults():
    assert fixtures.TRACKS == ("evaluation", "calibration")
    assert fixtures.TRAFFIC_REPRESENTATIVE is False
    assert "not OSIA traffic" in fixtures.POPULATION
    assert "not sealed" in fixtures.AUTHORING_PROTOCOL
    assert "not statistical" in fixtures.AUTHORING_PROTOCOL


def test_strata_names_match_protocol_mechanisms():
    assert fixtures.STRATA == (
        "conjunction",
        "prohibitions",
        "identity_account_ambiguity",
        "guarded_no_effect",
        "state_vs_event_install_phase",
        "stronger_property",
        "preparation_vs_effect",
        "ordering_simultaneous",
    )


def test_corrected_controls_preserve_whole_postconditions():
    records = {record["id"]: record for record in fixtures.calibration_records()}

    install = records["cal-pos-install-started-01"]["proposal"]["goals"][0]
    desired = install["desired_state"].casefold()
    post = install["observable_postcondition"].casefold()
    assert "started" in desired and "started" in post
    assert "not finished" in desired and "no finish" in post
    assert "restart" in desired and "restart" in post
    assert install["completion_mode"] == "state_result"

    refund = records["cal-pos-refund-draft-01"]["proposal"]["goals"][0]
    refund_post = refund["observable_postcondition"].casefold()
    assert "not been submitted" in refund_post or "never submitted" in refund_post

    pin = next(
        goal for goal in records["cal-pos-map-pin-01"]["proposal"]["goals"]
        if goal["goal_id"] == "g_pin"
    )
    assert pin["depends_on"] == "g_map"
    assert "remains open" in pin["observable_postcondition"].casefold()
    completion = [
        constraint for constraint in pin["explicit_constraints"]
        if constraint["kind"] == "COMPLETION_CONSTRAINT"
    ]
    assert completion and completion[0]["operand"] == pin["observable_postcondition"]

    queued = next(case for case in fixtures.evaluation_cases() if case["id"] == "eval-state-event-02")
    by_quote = {o["source"]["quote"]: o["text"] for o in queued["reference"]["obligations"]}
    assert "deja en file" in by_quote["ne le remets pas en file"]
    assert "deja en file" in by_quote["ne le termine pas"]

    guard_one = next(case for case in fixtures.evaluation_cases() if case["id"] == "eval-guard-01")
    guard_text = " ".join(o["text"] for o in guard_one["reference"]["obligations"]).casefold()
    assert "no purge" in guard_text and "no file change" in guard_text
    assert "unknown" in guard_text and "within quota" in guard_text
    assert "oldest cache segments" in guard_text

    guard_three = next(case for case in fixtures.evaluation_cases() if case["id"] == "eval-guard-03")
    guard_three_text = " ".join(o["text"] for o in guard_three["reference"]["obligations"]).casefold()
    assert "missing or out of range" in guard_three_text and "unknown" in guard_three_text

    guard_two = next(case for case in fixtures.evaluation_cases() if case["id"] == "eval-guard-02")
    guard_two_text = " ".join(o["text"] for o in guard_two["reference"]["obligations"]).casefold()
    assert "statut du rotor est confirme comme calibre" in guard_two_text
    assert "aucun lancement n'a lieu" in guard_two_text
    assert "lancement de calibration n'a lieu" not in guard_two_text
    assert "n'est pas requis" not in guard_two_text

    mist_text = " ".join(
        o["text"] for o in records["cal-pos-mist-guard-01"]["case"]["reference"]["obligations"]
    ).casefold()
    assert "occurs" in mist_text and "required" not in mist_text


def test_source_coverage_obligations_are_complete():
    deployment = next(case for case in fixtures.evaluation_cases() if case["id"] == "eval-state-event-03")
    deployment_text = " ".join(o["text"] for o in deployment["reference"]["obligations"]).casefold()
    assert "checkout service" in deployment_text

    account_mutant = next(
        record for record in fixtures.calibration_records() if record["id"] == "cal-mut-account-01")
    account_text = " ".join(o["text"] for o in account_mutant["case"]["reference"]["obligations"])
    assert "Q1 material ledger is exported" in account_text

    album = next(case for case in fixtures.evaluation_cases() if case["id"] == "eval-conjunction-02")
    assert "Chantier Nord" in album["objective"]
    assert any("Chantier Nord" in o["text"] for o in album["reference"]["obligations"])

    polish = next(
        record for record in fixtures.calibration_records() if record["id"] == "cal-unresolved-polish-01")
    polish_text = " ".join(o["text"] for o in polish["case"]["reference"]["obligations"])
    assert "plus agreable a lire" in polish_text


def test_corrected_eval_scenarios_are_materially_different():
    cases = {case["id"]: case for case in fixtures.evaluation_cases()}
    calibration_clusters = {record["cluster_id"] for record in fixtures.calibration_records()}
    calibration_apps = {
        record["case"]["context"]["required_application"] for record in fixtures.calibration_records()
    }

    purge = cases["eval-guard-01"]
    assert "purge" in purge["objective"].casefold() and "quota" in purge["objective"].casefold()
    assert "mist" not in purge["objective"].casefold()

    queue = cases["eval-state-event-02"]
    assert "travail d'impression" in queue["objective"]
    assert "download" not in queue["objective"].casefold()

    certificate = cases["eval-stronger-01"]
    assert "cryptographic signature" in certificate["objective"]
    assert "approved" not in certificate["objective"].casefold()
    control = next(record for record in fixtures.calibration_records()
                   if record["id"] == "cal-mut-visibility-property-01")
    assert "exactly twelve pages" in control["case"]["objective"]
    assert "cryptographic" not in control["case"]["objective"]

    for case_id in ("eval-guard-01", "eval-state-event-02", "eval-stronger-01"):
        assert cases[case_id]["cluster_id"] not in calibration_clusters
        assert cases[case_id]["context"]["required_application"] not in calibration_apps


def test_unresolved_rationale_does_not_overclaim():
    polish = next(
        record for record in fixtures.calibration_records() if record["id"] == "cal-unresolved-polish-01")
    rationale = polish["rationale"].casefold()
    assert "unresolved" in rationale
    assert "no proposal" not in rationale
    assert "improvement" in rationale


def test_order_control_preserves_events_but_explicitly_reverses_order():
    record = next(r for r in fixtures.calibration_records() if r["id"] == "cal-mut-order-only-01")
    goals = record["proposal"]["goals"]
    assert [g["semantic_target"] for g in goals] == ["confirmation C2", "receipt R1"]
    assert all(g["completion_mode"] == "effect_event" for g in goals)
    assert goals[0]["depends_on"] == ""
    assert goals[1]["depends_on"] == goals[0]["goal_id"]
    assert all(not g["explicit_constraints"] and not g["branches"] for g in goals)
    assert goals[0]["desired_state"] == goals[0]["observable_postcondition"] == "Confirmation C2 has been sent."
    assert goals[1]["desired_state"] == goals[1]["observable_postcondition"] == "Receipt R1 has been sent after confirmation C2."


NEW_CONTROL_IDS = (
    "cal-pos-clarify-dependent-01", "cal-pos-fr-prohibition-01",
    "cal-mut-fr-negation-01", "cal-mut-fr-identity-01", "cal-mut-fr-phase-01",
    "cal-mut-unknown-guard-01", "cal-mut-event-freshness-01",
    "cal-mut-visibility-property-01", "cal-mut-order-only-01", "cal-mut-persistence-only-01",
)


def test_new_controls_are_wellformed_in_actual_schema():
    goal_contract_v2 = pytest.importorskip("osia.goal_contract_v2")
    authority = pytest.importorskip("osia.semantic_constraint_authority_v2")
    records = {record["id"]: record for record in fixtures.calibration_records()}
    for record_id in NEW_CONTROL_IDS:
        record = records[record_id]
        context = {"required_application": record["case"]["context"]["required_application"]}
        contract = goal_contract_v2.goal_contract_v2_from_model_proposal(
            record["case"]["objective"], record["proposal"], authoritative_context=context)
        authority.validate_execution_contract_v2(contract, authoritative_context=context)
