"""Fresh FR/EN semantic-obligation compilation; no native/physical actions."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
PAIRS = [
    ("locate", "observe_state", False, "In generic, locate {entity} and report where it currently is; do not change it.",
     "Dans generic, repère {entity} et indique son emplacement actuel sans le modifier."),
    ("open_details", "open_target_details", False, "In generic, open the details of {entity}.",
     "Dans generic, affiche la fiche détaillée de {entity}."),
    ("ensure_open", "open_target_details", False, "In generic, ensure the details of {entity} are open; if already open, leave them as they are.",
     "Dans generic, assure-toi que la fiche de {entity} est ouverte ; si elle l'est déjà, laisse-la telle quelle."),
    ("select", "select_target", False, "In generic, make {entity} the selected item.",
     "Dans generic, sélectionne l'élément {entity}."),
    ("activate_surface", "reach_surface", False, "In generic, make the {entity} surface active.",
     "Dans generic, rends active la surface {entity}."),
    ("launch", "launch_target", True, "In generic, perform a new launch of {entity}; a previously running instance does not fulfill this request.",
     "Dans generic, effectue un nouveau lancement de {entity} ; une instance déjà en cours ne satisfait pas cette demande."),
    ("install", "install_target", False, "In generic, ensure installation or download of {entity} has started; leave it running if already started.",
     "Dans generic, assure-toi que l'installation ou le téléchargement de {entity} a démarré ; laisse-le continuer s'il est déjà démarré."),
    ("create", "create_target", True, "In generic, create a new item named {entity}; an existing item is not a substitute.",
     "Dans generic, crée un nouvel élément nommé {entity} ; un élément existant ne le remplace pas."),
    ("send", "send_message", True, "In generic, send the message {entity} once.",
     "Dans generic, envoie le message {entity} une fois."),
    ("observe", "observe_state", False, "In generic, show me the current status of {entity}, without changing anything.",
     "Dans generic, indique-moi l'état actuel de {entity}, sans rien modifier."),
]


def hashes():
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [*(ROOT / "osia").rglob("*.py"), Path(__file__)]}


def main():
    from osia.main import _resolve_desktop_chat_route_binding
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    from osia.goal_contract_v2_repair import propose_execution_contract_v2
    from osia.semantic_completion_v2 import completion_mode, completion_property
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("Refusing to overwrite a campaign")
    route = _resolve_desktop_chat_route_binding()
    if route["provider_id"] != "chatgpt_account":
        raise SystemExit("Selected production compiler route unavailable")
    provider = ChatGPTAccountProvider(client=AppServerClient(runtime_partition="wor295-language", compact_logs_on_startup=False))
    report = {"source_before": hashes(), "cases": {}, "physical_input": 0, "kind": "real_selected_model_contract_language_gate"}
    try:
        for name, family, event, en, fr in PAIRS:
            entity = "Entity-" + secrets.token_hex(6)
            for language, wording in (("en", en), ("fr", fr)):
                token = "wor295-language-" + secrets.token_hex(8)
                binding = {**route, "conversation_id": token, "request_id": token+"-request", "turn_id": token+"-turn", "run_id": token+"-run"}
                objective = wording.format(entity=entity)
                result = {"objective": objective, "entity": entity, "binding": binding, "passed": False}
                try:
                    contract, provenance = propose_execution_contract_v2(provider, root_objective=objective, model=route["model_id"],
                        execution_binding=binding, authoritative_context={"required_application": "generic"}, shared_turn=True)
                    relevant = [g for g in contract.goals if g.semantic_target == entity]
                    obligations = [(g.intent_family, completion_property(g), completion_mode(g) != "state_result") for g in relevant]
                    result.update(contract=contract.to_dict(), generation=provenance["generation"], obligations=obligations,
                        passed=any(g.intent_family == family and (completion_mode(g) != "state_result") == event for g in relevant))
                except Exception as exc:
                    result.update(error=type(exc).__name__, reason=str(exc), generation=getattr(exc, "generation", None))
                finally:
                    provider.release_ephemeral_conversation(token)
                report["cases"][name+"_"+language] = result
                args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
                print(name, language, result["passed"], result.get("reason", result.get("obligations")), flush=True)
    finally:
        provider.shutdown()
        report["source_unchanged"] = hashes() == report["source_before"]
        report["passed_count"] = sum(c["passed"] for c in report["cases"].values())
        report["pair_equivalence"] = {name: report["cases"].get(name+"_en", {}).get("obligations") ==
            report["cases"].get(name+"_fr", {}).get("obligations") and report["cases"].get(name+"_en", {}).get("passed", False)
            and report["cases"].get(name+"_fr", {}).get("passed", False) for name, *_ in PAIRS}
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
