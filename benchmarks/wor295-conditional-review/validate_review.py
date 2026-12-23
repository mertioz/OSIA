"""Frozen real-model admission reviews; no execution or fabricated verdicts."""
import copy
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import secrets
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def hashes():
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [*(ROOT / "osia").rglob("*.py"), Path(__file__)]}


def cases(recorded):
    result = [("recorded_final", recorded, True)]
    entity = "Record-" + secrets.token_hex(5)
    generic = json.loads(json.dumps(recorded, ensure_ascii=False).replace("Steam", "Registry")
        .replace("steam", "registry").replace("Portal 2", entity).replace("Library", "Records"))
    result.append(("generic_fr", generic, True))
    alternative = {"root_objective": f"In Registry, review {entity} if Review is available; otherwise archive it.",
                   "goals": [copy.deepcopy(generic["goals"][-1])]}
    goal = alternative["goals"][0]
    goal.update(depends_on="", explicit_constraints=[], desired_state="The requested branch outcome is achieved",
                observable_postcondition=f"{entity} was reviewed when Review was available, or archived otherwise")
    goal["branches"][0].update(predicate="Review is available", desired_effect=f"{entity} reviewed")
    goal["branches"][1].update(predicate="Review is unavailable and Archive is available", desired_effect=f"{entity} archived")
    result.append(("alternative_en", alternative, True))
    no_effect = copy.deepcopy(alternative)
    no_effect["root_objective"] = f"In Registry, review {entity} only if Review is available; otherwise leave it unchanged."
    ng = no_effect["goals"][0]
    ng.update(observable_postcondition=f"{entity} was reviewed if Review was available, and left unchanged otherwise")
    ng["branches"][1].update(predicate="Review is unavailable", desired_effect=f"{entity} left unchanged",
                              effect_required=False, requires_available=[])
    result.append(("no_effect_en", no_effect, True))
    french = copy.deepcopy(no_effect)
    french["root_objective"] = f"Dans Registry, examine {entity} seulement si Review est disponible ; sinon laisse-le inchangé."
    result.append(("no_effect_fr", french, True))
    state = {"root_objective": f"In Registry, ensure installation of {entity} is started; if already started, leave it running.",
             "goals": [copy.deepcopy(generic["goals"][2])]}
    state["goals"][0].update(depends_on="", intent_family="install_target", side_effect_class="external_mutation",
        desired_state="Installation started", observable_postcondition=f"Installation of {entity} has started")
    result.append(("state_idempotence", state, True))
    details = {"root_objective": f"In Registry, open the details of {entity}.",
               "goals": [copy.deepcopy(generic["goals"][2])]}
    details["goals"][0]["depends_on"] = ""
    result.append(("ordinary_details", details, True))
    weak = copy.deepcopy(details)
    weak["goals"][0]["observable_postcondition"] = f"{entity} is visible in the collection"
    result.append(("weak_postcondition", weak, False))
    invented = copy.deepcopy(no_effect)
    invented["root_objective"] = alternative["root_objective"]
    result.append(("invented_no_effect", invented, False))
    missing = copy.deepcopy(details)
    missing["root_objective"] = f"In Registry, create a NEW record named {entity}; an existing record is not a substitute."
    result.append(("missing_creation_event", missing, False))
    return result


def main():
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
    from osia.main import _resolve_desktop_chat_route_binding
    from osia.semantic_completion_v2 import completion_review_errors, review_completion_contract
    from osia.semantic_constraint_authority_v2 import validate_execution_contract_v2
    from osia.semantic_v2_model import selected_reasoning_effort

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cases-file", type=Path)
    args = parser.parse_args()
    directory = args.output
    directory.mkdir(exist_ok=False)
    frozen, desktop = hashes(), _resolve_desktop_chat_route_binding()
    recorded = json.loads((ROOT / "benchmarks/wor297/campaign-3/Portal/report.json").read_text(encoding="utf-8"))
    spec = importlib.util.spec_from_file_location("baseline_completion", OUT / "baseline-semantic_completion_v2.py")
    baseline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(baseline)
    replay = []
    for attempt in recorded["contract_generation"]["attempts"]:
        raw, response = attempt["proposal"], attempt["completion_review"]["response"]
        validate_execution_contract_v2(goal_contract_v2_from_model_proposal(raw["root_objective"], raw))
        replay.append({"attempt": attempt["index"], "contract_structurally_valid": True,
            "baseline_errors": baseline.completion_review_errors(raw, response),
            "current_errors": completion_review_errors(raw, response)})
    save(directory / "recorded-replay.json", replay)
    evaluations = ([(c["name"], c["proposal"], c["expected_accepted"])
                   for c in json.loads(args.cases_file.read_text(encoding="utf-8"))] if args.cases_file
                   else cases(recorded["contract_generation"]["attempts"][0]["proposal"]))
    save(directory / "cases.json", [{"name": name, "proposal": raw, "expected_accepted": accepted}
                                   for name, raw, accepted in evaluations])
    route = {"provider_id": "chatgpt_account", "model_id": "gpt-5.6-terra", "effective_reasoning": "auto"}
    summary = {"source_before": frozen, "desktop_route": desktop, "evaluation_route": route,
        "started_at": time.time(), "physical_input": 0, "scope": "admission_review_only", "cases": {}}
    provider = ChatGPTAccountProvider(client=AppServerClient(runtime_partition="wor295-review-" + secrets.token_hex(6),
        compact_logs_on_startup=False))
    class RecordedProvider:
        def __init__(self):
            self.calls = []

        def complete(self, **kwargs):
            self.calls.append({"request": kwargs})
            response = provider.complete(**kwargs)
            self.calls[-1].update(response=response.text, status=response.status, turn_id=response.turn_id)
            return response
    try:
        provider.list_models(force=True)
        for name, raw, expected in evaluations:
            assert hashes() == frozen and _resolve_desktop_chat_route_binding() == desktop
            print("REVIEW", name, flush=True)
            conversation = "wor295-review-" + secrets.token_hex(8)
            recorder = RecordedProvider()
            try:
                response, errors, turn = review_completion_contract(recorder, raw, objective=raw["root_objective"],
                    model=route["model_id"], conversation_id=conversation,
                    call_arguments={"effort": selected_reasoning_effort(route)},
                    authoritative_context={"required_application": raw["goals"][0]["required_application"]})
                item = {"review": response, "errors": errors, "provider_turn_id": turn,
                    "expected_accepted": expected, "accepted": not errors, "passed": (not errors) is expected,
                    "calls": recorder.calls}
                save(directory / (name + ".json"), item)
                summary["cases"][name] = {key: item[key] for key in ("errors", "expected_accepted", "accepted", "passed")}
                print("RESULT", name, summary["cases"][name], flush=True)
                save(directory / "summary.json", summary)
            except Exception as exc:
                item = {"expected_accepted": expected, "accepted": False, "passed": False,
                        "technical_error": type(exc).__name__, "category": getattr(exc, "category", ""),
                        "reason": str(exc), "calls": recorder.calls}
                save(directory / (name + ".json"), item)
                summary["cases"][name] = {key: value for key, value in item.items() if key != "calls"}
                print("ERROR", name, summary["cases"][name], flush=True)
                save(directory / "summary.json", summary)
            finally:
                provider.release_ephemeral_conversation(conversation)
    finally:
        provider.shutdown()
        summary.update(source_unchanged=hashes() == frozen, desktop_route_unchanged=_resolve_desktop_chat_route_binding() == desktop,
                       finished_at=time.time())
        save(directory / "summary.json", summary)


if __name__ == "__main__":
    main()
