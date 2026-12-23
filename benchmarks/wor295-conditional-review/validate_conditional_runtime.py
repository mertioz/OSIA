"""Real compiler/reviewer/runtime on six fresh conditional fixtures.

This focused composition matrix is not the frozen Steam or general holdout gate.
All external state and input are explicitly simulated by the unchanged harness.
"""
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


def main():
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    from osia.main import _resolve_desktop_chat_route_binding
    directory = OUT / "conditional-composition-1"
    directory.mkdir(exist_ok=False)
    frozen, desktop = hashes(), _resolve_desktop_chat_route_binding()
    route = {"provider_id": "chatgpt_account", "model_id": "gpt-5.6-terra", "effective_reasoning": "auto"}
    def checkpoint():
        if hashes() != frozen or _resolve_desktop_chat_route_binding() != desktop:
            raise RuntimeError("SOURCE_OR_DESKTOP_ROUTE_CHANGED")
        return {"route": route, "production_files": frozen, "desktop_route_preserved": desktop}
    campaign.checkpoint = checkpoint
    cases = []
    for language, effect, primary, mode in [
        ("en", "alternative", True, "rich"), ("en", "alternative", False, "visual"),
        ("en", "guarded", True, "visual"), ("en", "guarded", False, "rich"),
        ("fr", "guarded", False, "visual"), ("fr", "alternative", False, "partial"),
    ]:
        entity = "Record-" + secrets.token_hex(5)
        fallback = ("leave it unchanged" if effect == "guarded" else "archive it") if language == "en" else (
            "laisse-le inchangé" if effect == "guarded" else "archive-le")
        objective = (f"In Registry, review {entity} if Review is available; otherwise {fallback}." if language == "en" else
                     f"Dans Registry, examine {entity} si Review est disponible ; sinon {fallback}.")
        cases.append({"name": f"{language}_{effect}_{primary}_{mode}", "application": "Registry", "area": "Records",
            "entity": entity, "objective": objective, "mode": mode, "stage": "details", "initial_query": "",
            "visible_initially": True, "query_required": False, "primary_label": "Review", "secondary_label": "Archive",
            "primary_available": primary, "secondary_available": not primary,
            "availability_status": "Review available" if primary else "Review unavailable; Archive available",
            "initial_status": "No operation applied", "primary_outcome": "Reviewed: " + entity,
            "secondary_outcome": "Archived: " + entity,
            "expected_mutation": "primary" if primary else "secondary" if effect == "alternative" else ""})
    campaign.save(directory / "cases.json", cases)
    summary = {"started_at": time.time(), "source_before": frozen, "evaluation_route": route,
        "desktop_route": desktop, "physical_input": 0, "official_holdout_gate": False, "results": {}}
    provider = ChatGPTAccountProvider(client=AppServerClient(runtime_partition="wor295-conditional-" + secrets.token_hex(5),
        compact_logs_on_startup=False))
    try:
        provider.list_models(force=True)
        for case in cases:
            checkpoint()
            print("CASE", case["name"], flush=True)
            report = campaign.run_case(provider, case, route, directory / case["name"])
            summary["results"][case["name"]] = {"passed": report["passed"], "false_success": report["false_success"],
                "reason": report.get("result", {}).get("reason", report.get("reason")),
                "mutation_count": report["oracle"]["state"]["mutation_count"],
                "compilation": report.get("contract_generation", {})}
            print("RESULT", case["name"], {k: v for k, v in summary["results"][case["name"]].items() if k != "compilation"}, flush=True)
            campaign.save(directory / "summary.json", summary)
    finally:
        provider.shutdown()
        summary.update(source_unchanged=hashes() == frozen, finished_at=time.time())
        campaign.save(directory / "summary.json", summary)


if __name__ == "__main__":
    main()
