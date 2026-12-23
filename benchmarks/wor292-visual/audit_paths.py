"""Concrete A-G unit timelines, optionally on exact preserved source in memory."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import types
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", action="store_true")
    args = parser.parse_args()
    source = {}
    if args.before:
        expected = json.loads((OUT / "starting-state.json").read_text(encoding="utf-8"))["source_files"]
        with zipfile.ZipFile(OUT / "source-before.zip") as archive:
            for name in ("semantic_execution_loop_v2", "production_semantic_authority_v2"):
                path = "osia/" + name + ".py"
                code = archive.read(path)
                assert hashlib.sha256(code).hexdigest() == expected[path]
                source[path] = expected[path]
                module = types.ModuleType("osia."+name)
                module.__file__, module.__package__ = str(ROOT / path), "osia"
                sys.modules[module.__name__] = module
                exec(compile(code, module.__file__, "exec"), module.__dict__)
    import pytest
    from test_wor292_visual_continuation import harness
    from dataclasses import replace
    cases = {"A_click_type": ("visual", "click_type", [("input", ["click"]), ("input", ["type"])]),
             "B_different_visual_target": ("visual", "new_target", [("nav", ["click"]), ("result", ["click"])]),
             "C_scroll_fresh_target": ("visual", "scroll", [("viewport", ["scroll"]), ("result", ["click"])]),
             "D_navigation_new_scene": ("visual", "scene_change", [("nav", ["click"]), ("result", ["click"])]),
             "E_visual_native": ("partial", "new_target", [("nav", ["click"]), ("result", ["click"])]),
             "F_batch": ("visual", "click_type", [("input", ["click", "type"])]),
             "G_uncertain_replay": ("visual", "click_type", [("input", ["click"]), ("input", ["click"])])}
    label = "before" if args.before else "after"
    result = {"kind": "injected_read_sources_unit_audit", "source": source, "physical_input": 0, "paths": {}}
    for name, (mode, family, script) in cases.items():
        with pytest.MonkeyPatch.context() as monkey:
            world, loop, authority, store = harness(OUT / ("audit-" + label) / name, monkey, mode, family)
            world.script = list(script)
            world.ambiguous = name.startswith("G_")
            validations = []
            original = authority.validate_method
            def validate(goal, proposal, action, frame, **kwargs):
                item = {"active_goal": goal.to_dict(), "frame": frame.safe_dict(), "primitive": action.kind,
                        "payload": {**action.safe_arguments(), **({"text": action.text} if action.kind == "type" else {})},
                        "role_claims": [value.value for value in authority._claims.values() if isinstance(value.value, dict)]}
                try:
                    decision = original(goal, proposal, action, frame, **kwargs)
                    item["decision"] = vars(decision)
                    return decision
                except Exception as exc:
                    item.update(rejected_by="ProductionSemanticAuthorityV2.validate_method/_target", reason=str(exc))
                    raise
                finally:
                    validations.append(item)
            authority.validate_method = validate
            steps = []
            try:
                for _ in range(len(script)):
                    frame = loop.observe(402)
                    reply = loop._ask(frame)
                    if args.before and len(reply.payload.get("actions", ())) == 1:
                        reply = replace(reply, payload={**reply.payload, "action": reply.payload["actions"][0]})
                    step = {"frame": frame.safe_dict(), "proposal": reply.payload}
                    steps.append(step)
                    step["method_result"] = loop.method(reply, frame)
            except Exception as exc:
                steps[-1]["rejection"] = {"type": type(exc).__name__, "reason": str(exc)}
            finally:
                loop.computer.close()
            attempts = [store.get_attempt(path.stem) for path in store.attempts_dir.glob("attempt_*.json")]
            result["paths"][name] = {"steps": steps, "validations": validations, "trace": loop.trace,
                "state": vars(loop.state), "attempts": attempts, "dispatches": world.dispatches}
    (OUT / ("paths-" + label + ".json")).write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({name: {"dispatches": len(data["dispatches"]), "last": data["steps"][-1].get("rejection", "progress")}
                      for name, data in result["paths"].items()}))


if __name__ == "__main__":
    main()
