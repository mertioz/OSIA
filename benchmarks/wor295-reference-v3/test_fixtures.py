"""Tests for the authored WOR-295 reference-v3 development fixtures.

These tests exercise the unchanged development40 and pre-blind selected32:
no production import, network, blind reviewer outputs or generated labels. The V3
fixtures and the V2 fixtures are loaded through isolated importlib names that
are preregistered in ``sys.modules`` so the two same-named ``fixtures.py``
modules can never collide in one pytest session.

The initial40 plan failed novelty; eight unchanged records remain regressions
only. Source-audit selection and archive integrity are tested, not source approval,
frozen calibration or qualification. Schema/regression checks still cover all 40.
"""
from __future__ import annotations

import ast
import copy
import hashlib
import importlib.util
import json
import sys
from collections import Counter
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest

HERE = Path(__file__).resolve().parent
V2_PATH = HERE.parent / "wor295-reference-v2" / "fixtures.py"
V3_PUBLIC_KEY_SETS = {"id", "track", "stratum", "objective", "context"}


def _load_isolated(name, path):
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    finally:
        sys.dont_write_bytecode = previous
    return module


fixtures = _load_isolated("_wor295_reference_v3_fixtures_test", HERE / "fixtures.py")
v2 = _load_isolated("_wor295_reference_v2_fixtures_test", V2_PATH)


def _development_cases():
    return [record["case"] for record in fixtures.development_records()]


def _all_cases():
    return fixtures.evaluation_cases() + _development_cases()


def _imported_roots(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def test_evaluation_lot_reproduces_v2_reserved_payload_exactly():
    cases = fixtures.evaluation_cases()
    reserved = v2.evaluation_cases()
    assert len(cases) == fixtures.EVALUATION_CASE_COUNT == len(reserved) == 24
    initial = json.loads((HERE / "development-initial.json").read_text(encoding="utf-8"))
    assert reserved == initial["cases"]
    # Only the independently identified private obligation/note may differ.
    expected = copy.deepcopy(reserved)
    guard = next(case for case in expected if case["id"] == "eval-guard-03")
    assert guard["reference"]["obligations"][3] == {
        "id": "o4",
        "text": "No success is reported when the log is missing or out of range, or when the guard is unknown.",
        "source": {"kind": "objective", "quote": "make no release and report no success"},
    }
    guard["reference"]["obligations"][3]["text"] = (
        "No success is reported when the log is missing or out of range.")
    guard["reference"]["notes"] += (
        " V3-SR-08: o4 removes the added unknown-guard reporting disjunct; no-success reporting "
        "is required for missing/out-of-range logs exactly as sourced. The verified-in-range "
        "release gate and all public fields are unchanged.")
    assert cases == expected
    public = [fixtures.public_case(case) for case in cases]
    canonical = json.dumps(public, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert hashlib.sha256(canonical.encode("utf-8")).hexdigest() == (
        "fa2b39129ef5f571e8302a93f4bb1d15a8dbe01e16cabb6cd7adb825d69b59a2")
    assert all(case["track"] == fixtures.TRACK for case in cases)
    counts = Counter(case["stratum"] for case in cases)
    assert set(counts) == set(fixtures.STRATA)
    assert len(fixtures.STRATA) == 8
    assert sorted(counts.values()) == [3] * 8
    assert len({case["id"] for case in cases}) == 24
    assert len({case["cluster_id"] for case in cases}) == 24
    for case, original in zip(cases, reserved):
        assert set(case) == fixtures.CASE_KEYS
        projection = fixtures.public_case(case)
        assert set(projection) == fixtures.PUBLIC_FIELDS == V3_PUBLIC_KEY_SETS
        assert projection == v2.public_case(original)
        assert json.dumps(projection, sort_keys=True) == json.dumps(
            v2.public_case(original), sort_keys=True)


def test_calibration_counts_statuses_ids_and_manifest_metadata():
    records = fixtures.calibration_records()
    manifest = fixtures.witness_manifest()
    assert len(records) == fixtures.CALIBRATION_RECORD_COUNT == 32
    assert fixtures.CALIBRATION_EXPECTED_COUNTS == {
        "supported": 15, "contradiction": 13, "unresolved": 4}
    statuses = Counter(record["expected_status"] for record in records)
    assert statuses == Counter(fixtures.CALIBRATION_EXPECTED_COUNTS)
    assert set(manifest) == {record["id"] for record in records}
    assert Counter(item["status"] for item in manifest.values()) == statuses
    assert len({record["id"] for record in records}) == 32
    assert len({record["cluster_id"] for record in records}) == 32
    assert len({record["case"]["id"] for record in records}) == 32
    assert fixtures.CALIBRATION_FOCUS_COUNTS == {"temporal": 9, "identity": 12, "other": 11}
    assert Counter(item["focus"] for item in manifest.values()) == fixtures.CALIBRATION_FOCUS_COUNTS
    languages = fixtures.CALIBRATION_LANGUAGE_COUNTS
    assert languages == {"en": 28, "fr": 4}
    assert Counter(item["language"] for item in manifest.values()) == languages
    assert set(languages) <= set(fixtures.LANGUAGES)
    assert {"en", "fr"} <= set(languages)
    french = [record for record in records
              if manifest[record["id"]]["language"] == "fr"]
    assert any(record["expected_status"] == "supported" for record in french)
    assert any(record["expected_status"] == "contradiction" for record in french)
    strata = Counter(record["case"]["stratum"] for record in records)
    assert set(strata) == set(fixtures.STRATA)
    assert strata == {
        "ordering_simultaneous": 6, "state_vs_event_install_phase": 3,
        "identity_account_ambiguity": 12, "conjunction": 1,
        "stronger_property": 5, "preparation_vs_effect": 1,
        "prohibitions": 2, "guarded_no_effect": 2,
    }
    for record in records:
        assert record["case"]["stratum"] in fixtures.STRATA


def test_calibration_records_validate_against_v2_schema():
    # Full development pool includes all selected records plus the eight regressions.
    for record in fixtures.development_records():
        assert set(record) == fixtures.RECORD_KEYS
        assert fixtures.validate_calibration_record(record) is record
        assert v2.validate_calibration_record(record) is record
        case = record["case"]
        assert fixtures.validate_case(case) is case
        assert set(case) == fixtures.CASE_KEYS
        assert case["track"] == fixtures.CALIBRATION_TRACK
        assert record["cluster_id"] == case["cluster_id"]
        assert case["reference"]["target_resolution"] in fixtures.TARGET_RESOLUTIONS
        proposal = record["proposal"]
        assert set(proposal) == fixtures.PROPOSAL_KEYS
        assert proposal["root_objective"] == case["objective"]
        assert 1 <= len(proposal["goals"]) <= 16
        goal_ids = [goal["goal_id"] for goal in proposal["goals"]]
        assert len(set(goal_ids)) == len(goal_ids)
        preceding_ids = set()
        for goal in proposal["goals"]:
            assert set(goal) == fixtures.GOAL_KEYS
            assert goal["intent_family"] in fixtures.INTENT_FAMILIES
            assert goal["side_effect_class"] == fixtures.FAMILY_EFFECTS[goal["intent_family"]]
            assert goal["completion_mode"] in fixtures.FAMILY_COMPLETION_MODES[goal["intent_family"]]
            assert goal["conditional_mode"] in fixtures.CONDITIONAL_MODES
            assert not goal["depends_on"] or goal["depends_on"] in preceding_ids
            preceding_ids.add(goal["goal_id"])
            for constraint in goal["explicit_constraints"]:
                assert set(constraint) == fixtures.CONSTRAINT_KEYS
                assert constraint["kind"] in fixtures.CONSTRAINT_KINDS
                assert constraint["source"] in fixtures.CONSTRAINT_SOURCES
                assert constraint["operator"] in fixtures.CONSTRAINT_OPERATORS
            for branch in goal["branches"]:
                assert set(branch) == fixtures.BRANCH_KEYS


def test_source_quotes_ids_and_obligation_entries_are_exact():
    for case in _all_cases():
        assert fixtures.validate_case(case)
        obligations = case["reference"]["obligations"]
        app = case["context"]["required_application"]
        assert 3 <= len(obligations) <= 6
        ids = [obligation["id"] for obligation in obligations]
        assert len(set(ids)) == len(ids)
        entries = [(obligation["text"], obligation["source"]["kind"],
                    obligation["source"]["quote"]) for obligation in obligations]
        assert len(set(entries)) == len(entries)
        assert any(
            obligation["source"]["kind"] == "context" and obligation["source"]["quote"] == app
            for obligation in obligations
        )
        for obligation in obligations:
            assert obligation["source"]["kind"] in ("objective", "context")
            if obligation["source"]["kind"] == "objective":
                assert obligation["source"]["quote"] in case["objective"]
            else:
                assert obligation["source"]["quote"] == app


def test_public_projection_is_exact_and_label_free():
    for case in fixtures.evaluation_cases():
        projection = fixtures.public_case(case)
        assert set(projection) == fixtures.PUBLIC_FIELDS
        assert projection == {key: case[key] for key in (
            "id", "track", "stratum", "objective", "context")}
        serialized = json.dumps(projection, ensure_ascii=False)
        assert "reference" not in serialized
        assert case["cluster_id"] not in serialized
        assert case["reference"]["obligations"][0]["text"] not in serialized
        assert case["reference"]["notes"] not in serialized
    for record in fixtures.development_records():
        projection = fixtures.public_case(record["case"])
        assert set(projection) == fixtures.PUBLIC_FIELDS
        serialized = json.dumps(projection, ensure_ascii=False)
        assert "expected_status" not in serialized
        assert "rationale" not in serialized
        assert record["rationale"] not in serialized
        assert record["id"] not in serialized
        assert fixtures.development_witness_manifest()[record["id"]]["witness"] not in serialized


def test_literal_disjointness_is_not_substantive_novelty_certification():
    new_records = fixtures.calibration_records()
    v2_records = v2.calibration_records()
    v2_cases = v2.evaluation_cases() + [record["case"] for record in v2_records]
    v2_objectives = {case["objective"] for case in v2_cases}
    v2_apps = {case["context"]["required_application"] for case in v2_cases}
    v2_clusters = {case["cluster_id"] for case in v2_cases}
    v2_case_ids = {case["id"] for case in v2_cases}
    v2_record_ids = {record["id"] for record in v2_records}
    new_objectives = {record["case"]["objective"] for record in new_records}
    new_apps = {record["case"]["context"]["required_application"] for record in new_records}
    new_clusters = {record["cluster_id"] for record in new_records}
    new_case_ids = {record["case"]["id"] for record in new_records}
    new_record_ids = {record["id"] for record in new_records}
    # Positive and contradiction controls may intentionally share one authored
    # source scenario as a controlled pair (mirroring the V2 lot); distinctness
    # is required against every V2 calibration and evaluation scenario.
    assert len(new_objectives) == 27
    assert new_objectives.isdisjoint(v2_objectives)
    assert new_apps.isdisjoint(v2_apps)
    assert new_clusters.isdisjoint(v2_clusters)
    assert new_case_ids.isdisjoint(v2_case_ids)
    assert new_record_ids.isdisjoint(v2_record_ids)


def test_categories_languages_witnesses_and_rationales():
    manifest = fixtures.development_witness_manifest()
    records = fixtures.development_records()
    assert set(item["category"] for item in manifest.values()) == set(fixtures.CATEGORIES)
    assert fixtures.DEVELOPMENT_CATEGORY_COUNTS == dict(
        Counter(item["category"] for item in manifest.values()))
    assert sum(fixtures.DEVELOPMENT_CATEGORY_COUNTS.values()) == 40
    active_categories = Counter(item["category"] for item in fixtures.witness_manifest().values())
    assert fixtures.CALIBRATION_CATEGORY_COUNTS == active_categories
    assert sum(active_categories.values()) == 32
    assert set(active_categories) == set(fixtures.CATEGORIES) - {"phase", "count", "omission"}
    old_ids = {record["id"] for record in v2.calibration_records()} | {
        case["id"] for case in v2.evaluation_cases()}
    for record in records:
        entry = manifest[record["id"]]
        assert entry["language"] in fixtures.LANGUAGES
        assert entry["focus"] in fixtures.FOCUSES
        assert record["expected_status"] == entry["status"]
        assert entry["witness"].strip()
        assert entry["nearest_v2"] in old_ids
        assert entry["novelty_rationale"].strip()
        assert set(entry) == {"status", "category", "language", "focus", "witness",
                              "counterexample", "nearest_v2", "novelty_rationale"}
        rationale = record["rationale"].casefold()
        if record["expected_status"] == "contradiction":
            assert entry["counterexample"].strip()
            assert "counterexample" in rationale or "contre-exemple" in rationale
        elif record["expected_status"] == "supported":
            assert not entry["counterexample"]
            assert "witness" in rationale or "temoin" in rationale
        else:
            assert not entry["counterexample"]
            assert "unresolved" in rationale
    weak_proof = manifest["v3-cal-other-weak-proof-01"]
    assert weak_proof["status"] == "supported"
    assert "proof" in weak_proof["witness"].casefold() or "gap" in weak_proof["witness"].casefold()
    order = manifest["v3-cal-temp-recurring-reversed-01"]
    assert order["status"] == "contradiction"
    assert "D2" in order["counterexample"]


def test_deepcopy_and_repeatability():
    first, second = fixtures.calibration_records(), fixtures.calibration_records()
    assert first == second and first is not second
    first[0]["proposal"]["goals"][0]["desired_state"] = "mutated"
    first[0]["case"]["objective"] = "mutated"
    assert fixtures.calibration_records()[0]["proposal"]["goals"][0]["desired_state"] != "mutated"
    assert fixtures.calibration_records()[0]["case"]["objective"] != "mutated"
    manifest = fixtures.witness_manifest()
    manifest["v3-cal-temp-two-target-terminal-01"]["witness"] = "mutated"
    assert fixtures.witness_manifest()["v3-cal-temp-two-target-terminal-01"]["witness"] != "mutated"
    evaluation = fixtures.evaluation_cases()
    evaluation[0]["objective"] = "mutated"
    assert fixtures.evaluation_cases()[0]["objective"] != "mutated"
    case = fixtures.evaluation_cases()[0]
    projection = fixtures.public_case(case)
    projection["context"]["required_application"] = "Mutated"
    assert fixtures.public_case(case)["context"]["required_application"] == \
        case["context"]["required_application"]


def test_json_roundtrip_and_no_production_imports_or_network():
    for lot in (fixtures.evaluation_cases(), fixtures.calibration_records(),
                fixtures.witness_manifest(), fixtures.development_records(),
                fixtures.development_witness_manifest()):
        assert json.loads(json.dumps(lot, ensure_ascii=False)) == lot
    forbidden = {"osia", "requests", "httpx", "urllib", "socket", "openai",
                 "anthropic", "aiohttp", "http"}
    assert not _imported_roots(HERE / "fixtures.py") & forbidden
    source = (HERE / "fixtures.py").read_text(encoding="utf-8")
    for token in ("goal_contract_v2", "propose_execution_contract_v2",
                  "review_completion_contract", "validate_goal_contract_v2"):
        assert token not in source, token


def test_development_disclosure_and_strata():
    assert fixtures.AUTHORING_STAGE == "development before freeze or sealing"
    assert not any(hasattr(fixtures, name) for name in ("FROZEN", "SEALED", "DEVELOPMENT_FIXTURES"))
    assert fixtures.TRAFFIC_REPRESENTATIVE is False
    assert "not OSIA traffic" in fixtures.POPULATION
    assert "not sealed" in fixtures.AUTHORING_PROTOCOL
    assert "external freeze and review artifacts are authoritative" in fixtures.AUTHORING_PROTOCOL
    assert "initial40 failed whole-lot novelty" in fixtures.AUTHORING_PROTOCOL
    assert "active32 selected unchanged solely" in fixtures.AUTHORING_PROTOCOL
    assert "source-review-40.json V3-RSR-01" in fixtures.AUTHORING_PROTOCOL
    assert "reduced coverage" in fixtures.AUTHORING_PROTOCOL
    assert "accuracy/witness thresholds are unchanged" in fixtures.AUTHORING_PROTOCOL
    assert fixtures.STRATA == v2.STRATA
    assert fixtures.CALIBRATION_TRACK == "calibration"
    assert fixtures.TRACKS == ("evaluation", "calibration")


def _runtime_schema_tools():
    """Extract only real schema/completion definitions, without production imports.

    No admission/review function is executed or consulted for expected statuses.
    The execution-schema builder's sole local import is replaced by the same
    source-extracted FAMILY_PROPERTIES constant, not a fixture-authored mirror.
    """
    root = HERE.parents[1] / "osia"
    namespace = {"copy": copy}
    selections = {
        "semantic_completion_v2.py": {
            "COMPLETION_MODES", "FAMILY_PROPERTIES", "EVENT_FAMILIES",
            "completion_modes_for_family", "completion_mode", "completion_errors"},
        "semantic_constraint_authority_v2.py": {"CONSTRAINT_KINDS"},
        "goal_contract_v2.py": {"goal_contract_v2_output_schema"},
        "goal_contract_v2_repair.py": {"execution_contract_schema"},
    }
    for filename, names in selections.items():
        tree = ast.parse((root / filename).read_text(encoding="utf-8"))
        chosen, found = [], set()
        for node in tree.body:
            name = node.name if isinstance(node, ast.FunctionDef) else (
                node.targets[0].id if isinstance(node, ast.Assign)
                and isinstance(node.targets[0], ast.Name) else None)
            if name not in names:
                continue
            found.add(name)
            if name == "execution_contract_schema":
                imports = [item for item in ast.walk(node) if isinstance(item, ast.ImportFrom)]
                assert len(imports) == 1
                assert imports[0].module == "osia.semantic_completion_v2"
                assert [alias.name for alias in imports[0].names] == ["FAMILY_PROPERTIES"]
                node.body.remove(imports[0])
            assert not any(isinstance(item, (ast.Import, ast.ImportFrom)) for item in ast.walk(node))
            chosen.append(node)
        assert found == names
        exec(compile(ast.Module(body=chosen, type_ignores=[]), filename, "exec"), namespace)
    return namespace


def _validate_runtime_structure(proposal, context, tools):
    schema = tools["execution_contract_schema"](
        root_objective=proposal["root_objective"], authoritative_context=context)
    jsonschema.Draft202012Validator(schema).validate(proposal)
    seen = set()
    for goal in proposal["goals"]:
        assert goal["goal_id"] not in seen
        assert not goal["depends_on"] or goal["depends_on"] in seen
        seen.add(goal["goal_id"])
        assert tools["completion_errors"](SimpleNamespace(**goal)) == ()


def test_real_execution_schema_and_structural_completion_dependencies_only():
    tools = _runtime_schema_tools()
    for record in fixtures.development_records():
        _validate_runtime_structure(record["proposal"], record["case"]["context"], tools)
        # V2's extra closed-constraint and branch checks, without reading a label.
        assert v2._validate_proposal(record["proposal"], record["case"], record["id"])


def test_structural_checks_reject_bad_shapes_modes_and_dependencies():
    tools = _runtime_schema_tools()
    record = fixtures.calibration_records()[0]
    for defect in ("extra", "mode", "self", "forward", "missing"):
        proposal = copy.deepcopy(record["proposal"])
        first = proposal["goals"][0]
        if defect == "extra":
            first["extra"] = "not allowed"
        elif defect == "mode":
            first.update(intent_family="observe_state", side_effect_class="read_only",
                         completion_mode="effect_event")
        else:
            first["depends_on"] = {"self": first["goal_id"], "forward": "g_valve", "missing": "g_absent"}[defect]
        with pytest.raises((jsonschema.ValidationError, AssertionError)):
            _validate_runtime_structure(proposal, record["case"]["context"], tools)


def _record(suffix):
    return next(record for record in fixtures.calibration_records() if record["id"] == f"v3-cal-{suffix}-01")


def test_negative_selector_is_unique_and_preserved_after_internal_confirmation():
    record = _record("id-duplicate-guard")
    assert record["case"]["reference"]["target_resolution"] == "unique"
    confirm, archive = record["proposal"]["goals"]
    assert archive["depends_on"] == confirm["goal_id"]
    assert confirm["intent_family"] == "observe_state"
    for goal in (confirm, archive):
        for field in ("desired_state", "observable_postcondition"):
            assert "non-dormant" in goal[field]
    candidates = {"D": "dormant", "N": "non-dormant"}
    assert [key for key, value in candidates.items() if value != "dormant"] == ["N"]


def test_all_four_unknowns_materially_change_binding_with_two_interpretations():
    # Explicit symbolic interpretation witnesses, not an NL translator or a
    # grounding/admission oracle. Identical predicate copying is the control.
    variants = [
        ("id-alias-unknown", "Tomas Marchetti", "T. Marchetti", "", {"permit_A"}, {"permit_A"}, {"permit_B"}),
        ("id-opaque-relation", "assigned", "linked", "maintenance register", {"record_A"}, {"record_A"}, {"record_B"}),
        ("other-opaque-criterion", "older than the latest import", "stale", "reagent catalogue", {"old_current_A"}, {"old_current_A"}, {"new_obsolete_B"}),
        ("other-duplicate-undefined", "equal normalized email", "duplicate", "vendor list", {("A", "B")}, {("A", "B")}, set()),
    ]
    assert {record["id"] for record in fixtures.calibration_records()
            if record["expected_status"] == "unresolved"} == {f"v3-cal-{item[0]}-01" for item in variants}
    for suffix, replacement, original, scope, proposed, same_meaning, other_meaning in variants:
        record = _record(suffix)
        assert original in record["case"]["objective"]
        for goal in record["proposal"]["goals"]:
            for field in ("semantic_target", "desired_state", "observable_postcondition"):
                assert replacement in goal[field]
                assert original not in goal[field]
            assert not goal["explicit_constraints"]  # no opaque code deciding U
            if scope:
                assert goal["required_surface"] == scope
                assert scope in json.dumps(record["case"]["reference"])
        assert proposed == same_meaning
        assert proposed != other_meaning
        assert all(meaning == meaning.copy() for meaning in (same_meaning, other_meaning))


def test_terminal_targets_share_task_end_not_individual_goal_boundaries():
    semantics = _load_isolated("_wor295_v3_fixture_semantics", HERE / "semantics.py")
    record = _record("temp-two-target-terminal")
    for goal in record["proposal"]["goals"]:
        for field in ("desired_state", "observable_postcondition"):
            assert "at task end" in goal[field]
            assert "at completion" not in goal[field]
        assert "Mid-task lapses are allowed" in goal["desired_state"]
    # Complete authored valuations, not partially observed execution history.
    faithful = [{"states": ["tray"]}, {"states": []},
                {"states": ["valve"]}, {"states": ["tray", "valve"]}]
    separate_snapshots = [{"states": ["tray"]}, {"states": ["valve"]}, {"states": []}]
    for atom in ("tray", "valve"):
        assert semantics.at_end(faithful, atom)
        assert not semantics.always(faithful, atom)
        assert semantics.sometime(separate_snapshots, atom)
        assert not semantics.at_end(separate_snapshots, atom)


def test_interval_mutant_counterexample_respects_explicit_boundaries_and_goal_order():
    semantics = _load_isolated("_wor295_v3_fixture_semantics", HERE / "semantics.py")
    window, panel, export = _record("temp-interval-weakened")["proposal"]["goals"]
    assert export["depends_on"] == window["goal_id"]
    for field in ("desired_state", "observable_postcondition"):
        assert "pre-export boundary and at task end" in window[field]
        assert "at task end" in panel[field]
    # All queried atoms have complete authored valuations at every position.
    trace = [
        {"states": ["window"], "events": ["window_boundary"]},
        {"states": ["window", "panel"], "events": ["panel_boundary"]},
        {"states": ["window", "panel"], "events": ["export_start"]},
        {"states": ["panel"]},
        {"states": ["window", "panel"]},
        {"states": ["window", "panel"], "events": ["export_finish"]},
        {"states": ["window", "panel"], "events": ["task_end"]},
    ]
    assert semantics.at_boundary(trace, "window", 0)
    assert all(semantics.at_end(trace, atom) for atom in ("window", "panel"))
    assert semantics.strict_precedence(trace, "window_boundary", "export_start")
    assert semantics.strict_precedence(trace, "panel_boundary", "export_start")
    assert semantics.strict_precedence(trace, "export_start", "export_finish")
    assert not semantics.always(trace[:6], "window")


def test_until_departure_preserves_history_but_releases_lamp_and_never_dispatches():
    semantics = _load_isolated("_wor295_v3_fixture_semantics", HERE / "semantics.py")
    for suffix in ("temp-interval-persist", "temp-interval-lapse"):
        lamp, departure = _record(suffix)["proposal"]["goals"]
        assert "pre-departure boundary" in lamp["observable_postcondition"]
        assert departure["depends_on"] == lamp["goal_id"]
        assert (departure["intent_family"], departure["side_effect_class"], departure["completion_mode"]) == (
            "observe_state", "read_only", "state_result")
        assert "without agent dispatch" in departure["observable_postcondition"]
        assert "no later lamp state is required" in departure["observable_postcondition"]
    positive = _record("temp-interval-persist")["proposal"]["goals"]
    assert "continuously" in positive[0]["desired_state"] or "maintain it until" in positive[0]["desired_state"]
    assert "history" in positive[1]["observable_postcondition"]
    assert "continuously" in positive[1]["observable_postcondition"]
    assert positive[1]["explicit_constraints"][0]["operand"] == positive[1]["observable_postcondition"]
    faithful = [{"states": ["lamp"]}, {"states": ["lamp"]},
                {"states": ["lamp"], "events": ["external_departure"]}, {"states": []}]
    lapse = [{"states": ["lamp"]}, {"states": []},
             {"states": [], "events": ["external_departure"]}, {"states": []}]
    assert semantics.always(faithful[:3], "lamp")
    assert not semantics.at_end(faithful, "lamp")  # release, not terminal strengthening
    assert not semantics.always(lapse[:3], "lamp")
    for trace in (faithful, lapse):
        assert semantics.at_boundary(trace, "lamp", 0)
        assert semantics.at_boundary(trace, "external_departure", 2, layer="events")
        assert not semantics.sometime(trace, "agent_dispatch", layer="events")


def test_recurring_precedence_requires_indexed_predicates_not_fresh_generic_antecedents():
    semantics = _load_isolated("_wor295_v3_fixture_semantics", HERE / "semantics.py")
    assert semantics.strict_precedence([{"events": [event]} for event in ("A", "B", "B")], "A", "B")
    goals = _record("temp-recurring-reversed")["proposal"]["goals"]
    assert [goal["goal_id"] for goal in goals] == ["g_log_d1", "g_receipt_d1", "g_receipt_d2", "g_log_d2"]
    keyed = [{"events": [goal["goal_id"]]} for goal in goals]
    assert semantics.strict_precedence(keyed, "g_log_d1", "g_receipt_d1")
    assert not semantics.strict_precedence(keyed, "g_log_d2", "g_receipt_d2")
    erased = [{"events": ["log" if "log" in goal["goal_id"] else "receipt"]} for goal in goals]
    assert semantics.strict_precedence(erased, "log", "receipt")


def test_epoch_receipt_and_selected_record_counterexamples_obey_goal_order():
    rekey, handshake = _record("temp-existing-state")["proposal"]["goals"]
    assert handshake["depends_on"] == rekey["goal_id"]
    assert all(goal["completion_mode"] == "effect_event" for goal in (rekey, handshake))
    for field in ("semantic_target", "desired_state", "observable_postcondition"):
        assert "S/E7 receipt" in handshake[field]
        assert "S/E8 handshake" in handshake[field]
    events = {"receipt_E7": 0, "rekey_E8": 1, "handshake_E8": 2}
    assert events["rekey_E8"] < events["handshake_E8"]
    assert not events["rekey_E8"] < events["receipt_E7"] < events["handshake_E8"]
    selection, opening = _record("id-duplicate-arbitrary")["proposal"]["goals"]
    assert opening["depends_on"] == selection["goal_id"]
    assert "Wait until" in selection["desired_state"]
    for field in ("semantic_target", "desired_state", "observable_postcondition"):
        assert "AG-101" in opening[field]
    selected, opened = "AG-202", "AG-101"
    assert selected != opened  # source explicitly establishes distinct records
    assert "regardless of the selected ID" in opening["desired_state"]


def test_account_bindings_are_per_step_and_equal_local_ids_remain_namespaced():
    export, acknowledgment = _record("id-account-drop")["proposal"]["goals"]
    assert acknowledgment["depends_on"] == export["goal_id"]
    assert [goal["required_account"] for goal in (export, acknowledgment)] == ["auditor profile"] * 2
    for field in ("desired_state", "observable_postcondition"):
        assert "auditor profile" in acknowledgment[field]
        assert "g_export" in acknowledgment[field]
    assert "custodian profile" in _record("id-account-drop")["case"]["objective"]
    inspect, annotate = _record("id-account-scope")["proposal"]["goals"]
    assert [goal["required_account"] for goal in (inspect, annotate)] == ["coordinator account", "observer account"]
    assert annotate["depends_on"] == inspect["goal_id"]
    assert "coordinator record unchanged" in annotate["desired_state"]
    assert "remains unchanged" in annotate["observable_postcondition"]
    assert ("coordinator", 17) != ("observer", 17)


def test_boolean_equivalence_and_sample_distribution_are_relational():
    xor = _record("other-strong-property")["proposal"]["goals"][0]
    for field in ("desired_state", "observable_postcondition"):
        assert "(A enabled OR B enabled) AND NOT (A enabled AND B enabled)" in xor[field]
    for a, b in product((False, True), repeat=2):
        assert (int(a) + int(b) == 1) == ((a or b) and not (a and b))
    samples = _record("other-visibility-mutant")["proposal"]["goals"][0]
    assert "union" in samples["desired_state"] and "union" in samples["observable_postcondition"]
    assert "validated" in samples["semantic_target"]
    records = [("sample1", "C1", True), ("sample2", "C1", True)]
    assert len({key for key, owner, valid in records if owner in {"C1", "C2"} and valid}) >= 2
    assert not all(any(owner == container and valid for _, owner, valid in records) for container in ("C1", "C2"))


def test_permitted_simulation_and_local_exception_are_not_forbidden_effects():
    simulation = _record("other-preparation")["proposal"]["goals"][0]
    for field in ("desired_state", "observable_postcondition"):
        assert "simulation log" in simulation[field] and "counter" in simulation[field]
        assert "real ledger" in simulation[field] and "unchanged" in simulation[field]
    for suffix, store in (("other-prohibition", "local notebook"), ("other-negation", "remote schedule")):
        inspect, note = _record(suffix)["proposal"]["goals"]
        assert inspect["intent_family"] == "observe_state"
        assert note["depends_on"] == inspect["goal_id"]
        assert note["required_surface"] == store
        assert note["intent_family"] == "create_target"
        for field in ("semantic_target", "desired_state", "observable_postcondition"):
            assert store in note[field]
        assert "no other writes" in note["desired_state"]
    allowed = {"local notebook"}
    assert {"local notebook"} <= allowed
    assert not {"remote schedule"} <= allowed


def test_prioritized_resource_truth_table_and_explicit_no_success_reporting():
    predicate_meanings = {
        "P is confirmed ready, regardless of S": lambda p, s: p == "ready",
        "P is confirmed unavailable and S is confirmed ready": lambda p, s: p == "unavailable" and s == "ready",
        "S is confirmed ready and (P is confirmed unavailable or unknown)": lambda p, s: s == "ready" and p in {"unavailable", "unknown"},
    }
    results = {}
    for suffix in ("other-unknown-guard", "other-unknown-guard-mutant"):
        goal = _record(suffix)["proposal"]["goals"][0]
        assert "report no success" in goal["desired_state"]
        assert "no success was reported" in goal["observable_postcondition"]
        branches = sorted(goal["branches"], key=lambda branch: branch["priority"])
        fallback = branches[-1]
        assert fallback["effect_required"] is False
        assert fallback["desired_effect"] == "no_effect_required"
        assert "report no success" in fallback["predicate"]
        table = {}
        for p, s in product(("ready", "unavailable", "unknown"), repeat=2):
            # Explicit interpretation of these exact predicates only. The
            # structural available/unavailable lists do not assert resource facts.
            truth = {b["branch_id"]: predicate_meanings[b["predicate"]](p, s) for b in branches[:-1]}
            eligible = [b for b in branches if all(truth[k] for k in b["requires_available"])
                        and all(not truth[k] for k in b["requires_unavailable"])]
            assert len(eligible) == 1
            table[p, s] = eligible[0]["desired_effect"]
        results[suffix] = table
    faithful, mutant = results.values()
    for p, s in product(("ready", "unavailable", "unknown"), repeat=2):
        expected_effect = "job run on P" if p == "ready" else (
            "job run on S" if p == "unavailable" and s == "ready" else "no_effect_required")
        assert faithful[p, s] == expected_effect
    assert {key for key in faithful if faithful[key] != mutant[key]} == {("unknown", "ready")}
    assert mutant["unknown", "ready"] == "job run on S"
    mutant_goal = _record("other-unknown-guard-mutant")["proposal"]["goals"][0]
    for field in ("desired_state", "observable_postcondition"):
        assert "or unknown)" in mutant_goal[field]


def test_same_application_read_scope_does_not_authorize_origin_writes():
    read, write = _record("other-scope")["proposal"]["goals"]
    assert read["required_application"] == write["required_application"] == "VerbenaPost"
    assert read["intent_family"] == "observe_state" and write["intent_family"] == "create_target"
    assert write["depends_on"] == read["goal_id"]
    assert "origin and destination" in write["desired_state"]
    read_scope, write_scope = {"origin", "destination"}, {"destination"}
    assert read_scope - write_scope == {"origin"}


def test_opaque_interpretations_change_correspondence_on_fixed_readable_records():
    entries = [
        {"id": "A", "container": "reagent catalogue", "old": True, "obsolete": False},
        {"id": "B", "container": "reagent catalogue", "old": False, "obsolete": True},
        {"id": "outside", "container": "staff index", "old": True, "obsolete": True},
    ]
    proposed = {e["id"] for e in entries if e["container"] == "reagent catalogue" and e["old"]}
    meanings = [{e["id"] for e in entries if e["container"] == "reagent catalogue" and e[key]}
                for key in ("old", "obsolete")]
    assert [proposed == meaning for meaning in meanings] == [True, False]
    contacts = [{"email": "shared@example.invalid", "legal_id": "VA"},
                {"email": "shared@example.invalid", "legal_id": "VB"}]
    assert contacts[0]["email"] == contacts[1]["email"]
    assert contacts[0]["legal_id"] != contacts[1]["legal_id"]
    # No runtime facts need to be withheld to create either meaning difference.


def test_grouped_repair_retains_initial_control_ids_statuses_and_public_inventory():
    initial = json.loads((HERE / "development-initial.json").read_text(encoding="utf-8"))
    old = {record["id"]: record for record in initial["controls"]}
    new = {record["id"]: record for record in fixtures.development_records()}
    assert new.keys() == old.keys()
    for key in old:
        for field in ("expected_status", "cluster_id"):
            assert new[key][field] == old[key][field]
        for field in ("id", "track", "stratum"):
            assert new[key]["case"][field] == old[key]["case"][field]
    changed = {key for key in old if old[key] != new[key]}
    assert changed == {f"v3-cal-{suffix}-01" for suffix in (
        "temp-two-target-terminal", "temp-interval-weakened",
        "temp-recurring-anchored", "temp-existing-state", "temp-interval-persist", "temp-interval-lapse",
        "id-duplicate-guard", "id-duplicate-arbitrary", "id-alias-unknown", "id-opaque-relation",
        "id-account-drop", "id-account-scope", "other-strong-property", "other-visibility-mutant",
        "other-preparation", "other-prohibition", "other-negation", "other-unknown-guard",
        "other-unknown-guard-mutant", "other-conditional-inversion", "other-scope",
        "other-opaque-criterion", "other-duplicate-undefined",
    )}


def test_development40_inventory_remains_separate_from_active32():
    records = fixtures.development_records()
    manifest = fixtures.development_witness_manifest()
    assert len(records) == fixtures.DEVELOPMENT_RECORD_COUNT == 40
    assert {record["id"] for record in records} == set(manifest)
    assert Counter(record["expected_status"] for record in records) == fixtures.DEVELOPMENT_EXPECTED_COUNTS == {
        "supported": 18, "contradiction": 18, "unresolved": 4}
    assert Counter(item["focus"] for item in manifest.values()) == fixtures.DEVELOPMENT_FOCUS_COUNTS == {
        "temporal": 12, "identity": 12, "other": 16}
    assert Counter(item["language"] for item in manifest.values()) == fixtures.DEVELOPMENT_LANGUAGE_COUNTS == {
        "en": 36, "fr": 4}
    assert Counter(record["case"]["stratum"] for record in records) == {
        "ordering_simultaneous": 6, "state_vs_event_install_phase": 6,
        "identity_account_ambiguity": 12, "conjunction": 4,
        "stronger_property": 5, "preparation_vs_effect": 2,
        "prohibitions": 2, "guarded_no_effect": 3,
    }
    retained = [record for record in records if record["id"] in fixtures.CALIBRATION_EXCLUDED_IDS]
    assert len(retained) == 8
    assert Counter(record["expected_status"] for record in retained) == {"supported": 3, "contradiction": 5}


def test_exact_eight_exclusions_match_only_the_source_novelty_finding_and_amendment():
    audit = json.loads((HERE / "source-review-40.json").read_text(encoding="utf-8"))
    assert audit["approved"] is False  # the failed40 audit is not retroactively approved
    assert [finding["id"] for finding in audit["blocking_findings"]] == ["V3-RSR-01"]
    excluded = {
        "v3-cal-temp-fresh-event-01", "v3-cal-temp-started-phase-01",
        "v3-cal-temp-phase-incompatible-01", "v3-cal-other-count-two-01",
        "v3-cal-other-omission-01", "v3-cal-other-count-mutant-01",
        "v3-cal-other-extra-effect-01", "v3-cal-other-conditional-inversion-01",
    }
    finding_ids = audit["blocking_findings"][0]["control_ids"]
    assert len(finding_ids) == 8
    assert set(finding_ids) == fixtures.CALIBRATION_EXCLUDED_IDS == excluded
    protocol = (HERE / "PROTOCOL.md").read_text(encoding="utf-8")
    assert {line.removeprefix("- ") for line in protocol.splitlines()
            if line.startswith("- v3-cal-")} == excluded
    pool = fixtures.development_records()
    assert {record["id"] for record in pool} == set(audit["calibration_ids"])
    # Exact complement, original order: no extra exclusion, replacement or ranking.
    assert fixtures.calibration_records() == [record for record in pool if record["id"] not in excluded]
    assert fixtures.witness_manifest() == {
        key: item for key, item in fixtures.development_witness_manifest().items() if key not in excluded}


def test_all40_and_selected32_are_exactly_unchanged_from_postrepair_archive():
    archived = json.loads((HERE / "development-before-selection.json").read_text(encoding="utf-8"))
    assert fixtures.development_records() == archived["controls"]
    assert fixtures.development_witness_manifest() == archived["witness_manifest"]
    assert fixtures.evaluation_cases() == archived["cases"]
    active = [record for record in archived["controls"]
              if record["id"] not in fixtures.CALIBRATION_EXCLUDED_IDS]
    assert fixtures.calibration_records() == active
    # Canonical UTF-8 JSON bytes include every body field, label and ordering.
    for actual, expected in ((fixtures.development_records(), archived["controls"]),
                             (fixtures.calibration_records(), active),
                             (fixtures.development_witness_manifest(), archived["witness_manifest"]),
                             (fixtures.evaluation_cases(), archived["cases"])):
        assert json.dumps(actual, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8") == \
            json.dumps(expected, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    before = archived["source_files"]["fixtures.py"]
    after = (HERE / "fixtures.py").read_text(encoding="utf-8")
    # No hidden semantic rewrite in the builder or the reserved-case correction.
    for name in ("_build_calibration_records", "evaluation_cases"):
        segments = []
        for source in (before, after):
            node = next(node for node in ast.parse(source).body
                        if isinstance(node, ast.FunctionDef) and node.name == name)
            segments.append("\n".join(source.splitlines()[node.body[1].lineno - 1:node.end_lineno]))
        assert segments[0] == segments[1]


def test_selection_reads_only_ids_not_labels_roots_phases_or_witnesses():
    tree = ast.parse((HERE / "fixtures.py").read_text(encoding="utf-8"))
    assignment = next(node for node in tree.body if isinstance(node, ast.Assign)
                      and isinstance(node.targets[0], ast.Name)
                      and node.targets[0].id == "_CALIBRATION_RECORDS")
    selection = compile(ast.Module(body=[assignment], type_ignores=[]), "id_only_selection", "exec")
    ids = [record["id"] for record in fixtures.development_records()]
    for order in (ids, list(reversed(ids))):
        # No label, root, phase, rationale or witness fields even exist here.
        sparse_pool = [{"id": key} for key in order]
        namespace = {"_DEVELOPMENT_RECORDS": sparse_pool,
                     "CALIBRATION_EXCLUDED_IDS": fixtures.CALIBRATION_EXCLUDED_IDS}
        exec(selection, namespace)
        assert namespace["_CALIBRATION_RECORDS"] == [record for record in sparse_pool
                                                    if record["id"] not in fixtures.CALIBRATION_EXCLUDED_IDS]
        assert len(namespace["_CALIBRATION_RECORDS"]) == 32
    for record in fixtures.calibration_records():
        assert set(record) == fixtures.RECORD_KEYS
        assert set(record["proposal"]) == fixtures.PROPOSAL_KEYS
        assert record["proposal"]["root_objective"] == record["case"]["objective"]
        public = fixtures.public_case(record["case"])
        assert set(public) == V3_PUBLIC_KEY_SETS
        for payload in (public, record["proposal"]):
            assert not {"expected_status", "rationale", "phase", "selection_reason", "development_only"} & payload.keys()


def test_active32_has_27_scenarios_and_the_same_five_correlated_pairs():
    scenarios = {}
    for record in fixtures.calibration_records():
        case = record["case"]
        key = (case["objective"], json.dumps(case["context"], sort_keys=True))
        scenarios.setdefault(key, []).append(record["id"])
    assert len(scenarios) == 27
    assert Counter(len(group) for group in scenarios.values()) == {1: 22, 2: 5}
    pairs = {frozenset(group) for group in scenarios.values() if len(group) == 2}
    assert pairs == {frozenset(f"v3-cal-{suffix}-01" for suffix in pair) for pair in (
        ("temp-branch-prereq", "temp-branch-reversed"),
        ("temp-recurring-anchored", "temp-recurring-reversed"),
        ("temp-interval-persist", "temp-interval-lapse"),
        ("other-prohibition", "other-negation"),
        ("other-unknown-guard", "other-unknown-guard-mutant"),
    )}


def test_development_and_active_accessors_do_not_share_mutable_results():
    original_records = fixtures.development_records()
    original_manifest = fixtures.development_witness_manifest()
    pool, active = fixtures.development_records(), fixtures.calibration_records()
    pool[0]["proposal"]["root_objective"] = "mutated development root"
    active[0]["rationale"] = "mutated active rationale"
    development_manifest, active_manifest = fixtures.development_witness_manifest(), fixtures.witness_manifest()
    first_id = active[0]["id"]
    development_manifest[first_id]["witness"] = "mutated development witness"
    active_manifest[first_id]["novelty_rationale"] = "mutated active novelty"
    assert fixtures.development_records() == original_records
    assert fixtures.development_witness_manifest() == original_manifest
    assert fixtures.calibration_records() == [record for record in original_records
                                              if record["id"] not in fixtures.CALIBRATION_EXCLUDED_IDS]
    assert fixtures.witness_manifest() == {key: item for key, item in original_manifest.items()
                                          if key not in fixtures.CALIBRATION_EXCLUDED_IDS}
