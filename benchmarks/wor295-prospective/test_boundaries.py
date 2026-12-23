"""Offline characterizations of production boundaries, never desktop actions."""
import json
import threading
from types import SimpleNamespace


def test_selected_deepseek_route_is_blocked_before_capture_or_compilation(monkeypatch, tmp_path):
    from osia import computer_use_v4, goal_contract_v2_repair, semantic_v2_chat as gate

    def forbidden(*args, **kwargs):
        raise AssertionError("No executor or compiler may be entered")

    monkeypatch.setattr(computer_use_v4, "ComputerUseV4", forbidden)
    monkeypatch.setattr(goal_contract_v2_repair, "propose_execution_contract_v2", forbidden)
    controller = SimpleNamespace(
        set_execution_binding=lambda binding: None,
        snapshot=lambda: {},
        prepare_failure_projection=lambda boundary: None,
        failure="",
    )
    monkeypatch.setattr(gate, "V2TerminalProjection", lambda **kwargs: controller)
    binding = {
        "conversation_id": "prospective-offline-route",
        "request_id": "request", "turn_id": "turn", "run_id": "run",
        "provider_id": "deepseek", "model_id": "deepseek-flash",
        "effective_reasoning": "max",
    }
    admission = gate.LocalV2Admission(binding, "synthetic objective", 0, "offline", storage_root=tmp_path)
    agent = SimpleNamespace(
        provider="deepseek", model="deepseek-flash", lang="en",
        _activate_execution_generation=lambda *args, **kwargs: 1,
        _execution_generation_is_current=lambda **kwargs: True,
        _clear_execution_generation_context=lambda *args: None,
        _terminality_cancel_lock=threading.Lock(),
        _queued_terminal_cancellations={}, _turn_terminal_results={},
    )

    def reserve(_controller, decision, candidate, **kwargs):
        assert candidate == ""
        agent._turn_terminal_results["turn"] = {
            "terminal_state": decision.terminal_state,
            "reason": decision.reason_code,
        }
        return "blocked"

    agent._reserve_terminal_final = reserve
    assert gate.run_admitted_v2_turn(
        agent, admission, objective=admission.objective,
        conversation_id=binding["conversation_id"],
    ) == "blocked"
    diagnostic = json.loads(gate._diagnostic_path("turn", tmp_path).read_text(encoding="utf-8"))
    assert diagnostic["reason"] == "selected_provider_v2_transport_unavailable"
    assert diagnostic["terminal"]["terminal_state"] == "blocked_verified"
    assert diagnostic["v1_fallback_count"] == diagnostic["v3_usage"] == 0
    assert diagnostic["boundaries"] == []


def test_standard_details_projection_does_not_encode_added_status():
    from osia.visual_entailment_v2 import choices_for, property_definition

    basic = SimpleNamespace(
        purpose="goal_completion", state_identity="target_details_open",
        postcondition="Exact target details are open",
    )
    stronger = SimpleNamespace(
        purpose="goal_completion", state_identity="target_details_open",
        postcondition="Exact target details are open and approved status is verified",
    )
    assert property_definition(basic) == property_definition(stronger)
    assert choices_for(basic, None) == choices_for(stronger, None)
