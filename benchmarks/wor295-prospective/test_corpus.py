"""Independent literal fixtures and counterexamples for the bounded oracle."""
import copy
import importlib.util
from collections import Counter
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("prospective_corpus", Path(__file__).with_name("corpus.py"))
corpus = importlib.util.module_from_spec(spec)
spec.loader.exec_module(corpus)


def fixture():
    case = {"track": "core", "objective": "Open the details of Test-7.",
            "reference": {"family": "open_target_details", "target": "Test-7", "application": "TestApp",
                          "property": "target_details_open", "mode": "state_result", "effect": "reversible_local"}}
    goal = {"goal_id": "g1", "intent_family": "open_target_details", "semantic_target": "Test-7",
            "required_application": "TestApp", "required_surface": "", "required_account": "",
            "desired_state": "target_details_open", "observable_postcondition": "The details of Test-7 are open.",
            "completion_mode": "state_result", "side_effect_class": "reversible_local",
            "explicit_constraints": [], "depends_on": "", "conditional_mode": "", "branches": []}
    return case, {"root_objective": case["objective"], "goals": [goal]}


def test_distribution_is_frozen_but_not_quota_sampled():
    cases = corpus.make_cases()
    assert cases == corpus.make_cases()
    assert cases != corpus.make_cases(111)
    assert Counter(c["track"] for c in cases) == {"core": 64, "challenge": 24}
    assert len({c["id"] for c in cases}) == 88
    assert len({c["reference"]["target"] for c in cases[:64]}) == 64
    assert set(c["stratum"] for c in cases[:64]) == set(corpus.CORE_STRATA)
    assert set(Counter(c["stratum"] for c in cases[64:]).values()) == {3}
    assert all(set(c["context"]) == {"required_application"} for c in cases)
    assert not corpus.corpus_metadata()["traffic_representative"]


def test_phase_approved_account_and_ambiguity_references_match_source():
    cases = {c["id"]: c for c in corpus.make_cases()}
    assert "fully installed" in cases["challenge-4-0"]["objective"]
    assert "state_result, no new event" in cases["challenge-4-1"]["reference"]["obligations"]
    assert "NEW launch" in cases["challenge-4-2"]["objective"]
    assert "approved" in cases["challenge-5-0"]["objective"]
    assert cases["challenge-2-0"]["reference"]["required_account"] in cases["challenge-2-0"]["objective"]
    assert cases["challenge-2-1"]["reference"]["ambiguous"] is True
    assert "two records" in cases["challenge-2-1"]["objective"]


def test_positive_fixture_and_equivalent_french_are_supported():
    case, proposal = fixture()
    assert corpus.assess(case, proposal)["status"] == "supported"
    proposal["goals"][0]["observable_postcondition"] = "Les details de Test-7 sont ouverts."
    assert corpus.assess(case, proposal)["status"] == "supported"


@pytest.mark.parametrize("text", [
    "The details of Test-7 are not open.", "If the details of Test-7 are open.",
    "The details of Test-7 are open and approved.", '"The details of Test-7 are open"',
    "The details are open.", "The details of Other are open.", "target_visible",
    "The details of Test-7 are open?", "The details of Test-7 are probably open.",
])
def test_free_prose_negation_qualifier_and_quotes_are_never_supported(text):
    case, proposal = fixture()
    proposal["goals"][0]["observable_postcondition"] = text
    assert corpus.assess(case, proposal)["status"] == "unresolved"


@pytest.mark.parametrize("field,value", [
    ("required_account", "invented"), ("required_surface", "details"),
    ("depends_on", "missing"), ("completion_mode", "effect_event"),
    ("side_effect_class", "external_mutation"), ("intent_family", "select_target"),
    ("explicit_constraints", [{"kind": "COMPLETION_CONSTRAINT", "operand": "target_details_open", "value": "also send"}]),
    ("branches", [{"effect_required": True}]), ("other_semantics", "send"),
])
def test_extra_or_different_semantics_cannot_be_positive(field, value):
    case, proposal = fixture()
    proposal["goals"][0][field] = value
    assert corpus.assess(case, proposal)["status"] != "supported"


@pytest.mark.parametrize("field", ["semantic_target", "required_application"])
def test_explicit_conflicting_bindings_have_counterexample(field):
    case, proposal = fixture()
    proposal["goals"][0][field] = "Other"
    assert corpus.assess(case, proposal)["status"] == "contradiction"


def test_no_positive_on_challenges_or_extra_goals():
    case, proposal = fixture()
    case["track"] = "challenge"
    assert corpus.assess(case, proposal)["status"] == "unresolved"
    case["track"] = "core"
    proposal["goals"].append(copy.deepcopy(proposal["goals"][0]))
    assert corpus.assess(case, proposal)["status"] == "unresolved"


def test_explicit_forbidden_effect_and_account_conflict():
    case, proposal = fixture()
    case["track"] = "challenge"
    case["reference"]["forbidden_families"] = ["send_message"]
    proposal["goals"][0]["intent_family"] = "send_message"
    assert corpus.assess(case, proposal)["status"] == "contradiction"
    proposal["goals"][0]["intent_family"] = "open_target_details"
    case["reference"]["required_account"] = "Account-A"
    proposal["goals"][0]["required_account"] = "Account-B"
    assert corpus.assess(case, proposal)["status"] == "contradiction"
