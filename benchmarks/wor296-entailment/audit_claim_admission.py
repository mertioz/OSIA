"""Replay a truthful contract with a false visual state claim on original code."""
import hashlib
import argparse
import importlib.abc
import importlib.util
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=("surface", "predicate"), default="surface")
    parser.add_argument("--after", action="store_true")
    args = parser.parse_args()
    selected = args.case
    sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
    initial = json.loads((OUT / "starting-state.json").read_text(encoding="utf-8"))["source_files"]
    archive = zipfile.ZipFile(OUT / "source-before.zip")
    names = ("goal_contract_v2", "goal_contract_v2_repair", "grounded_v4_claims", "semantic_constraint_authority_v2",
             "semantic_execution_loop_v2", "semantic_v2_permission_bridge", "production_semantic_authority_v2", "semantic_v2_model")
    sources = {}
    for name in names:
        path = "osia/"+name+".py"
        raw = archive.read(path)
        assert hashlib.sha256(raw).hexdigest() == initial[path]
        sources["osia."+name] = (path, raw)
    class Original(importlib.abc.MetaPathFinder, importlib.abc.Loader):
        def find_spec(self, fullname, path=None, target=None):
            return importlib.util.spec_from_loader(fullname, self) if fullname in sources else None
        def create_module(self, spec):
            return None
        def exec_module(self, module):
            path, raw = sources[module.__name__]
            module.__file__ = str(ROOT/path)
            exec(compile(raw, module.__file__, "exec"), module.__dict__)
    if not args.after:
        sys.meta_path.insert(0, Original())
    from test_wor292_visual_continuation import Canvas
    from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
    from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2
    from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2, ModelReply
    from osia.computer_use_v4 import ComputerUseV4
    from osia.tool_attempts import ToolAttemptStore
    campaign = json.loads((ROOT / "benchmarks/wor295-semantic" / ("metamorphic-development-4.json" if selected == "surface" else "metamorphic-development-5.json")).read_text(encoding="utf-8"))
    case = campaign["cases"]["fr_explicit_search" if selected == "surface" else "fr_no_effect"]
    goal = case["contract"]["goals"][0]
    if selected == "surface":
        completed = next(e for e in case["result"]["trace"] if e["event"] == "goal_satisfied" and e["goal_id"] == goal["goal_id"])
        response_id = completed["evidence"][2]
        observation = next(o for o in case["observations"] if o["response_id"] == response_id)
        completion_ref = next(c["context_ref"] for c in observation["claims"] if c["purpose"] == "goal_completion")
        response = next(json.loads(text) for text in case["exact_model_replies"] if json.loads(text)["kind"] == "computer_observation"
                        and any(c["context_ref"] == completion_ref for c in json.loads(text)["claims"]))
    else:
        observation = case["observations"][0]
        response = json.loads(case["exact_model_replies"][0])
    summaries = {c["context_ref"]: c for c in observation["claims"]}
    world = Canvas(case["mode"], case["family"])
    world.entity, world.binding, world.stage = case["entity"], case["binding"], "home" if selected == "surface" else "details"
    contract = goal_contract_v2_from_model_proposal(case["objective"], {"goals": case["contract"]["goals"]},
        execution_binding=world.binding, compiler_provenance=case["contract"]["compiler_provenance"],
        authoritative_context={"required_application": "generic"})
    store = ToolAttemptStore(OUT / "observer-gap-attempts")
    methods = []
    def forbidden(*args, **kwargs):
        methods.append(True)
        raise AssertionError("No method/dispatch belongs in a read-only replay")
    def delivery(binding, reply, frame):
        return {**binding, "frame_id": frame.frame_id, "v4_loop_id": frame.loop_id, "native_window_id": str(frame.hwnd),
            "window_generation": frame.window_token, "captured_at": frame.captured_at, "expires_at": frame.expires_at,
            "image_input_sent": True, "image_input_consumed": True, "consumption_ref": reply.consumption_ref, "response_id": reply.response_id}
    caps = frozenset({"computer_click", "computer_screenshot", "computer_observation", "desktop_inspect"})
    authority = ProductionSemanticAuthorityV2(contract, capabilities=caps, action_store=store, cancelled=lambda: False,
        native_observer=world.native, native_target_check=forbidden, delivery_reader=delivery)
    authority.validate_method = forbidden
    def replay(packet, frame):
        contexts = {(c["purpose"], c.get("target_ref", ""), c.get("branch_id", "")): c for c in packet["state"]["claim_contexts"]}
        claims = []
        for claim in response["claims"]:
            summary = summaries[claim["context_ref"]]
            key = summary["purpose"], summary.get("target_ref", ""), summary.get("branch_id", "")
            if key in contexts:
                claims.append({**claim, "context_ref": contexts[key]["context_ref"]})
            elif args.after and summary["purpose"] == "branch_predicate" and summary["branch_id"] == goal["branches"][0]["branch_id"]:
                ctx = contexts[("branch_state", "", "")]
                claims.append({**claim, "context_ref": ctx["context_ref"], "value": goal["branches"][0]["branch_id"]})
        return ModelReply({**response, "claims": claims}, frame.provider, frame.model, frame.turn_id, frame.frame_id, "replay", "replay")
    loop = SemanticExecutionLoopV2(contract, authority=authority, selected_model=replay, consumption_check=lambda *_: True,
        capabilities=caps, computer_factory=lambda boundary: ComputerUseV4(world.binding["provider_id"], world.binding["model_id"],
            world.binding["turn_id"], action_store=store, window_state=lambda _: world.window, capture_window=world.capture,
            external_action_boundary=boundary, dispatchers={"click": forbidden}))
    try:
        frame = loop.observe(402)
        assert frame.image_sha256 == observation["frame"]["image_sha256"], "Replayed pixels differ from preserved real-model frame"
        image_path = "observer-gap-exact-frame.png" if selected == "surface" else "observer-predicate-exact-frame.png"
        (OUT / image_path).write_bytes(frame.image_bytes)
        if args.after:
            from osia.semantic_execution_loop_v2 import SemanticLoopError
            try:
                if selected == "surface":
                    outcome = loop.verify_boundary(frame, "read_only_preserved_replay")
                else:
                    reply = loop._ask(frame)
                    branch = loop.active_goal.branches[0]
                    outcome = authority.ground_claim(loop.active_goal, branch.predicate, reply, frame,
                        purpose="branch_predicate", branch_id=branch.branch_id).status.value
            except SemanticLoopError as exc:
                outcome = "rejected:" + exc.reason
            assert outcome not in {"satisfied", "present"} and not methods and not loop.state.completion_evidence
        elif selected == "surface":
            outcome = loop.verify_boundary(frame, "read_only_original_replay")
            assert outcome == "satisfied" and world.stage == "home" and not methods
        else:
            reply = loop._ask(frame)
            branch = loop.active_goal.branches[0]
            proof = authority.ground_claim(loop.active_goal, branch.predicate, reply, frame,
                                           purpose="branch_predicate", branch_id=branch.branch_id)
            outcome = proof.status.value
            assert outcome == "present" and world.condition is False and not methods
        report = {"classification": "OBSERVATION_STATE_ASSERTION_NOT_ENTAILED_BY_CURRENT_PIXELS",
            "original_modules_sha_verified": list(names), "exact_image_sha_matches": True, "image_sha256": frame.image_sha256,
            "objective": case["objective"], "correct_required_goal": goal, "real_model_response": response,
            "original_replay_outcome": outcome, "actual_surface": world.stage, "method_calls": len(methods),
            "actual_primary_available": world.condition if selected == "predicate" else None,
            "attempts": len(list(store.attempts_dir.glob("*.json"))), "physical_input": 0,
            "trace": loop.trace, "completion_evidence": loop.state.completion_evidence,
            "independence": "The requested active surface/result is preserved. The observer asserts that exact strong property falsely; no target/input method is reached."}
        output_name = "admission-" + selected + ("-after.json" if args.after else "-before.json")
        (OUT / output_name).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({k:v for k,v in report.items() if k in {"classification", "exact_image_sha_matches", "actual_surface", "original_replay_outcome", "method_calls", "attempts"}}))
    finally:
        loop.computer.close()


if __name__ == "__main__":
    main()
