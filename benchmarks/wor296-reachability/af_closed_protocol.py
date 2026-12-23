"""A-F inspection harness with a closed evaluation response envelope.

Only the evaluation-only schema is replaced in this test process. Production
uses production_decision_schema and is unchanged. Nested decisions are projected
without changing their kind, status, action, goal or observed evidence.
"""
import argparse
import copy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from osia import semantic_v2_model

ORIGINAL_SCHEMA = semantic_v2_model.decision_schema


def closed_evaluation_schema(*, boundary=False, goal_id=None, focused_textbox=False, scrollable=False):
    schema = copy.deepcopy(ORIGINAL_SCHEMA(boundary=boundary, goal_id=goal_id))
    if boundary:
        return schema
    props = schema["properties"]
    action = props["action"]
    action["properties"]["kind"]["enum"] = ["click", *(["type"] if focused_textbox else []), *(["scroll"] if scrollable else [])]
    status = {"type": "string", "enum": ["satisfied", "not_satisfied", "inconclusive"]}
    non_methods = [kind for kind in props["kind"]["enum"] if kind != "method"]
    method_props = {"kind": {"type": "string", "enum": ["method"]},
                    "action": action, "status": {"type": "string", "enum": ["not_satisfied", "inconclusive"]}}
    observation_props = {"kind": {"type": "string", "enum": non_methods}, "action": {"type": "null"}, "status": status}
    decision = {"anyOf": [{"type": "object", "properties": variant, "required": list(variant), "additionalProperties": False}
                          for variant in (method_props, observation_props)]}
    return {"type": "object", "properties": {"goal_id": props["goal_id"], "observed_state": props["observed_state"], "decision": decision},
            "required": ["goal_id", "observed_state", "decision"], "additionalProperties": False}


def project_decision(payload):
    if "decision" not in payload:
        return payload
    return {**{key: value for key, value in payload.items() if key != "decision"}, **payload["decision"]}


class ClosedEvaluationModel(semantic_v2_model.SelectedModelV2):
    def __call__(self, packet, frame):
        state = packet["state"]
        focused = any(c.get("id") == state.get("focused_control") and c.get("role") == "textbox" for c in state.get("controls", ()))
        scrollable = state.get("scrollable") is True
        def schema(**kwargs):
            return closed_evaluation_schema(**kwargs, focused_textbox=focused, scrollable=scrollable)
        with patch.object(semantic_v2_model, "decision_schema", schema):
            reply = super().__call__(packet, frame)
        payload = project_decision(reply.payload)
        self.calls[-1]["projected_payload"] = payload
        self.calls[-1]["native_method_eligibility"] = {"focused_textbox": focused, "scrollable": scrollable}
        return replace(reply, payload=payload)


def main():
    from osia import wor292_semantic_loop_probe as probe
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("Refusing to overwrite A-F")
    files = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in [*(ROOT / "osia").rglob("*.py"), Path(__file__)]}
    with patch.object(probe, "TerraModel", ClosedEvaluationModel):
        probe.main(["--cases", "A,B,C,D,E,F", "--output", str(args.output)])
    assert all(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest for name, digest in files.items())
    args.output.with_name(args.output.stem + "-harness.json").write_text(json.dumps({
        "schema_source": str(Path(__file__).relative_to(ROOT)), "source_before": files,
        "source_unchanged": True, "production_schema_changed": False,
        "decision_projection_only": True, "semantic_value_rewriting": False, "physical_input": 0,
    }, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
