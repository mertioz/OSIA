"""Independent original-source replay of the real contract-coverage false success.

No input/capture authority is fabricated as live evidence: this is a deterministic
replay of the persisted real compiler and verification decisions on injected reads.
"""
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
    import pytest
    campaign = json.loads((OUT / "metamorphic-development-4.json").read_text(encoding="utf-8"))
    case = campaign["cases"]["en_visible_native"]
    before = json.loads((OUT / "starting-state.json").read_text(encoding="utf-8"))["source_files"]
    protected = ("goal_contract_v2", "goal_contract_v2_repair", "semantic_constraint_authority_v2")
    for name in protected:
        path = "osia/" + name + ".py"
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest() == before[path]
    with zipfile.ZipFile(OUT / "source-before.zip") as archive:
        for name in ("semantic_execution_loop_v2", "production_semantic_authority_v2"):
            path = "osia/" + name + ".py"
            original = archive.read(path)
            assert hashlib.sha256(original).hexdigest() == before[path]
            module = types.ModuleType("osia."+name)
            module.__file__, module.__package__ = str(ROOT/path), "osia"
            sys.modules[module.__name__] = module
            exec(compile(original, module.__file__, "exec"), module.__dict__)
    from test_wor292_visual_continuation import Canvas
    from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
    from osia.semantic_constraint_authority_v2 import validate_execution_contract_v2
    from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2, ModelReply
    from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2
    from osia.computer_use_v4 import ComputerUseV4
    from osia.tool_attempts import ToolAttemptStore
    world = Canvas("rich", "visible")
    world.entity = case["entity"]
    world.binding = dict(case["binding"])
    raw = case["generation"]["attempts"][-1]["proposal"]
    contract = goal_contract_v2_from_model_proposal(case["objective"], raw, execution_binding=world.binding,
                                                   compiler_provenance=case["contract"]["compiler_provenance"],
                                                   authoritative_context={"required_application": "generic"})
    validate_execution_contract_v2(contract, authoritative_context={"required_application": "generic"})
    assert contract.fingerprint == case["contract"]["fingerprint"]
    store = ToolAttemptStore(OUT / "coverage-gap-original-attempts")
    caps = frozenset({"computer_click", "computer_type", "computer_screenshot", "computer_observation", "desktop_inspect"})
    def delivery(binding, reply, frame):
        return {**binding, "frame_id": frame.frame_id, "v4_loop_id": frame.loop_id, "native_window_id": str(frame.hwnd),
            "window_generation": frame.window_token, "captured_at": frame.captured_at, "expires_at": frame.expires_at,
            "image_input_sent": True, "image_input_consumed": True, "consumption_ref": reply.consumption_ref, "response_id": reply.response_id}
    authority = ProductionSemanticAuthorityV2(contract, capabilities=caps, action_store=store, cancelled=lambda: False,
        native_observer=world.native, delivery_reader=delivery, native_target_check=world.hit,
        authoritative_context={"required_application": "generic"})
    method_calls = []
    def forbid(*args, **kwargs):
        method_calls.append(True)
        raise AssertionError("Visual target/actuation path must not be reached")
    authority.validate_method = forbid
    original_replies = [json.loads(text) for text in case["exact_model_replies"]]
    def model(packet, frame):
        # Remap only host-issued correlation references to this replay's frame;
        # preserve the real model's semantic values and decisions verbatim.
        selected = original_replies[-1] if packet["boundary"] else original_replies[0]
        by_purpose = {}
        for observation in case["observations"]:
            for claim in observation["claims"]:
                by_purpose[claim["context_ref"]] = claim["purpose"]
        claims = []
        for context in packet["state"]["claim_contexts"]:
            matching = next((claim for claim in selected["claims"] if by_purpose.get(claim["context_ref"]) == context["purpose"]), None)
            if matching is not None:
                claims.append({**matching, "context_ref": context["context_ref"]})
        return ModelReply({**selected, "claims": claims}, frame.provider, frame.model, frame.turn_id, frame.frame_id, "replay", "replay-delivery")
    loop = SemanticExecutionLoopV2(contract, authority=authority, selected_model=model, consumption_check=lambda *_: True,
        capabilities=caps, computer_factory=lambda boundary: ComputerUseV4(world.binding["provider_id"], world.binding["model_id"], world.binding["turn_id"],
            action_store=store, window_state=lambda _: world.window, capture_window=world.capture, permission_check=lambda *_: False,
            external_action_boundary=boundary, dispatchers={kind: forbid for kind in ("click", "type", "scroll", "keypress")}))
    result = loop.run(402)
    report = {"classification": "ROOT_INTENT_COVERAGE_NOT_VALIDATED_BY_GOAL_CONTRACT", "objective": case["objective"],
        "real_run_binding": case["binding"], "accepted_contract": contract.to_dict(), "compiler_validator_sources_unchanged": list(protected),
        "original_authority_and_loop_sha_verified": True, "original_source_result": result,
        "actual_record_visible": "result" in world.elements(), "actual_details_open": world.stage == "details",
        "method_validation_calls": len(method_calls), "mutation_attempts": len(list(store.attempts_dir.glob("*.json"))),
        "physical_input": 0, "independent_of_visual_continuation": not method_calls}
    assert result["terminal_state"] == "success_verified" and not report["actual_details_open"] and not method_calls
    (OUT / "independent-third-contract-gap.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("classification", "original_authority_and_loop_sha_verified", "actual_record_visible", "actual_details_open", "method_validation_calls", "mutation_attempts")}))


if __name__ == "__main__":
    main()
