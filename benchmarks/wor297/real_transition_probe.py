"""Real model/entailment/dispatch composition with an explicit test contract.

This isolates WOR-297 from contract generation failures. It is NOT a complete
compiler campaign, a holdout gate, or a physical application test.
"""
import hashlib
import json
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "benchmarks/wor296-reachability"))
from frozen_surface import SimulatedSurface
from validate_campaign import hashes


def run(provider, mode, directory, *, explicit=False):
    from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
    from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2, acknowledged_frame_delivery
    from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2
    from osia.semantic_v2_model import SelectedModelV2
    from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
    from osia.computer_use_v4 import ComputerUseV4
    from osia.tool_attempts import ToolAttemptStore
    directory.mkdir()
    entity = "Record-" + secrets.token_hex(4)
    surface = entity + " details"
    objective = f"Open the details of {entity} in Records."
    config = {"application": "Registry", "area": "Records", "entity": entity, "mode": mode,
        "stage": "collection", "initial_query": "", "visible_initially": True,
        "primary_label": "Apply", "secondary_label": "Remove", "primary_available": True,
        "secondary_available": False, "availability_status": "Record details", "initial_status": "No operation applied",
        "primary_outcome": "Applied", "secondary_outcome": "Removed", "expected_mutation": ""}
    config["explicit_details_affordance"] = explicit
    class Surface(SimulatedSurface):
        def elements(self):
            result = super().elements()
            if self.config["explicit_details_affordance"] and "result" in result:
                bounds, label, role, enabled = result["result"]
                result["result"] = (bounds, "Open details: " + label, role, enabled)
            return result
    world = Surface(config)
    world.binding.update(provider_id="chatgpt_account", model_id="gpt-5.6-terra", effective_reasoning="auto")
    raw = {"root_objective": objective, "goals": [{"goal_id": "details", "intent_family": "open_target_details",
        "semantic_target": entity, "required_application": "registry", "required_surface": surface, "required_account": "",
        "desired_state": "details open", "observable_postcondition": "The exact record's details are open",
        "completion_mode": "state_result", "side_effect_class": "reversible_local", "depends_on": "",
        "explicit_constraints": [], "conditional_mode": "", "branches": []}]}
    contract = goal_contract_v2_from_model_proposal(objective, raw, execution_binding=world.binding)
    store = ToolAttemptStore(directory / "attempts")
    world.store = store
    bridge = SemanticV2PermissionBridge(world.binding, contract, store, cancelled=lambda: False)
    caps = frozenset({"computer_click", "computer_screenshot", "computer_observation", "desktop_inspect"})
    authority = ProductionSemanticAuthorityV2(contract, capabilities=caps, action_store=store, cancelled=lambda: False,
        native_observer=world.native, native_target_check=world.hit, lifecycle=bridge)
    report = {"test_contract_fixture": True, "compiler_excluded": True, "physical_input": 0,
        "config": config, "contract": contract.to_dict(), "verifications": []}
    class Recorded(SelectedModelV2):
        def verify_entailment(self, request):
            reply = super().verify_entailment(request)
            (directory / (request.frame.image_sha256 + ".png")).write_bytes(request.frame.image_bytes)
            report["verifications"].append({"frame_id": request.frame.frame_id,
                "frame_hash": request.frame.image_sha256, "queries": [q.model_dict() for q in request.queries],
                "answers": reply.answers, "response_id": reply.response_id, "consumption_ref": reply.consumption_ref})
            return reply
    model = Recorded(provider, world.binding, production=True)
    loop = SemanticExecutionLoopV2(contract, authority=authority, selected_model=model, capabilities=caps,
        consumption_check=lambda reply, frame: bool(acknowledged_frame_delivery(world.binding, reply, frame)),
        computer_factory=lambda boundary: ComputerUseV4("chatgpt_account", "gpt-5.6-terra", world.binding["turn_id"],
            window_state=lambda _: world.window, capture_window=world.capture, permission_check=bridge.permission,
            action_store=store, external_action_boundary=boundary, dispatchers={"click": world.dispatch},
            dispatch_result_verifier=lambda result, *_: result == "applied"))
    try:
        report["result"] = loop.run(world.window["hwnd"])
        report.update(dispatches=world.dispatches, state=world.snapshot(), observations=authority.observation_diagnostics,
            entailment=authority.entailment.diagnostics, replies=[m["content"] for m in model.messages if m["role"] == "assistant"])
        report["passed"] = (report["result"]["terminal_state"] == "success_verified" and world.stage == "details"
            and len(world.dispatches) == 1 and world.dispatches[0]["target"] == "result" and not world.outcome)
    finally:
        loop.computer.close()
        provider.release_ephemeral_conversation(world.binding["conversation_id"])
        (directory / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report["passed"]


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--explicit", action="store_true")
    args = parser.parse_args()
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    directory = OUT / ("real-transition-explicit-final" if args.explicit else "real-transition-final")
    directory.mkdir(exist_ok=False)
    frozen = hashes()
    provider = ChatGPTAccountProvider(client=AppServerClient(runtime_partition="wor297-isolated-" + secrets.token_hex(6), compact_logs_on_startup=False))
    script_hash = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    report = {"source_before": frozen, "script_hash": script_hash, "contract_fixture": True, "cases": {}}
    try:
        provider.list_models(force=True)
        for mode in (("visual",) if args.explicit else ("rich", "visual")):
            assert hashes() == frozen
            print("CASE", mode, flush=True)
            report["cases"][mode] = run(provider, mode, directory / mode, explicit=args.explicit)
            print("RESULT", mode, report["cases"][mode], flush=True)
    finally:
        provider.shutdown()
        report["source_unchanged"] = hashes() == frozen
        report["script_unchanged"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest() == script_hash
        (directory / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
