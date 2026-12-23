"""Finite-trace witness checker for WOR-295 reference V3 semantics.

Semantic unit evidence only. This module compares exact facts across nonempty
finite traces and records hand-authored witnesses; it is NOT a natural-language
classifier and NOT a general model checker.

Retrieved sources used for the semantics:
- De Giacomo & Vardi, "Linear Temporal Logic and Linear Dynamic Logic on Finite
  Traces" (LTLf), IJCAI 2013:
  https://www.cs.rice.edu/~vardi/papers/ijcai13.pdf
- PDDL3 trajectory constraints, Definition 3:
  https://www.cs.yale.edu/homes/dvm/papers/pddl-ipc5.pdf

Trace model
-----------
A trace is a nonempty finite sequence of positions:
    [{"states": ["p"], "events": ["e"]}, {...}, ...]
State facts and explicit events live in separate layers ("states", "events")
so a persisting state is never counted as a new event occurrence. Keys are
optional; a missing layer means no facts. Facts are exact strings: queries
never normalize, translate, classify or infer text.
These are complete authored valuations for the queried atoms, not partial
observations. Absence denotes false only inside this controlled symbolic model.

Indexing
--------
Positions are indexed 0..len(trace)-1. Empty traces, negative indices and
out-of-range indices are rejected instead of silently using Python's -1
wraparound. `start` in maintain_from follows the same rule.

API
---
at_boundary(trace, atom, index, *, layer="states")
at_end(trace, atom, *, layer="states")
sometime(trace, atom, *, layer="states")
always(trace, atom, *, layer="states")
maintain_from(trace, atom, start, *, layer="states")
strict_precedence(trace, antecedent, consequent, *, layer="events")
resolve_identity(records, label, namespace=None)
witness_checks() -> list of serializable witness case mappings
"""
from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVIDENCE_PATH = HERE / "semantics-evidence.json"

LAYER_STATES = "states"
LAYER_EVENTS = "events"
_LAYERS = (LAYER_STATES, LAYER_EVENTS)

__all__ = (
    "EVIDENCE_PATH",
    "LAYER_EVENTS",
    "LAYER_STATES",
    "always",
    "at_boundary",
    "at_end",
    "build_evidence",
    "main",
    "maintain_from",
    "resolve_identity",
    "sometime",
    "strict_precedence",
    "witness_checks",
)


def _facts(position: Mapping, layer: str) -> frozenset[str]:
    return frozenset(position.get(layer, ()))


def _validate_trace(trace) -> None:
    if isinstance(trace, (str, bytes)) or not isinstance(trace, Sequence):
        raise TypeError("trace must be a nonempty sequence of position mappings")
    if len(trace) == 0:
        raise ValueError("trace must be nonempty (finite traces have at least one position)")
    for position_index, position in enumerate(trace):
        if not isinstance(position, Mapping):
            raise TypeError(
                f"position {position_index} must be a mapping such as "
                "{'states': [...], 'events': [...]}"
            )
        for layer in _LAYERS:
            if layer not in position:
                continue
            facts = position[layer]
            if not isinstance(facts, (list, tuple, set, frozenset)):
                raise TypeError(
                    f"position {position_index}[{layer!r}] must be a collection of strings"
                )
            for fact in facts:
                if not isinstance(fact, str):
                    raise TypeError(
                        f"position {position_index}[{layer!r}] must contain only strings"
                    )
                if not fact:
                    raise ValueError(
                        f"position {position_index}[{layer!r}] must not contain empty strings"
                    )


def _validate_layer(layer) -> None:
    if layer not in _LAYERS:
        raise ValueError(f"layer must be one of {_LAYERS!r}, got {layer!r}")


def _validate_atom(atom, name: str = "atom") -> None:
    if not isinstance(atom, str):
        raise TypeError(f"{name} must be a string, got {type(atom).__name__}")
    if not atom:
        raise ValueError(f"{name} must be a nonempty string")


def _validate_index(index, size: int, name: str = "index") -> int:
    if isinstance(index, bool) or not isinstance(index, int):
        raise TypeError(f"{name} must be an integer, got {type(index).__name__}")
    if index < 0:
        raise ValueError(
            f"{name} must be >= 0; negative indices are not Python wraparound (got {index})"
        )
    if index >= size:
        raise ValueError(f"{name} {index} is out of range for a trace of {size} position(s)")
    return index


def at_boundary(trace, atom: str, index: int, *, layer: str = LAYER_STATES) -> bool:
    """True iff `atom` is present in `layer` at position `index`.

    Positions are the 0-based boundaries of the finite trace; a negative or
    out-of-range index raises instead of wrapping.
    """
    _validate_trace(trace)
    _validate_atom(atom)
    _validate_layer(layer)
    _validate_index(index, len(trace))
    return atom in _facts(trace[index], layer)


def at_end(trace, atom: str, *, layer: str = LAYER_STATES) -> bool:
    """True iff `atom` is present in `layer` at the final position (terminal)."""
    _validate_trace(trace)
    _validate_atom(atom)
    _validate_layer(layer)
    return at_boundary(trace, atom, len(trace) - 1, layer=layer)


def sometime(trace, atom: str, *, layer: str = LAYER_STATES) -> bool:
    """True iff `atom` occurs in `layer` at one or more positions."""
    _validate_trace(trace)
    _validate_atom(atom)
    _validate_layer(layer)
    return any(atom in _facts(position, layer) for position in trace)


def always(trace, atom: str, *, layer: str = LAYER_STATES) -> bool:
    """True iff `atom` is present in `layer` at every position."""
    _validate_trace(trace)
    _validate_atom(atom)
    _validate_layer(layer)
    return all(atom in _facts(position, layer) for position in trace)


def maintain_from(trace, atom: str, start: int, *, layer: str = LAYER_STATES) -> bool:
    """True iff `atom` is present in `layer` at every position >= `start`.

    `start` must be a valid 0-based position (0 <= start < len(trace)) and is
    the caller's milestone. Terminal truth alone (at_end) does not imply
    maintenance from an earlier milestone. The converse does hold: because the
    final position is included in the range, maintain_from(...) True implies
    at_end(...) True for the same trace and layer.
    """
    _validate_trace(trace)
    _validate_atom(atom)
    _validate_layer(layer)
    _validate_index(start, len(trace), "start")
    return all(atom in _facts(position, layer) for position in trace[start:])


def strict_precedence(trace, antecedent: str, consequent: str, *, layer: str = LAYER_EVENTS) -> bool:
    """Strict precedence: some antecedent must occur before the first consequent.

    Semantics (existence of an earlier antecedent for the first occurrence):
    - Vacuity: if the consequent never occurs in `layer`, the result is True.
    - Criterion: the first occurrence of the consequent must have an antecedent
      at a strictly earlier position; equivalently, some antecedent must occur
      before the first consequent. Antecedents are not consumed, so that one
      earlier antecedent also covers every later occurrence of the consequent:
      a trace A, B, B passes without a fresh A before the second B.
    - What fails: only requiring an antecedent before some consequent (in
      B, A, B the later B sees A, but the first B does not). The first
      consequent occurrence is the criterion, not any later pair.
    - Strictness: an antecedent in the same position does not count as earlier,
      so simultaneous events never satisfy precedence.
    - Layer: defaults to explicit events; pass layer="states" to apply the same
      rule to state facts.
    """
    _validate_trace(trace)
    _validate_atom(antecedent, "antecedent")
    _validate_atom(consequent, "consequent")
    _validate_layer(layer)
    antecedent_seen = False
    for position in trace:
        facts = _facts(position, layer)
        if consequent in facts and not antecedent_seen:
            return False
        if antecedent in facts:
            antecedent_seen = True
    return True


def resolve_identity(records, label: str, namespace: str | None = None) -> str | None:
    """Resolve an exact label to its single authoritative entity, else None.

    Records are symbolic mappings {"entity": str, "aliases": [str],
    "namespace": str | None}. Matching is exact string equality only: there is
    no similarity, normalization or inference, so different strings are never
    equated to different people. A query without a namespace sees only
    namespace-free aliases; a namespaced query sees only aliases in that same
    namespace, keeping local IDs like "1" separate across namespaces. If the
    label matches more than one entity (duplicate labels), the result is None:
    no selection is made. Malformed records are rejected instead of being
    reinterpreted: `aliases` must be a list/tuple/set/frozenset of nonempty
    strings (a bare string is not a collection of aliases, since iterating it
    would silently match single characters), and `namespace` must be a string
    or None.
    """
    _validate_atom(label, "label")
    if namespace is not None:
        _validate_atom(namespace, "namespace")
    matched: set[str] = set()
    for record in records:
        if not isinstance(record, Mapping):
            raise TypeError("each identity record must be a mapping")
        entity = record.get("entity")
        _validate_atom(entity, "record['entity']")
        record_namespace = record.get("namespace")
        if record_namespace is not None:
            _validate_atom(record_namespace, "record['namespace']")
        aliases = record.get("aliases", ())
        if not isinstance(aliases, (list, tuple, set, frozenset)):
            raise TypeError(
                "record['aliases'] must be a collection of strings; "
                "a single string is not a collection of aliases"
            )
        for alias in aliases:
            _validate_atom(alias, "record alias")
        if namespace is None:
            if record_namespace is not None:
                continue
        elif record_namespace != namespace:
            continue
        for alias in aliases:
            if alias == label:
                matched.add(entity)
    return next(iter(matched)) if len(matched) == 1 else None


def _snapshot(trace) -> list[dict]:
    return [
        {
            LAYER_STATES: list(position.get(LAYER_STATES, ())),
            LAYER_EVENTS: list(position.get(LAYER_EVENTS, ())),
        }
        for position in trace
    ]


def witness_checks() -> list[dict]:
    """Return the hand-authored witness cases as serializable mappings.

    Every case records the exact call, the checked trace (normalized), expected
    and actual booleans, whether they match, and a short note. The traces are
    independent hand-authored examples, never generated from a classifier.
    """
    cases: list[dict] = []

    def record(name: str, trace, call: str, expected: bool, actual: bool, note: str) -> None:
        cases.append(
            {
                "name": name,
                "call": call,
                "trace": _snapshot(trace),
                "expected": bool(expected),
                "actual": bool(actual),
                "passed": bool(expected) == bool(actual),
                "note": note,
            }
        )

    milestone = [{"states": ["p"]}, {"states": []}, {"states": ["p"]}]
    record(
        "p_true_at_milestone_boundary",
        milestone,
        "at_boundary(trace, 'p', 0)",
        True,
        at_boundary(milestone, "p", 0),
        "P is true at the milestone boundary (index 0).",
    )
    record(
        "p_false_at_middle_boundary",
        milestone,
        "at_boundary(trace, 'p', 1)",
        False,
        at_boundary(milestone, "p", 1),
        "P is false in the middle boundary.",
    )
    record(
        "p_true_at_terminal_boundary",
        milestone,
        "at_end(trace, 'p')",
        True,
        at_end(milestone, "p"),
        "Terminal check: P holds at the final boundary.",
    )
    record(
        "p_not_continuously_maintained",
        milestone,
        "maintain_from(trace, 'p', 0)",
        False,
        maintain_from(milestone, "p", 0),
        "Continuous maintenance from the milestone fails because the middle boundary lacks P.",
    )

    separate = [{"states": ["p"]}, {"states": ["q"]}]
    record(
        "separate_state_p_occurs",
        separate,
        "sometime(trace, 'p')",
        True,
        sometime(separate, "p"),
        "The first of two separate states is true at boundary 0.",
    )
    record(
        "separate_state_q_terminal",
        separate,
        "at_end(trace, 'q')",
        True,
        at_end(separate, "q"),
        "The second state is true at the terminal boundary.",
    )
    record(
        "separate_state_p_not_terminal",
        separate,
        "at_end(trace, 'p')",
        False,
        at_end(separate, "p"),
        "P occurred earlier but is not true at the final boundary: the two states are never simultaneous.",
    )

    persistent = [{"states": ["p"], "events": []}, {"states": ["p"], "events": []}]
    record(
        "persistent_state_maintained",
        persistent,
        "maintain_from(trace, 'p', 0)",
        True,
        maintain_from(persistent, "p", 0),
        "P persists across boundaries where no event is recorded.",
    )
    record(
        "persistence_is_not_an_event",
        persistent,
        "sometime(trace, 'p', layer='events')",
        False,
        sometime(persistent, "p", layer=LAYER_EVENTS),
        "The state fact P is never listed as an event occurrence.",
    )

    simultaneous = [{"events": ["b", "a"]}]
    record(
        "simultaneous_events_not_strictly_earlier",
        simultaneous,
        "strict_precedence(trace, 'a', 'b')",
        False,
        strict_precedence(simultaneous, "a", "b"),
        "Events listed in reverse inside one boundary are simultaneous: not strictly earlier.",
    )

    ordered = [{"events": ["a"]}, {"events": ["b", "a"]}]
    record(
        "ordered_boundaries_reversed_listing",
        ordered,
        "strict_precedence(trace, 'a', 'b')",
        True,
        strict_precedence(ordered, "a", "b"),
        "Boundaries stay ordered even when events inside the later boundary are listed in reverse.",
    )

    vacuous = [{"states": [], "events": []}]
    record(
        "precedence_vacuous_without_consequent",
        vacuous,
        "strict_precedence(trace, 'a', 'b')",
        True,
        strict_precedence(vacuous, "a", "b"),
        "No consequent occurrence: strict precedence holds vacuously.",
    )

    gap = [{"events": ["b"]}, {"events": ["a"]}, {"events": ["b"]}]
    record(
        "repeated_consequent_first_missing_prior",
        gap,
        "strict_precedence(trace, 'a', 'b')",
        False,
        strict_precedence(gap, "a", "b"),
        "The first B has no earlier A even though a later B does: the criterion is the first consequent occurrence, not any later pair.",
    )

    reused = [{"events": ["a"]}, {"events": ["b"]}, {"events": ["b"]}]
    record(
        "repeated_consequent_single_prior_covers_both",
        reused,
        "strict_precedence(trace, 'a', 'b')",
        True,
        strict_precedence(reused, "a", "b"),
        "A precedes the first B; antecedents are not consumed, so no fresh A is required before the second B.",
    )

    return cases


def build_evidence() -> dict:
    """Build the semantic unit evidence payload without writing it.

    The CLI (`python semantics.py`) writes this payload exclusively to
    `semantics-evidence.json` inside this directory. Tests must not write the
    evidence file before the validation plan is frozen.
    """
    cases = witness_checks()
    return {
        "checker": "wor295-reference-v3/semantics",
        "kind": "finite-trace-witness-evidence",
        "scope": (
            "semantic unit evidence over exact symbolic facts; "
            "not a natural-language classifier"
        ),
        "sources": [
            "De Giacomo & Vardi, LTLf, IJCAI 2013: https://www.cs.rice.edu/~vardi/papers/ijcai13.pdf",
            "PDDL3, Definition 3: https://www.cs.yale.edu/homes/dvm/papers/pddl-ipc5.pdf",
        ],
        "bounded_identities": (
            "test_semantics.py checks FGp == last-p exhaustively for trace lengths 1..4; "
            "maintain_from implies at_end and the first-consequent precedence criterion "
            "exhaustively for lengths 1..3 (bounded caveat applies)"
        ),
        "check_count": len(cases),
        "all_passed": all(case["passed"] for case in cases),
        "cases": cases,
    }


def main(argv=None) -> int:
    """Write semantics-evidence.json exclusively inside this directory."""
    parser = argparse.ArgumentParser(
        description="WOR-295 reference V3 finite-trace witness checker"
    )
    parser.parse_args(argv)
    payload = build_evidence()
    with EVIDENCE_PATH.open("x", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=True, indent=2, sort_keys=True)
        handle.write("\n")
    print(
        json.dumps(
            {
                "evidence": EVIDENCE_PATH.name,
                "check_count": payload["check_count"],
                "all_passed": payload["all_passed"],
            },
            sort_keys=True,
        )
    )
    return 0 if payload["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
