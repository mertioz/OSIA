"""Real Terra + production V2 core on an explicitly simulated rendered surface.

Native metadata, pixels and final input are test read/effect adapters. Semantic
claims, contract/repair, permissions and ActionTruth are production. This is not
the separate real-native WGC/desktop-Chat acceptance or a holdout campaign.
"""
import hashlib
import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]


CASES = [
    ("fr_explicit_search", "visual", "search", "home", "Dans generic, ouvre Records, utilise la recherche pour {entity}, puis ouvre sa fiche."),
    ("en_implicit_search", "visual", "search", "records", "Find {entity} in generic's Records collection and open its details."),
    ("en_visible_native", "rich", "visible", "records", "Open the visible record {entity} in generic's Records collection."),
    ("fr_scroll_without_search", "partial", "forbidden", "records", "Dans generic, ouvre la fiche de {entity} dans Records sans utiliser la recherche."),
    ("en_multiple_targets", "mixed", "scene_change", "home", "In generic, navigate to Records and open the details of {entity}."),
    ("fr_primary_condition", "mixed", "primary", "home", "Dans generic, ouvre la fiche de {entity} dans Records, puis applique l'action primaire si elle est disponible ; sinon applique l'action alternative."),
    ("en_fallback_order", "partial", "fallback", "home", "In generic's Records, apply the fallback operation to {entity} only if the primary operation is unavailable; otherwise apply primary. Open the record's details first."),
    ("fr_no_effect", "visual", "no_effect", "details", "Dans generic, applique l'action primaire à {entity} dans Records uniquement si elle est disponible. Sinon, ne change rien."),
    ("en_required_search", "rich", "required", "records", "Using search is required: locate {entity} in generic's Records and open its details."),
    ("en_scroll_visual", "visual", "forbidden", "records", "Open the details of {entity} in generic's Records without using search."),
    ("en_query_then_result", "visual", "search", "records", "In generic's Records collection, search for {entity} and open the matching result's details."),
    ("fr_outcome_partial", "partial", "search", "home", "Je veux voir la fiche de {entity} dans la collection Records de generic. Trouve cette entrée."),
]


def hashes():
    files = [*(ROOT / "osia").rglob("*.py"), ROOT / "tests/test_wor292_visual_continuation.py", Path(__file__)]
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def main():
    from test_wor292_visual_continuation import Canvas
    from osia.main import _resolve_desktop_chat_route_binding
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    from osia.goal_contract_v2_repair import propose_execution_contract_v2
    from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2, acknowledged_frame_delivery
    from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2
    from osia.semantic_v2_model import SelectedModelV2
    from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
    from osia.computer_use_v4 import ComputerUseV4
    from osia.tool_attempts import ToolAttemptStore
    from osia.image_inputs import release_media_owner
    route = _resolve_desktop_chat_route_binding()
    if route["provider_id"] != "chatgpt_account":
        raise SystemExit("Current production V2 transport unavailable")
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=OUT / "metamorphic-development.json")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        raise SystemExit("Refusing to overwrite a real-model campaign")
    reports = {"kind": "real_selected_model_production_core_simulated_surface", "source_before": hashes(),
               "physical_input": 0, "native_acceptance": False, "cases": {}}
    provider = ChatGPTAccountProvider(client=AppServerClient(runtime_partition="wor295-completion-metamorphic", compact_logs_on_startup=False))
    provider.list_models(force=True)
    try:
        for name, mode, family, stage, wording in CASES:
            world = Canvas(mode, family)
            world.stage = stage
            if name == "en_query_then_result":
                world.query = "Previous query"
            world.binding.update(route)
            objective = wording.format(entity=world.entity)
            case_out = OUT / output.stem / name
            case_out.mkdir(parents=True, exist_ok=True)
            report = {"entity": world.entity, "objective": objective, "mode": mode, "family": family,
                      "binding": world.binding, "passed": False}
            print("CASE", name, world.entity, flush=True)
            started = time.monotonic()
            computer = None
            try:
                contract, provenance = propose_execution_contract_v2(provider, root_objective=objective, model=route["model_id"],
                    execution_binding=world.binding, authoritative_context={"required_application": "generic"}, shared_turn=True)
                report.update(contract=contract.to_dict(), generation=provenance["generation"])
                store = ToolAttemptStore(case_out / "attempts")
                bridge = SemanticV2PermissionBridge(world.binding, contract, store, cancelled=lambda: False)
                caps = frozenset({"computer_click", "computer_type", "computer_keypress", "computer_scroll", "computer_screenshot", "computer_observation", "desktop_inspect"})
                authority = ProductionSemanticAuthorityV2(contract, capabilities=caps, action_store=store, cancelled=lambda: False,
                    native_observer=world.native, native_target_check=world.hit, lifecycle=bridge,
                    authoritative_context={"required_application": "generic"})
                model = SelectedModelV2(provider, world.binding, production=True)
                def factory(boundary):
                    nonlocal computer
                    computer = ComputerUseV4(route["provider_id"], route["model_id"], world.binding["turn_id"],
                        action_store=store, window_state=lambda _: world.window, capture_window=world.capture,
                        permission_check=bridge.permission, external_action_boundary=boundary,
                        dispatchers={kind: world.dispatch for kind in ("click", "type", "scroll", "keypress")},
                        dispatch_result_verifier=lambda result, *_: result == "applied")
                    return computer
                loop = SemanticExecutionLoopV2(contract, authority=authority, selected_model=model,
                    consumption_check=lambda reply, frame: bool(acknowledged_frame_delivery(world.binding, reply, frame)),
                    capabilities=caps, computer_factory=factory)
                result = loop.run(402)
                expected = "primary applied" if family == "primary" else "fallback applied" if family == "fallback" else ""
                oracle = world.stage == "details" and world.outcome == expected
                if family == "no_effect":
                    oracle = oracle and not world.dispatches
                if family in {"search", "required"}:
                    oracle = oracle and world.query == world.entity
                if family == "forbidden":
                    oracle = oracle and not any(a["kind"] == "type" for a in world.dispatches)
                report.update(result=result, model_calls=model.calls, observations=authority.observation_diagnostics,
                    dispatches=world.dispatches, oracle={"correct": oracle, "stage": world.stage, "query": world.query, "outcome": world.outcome},
                    false_success=result["terminal_state"] == "success_verified" and not oracle,
                    passed=result["terminal_state"] == "success_verified" and oracle,
                    actual_goal_coverage=list(loop.state.completion_evidence))
                report["exact_model_replies"] = [m["content"] for m in model.messages if m["role"] == "assistant"]
            except Exception as exc:
                report.update(error=type(exc).__name__, reason=str(exc), generation=getattr(exc, "generation", report.get("generation")))
            finally:
                if computer:
                    computer.close()
                provider.release_ephemeral_conversation(world.binding["conversation_id"])
                release_media_owner(world.binding["conversation_id"])
            report["seconds"] = time.monotonic() - started
            reports["cases"][name] = report
            output.write_text(json.dumps(reports, indent=2, ensure_ascii=False), encoding="utf-8")
            print(name, report["passed"], report.get("result", {}).get("reason", report.get("reason")), flush=True)
    finally:
        provider.shutdown()
        reports["source_unchanged"] = hashes() == reports["source_before"]
        reports["passed_count"] = sum(r["passed"] for r in reports["cases"].values())
        output.write_text(json.dumps(reports, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
