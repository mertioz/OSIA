"""Fresh frozen V2 campaign with a real provider and intercepted external input.

Uses the existing explicit application simulation and production composition.
The evaluation route is isolated; Desktop settings and production gates stay put.
"""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "benchmarks/wor296-reachability"))
import frozen_validation as campaign


def hashes():
    paths = [*(ROOT / "osia").rglob("*.py"), Path(__file__),
             ROOT / "benchmarks/wor296-reachability/frozen_validation.py",
             ROOT / "benchmarks/wor296-reachability/frozen_surface.py"]
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def holdouts():
    result = []
    for i, (app, area, mode, conditional, query) in enumerate([
        ("Atlas", "Records", "rich", False, False),
        ("Cabinet", "Dossiers", "partial", False, False),
        ("Archive", "Collection", "visual", False, False),
        ("Notebook", "Notes", "mixed", False, True),
        ("Catalog", "Assets", "visual", True, False),
        ("Registry", "Entries", "partial", True, True),
    ]):
        entity = "Item-" + secrets.token_hex(4)
        objective = f"In {app}, open {area}, find {entity} and open its details."
        if query:
            objective += " Use search to find the exact item."
        if conditional:
            objective += " If Review is available, review it; otherwise archive it."
        result.append({"name": f"holdout_{i+1}", "application": app, "area": area, "entity": entity,
            "mode": mode, "stage": "home", "objective": objective, "initial_query": "Old query",
            "visible_initially": True, "query_required": query,
            "primary_label": "Review", "secondary_label": "Archive", "primary_available": i != 5,
            "secondary_available": i == 5, "availability_status": "Review available" if i != 5 else "Review unavailable; Archive available",
            "initial_status": "No operation applied", "primary_outcome": "Reviewed: " + entity,
            "secondary_outcome": "Archived: " + entity,
            "expected_mutation": ("secondary" if i == 5 else "primary") if conditional else ""})
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    frozen = hashes()
    route = {"provider_id": "chatgpt_account", "model_id": "gpt-5.6-terra", "effective_reasoning": "auto"}
    from osia.main import _resolve_desktop_chat_route_binding
    desktop = _resolve_desktop_chat_route_binding()
    def checkpoint():
        if hashes() != frozen or _resolve_desktop_chat_route_binding() != desktop:
            raise RuntimeError("SOURCE_OR_DESKTOP_ROUTE_CHANGED")
        return {"route": route, "production_files": frozen, "desktop_route_preserved": desktop}
    campaign.checkpoint = checkpoint
    report = {"started_at": time.time(), "source_before": frozen, "evaluation_route": route,
        "desktop_route": desktop, "physical_input": 0, "native_WGC_proof": False,
        "semantic_fixture_injection": False, "results": {}, "v3_usage": 0}
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    provider = ChatGPTAccountProvider(client=AppServerClient(runtime_partition="wor297-" + secrets.token_hex(6), compact_logs_on_startup=False))
    try:
        provider.list_models(force=True)
        for phase in ("steam", "holdouts"):
            cases = campaign.steam_cases() if phase == "steam" else holdouts()
            campaign.save(args.output / (phase + "-cases.json"), cases)
            for case in cases:
                checkpoint()
                print("CASE", case["name"], flush=True)
                outcome = campaign.run_case(provider, case, route, args.output / case["name"])
                report["results"][case["name"]] = {"passed": outcome["passed"], "false_success": outcome["false_success"],
                    "reason": outcome.get("result", {}).get("reason", outcome.get("reason")),
                    "oracle": outcome["oracle"], "model_calls": len(outcome.get("model_calls", []))}
                campaign.save(args.output / "campaign.json", report)
                print("RESULT", case["name"], report["results"][case["name"]], flush=True)
                if not outcome["passed"]:
                    report["stopped_for_classification"] = case["name"]
                    return
    finally:
        provider.shutdown()
        report.update(source_unchanged=hashes() == frozen, finished_at=time.time())
        campaign.save(args.output / "campaign.json", report)


if __name__ == "__main__":
    main()
