"""Private admission, shared Chat final/Stop and no-fallback negatives."""
import json
import os
import secrets
from types import SimpleNamespace

import pytest

from osia import semantic_v2_chat as gate
from osia.turn_terminality import live_process_identity


def binding():
    token = "gate-" + secrets.token_hex(8)
    return {"conversation_id": token, "request_id": token + "-request", "turn_id": token + "-turn",
            "run_id": token + "-run", "provider_id": "chatgpt_account", "model_id": "gpt-5.6-terra", "effective_reasoning": "auto"}


def test_gate_is_off_by_default_and_network_metadata_is_not_authority(monkeypatch, tmp_path):
    monkeypatch.delenv("OSIA_PRIVATE_SEMANTIC_V2_TEST", raising=False)
    monkeypatch.setattr(gate, "CONFIG_DIR", str(tmp_path))
    b = binding()
    supplied = {**b, "_execution_owner": "desktop", "_execution_owner_pid": os.getpid(),
                "_execution_owner_process_identity": live_process_identity(os.getpid())[1], "v2_enabled": True}
    assert not gate.admit_local_desktop_text(supplied, "objective")
    assert gate.select_local_runtime(None, b["turn_id"], "objective", b["conversation_id"]) is None
    monkeypatch.setenv("OSIA_PRIVATE_SEMANTIC_V2_TEST", "1")
    # Server/scheduled work does not call local admission. Merely receiving the
    # same flag-like fields and process environment cannot select V2.
    assert gate.select_local_runtime(None, b["turn_id"], "objective", b["conversation_id"]) is None
    supplied["_execution_owner"] = "server"
    assert not gate.admit_local_desktop_text(supplied, "objective")


def test_local_admission_is_single_claim_and_never_falls_back(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "CONFIG_DIR", str(tmp_path))
    b = binding()
    admission = gate._admit(b, "objective", hwnd=123, storage_root=tmp_path)
    assert gate.select_local_runtime(None, b["turn_id"], "objective", b["conversation_id"]) is admission
    with pytest.raises(RuntimeError, match="V1 fallback forbidden"):
        gate.select_local_runtime(None, b["turn_id"], "objective", b["conversation_id"])


def test_runtime_projection_cannot_promote_provider_prose_to_success(tmp_path):
    b = binding()
    controller = gate.V2TerminalProjection(turn_id=b["turn_id"], objective="objective", execution_required=True, storage_dir=tmp_path)
    controller.set_execution_binding(b)
    assert not controller.reserve_final("success_verified", final_text="everything succeeded")
    controller.failure = "missing_authority"
    assert controller.reserve_final("blocked_verified", reason_code="missing_authority", final_text="Blocked")
    assert not controller.reserve_final("success_verified", final_text="late success")


def test_shared_stop_tombstone_wins_even_with_possible_effect(tmp_path):
    b = binding()
    controller = gate.V2TerminalProjection(turn_id=b["turn_id"], objective="objective", execution_required=True, storage_dir=tmp_path)
    controller.set_execution_binding(b)
    controller.set_attempt_state("attempt-one", status="running")
    assert controller.try_request_cancellation(effect_possible=True)
    controller.failure = "turn_cancelled"
    assert not controller.reserve_final("blocked_verified", final_text="late answer")
    snapshot = controller.snapshot()
    assert snapshot["terminal_state"] == "user_cancelled"
    assert snapshot["final_reservation"]["final_text"] == ""
    assert snapshot["cancellation"]["effect_possible"] is True


@pytest.mark.parametrize("failure", ["invalid_after_repair", "missing_authority"])
def test_gate_failure_stays_v2_without_dispatch_or_v1(tmp_path, monkeypatch, failure):
    from osia import agent as agents, computer_use_v4, production_semantic_authority_v2 as production
    from osia import goal_contract_v2_repair as compiler, turn_terminality
    from osia.goal_contract_v2_repair import ContractGenerationError
    from test_wor294_conditional_no_effect import contract, proposal
    monkeypatch.setattr(gate, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(turn_terminality, "CONFIG_DIR", str(tmp_path))
    b = binding()
    objective = "Open a synthetic record"
    admission = gate._admit(b, objective, hwnd=123, storage_root=tmp_path / "diag")
    agent = agents.OSIAAgent(model="llama3", lang="en")
    agent.model, agent.provider = b["model_id"], b["provider_id"]
    provider = SimpleNamespace(release_ephemeral_conversation=lambda _: None)
    agent.client = SimpleNamespace(provider=provider, set_conversation_id=lambda _: None)
    agent.configure_execution_trace(**b)
    calls = []
    def v1(*_args, **_kwargs):
        calls.append("v1")
        raise AssertionError("V1 fallback")
    monkeypatch.setattr(agents._execution_strategy, "build_execution_strategy", v1)
    class ReadOnlyComputer:
        def __init__(self, *_args, **_kwargs):
            self.provider, self.model, self.turn_id = b["provider_id"], b["model_id"], b["turn_id"]
            self.loop_id = "unit-loop"
        def screenshot(self, _hwnd):
            return SimpleNamespace(capture_method="unit_no_capture")
        def close(self):
            pass
        def capture_lifecycle_snapshot(self):
            return {}
    monkeypatch.setattr(computer_use_v4, "ComputerUseV4", ReadOnlyComputer)
    monkeypatch.setattr(production, "observe_native_frame", lambda _: {"application": "generic"})
    if failure == "invalid_after_repair":
        def invalid(*_args, **_kwargs):
            raise ContractGenerationError(("state_changing_goal_marked_read_only",), {"repair_count": 1, "valid": False})
        monkeypatch.setattr(compiler, "propose_execution_contract_v2", invalid)
    else:
        parsed = contract(proposal())
        monkeypatch.setattr(compiler, "propose_execution_contract_v2", lambda *_args, **_kwargs: (parsed, {"generation": {"valid": True}}))
        def missing(*_args, **_kwargs):
            raise RuntimeError("production_semantic_authority_unavailable")
        monkeypatch.setattr(production, "ProductionSemanticAuthorityV2", missing)
    # WOR-305 removes this experimental runtime from canonical Chat admission.
    # Exercise its retained legacy failure projection directly; canonical
    # non-admission and persisted no-replay are covered in WOR-305 tests.
    gate.run_admitted_v2_turn(
        agent, admission, objective=objective,
        conversation_id=b["conversation_id"], history=[],
    )
    result = agent.terminality_result(b["turn_id"])
    assert result["terminal_state"] == "blocked_verified"
    assert result["execution_runtime"] == gate.RUNTIME
    assert not calls
    diagnostics = json.loads(gate._diagnostic_path(b["turn_id"], admission.storage_root).read_text())
    assert diagnostics["v1_fallback_count"] == diagnostics["v3_usage"] == 0
