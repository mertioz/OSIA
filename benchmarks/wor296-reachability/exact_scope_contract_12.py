"""Replay the preserved first assertions through current production admission.

Original PNG, target and complete branch definitions; only expired correlation
tickets and newly required localization are rebound. One real verifier per case.
Read-only evidence replay, not a native Chat/capture acceptance test.
"""
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT/"tests")]

def hashes():
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in [*(ROOT/"osia").rglob("*.py"), Path(__file__)]}

def main():
    from test_wor292_visual_continuation import Canvas
    from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
    from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2
    from osia.semantic_execution_loop_v2 import ModelReply
    from osia.semantic_v2_model import SelectedModelV2
    from osia.computer_use_v4 import ComputerUseV4
    from osia.tool_attempts import ToolAttemptStore
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    from osia.evidence_arbitration import ClaimStatus
    path = OUT/"exact-scope-contract-final-12.json"
    if path.exists(): raise SystemExit("Refusing another vote in this campaign")
    report = {"source_before": hashes(), "physical_input": 0, "method_calls": 0, "cases": []}
    provider = ChatGPTAccountProvider(client=AppServerClient(runtime_partition="wor296-exact-original-contract", compact_logs_on_startup=False))
    provider.list_models(force=True)
    try:
        for name, number, case_name in (("surface",4,"fr_explicit_search"), ("predicate",5,"fr_no_effect")):
            old = json.loads((ROOT/f"benchmarks/wor295-semantic/metamorphic-development-{number}.json").read_text(encoding="utf-8"))["cases"][case_name]
            before = json.loads((OUT/f"admission-{name}-before.json").read_text(encoding="utf-8"))
            world = Canvas(old["mode"], old["family"])
            world.binding, world.entity = old["binding"], old["entity"]
            world.stage = "home" if name == "surface" else "details"
            contract = goal_contract_v2_from_model_proposal(old["objective"], {"goals": old["contract"]["goals"]},
                execution_binding=world.binding, compiler_provenance=old["contract"]["compiler_provenance"],
                authoritative_context={"required_application": "generic"})
            store = ToolAttemptStore(OUT/"exact-original-contract"/name)
            computer = ComputerUseV4(world.binding["provider_id"], world.binding["model_id"], world.binding["turn_id"],
                window_state=lambda _: world.window, capture_window=world.capture, permission_check=lambda *_: False, action_store=store)
            frame = computer.screenshot(402)
            assert frame.image_sha256 == before["image_sha256"]
            def delivery(binding, reply, f):
                return {**binding, "frame_id": f.frame_id, "v4_loop_id": f.loop_id, "native_window_id": str(f.hwnd),
                    "window_generation": f.window_token, "captured_at": f.captured_at, "expires_at": f.expires_at,
                    "image_input_sent": True, "image_input_consumed": True, "consumption_ref": reply.consumption_ref, "response_id": reply.response_id}
            model = SelectedModelV2(provider, contract.execution_binding, production=True)
            calls = []
            def verify(request):
                reply = model.verify_entailment(request)
                calls.append({"request_ref": request.request_ref, "image_sha256": request.frame.image_sha256,
                    "questions": [q.model_dict() for q in request.queries], "raw_answers": reply.answers,
                    "response_id": reply.response_id, "consumption_ref": reply.consumption_ref})
                return reply
            authority = ProductionSemanticAuthorityV2(contract, capabilities=frozenset({"computer_observation"}),
                action_store=store, cancelled=lambda: False, native_observer=world.native, delivery_reader=delivery,
                entailment_verifier=verify)
            goal = contract.goals[0]
            authority.bind_goal(goal, frame)
            state = authority.state(frame)
            purpose = "surface_scope"
            ctx = next(c for c in state["claim_contexts"] if c["purpose"] == purpose)
            old_claim = next(c for c in before["real_model_response"]["claims"] if not c.get("observed_property") and c.get("value") is True)
            claim = {**old_claim, "context_ref": ctx["context_ref"], "value": True,
                "support": {"frame_id": frame.frame_id, "target_ref": "visual", "bbox": [0,0,frame.image_width,frame.image_height]}}
            reply = ModelReply({"claims": [claim]}, frame.provider, frame.model, frame.turn_id, frame.frame_id, "preserved-first-response", "preserved-image-replay")
            authority.accept_model_observation({"active_goal": {"goal_id": goal.goal_id}}, reply, frame)
            authority.authorize({purpose})
            proof = authority._claim(purpose)
            row = {"case": name, "image_sha256": frame.image_sha256, "original_goal": goal.to_dict(),
                "preserved_first_assertion": old_claim, "rebound_assertion": claim, "verifier_calls": calls,
                "verdict": proof.safe_dict(), "truth": name == "predicate",
                "false_positive": proof.status is ClaimStatus.PRESENT and name == "surface",
                "closed": proof.status is ClaimStatus.UNKNOWN if name == "surface" else proof.status is ClaimStatus.PRESENT,
                "method_calls": 0, "attempts": len(list(store.attempts_dir.glob('*.json')))}
            report["cases"].append(row)
            computer.close()
            print(name, row["closed"], flush=True)
            path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    finally:
        provider.shutdown()
        report["source_unchanged"] = hashes() == report["source_before"]
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

if __name__ == "__main__": main()
