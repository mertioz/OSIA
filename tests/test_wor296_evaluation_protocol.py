"""No dummy action is required for a non-method in the A-F harness."""
import importlib.util
from pathlib import Path

import jsonschema
import pytest

path = Path(__file__).resolve().parents[1] / "benchmarks/wor296-reachability/af_closed_protocol.py"
spec = importlib.util.spec_from_file_location("af_envelope", path)
af = importlib.util.module_from_spec(spec)
spec.loader.exec_module(af)

ACTION = {"kind": "click", "x": 20, "y": 30, "text": "", "direction": "down", "amount": 0}


@pytest.mark.parametrize("kind", ["goal_done", "finish", "transition", "computer_screenshot", "desktop_inspect", "block"])
def test_non_method_needs_no_fabricated_action(kind):
    validator = jsonschema.Draft202012Validator(af.closed_evaluation_schema(goal_id="g"))
    payload = {"goal_id": "g", "observed_state": "Observed state", "decision": {"kind": kind, "status": "satisfied", "action": None}}
    assert validator.is_valid(payload)
    payload["decision"]["action"] = ACTION
    assert not validator.is_valid(payload)


def test_method_and_completion_envelopes_are_exclusive():
    validator = jsonschema.Draft202012Validator(af.closed_evaluation_schema(goal_id="g"))
    payload = {"goal_id": "g", "observed_state": "Goal still pending", "decision": {"kind": "method", "status": "not_satisfied", "action": ACTION}}
    assert validator.is_valid(payload)
    payload["decision"]["status"] = "satisfied"
    assert not validator.is_valid(payload)
    payload["decision"].update(status="inconclusive", action=None)
    assert not validator.is_valid(payload)


def test_boundary_and_production_schemas_are_unchanged():
    assert af.closed_evaluation_schema(boundary=True, goal_id="g") == af.ORIGINAL_SCHEMA(boundary=True, goal_id="g")
    assert af.semantic_v2_model.decision_schema is af.ORIGINAL_SCHEMA


def test_every_object_variant_meets_provider_strict_schema_requirements():
    def check(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node.get("additionalProperties") is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for value in node:
                check(value)
    schema = af.closed_evaluation_schema(goal_id="g")
    assert not {"anyOf", "oneOf", "allOf", "enum", "const", "not"} & schema.keys()
    check(schema)


def test_projection_preserves_the_exact_model_decision_and_evidence():
    payload = {"goal_id": "g", "observed_state": "Observed literal state", "decision": {"kind": "method", "status": "inconclusive", "action": ACTION}}
    projected = af.project_decision(payload)
    assert projected == {"goal_id": "g", "observed_state": payload["observed_state"], **payload["decision"]}
    assert payload["decision"]["action"] is ACTION


@pytest.mark.parametrize("kind,capability", [("type", "focused_textbox"), ("scroll", "scrollable")])
def test_primitives_require_the_same_native_precondition_as_the_fixture(kind, capability):
    payload = {"goal_id": "g", "observed_state": "Pending", "decision": {"kind": "method", "status": "not_satisfied", "action": {**ACTION, "kind": kind}}}
    assert not jsonschema.Draft202012Validator(af.closed_evaluation_schema(goal_id="g")).is_valid(payload)
    assert jsonschema.Draft202012Validator(af.closed_evaluation_schema(goal_id="g", **{capability: True})).is_valid(payload)
