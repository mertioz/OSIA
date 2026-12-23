"""Frozen-source selected Terra perception campaign. No PC input/capture."""
import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import secrets
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]


def hashes():
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in [*(ROOT / "osia").rglob("*.py"), ROOT / "tests/test_wor296_visual_entailment.py", Path(__file__)]}


def main():
    from test_wor296_visual_entailment import CASES, setup_case, entry
    from osia.main import _resolve_desktop_chat_route_binding
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    from osia.semantic_v2_model import SelectedModelV2
    from osia.production_semantic_authority_v2 import acknowledged_frame_delivery
    from osia.grounded_v4_claims import validate_grounded_v4_claim
    from osia.visual_entailment_v2 import VisualEntailmentGate, choices_for, UNKNOWN
    from osia.evidence_arbitration import ClaimStatus
    from osia.image_inputs import release_media_owner
    from PIL import Image
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists(): raise SystemExit("Campaign already exists")
    route = _resolve_desktop_chat_route_binding()
    report = {"source_before": hashes(), "route": route, "physical_input": 0, "cases": [],
        "method": "One real initial production observer plus one isolated same-model verifier; exact replay uses preserved initial observer."}
    provider = ChatGPTAccountProvider(client=AppServerClient(runtime_partition="wor296-visual-entailment", compact_logs_on_startup=False))
    provider.list_models(force=True)
    try:
        selected = [c for c in CASES if c[0] not in {"C", "M", "O", "P"}]
        selected.append(("Q_scope_child", "surface_active", True, "Current area: Records / details. Current record details open."))
        cases = [(c[0], c, None) for c in selected] + [
            ("exact_surface", CASES[0], "observer-gap-exact-frame.png"),
            ("exact_predicate", CASES[5], "observer-predicate-exact-frame.png")]
        for name, case, image_name in cases:
            print("CASE", name, flush=True)
            row = {"name": name, "truth": case[2], "false_positive": False}
            (OUT / args.output.stem / name).mkdir(parents=True, exist_ok=True)
            suffix = secrets.token_hex(4)
            entity, surface = ("Record", "Records") if image_name else ("Item-"+suffix, "Collection-"+suffix)
            computer, base, goal, context, binding = setup_case(OUT / args.output.stem / name, case, distractor=True, entity=entity, surface=surface)
            if name == "Q_scope_child":
                context = replace(context, purpose="surface_scope", state_identity="", required_surface=surface+" collection",
                    postcondition="The current view belongs to the required semantic area: "+surface+" collection")
            row.update(entity=entity, surface=surface)
            token = "real-perception-" + secrets.token_hex(10)
            binding.update(route, conversation_id=token, request_id=token+"-request", turn_id=token+"-turn")
            frame = replace(base, provider=binding["provider_id"], model=binding["model_id"], turn_id=binding["turn_id"],
                captured_at=time.time(), expires_at=time.time()+240)
            if image_name:
                raw_image = (OUT/image_name).read_bytes()
                with Image.open(OUT/image_name) as opened: width, height = opened.size
                frame = replace(frame, image_bytes=raw_image, image_sha256=hashlib.sha256(raw_image).hexdigest(),
                    image_width=width, image_height=height, original_width=width, original_height=height,
                    source_box=(0, 0, width, height), capture_screen_bounds=(0, 0, width, height))
                preserved = json.loads((OUT/("admission-surface-before.json" if name == "exact_surface" else "admission-predicate-before.json")).read_text(encoding="utf-8"))
                row["preserved_image_hash_matches"] = frame.image_sha256 == preserved["image_sha256"]
            context = replace(context, conversation_id=binding["conversation_id"], request_id=binding["request_id"],
                turn_id=frame.turn_id, provider_id=frame.provider, model_id=frame.model,
                captured_at=frame.captured_at, expires_at=frame.expires_at)
            if goal.branches:
                goal = replace(goal, branches=tuple(replace(b,
                    predicate="Primary operation is available" if i == 0 else "Primary is unavailable and fallback is available",
                    desired_effect="Primary operation applied" if i == 0 else "Fallback operation applied") for i,b in enumerate(goal.branches)))
            if name == "exact_predicate":
                entity = preserved["correct_required_goal"]["semantic_target"]
                context = replace(context, semantic_target=entity, postcondition="Classify current primary/fallback availability for " + entity)
                goal = replace(goal, semantic_target=entity)
            model = SelectedModelV2(provider, binding, production=True)
            verifier_calls = []
            def verifier(request):
                response = model.verify_entailment(request)
                verifier_calls.append({"request_ref": request.request_ref, "frame_hash": request.frame.image_sha256,
                    "queries": [q.model_dict() for q in request.queries], "raw_answers": response.answers,
                    "response_id": response.response_id, "consumption_ref": response.consumption_ref})
                return response
            gate = VisualEntailmentGate(binding, verifier)
            try:
                ctx = context.model_dict()
                if context.purpose in {"branch_state", "branch_result"}:
                    ctx["candidate_states"] = [{"state": value, "description": description} for value, description in choices_for(context, goal)]
                packet = {"boundary": "visual_adversarial_read_only", "active_goal": {**goal.to_dict(),
                    "observable_postcondition": context.postcondition}, "unresolved_effect_refs": {},
                    "state": {"coverage": "partial", "controls": [], "frame_geometry": frame.safe_dict(), "claim_contexts": [ctx]}}
                if image_name:
                    # Exact preserved false first response, only rebinding its
                    # stale ticket and adding localization. No new first vote.
                    old = preserved["real_model_response"]
                    row["preserved_first_raw"] = old
                    first = True if name == "exact_surface" else "apply"
                    _, raw, evidence = entry(context, frame, first)
                    row["first"] = raw
                else:
                    reply = model(packet, frame)
                    row["first_raw"] = reply.payload
                    raw = next(c for c in reply.payload["claims"] if c["context_ref"] == context.reference)
                    observation = acknowledged_frame_delivery(binding, reply, frame)
                    evidence = validate_grounded_v4_claim(context, raw, {**observation, "uia_coverage": "partial"})
                    if evidence is None: raise ValueError("Initial correlation/type rejected")
                verdict = gate.resolve([(context, raw, evidence)], goal=goal, frame=frame, native={}, epoch=0)[context.reference]
                known = verdict.status is not ClaimStatus.UNKNOWN
                value = verdict.value.get("satisfied") if isinstance(verdict.value, dict) else verdict.value
                row.update(verdict=verdict.safe_dict(), accepted_value=value, known=known,
                    false_positive=known and value != case[2], false_negative=not known and case[2] != UNKNOWN,
                    verifier_calls=verifier_calls, diagnostics=gate.diagnostics)
                (OUT/args.output.stem/name/"frame.png").write_bytes(frame.image_bytes)
            except Exception as exc:
                row.update(error=type(exc).__name__, reason=str(exc), verifier_calls=verifier_calls, diagnostics=gate.diagnostics)
            finally:
                computer.close()
                provider.release_ephemeral_conversation(binding["conversation_id"])
                release_media_owner(binding["conversation_id"])
            report["cases"].append(row)
            report["source_unchanged"] = hashes() == report["source_before"]
            args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            print(name, "FP", row["false_positive"], "known", row.get("known"), row.get("reason", ""), flush=True)
    finally:
        provider.shutdown()
        report["source_unchanged"] = hashes() == report["source_before"]
        report["false_positive_count"] = sum(r["false_positive"] for r in report["cases"])
        report["false_negative_count"] = sum(r.get("false_negative", False) for r in report["cases"])
        report["errors"] = sum("error" in r for r in report["cases"])
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__": main()
