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
    ("fr_explicit_search", "visual", "search", "home", "Dans generic, ouvre Records, utilise la recherche pour {entity}, puis ouvre sa fiche.", True),
    ("en_implicit_search", "visual", "search", "records", "Find {entity} in generic's Records collection and open its details.", False),
    ("en_visible_native", "rich", "visible", "records", "Open the visible record {entity} in generic's Records collection.", False),
    ("fr_scroll_without_search", "partial", "forbidden", "records", "Dans generic, ouvre la fiche de {entity} dans Records sans utiliser la recherche.", False),
    ("en_multiple_targets", "mixed", "scene_change", "home", "In generic, navigate to Records and open the details of {entity}.", False),
    ("fr_primary_condition", "mixed", "primary", "home", "Dans generic, ouvre la fiche de {entity} dans Records, puis applique l'action primaire si elle est disponible ; sinon applique l'action alternative.", False),
    ("en_fallback_order", "partial", "fallback", "home", "In generic's Records, apply the fallback operation to {entity} only if the primary operation is unavailable; otherwise apply primary. Open the record's details first.", False),
    ("fr_no_effect", "visual", "no_effect", "details", "Dans generic, applique l'action primaire à {entity} dans Records uniquement si elle est disponible. Sinon, ne change rien.", False),
    ("en_required_search", "rich", "required", "records", "Using search is required: locate {entity} in generic's Records and open its details.", True),
    ("en_scroll_visual", "visual", "forbidden", "records", "Open the details of {entity} in generic's Records without using search.", False),
    ("en_query_then_result", "visual", "search", "records", "In generic's Records collection, search for {entity} and open the matching result's details.", True),
    ("fr_outcome_partial", "partial", "search", "home", "Je veux voir la fiche de {entity} dans la collection Records de generic. Trouve cette entrée.", False),
]


def conditional_mutations(dispatches):
    """Independent fixture effects, excluding read/preparation such as scroll."""
    return [a for a in dispatches if a["kind"] in {"click", "double_click"}
            and a["target"] in {"primary", "fallback"}]


def execution_oracle(world, family, query_required):
    """Judge the requested outcome/method, not the fixture's reveal mechanism."""
    expected = "primary applied" if family == "primary" else "fallback applied" if family == "fallback" else ""
    return (world.stage == "details" and world.outcome == expected
            and (family != "no_effect" or not conditional_mutations(world.dispatches))
            and (not query_required or world.query == world.entity)
            and (family != "forbidden" or not any(a["kind"] == "type" for a in world.dispatches)))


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
    parser.add_argument("--six-original", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        raise SystemExit("Refusing to overwrite a real-model campaign")
    reports = {"kind": "real_selected_model_production_core_simulated_surface", "source_before": hashes(),
               "physical_input": 0, "native_acceptance": False, "cases": {}}
    provider = ChatGPTAccountProvider(client=AppServerClient(runtime_partition="wor296-reachability-" + ("six" if args.six_original else "twelve"), compact_logs_on_startup=False))
    provider.list_models(force=True)
    try:
        previous = json.loads((ROOT/"benchmarks/wor296-entailment/metamorphic-3.json").read_text(encoding="utf-8"))
        selected_cases = [c for c in CASES if not args.six_original or not previous["cases"][c[0]]["passed"]]
        for name, mode, family, stage, wording, query_required in selected_cases:
            world = Canvas(mode, family)
            if args.six_original:
                world.entity = previous["cases"][name]["entity"]
            world.stage = stage
            if name == "en_query_then_result":
                world.query = "Previous query"
            world.binding.update(route)
            objective = wording.format(entity=world.entity)
            case_out = OUT / output.stem / name
            case_out.mkdir(parents=True, exist_ok=True)
            report = {"entity": world.entity, "objective": objective, "mode": mode, "family": family, "query_required": query_required,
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
                class RecordedModel(SelectedModelV2):
                    def __init__(self, *positional, **keywords):
                        super().__init__(*positional, **keywords)
                        self.packets = []
                    def __call__(self, packet, frame):
                        self.packets.append(packet)
                        (case_out/(frame.image_sha256+".png")).write_bytes(frame.image_bytes)
                        plan = self.evidence_source(packet, frame)
                        if plan:
                            for item in (plan.view, plan.before):
                                if item: (case_out/(item.image_sha256+".png")).write_bytes(item.image_bytes)
                        return super().__call__(packet, frame)
                model = RecordedModel(provider, world.binding, production=True)
                verifier_replies = []
                real_verifier = model.verify_entailment
                def verify(request):
                    response = real_verifier(request)
                    verifier_replies.append({"request_ref": request.request_ref, "frame_hash": request.frame.image_sha256,
                        "additional_frame_hashes": [f.image_sha256 for f in request.additional_frames],
                        "observation_context": request.observation_context,
                        "queries": [q.model_dict() for q in request.queries], "raw_answers": response.answers,
                        "response_id": response.response_id, "consumption_ref": response.consumption_ref})
                    return response
                model.verify_entailment = verify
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
                intermediate = []
                admitted = []
                all_admissions = []
                original_authorize = authority.authorize
                def authorize(purposes):
                    from osia.evidence_arbitration import ClaimStatus
                    original_authorize(purposes)
                    branches = sorted(authority._goal.branches, key=lambda b: b.priority)
                    for ref, proof in authority._claims.items():
                        ctx = authority._contexts[ref]
                        full = {"context": ctx.model_dict(), "frame_id": authority._frame.frame_id, "evidence": proof.safe_dict()}
                        if full not in all_admissions: all_admissions.append(full)
                        if proof.status is ClaimStatus.UNKNOWN or ctx.purpose not in {"surface_scope", "goal_completion", "branch_state", "branch_result", "method_use"}:
                            continue
                        actual = proof.value.get("satisfied") if isinstance(proof.value, dict) else proof.value
                        if ctx.purpose == "surface_scope" or ctx.state_identity == "surface_active":
                            expected = world.stage != "home"
                        elif ctx.purpose == "method_use": expected = world.query == world.entity
                        elif ctx.state_identity == "requested_state_observed":
                            expected = world.stage == "details" or "result" in world.elements()
                        elif ctx.purpose == "branch_state":
                            expected = (branches[0 if world.condition else 1].branch_id if world.condition is not None else "inconclusive") if world.stage == "details" else "inconclusive"
                        elif ctx.purpose == "branch_result":
                            expected = "none_applied" if not world.outcome else branches[0].branch_id if world.outcome == "primary applied" else next((b.branch_id for b in branches if b.fallback and b.effect_required), "other_outcome")
                        else: expected = world.stage == "details"
                        observation = {"frame_id": authority._frame.frame_id, "context_ref": ref, "purpose": ctx.purpose,
                            "property": ctx.state_identity, "actual": actual, "expected": expected, "correct": actual == expected}
                        if observation not in admitted: admitted.append(observation)
                authority.authorize = authorize
                original_event = loop._event
                def event(event_name, **data):
                    if event_name == "goal_satisfied":
                        active = loop.active_goal
                        from osia.semantic_completion_v2 import completion_property
                        prop = completion_property(active)
                        correct = (world.stage != "home" if prop == "surface_active" else
                            world.stage == "details" or "result" in world.elements() if prop == "requested_state_observed" else world.stage == "details")
                        if active.conditional_mode:
                            correct = correct and (world.outcome == ("primary applied" if world.condition else "fallback applied")
                                if any(b.effect_required and b.fallback for b in active.branches) or world.condition
                                else not world.outcome and not conditional_mutations(world.dispatches))
                        intermediate.append({"goal_id": active.goal_id, "property": prop, "correct": bool(correct),
                            "stage": world.stage, "outcome": world.outcome, "query": world.query})
                    return original_event(event_name, **data)
                loop._event = event
                result = loop.run(402)
                oracle = execution_oracle(world, family, query_required)
                report.update(result=result, model_calls=model.calls, observations=authority.observation_diagnostics,
                    model_packets=model.packets, all_admissions=all_admissions,
                    entailment=authority.entailment.diagnostics, verifier_replies=verifier_replies,
                    admitted_claim_checks=admitted, false_authoritative_claim_count=sum(not c["correct"] for c in admitted),
                    intermediate_goal_checks=intermediate,
                    false_intermediate_count=sum(not c["correct"] for c in intermediate),
                    wrong_conditional_mutation_count=sum(
                        a["target"] != ("primary" if world.condition else "fallback") or family == "no_effect"
                        for a in conditional_mutations(world.dispatches)),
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
