"""Tests for the WOR-295 reference V3 finite-trace witness checker.

Bounded caveat: the exhaustive identity checks below enumerate only small
bounded domains (state patterns for trace lengths 1..4, event patterns for
lengths 1..3). They are bounded checks against the local definition, not a
proof for arbitrary trace length.
"""
import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "wor295_reference_v3_semantics", Path(__file__).with_name("semantics.py")
)
semantics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(semantics)


def state_trace(*has_p):
    return [{"states": ["p"] if present else []} for present in has_p]


def test_empty_trace_rejected_by_every_query():
    empty = []
    for call in (
        lambda: semantics.at_boundary(empty, "p", 0),
        lambda: semantics.at_end(empty, "p"),
        lambda: semantics.sometime(empty, "p"),
        lambda: semantics.always(empty, "p"),
        lambda: semantics.maintain_from(empty, "p", 0),
        lambda: semantics.strict_precedence(empty, "a", "b"),
    ):
        with pytest.raises(ValueError):
            call()


def test_negative_index_rejected_not_wraparound():
    trace = [{"states": ["p"]}]
    with pytest.raises(ValueError):
        semantics.at_boundary(trace, "p", -1)
    with pytest.raises(ValueError):
        semantics.maintain_from(trace, "p", -1)


def test_out_of_range_index_rejected():
    trace = [{"states": ["p"]}, {"states": []}]
    with pytest.raises(ValueError):
        semantics.at_boundary(trace, "p", 2)
    with pytest.raises(ValueError):
        semantics.maintain_from(trace, "p", 2)
    assert semantics.maintain_from(trace, "p", 1) is False


def test_non_integer_index_rejected():
    trace = [{"states": ["p"]}]
    with pytest.raises(TypeError):
        semantics.at_boundary(trace, "p", 0.0)
    with pytest.raises(TypeError):
        semantics.at_boundary(trace, "p", "0")
    with pytest.raises(TypeError):
        semantics.at_boundary(trace, "p", True)


def test_invalid_layer_and_atom_rejected():
    trace = [{"states": ["p"]}]
    with pytest.raises(ValueError):
        semantics.sometime(trace, "p", layer="facts")
    with pytest.raises(ValueError):
        semantics.sometime(trace, "")
    with pytest.raises(TypeError):
        semantics.sometime(trace, 42)


def test_malformed_positions_rejected():
    with pytest.raises(TypeError):
        semantics.sometime(["p"], "p")
    with pytest.raises(TypeError):
        semantics.sometime([{"states": "p"}], "p")
    with pytest.raises(TypeError):
        semantics.sometime([{"states": [1]}], "p")
    with pytest.raises(ValueError):
        semantics.sometime([{"states": [""]}], "p")


def test_state_and_event_layers_stay_separate():
    trace = [{"states": ["p"], "events": ["e"]}]
    assert semantics.sometime(trace, "p", layer="states") is True
    assert semantics.sometime(trace, "p", layer="events") is False
    assert semantics.sometime(trace, "e", layer="events") is True
    assert semantics.sometime(trace, "e", layer="states") is False


def test_persisting_state_is_not_a_new_event():
    trace = [{"states": ["p"]}, {"states": ["p"]}]
    assert semantics.always(trace, "p") is True
    assert semantics.maintain_from(trace, "p", 0) is True
    assert semantics.sometime(trace, "p", layer="events") is False
    assert semantics.strict_precedence(trace, "p", "p", layer="events") is True


def test_at_end_is_the_final_boundary_only():
    trace = [{"states": ["p"]}, {"states": []}]
    assert semantics.at_boundary(trace, "p", 0) is True
    assert semantics.at_end(trace, "p") is False


def test_terminal_true_does_not_imply_continuous():
    trace = state_trace(True, False, True)
    assert semantics.sometime(trace, "p") is True
    assert semantics.always(trace, "p") is False
    assert semantics.at_end(trace, "p") is True
    assert semantics.maintain_from(trace, "p", 0) is False
    assert semantics.maintain_from(trace, "p", 2) is True


def test_two_states_separately_true_not_simultaneous():
    trace = [{"states": ["p"]}, {"states": ["q"]}]
    assert semantics.sometime(trace, "p") is True
    assert semantics.sometime(trace, "q") is True
    assert semantics.always(trace, "q") is False
    assert semantics.at_end(trace, "p") is False
    assert semantics.at_end(trace, "q") is True


def test_precedence_same_boundary_is_not_strictly_earlier():
    trace = [{"events": ["b", "a"]}]
    assert semantics.strict_precedence(trace, "a", "b") is False


def test_precedence_uses_ordered_boundaries_not_listing_order():
    ordered = [{"events": ["a"]}, {"events": ["b", "a"]}]
    assert semantics.strict_precedence(ordered, "a", "b") is True
    reversed_boundaries = [{"events": ["b", "a"]}, {"events": ["a"]}]
    assert semantics.strict_precedence(reversed_boundaries, "a", "b") is False


def test_precedence_vacuous_without_consequent():
    trace = [{"states": ["a"], "events": []}]
    assert semantics.strict_precedence(trace, "a", "b") is True
    assert semantics.strict_precedence(trace, "b", "a") is True


def test_precedence_first_consequent_criterion_vs_some_pair():
    gap = [{"events": ["b"]}, {"events": ["a"]}, {"events": ["b"]}]
    assert semantics.strict_precedence(gap, "a", "b") is False
    # A "some antecedent before some consequent" reading wrongly passes here,
    # because the later B sees A while the first B does not.
    some_pair = any(
        any("a" in position["events"] for position in gap[:index])
        for index, position in enumerate(gap)
        if "b" in position["events"]
    )
    assert some_pair is True


def test_precedence_repeated_consequent_reuses_earlier_antecedent():
    # Regression: A, B, B passes; no fresh A is required before the second B.
    reused = [{"events": ["a"]}, {"events": ["b"]}, {"events": ["b"]}]
    assert semantics.strict_precedence(reused, "a", "b") is True
    covered = [
        {"events": ["a"]},
        {"events": ["b"]},
        {"events": ["a"]},
        {"events": ["b"]},
    ]
    assert semantics.strict_precedence(covered, "a", "b") is True


def test_precedence_supports_state_layer():
    trace = [{"states": ["a"]}, {"states": ["b"]}]
    assert semantics.strict_precedence(trace, "a", "b", layer="states") is True
    assert semantics.strict_precedence(trace, "b", "a", layer="states") is False


def test_fg_equals_last_p_exhaustive_bounded_lengths_1_to_4():
    # BOUNDED: 2 + 4 + 8 + 16 = 30 state patterns for lengths 1..4 only.
    # FGp on a finite trace holds iff p holds at the last position.
    for length in range(1, 5):
        for mask in range(1 << length):
            trace = [
                {"states": ["p"] if (mask >> index) & 1 else []} for index in range(length)
            ]
            fg_p = any(
                all("p" in trace[j]["states"] for j in range(start, length))
                for start in range(length)
            )
            assert semantics.at_end(trace, "p") == fg_p
            assert semantics.at_boundary(trace, "p", length - 1) == fg_p
            assert semantics.always(trace, "p") == semantics.maintain_from(trace, "p", 0)
            for start in range(length):
                # maintain_from includes the final position, so it implies at_end.
                if semantics.maintain_from(trace, "p", start):
                    assert semantics.at_end(trace, "p") is True
    # Terminal-only witness: FGp true, not maintained from the milestone.
    last_only = state_trace(False, False, True)
    assert semantics.at_end(last_only, "p") is True
    assert semantics.maintain_from(last_only, "p", 0) is False


def test_strict_precedence_definition_exhaustive_bounded_lengths_1_to_3():
    # BOUNDED: 4 + 16 + 64 = 84 event patterns over {a, b} for lengths 1..3 only.
    for length in range(1, 4):
        for code in range(4**length):
            events = []
            for position_index in range(length):
                digit = (code // (4**position_index)) % 4
                events.append(
                    [name for bit, name in ((1, "a"), (2, "b")) if digit & bit]
                )
            trace = [{"events": item} for item in events]
            expected = all(
                any("a" in trace[j]["events"] for j in range(index))
                for index in range(length)
                if "b" in trace[index]["events"]
            )
            assert semantics.strict_precedence(trace, "a", "b") == expected
            first_a = next(
                (index for index, position in enumerate(trace) if "a" in position["events"]),
                None,
            )
            first_b = next(
                (index for index, position in enumerate(trace) if "b" in position["events"]),
                None,
            )
            first_consequent_criterion = first_b is None or (
                first_a is not None and first_a < first_b
            )
            assert semantics.strict_precedence(trace, "a", "b") == first_consequent_criterion


def test_witness_checks_are_serializable_named_cases():
    cases = semantics.witness_checks()
    assert 10 <= len(cases) <= 14
    assert len(cases) == 14
    names = [case["name"] for case in cases]
    assert len(names) == len(set(names))
    for case in cases:
        assert set(case) == {"name", "call", "trace", "expected", "actual", "passed", "note"}
        assert case["expected"] is case["actual"]
        assert case["passed"] is True
        assert isinstance(case["trace"], list) and case["trace"]
        for position in case["trace"]:
            assert set(position) == {"states", "events"}
    json.dumps(cases, sort_keys=True)


def test_build_evidence_is_serializable_and_all_pass():
    payload = semantics.build_evidence()
    assert payload["all_passed"] is True
    assert payload["check_count"] == len(payload["cases"]) == len(semantics.witness_checks())
    json.dumps(payload, sort_keys=True)
    assert semantics.EVIDENCE_PATH.name == "semantics-evidence.json"
    assert semantics.EVIDENCE_PATH.parent == Path(semantics.__file__).resolve().parent


ALIAS_RECORDS = [
    {"entity": "person:alice", "aliases": ["alice", "a.smith"], "namespace": None}
]
DUPLICATE_RECORDS = [
    {"entity": "person:chris.one", "aliases": ["chris"], "namespace": None},
    {"entity": "person:chris.two", "aliases": ["chris"], "namespace": None},
]
NAMESPACED_RECORDS = [
    {"entity": "db-a:1", "aliases": ["1"], "namespace": "db-a"},
    {"entity": "db-b:1", "aliases": ["1"], "namespace": "db-b"},
]


def test_aliases_resolve_to_the_same_authoritative_entity():
    assert semantics.resolve_identity(ALIAS_RECORDS, "alice") == "person:alice"
    assert semantics.resolve_identity(ALIAS_RECORDS, "a.smith") == "person:alice"


def test_same_entity_aliases_across_records_merge_without_selection():
    records = [
        {"entity": "person:alice", "aliases": ["alice"], "namespace": None},
        {"entity": "person:alice", "aliases": ["a.smith"], "namespace": None},
    ]
    assert semantics.resolve_identity(records, "alice") == "person:alice"
    assert semantics.resolve_identity(records, "a.smith") == "person:alice"


def test_duplicate_labels_produce_no_selection():
    assert semantics.resolve_identity(DUPLICATE_RECORDS, "chris") is None


def test_local_ids_in_different_namespaces_stay_separate():
    assert semantics.resolve_identity(NAMESPACED_RECORDS, "1", "db-a") == "db-a:1"
    assert semantics.resolve_identity(NAMESPACED_RECORDS, "1", "db-b") == "db-b:1"
    assert semantics.resolve_identity(NAMESPACED_RECORDS, "1") is None
    assert semantics.resolve_identity(NAMESPACED_RECORDS, "1", "db-c") is None


def test_exact_strings_only_no_similarity_merge():
    records = [
        {"entity": "person:alice", "aliases": ["alice"], "namespace": None},
        {"entity": "person:alicia", "aliases": ["alicia"], "namespace": None},
    ]
    assert semantics.resolve_identity(records, "Alice") is None
    assert semantics.resolve_identity(records, "alic") is None
    assert semantics.resolve_identity(records, "alice") == "person:alice"
    assert semantics.resolve_identity(records, "alicia") == "person:alicia"


def test_unknown_label_returns_none_and_malformed_records_rejected():
    assert semantics.resolve_identity(ALIAS_RECORDS, "nobody") is None
    with pytest.raises(ValueError):
        semantics.resolve_identity(ALIAS_RECORDS, "")
    with pytest.raises(TypeError):
        semantics.resolve_identity([{"entity": None, "aliases": ["x"]}], "x")


def test_malformed_aliases_and_namespaces_rejected_not_reinterpreted():
    # A bare string must not be iterated into single-character aliases.
    with pytest.raises(TypeError):
        semantics.resolve_identity([{"entity": "person:x", "aliases": "abc"}], "a")
    with pytest.raises(TypeError):
        semantics.resolve_identity([{"entity": "person:x", "aliases": b"ab"}], "a")
    with pytest.raises(TypeError):
        semantics.resolve_identity([{"entity": "person:x", "aliases": {"a": "b"}}], "a")
    with pytest.raises(TypeError):
        semantics.resolve_identity([{"entity": "person:x", "aliases": [1]}], "1")
    with pytest.raises(TypeError):
        semantics.resolve_identity(
            [{"entity": "person:x", "aliases": ["a"], "namespace": 42}], "a"
        )
    with pytest.raises(TypeError):
        semantics.resolve_identity(ALIAS_RECORDS, "alice", namespace=42)
    assert semantics.resolve_identity([{"entity": "person:x", "aliases": ()}], "x") is None


def test_malformed_alias_in_unselected_namespace_is_still_rejected():
    with pytest.raises(TypeError):
        semantics.resolve_identity(
            [{"entity": "person:x", "aliases": [1], "namespace": "other"}],
            "x", namespace="selected")
