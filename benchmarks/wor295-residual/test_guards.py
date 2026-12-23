"""Offline regression checks for this investigation; never invoke a real model."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from probe import ROOT
from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
from osia.goal_contract_v2_repair import (
    ContractGenerationError, propose_execution_contract_v2, repair_preservation_errors,
)
from osia.semantic_completion_v2 import completion_review_errors
from osia.semantic_constraint_authority_v2 import validate_execution_contract_v2

OUT = Path(__file__).resolve().parent


def recorded():
    path = ROOT / "benchmarks/wor295-conditional-review/full-campaign-1/Hollow_B/report.json"
    return json.loads(path.read_text(encoding="utf-8"))["contract_generation"]["attempts"][0]


def test_combined_rejection_never_revotes_or_repairs_branches():
    attempt = recorded()
    calls = []

    class Provider:
        def complete(self, **kwargs):
            calls.append(kwargs)
            assert len(calls) <= 2, "No extra vote after branch preservation refusal"
            payload = attempt["proposal"] if len(calls) == 1 else attempt["completion_review"]["response"]
            return SimpleNamespace(text=json.dumps(payload), status="completed", model_rerouted=False,
                                   effective_model_id="selected", turn_id=f"turn-{len(calls)}")

    with pytest.raises(ContractGenerationError) as failure:
        propose_execution_contract_v2(Provider(), root_objective=attempt["proposal"]["root_objective"],
            model="selected", execution_binding={"conversation_id": "offline", "model_id": "selected"},
            authoritative_context={"required_application": "steam"})
    assert list(failure.value.errors) == attempt["errors"]
    assert failure.value.generation["repair_count"] == 0
    assert failure.value.generation["valid"] is False and len(calls) == 2


def test_all_experiment_variants_are_structurally_admissible():
    plan = json.loads((OUT / "experiment-2/plan.json").read_text(encoding="utf-8"))
    for variant in plan["variants"]:
        raw = variant["proposal"]
        context = {"required_application": raw["goals"][0]["required_application"]}
        contract = goal_contract_v2_from_model_proposal(raw["root_objective"], raw, authoritative_context=context)
        validate_execution_contract_v2(contract, authoritative_context=context)
        for branch in contract.goals[-1].branches:
            if not branch.effect_required:
                assert branch.desired_effect == "no_effect_required"


@pytest.mark.parametrize("change", ["result_phase", "no_effect", "predicate", "branch_exclusion"])
def test_semantic_disagreement_never_permits_arbitrary_branch_repair(change):
    attempt = recorded()
    before, after = attempt["proposal"], deepcopy(attempt["proposal"])
    branches = after["goals"][-1]["branches"]
    if change == "result_phase":
        branches[0]["desired_effect"] = "Installation has started"
        expected = "repair_changed_branch_semantics"
    elif change == "no_effect":
        branches[1]["effect_required"] = True
        expected = "repair_changed_branch_effect_requirement"
    elif change == "predicate":
        branches[1]["predicate"] = "Installation is unavailable"
        expected = "repair_changed_branch_semantics"
    else:
        branches[1]["requires_unavailable"] = []
        expected = "repair_weakened_branch_predicate"
    failures = repair_preservation_errors(before, after, attempt["errors"],
                                          completion_review=attempt["completion_review"]["response"])
    assert expected in failures


def test_unknown_is_a_classification_mismatch_not_a_proved_order_of_strength():
    attempt = recorded()
    raw, review = attempt["proposal"], attempt["completion_review"]["response"]
    assert review["goals"][-1]["required_completion_mode"] == raw["goals"][-1]["completion_mode"] == "effect_event"
    assert review["goals"][-1]["postcondition_property"] == "unknown"
    assert list(completion_review_errors(raw, review, authoritative_context={"required_application": "steam"})) == attempt["errors"]


def test_branch_alpha_renaming_is_reversible_without_changing_predicates():
    plan = json.loads((OUT / "experiment-2/plan.json").read_text(encoding="utf-8"))
    variants = {v["name"]: v["proposal"] for v in plan["variants"]}
    candidate = deepcopy(variants["neutral_ids"])
    names = {"branch_a": "play_unavailable", "branch_b": "play_available"}
    for branch in candidate["goals"][-1]["branches"]:
        branch["branch_id"] = names[branch["branch_id"]]
        for key in ("requires_available", "requires_unavailable"):
            branch[key] = [names[value] for value in branch[key]]
    assert candidate == variants["exact"]


@pytest.mark.parametrize("phase", ["preflight", "provider_setup", "review_error", "completed", "native_error", "damaged_plan"])
def test_probe_records_setup_failures_and_qualifies_native_telemetry(tmp_path, monkeypatch, phase):
    import probe
    import osia.main
    import osia.chatgpt_account.app_server_client as client_module
    import osia.chatgpt_account.provider as provider_module
    import osia.semantic_constraint_authority_v2 as constraints

    trial_dir = tmp_path / "experiment"
    trial_dir.mkdir()
    attempt = recorded()
    probe.save(trial_dir / "plan.json", {"variants": [{"name": "exact", "proposal": attempt["proposal"]}],
                                       "schedule": [["exact", 1]]})
    probe.save(tmp_path / "baseline.json", {"files": {}})
    monkeypatch.setattr(probe, "OUT", tmp_path)
    monkeypatch.setattr(probe, "sources", lambda: {})
    monkeypatch.setattr(osia.main, "_resolve_desktop_chat_route_binding", lambda: {"provider_id": "unchanged"})
    monkeypatch.setattr(client_module, "AppServerClient", lambda **kwargs: None)
    calls = []

    class Provider:
        def __init__(self, **kwargs):
            calls.append("construct")
            if phase == "provider_setup":
                raise RuntimeError("planned setup failure")

        def list_models(self, **kwargs):
            if phase == "damaged_plan":
                (trial_dir / "plan.json").write_text("{", encoding="utf-8")
            return []

        def complete(self, **kwargs):
            calls.append("review")
            if phase == "review_error":
                raise RuntimeError("planned review failure")
            event = SimpleNamespace(source="provider_native", identity="web_search", phase="completed",
                                    outcome="success_verified", item_id="item", arguments={"unlogged": "private"})
            if phase == "native_error":
                error = client_module.AppServerError("planned native failure", capability_events=(event,),
                                                     native_turn_id="native-turn")
                error.response_items = ({"item_type": "webSearch", "unlogged": "private"},)
                raise provider_module.AccountProviderError(error, selected_model=kwargs["model"])
            return SimpleNamespace(text=json.dumps(attempt["completion_review"]["response"]), status="completed",
                turn_id="test-turn", effective_model_id=kwargs["model"], capability_events=(event,),
                response_items=({"item_type": "webSearch", "unlogged": "private"},))

        def release_ephemeral_conversation(self, conversation):
            pass

        def shutdown(self):
            pass

    monkeypatch.setattr(provider_module, "ChatGPTAccountProvider", Provider)
    if phase == "preflight":
        def fail(*args, **kwargs):
            raise RuntimeError("planned preflight failure")
        monkeypatch.setattr(constraints, "validate_execution_contract_v2", fail)
    if phase in {"preflight", "provider_setup", "damaged_plan"}:
        with pytest.raises(json.JSONDecodeError if phase == "damaged_plan" else RuntimeError):
            probe.run(trial_dir)
    else:
        probe.run(trial_dir)
    summary = json.loads((trial_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["physical_input"] is None and summary["runtime_admission"] is False
    assert summary["planned_trials"] == 1
    if phase in {"preflight", "provider_setup", "damaged_plan"}:
        assert summary["status"] == "aborted" and summary["phase"] == ("sampling" if phase == "damaged_plan" else phase)
        assert summary["completed_trials"] == 0
        assert summary["technical_error"] == ("JSONDecodeError" if phase == "damaged_plan" else "RuntimeError")
        if phase == "damaged_plan":
            assert summary["plan_unchanged"] is None and "plan_unchanged" in summary["integrity_errors"]
        assert "review" not in calls
    else:
        assert summary["status"] == "completed" and summary["completed_trials"] == 1
        item = json.loads((trial_dir / "trials/exact-1.json").read_text(encoding="utf-8"))
        if phase == "review_error":
            assert item["technical_error"] == "RuntimeError" and "accepted" not in item
        else:
            telemetry = item["calls"][0]
            assert telemetry["capability_telemetry_available"] and telemetry["response_telemetry_available"]
            assert telemetry["response_item_types"] == ["webSearch"]
            assert telemetry["capability_events"][0]["identity"] == "web_search"
            assert "unlogged" not in json.dumps(telemetry)
            if phase == "native_error":
                assert item["technical_error"] == "AccountProviderError" and "accepted" not in item
                assert telemetry["native_turn_id"] == "native-turn"
