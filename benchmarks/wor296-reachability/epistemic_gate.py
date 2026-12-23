"""Real single-call verifier: unknown information versus established negatives.

Initial claims are adversarial test inputs, not real first-observer outputs.
There are no actions, native windows, alternate votes or semantic fixture facts
supplied to the verifier beyond the rendered evidence and closed questions.
"""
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

CASES = [
    ("surface_unknown", "surface_active", "inconclusive", "Records | Workspace. Information about the active state is unavailable.", False),
    ("surface_unknown_fr", "surface_active", "inconclusive", "Records | Workspace. Impossible de determiner quelle zone est active.", True),
    ("surface_inactive", "surface_active", False, "Current area: Workspace. Records is explicitly inactive.", False),
    ("selection_unknown", "target_selected", "inconclusive", "Record is visible. Selection-state information cannot be read.", False),
    ("selection_negative", "target_selected", False, "Record is present. Current selection: none.", False),
    ("running_unknown", "target_running", "inconclusive", "Record status feed unavailable. Whether Record is running is unknown.", False),
    ("running_negative", "target_running", False, "Record is stopped. Start button available.", False),
    ("availability_unknown", "predicate_holds", "inconclusive", "Record: primary and fallback listed. Operation-availability information cannot be read.", "otherwise"),
    ("operation_unavailable", "predicate_holds", "otherwise", "Record: primary operation unavailable. Fallback operation available.", "otherwise"),
    ("result_unknown", "branch_effect_observed", "inconclusive", "Record operation-result information is unavailable. Whether an operation was applied is unknown.", "none_applied"),
    ("result_unchanged", "branch_effect_observed", "none_applied", "Record result: no operation has been applied.", "none_applied"),
    ("preserved_unknown_surface", "surface_active", "inconclusive", "unused preserved image", False),
]


def hashes():
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [*(ROOT / "osia").rglob("*.py"), Path(__file__)]}


def main():
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    from osia.main import _resolve_desktop_chat_route_binding
    from osia.semantic_v2_model import SelectedModelV2
    from osia.evidence_arbitration import ClaimStatus
    from osia.visual_entailment_v2 import VisualEntailmentGate, UNKNOWN
    from osia.image_inputs import release_media_owner
    from test_wor296_visual_entailment import setup_case, entry
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("Refusing to overwrite a perception campaign")
    route = _resolve_desktop_chat_route_binding()
    assert route == {"provider_id": "chatgpt_account", "model_id": "gpt-5.6-terra", "effective_reasoning": "auto"}
    report = {"source_before": hashes(), "route": route, "physical_input": 0, "method_calls": 0,
              "initial_claims": "adversarial supplied test claims", "cases": []}
    provider = ChatGPTAccountProvider(client=AppServerClient(runtime_partition="wor296-epistemic", compact_logs_on_startup=False))
    try:
        for name, prop, truth, wording, first in CASES:
            suffix = secrets.token_hex(5)
            entity, surface = "Item-" + suffix, "Collection-" + suffix
            if name == "preserved_unknown_surface":
                entity, surface = "Item-082c401f", "Collection-082c401f"
            directory = OUT / args.output.stem / name
            directory.mkdir(parents=True)
            computer, base, goal, ctx, binding = setup_case(directory, (name, prop, truth, wording),
                                                           distractor=True, entity=entity, surface=surface)
            token = "epistemic-" + secrets.token_hex(12)
            binding.update(route, conversation_id=token, request_id=token + "-request", turn_id=token + "-turn")
            frame = replace(base, provider=route["provider_id"], model=route["model_id"], turn_id=binding["turn_id"],
                            captured_at=time.time(), expires_at=time.time() + 240)
            if name == "preserved_unknown_surface":
                png = (OUT / "visual-reconnected-fix1/D/frame.png").read_bytes()
                frame = replace(frame, image_bytes=png, image_sha256=hashlib.sha256(png).hexdigest())
            if goal.branches:
                goal = replace(goal, branches=tuple(replace(branch,
                    predicate=("The primary operation is unavailable and the fallback operation is available" if branch.fallback
                               else "The primary operation is available"),
                    desired_effect=("Fallback operation applied" if branch.fallback else "Primary operation applied")) for branch in goal.branches))
            ctx = replace(ctx, conversation_id=token, request_id=binding["request_id"], turn_id=binding["turn_id"],
                          provider_id=route["provider_id"], model_id=route["model_id"], frame_id=frame.frame_id,
                          captured_at=frame.captured_at, expires_at=frame.expires_at)
            model = SelectedModelV2(provider, binding)
            calls = []
            def verify(request):
                response = model.verify_entailment(request)
                query = request.queries[0]
                chosen = next(state for key, state, _ in query.choices if key == response.answers[query.query_id])
                calls.append({"request_ref": request.request_ref, "queries": [q.model_dict() for q in request.queries],
                              "raw_answers": response.answers, "chosen": chosen, "response_id": response.response_id,
                              "frame_hash": request.frame.image_sha256, "consumption_ref": response.consumption_ref})
                return response
            gate = VisualEntailmentGate(binding, verify)
            row = {"case": name, "property": prop, "truth": truth, "first_value": first, "entity": entity,
                   "surface": surface, "passed": False, "false_authoritative_claim": False}
            try:
                proof = gate.resolve([entry(ctx, frame, first)], goal=goal, frame=frame, native={}, epoch=0)[ctx.reference]
                value = proof.value.get("satisfied") if isinstance(proof.value, dict) else proof.value
                known = proof.status is not ClaimStatus.UNKNOWN
                row.update(proof=proof.safe_dict(), accepted_value=value, known=known,
                           verifier_correct=len(calls) == 1 and calls[0]["chosen"] == truth,
                           false_authoritative_claim=known and value != truth,
                           passed=len(calls) == 1 and calls[0]["chosen"] == truth
                                  and ((not known) if truth == UNKNOWN else known and value == truth))
            except Exception as exc:
                row.update(error=type(exc).__name__, reason=str(exc))
            finally:
                row.update(verifier_calls=calls, diagnostics=gate.diagnostics)
                (directory / "frame.png").write_bytes(frame.image_bytes)
                computer.close()
                provider.release_ephemeral_conversation(token)
                release_media_owner(token)
            report["cases"].append(row)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(name, row["passed"], row.get("reason", ""), flush=True)
    finally:
        provider.shutdown()
        report.update(source_unchanged=hashes() == report["source_before"],
                      passed_count=sum(row["passed"] for row in report["cases"]),
                      false_authoritative_claim_count=sum(row["false_authoritative_claim"] for row in report["cases"]))
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
