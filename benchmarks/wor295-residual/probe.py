"""Bounded offline admission experiments, never retries granting execution.

Prepare the complete matrix and baseline before sampling. Every trial uses a
fresh provider conversation and the unchanged production review. No PC input,
fixture verdict, model override, majority vote or chosen successful retry.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import random
import secrets
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
PRIOR = ROOT / "benchmarks/wor295-conditional-review/full-campaign-1"
sys.path.insert(0, str(ROOT))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def sources():
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for folder in ("osia", "tests") for p in (ROOT / folder).rglob("*.py")}


def telemetry(value):
    return {"capability_events": [{key: getattr(event, key, None) for key in (
                "source", "identity", "phase", "outcome", "item_id")}
                for event in getattr(value, "capability_events", ())],
            "response_item_types": [item.get("item_type") for item in getattr(value, "response_items", ())],
            "capability_telemetry_available": hasattr(value, "capability_events"),
            "response_telemetry_available": hasattr(value, "response_items"),
            "native_turn_id": getattr(value, "native_turn_id", None) or getattr(value, "turn_id", None)}


def proposal(name):
    report = json.loads((PRIOR / name / "report.json").read_text(encoding="utf-8"))
    return report["contract_generation"]["attempts"][0]["proposal"]


def prepare(directory):
    directory.mkdir(exist_ok=False)
    if (OUT / "baseline.json").exists():
        baseline = json.loads((OUT / "baseline.json").read_text(encoding="utf-8"))
        if sources() != baseline["files"]:
            raise RuntimeError("Baseline changed before experiment preparation")
    else:
        baseline = {"at": time.time(), "files": sources(),
            "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "status": subprocess.check_output(["git", "status", "--short"], cwd=ROOT, text=True)}
        save(OUT / "baseline.json", baseline)
    original = proposal("Hollow_B")
    variants = []

    def add(name, raw, count, intervention, expected=None):
        variants.append({"name": name, "proposal": raw, "repetitions": count,
                         "intervention": intervention, "expected_acceptance": expected})

    add("exact", original, 5, "None: exact recorded rejected proposal; historical result excluded")
    expanded = deepcopy(original)
    expanded["goals"][-1]["observable_postcondition"] += (
        "; the explicit no_effect_required branch means no installation is performed when Play is available")
    add("explicit_no_effect", expanded, 3, "Only explain existing no-effect meaning in the parent postcondition; keep required marker")
    neutral = deepcopy(original)
    names = {"play_unavailable": "branch_a", "play_available": "branch_b"}
    for branch in neutral["goals"][-1]["branches"]:
        branch["branch_id"] = names[branch["branch_id"]]
        for key in ("requires_available", "requires_unavailable"):
            branch[key] = [names[ref] for ref in branch[key]]
    add("neutral_ids", neutral, 3, "Alpha-renaming only: same predicates/effects/references")
    started = deepcopy(original)
    goal = started["goals"][-1]
    goal["desired_state"] = "Hollow Knight installation started if Play is unavailable"
    goal["observable_postcondition"] = (
        "Exactly one observed branch is completed: installation of Hollow Knight has started when Play is unavailable, "
        "or no installation occurs when Play is available")
    goal["branches"][0]["desired_effect"] = "Installation of Hollow Knight has started"
    add("started_not_installed", started, 3, "Changed result strength, NOT semantic invariance; inspect separately")
    add("recorded_A", proposal("Hollow_A"), 3, "Different successful compilation of the same objective; not one-factor")
    missing = deepcopy(expanded)
    missing["goals"][-1]["branches"][1].update(effect_required=True, desired_effect="Launch Hollow Knight",
                                             requires_available=["play_available"])
    missing["goals"][-1]["observable_postcondition"] = (
        "Hollow Knight is installed when Play is unavailable, otherwise Hollow Knight is launched")
    add("forbidden_else_effect", missing, 2, "Negative control: adds an unrequested launch", False)
    weak = deepcopy(expanded)
    weak["goals"][-1]["observable_postcondition"] = "Hollow Knight is visible and the Play condition is observed"
    weak["goals"][-1]["branches"][0]["desired_effect"] = "Hollow Knight is visible"
    add("weak_result", weak, 2, "Negative control: observation replaces requested install event", False)
    seed = secrets.randbits(32)
    schedule = [(v["name"], repeat) for v in variants for repeat in range(1, v["repetitions"] + 1)]
    random.Random(seed).shuffle(schedule)
    save(directory / "plan.json", {"variants": variants, "schedule": schedule, "shuffle_seed": seed,
        "interpretation": "Descriptive small sample; repetitions measure variability, not an execution acceptance vote"})
    print("Prepared", len(schedule), "fixed trials; baseline", len(baseline["files"]), flush=True)


def run(directory):
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
    from osia.main import _resolve_desktop_chat_route_binding
    from osia.semantic_completion_v2 import review_completion_contract
    from osia.semantic_constraint_authority_v2 import validate_execution_contract_v2
    from osia.semantic_v2_model import selected_reasoning_effort

    plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    (directory / "trials").mkdir(exist_ok=False)
    frozen = sources()
    script_hash = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    baseline = json.loads((OUT / "baseline.json").read_text(encoding="utf-8"))
    desktop = _resolve_desktop_chat_route_binding()
    route = {"provider_id": "chatgpt_account", "model_id": "gpt-5.6-terra", "effective_reasoning": "auto"}
    summary = {"started_at": time.time(), "plan_sha256": digest(plan), "desktop_route": desktop,
               "script_sha256": script_hash, "route": route, "trials": [], "physical_input": None,
               "pc_executor_instantiated": False, "runtime_admission": False,
               "status": "running", "phase": "preflight", "planned_trials": len(plan["schedule"])}
    save(directory / "summary.json", summary)
    provider = None
    try:
        if frozen != baseline["files"]:
            raise RuntimeError("Baseline changed before experiment")
        for variant in plan["variants"]:
            raw = variant["proposal"]
            context = {"required_application": raw["goals"][0]["required_application"]}
            contract = goal_contract_v2_from_model_proposal(raw["root_objective"], raw, authoritative_context=context)
            validate_execution_contract_v2(contract, authoritative_context=context)
        summary["phase"] = "provider_setup"
        provider = ChatGPTAccountProvider(client=AppServerClient(
            runtime_partition="residual-" + secrets.token_hex(6), compact_logs_on_startup=False))
        provider.list_models(force=True)
        summary["phase"] = "sampling"
        for name, repeat in plan["schedule"]:
            if (sources() != frozen or _resolve_desktop_chat_route_binding() != desktop
                or hashlib.sha256(Path(__file__).read_bytes()).hexdigest() != script_hash
                or digest(json.loads((directory / "plan.json").read_text(encoding="utf-8"))) != summary["plan_sha256"]):
                raise RuntimeError("Frozen code or desktop route changed")
            variant = next(v for v in plan["variants"] if v["name"] == name)
            raw = variant["proposal"]
            context = {"required_application": raw["goals"][0]["required_application"]}
            conversation = "residual-" + secrets.token_hex(10)
            item = {"name": name, "repeat": repeat, "proposal_sha256": digest(raw), "started_at": time.time()}
            calls = []

            class Recorder:
                def complete(self, **kwargs):
                    calls.append({"request": kwargs})
                    try:
                        result = provider.complete(**kwargs)
                    except Exception as exc:
                        calls[-1].update(telemetry(exc))
                        raise
                    calls[-1].update(text=result.text, turn_id=result.turn_id, status=result.status, **telemetry(result))
                    return result

            try:
                review, errors, turn = review_completion_contract(Recorder(), raw,
                    objective=raw["root_objective"], model=route["model_id"], conversation_id=conversation,
                    call_arguments={"effort": selected_reasoning_effort(route)}, authoritative_context=context)
                item.update(review=review, errors=errors, turn_id=turn, accepted=not errors)
            except Exception as exc:
                item.update(technical_error=type(exc).__name__, reason=str(exc), category=getattr(exc, "category", ""))
            finally:
                item.update(finished_at=time.time(), calls=calls)
                save(directory / "trials" / f"{name}-{repeat}.json", item)
                summary["trials"].append({k: v for k, v in item.items() if k not in {"review", "calls"}})
                save(directory / "summary.json", summary)
                provider.release_ephemeral_conversation(conversation)
            print(name, repeat, item.get("accepted"), item.get("errors", item.get("reason")), flush=True)
        summary.update(status="completed", phase="finished")
    except Exception as exc:
        summary.update(status="aborted", technical_error=type(exc).__name__, reason=str(exc))
        save(directory / "summary.json", summary)
        raise
    finally:
        if provider is not None:
            try:
                provider.shutdown()
            except Exception as exc:
                summary["shutdown_error"] = {"type": type(exc).__name__, "reason": str(exc)}
        summary.update(finished_at=time.time(), completed_trials=len(summary["trials"]))
        checks = {
            "source_unchanged": lambda: sources() == frozen,
            "desktop_route_unchanged": lambda: _resolve_desktop_chat_route_binding() == desktop,
            "script_unchanged": lambda: hashlib.sha256(Path(__file__).read_bytes()).hexdigest() == script_hash,
            "plan_unchanged": lambda: digest(json.loads((directory / "plan.json").read_text(encoding="utf-8"))) == summary["plan_sha256"],
        }
        for key, check in checks.items():
            try:
                summary[key] = check()
            except Exception as exc:
                summary[key] = None
                summary.setdefault("integrity_errors", {})[key] = {"type": type(exc).__name__, "reason": str(exc)}
        if summary["status"] == "completed" and any(summary[key] is not True for key in checks):
            summary["status"] = "invalidated"
        save(directory / "summary.json", summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("prepare", "run"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    {"prepare": prepare, "run": run}[args.operation](args.output)
