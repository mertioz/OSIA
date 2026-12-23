"""Non-physical negative integration probes. These do NOT certify a live gate."""
from types import SimpleNamespace
import secrets
import time

import pytest


def test_default_desktop_chat_reaches_v1_selection_before_any_dispatch(monkeypatch):
    from osia import agent as agent_module, main
    from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2

    class V1Selected(Exception):
        pass

    request = "Open the details of Synthetic-" + secrets.token_hex(8)
    selected = []
    def select_v1(objective, tools, **kwargs):
        selected.append(objective)
        raise V1Selected
    def unexpected_v2(*_args, **_kwargs):
        pytest.fail("ordinary Chat unexpectedly selected V2")
    monkeypatch.setattr(agent_module._execution_strategy, "build_execution_strategy", select_v1)
    monkeypatch.setattr(SemanticExecutionLoopV2, "__init__", unexpected_v2)
    # Only fields read before the selection seam; no provider/client/OS owner.
    agent = agent_module.OSIAAgent.__new__(agent_module.OSIAAgent)
    agent._tool_attempt_metadata = {}
    agent._slash_turn_directives = None
    with pytest.raises(V1Selected):
        main._run_turn_to_terminality(agent, request, turn_id="readiness-turn")
    assert selected == [request]


def test_production_v4_permission_callback_cannot_authorize_unwrapped_v2(monkeypatch):
    from osia import computer_use_v4_integration as integration, tool_attempts
    monkeypatch.setattr(tool_attempts, "current_tool_attempt_id", lambda: "")
    with integration.computer_use_v4_turn_scope(
        "fixture", "selected-model", conversation_id="readiness", turn_id="readiness-turn",
    ):
        allowed, reason = integration._permission_preflight(None, None)
    assert not allowed
    assert reason == "unified_chat_permission_preflight_missing"


def test_production_observation_cannot_stage_without_v1_strategy_binding(monkeypatch):
    from osia import computer_use_v4_integration as integration, execution_strategy
    monkeypatch.setattr(integration, "computer_use_v4_tools_available", lambda: True)
    monkeypatch.setattr(execution_strategy, "current_execution_strategy", lambda: None)
    with integration.computer_use_v4_turn_scope(
        "fixture", "selected-model", conversation_id="readiness", turn_id="readiness-turn",
    ) as state:
        # No pixels/capture or input callbacks: isolate only the real staging
        # function's binding requirement with a current route-matching frame.
        frame = SimpleNamespace(frame_id="readiness-frame", loop_id=state.loop_id,
                                turn_id=state.turn_id, provider=state.provider,
                                model=state.model, expires_at=time.time() + 60)
        state.loop = SimpleNamespace(frame=lambda _: frame, latest_frame_id=frame.frame_id,
                                     close=lambda: None, capture_lifecycle_snapshot=lambda: {})
        result = integration.tool_computer_observation(
            frame.frame_id, "satisfied", "A synthetic exact state is visible",
        )
    assert "VISUAL_EVIDENCE_BINDING_FAILED" in result["text"]


def test_evaluation_reply_does_not_supply_production_semantic_control_authority():
    from osia.wor292_semantic_loop_probe import decision_schema
    from osia.semantic_execution_loop_v2 import MethodAuthority
    proposal_fields = decision_schema()["properties"]
    action_fields = proposal_fields["action"]["properties"]
    # Required trusted host decisions are intentionally absent from the model
    # action schema. A live adapter cannot equate pixels/labels with these facts.
    assert "target_ref" in MethodAuthority.__dataclass_fields__
    assert "branch_id" in MethodAuthority.__dataclass_fields__
    assert "safe_after_unknown" in MethodAuthority.__dataclass_fields__
    assert not {"target_ref", "branch_id", "safe_after_unknown"}.intersection(action_fields)
    assert "branch_predicates" not in proposal_fields
