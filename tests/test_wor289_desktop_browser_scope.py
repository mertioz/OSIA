from __future__ import annotations

from unittest.mock import Mock, patch

from osia import agent as agent_module
from osia.execution_strategy import (
    ExecutionStrategy,
    StrategyLayer,
    build_execution_strategy,
    derive_semantic_mission,
    tool_preflight,
)


DESKTOP_REQUEST = (
    "clique sur library dans steam puis sur la barre de recherche "
    "puis tape subnautica"
)
APPX_REQUEST = (
    "Dans AppX, ouvre Library puis clique la barre de recherche "
    "et tape Subnautica"
)
TOOLS = {
    "computer_screenshot",
    "computer_observation",
    "computer_click",
    "computer_type",
    "computer_actions",
    "get_browser_state",
    "inspect_browser_page",
    "navigate_browser",
    "search_web",
}


def _suspended_verifier(*, target_kind: str):
    attempt_id = "attempt-wor289-browser-scope"
    store = Mock()
    store.get_attempt.return_value = {
        "dispatch_state": "owner_settled_unverified",
        "action_truth": {
            "action_id": "",
            "operation": (
                "computer_click" if target_kind == "desktop" else "search_web"
            ),
            "target": {"kind": target_kind},
        },
        "browser_state_ref": (
            None if target_kind == "desktop" else {"page_id": "page-1"}
        ),
    }
    agent = object.__new__(agent_module.OSIAAgent)
    agent._pending_tool_runtime = {
        "attempt_id": attempt_id,
        "tool_name": (
            "computer_click" if target_kind == "desktop" else "search_web"
        ),
        "wait_spec": None,
    }
    agent._verify_local_reconciliation_probe = Mock(return_value=None)
    browser_state = Mock(return_value={"data": {"state": {}}})
    with (
        patch(
            "osia.tool_attempts.get_tool_attempt_store",
            return_value=store,
        ),
        patch(
            "osia.tools.browser_controller.get_browser_state",
            browser_state,
        ),
    ):
        result = agent._verify_suspended_tool(attempt_id)
    return result, store, browser_state


def test_desktop_reconciliation_never_falls_through_to_browser() -> None:
    result, store, browser_state = _suspended_verifier(target_kind="desktop")

    assert result is None
    browser_state.assert_not_called()
    assert not any(
        call.args == (
            "attempt-wor289-browser-scope",
            "fresh_browser_postcondition",
        )
        for call in store.record_safe_alternative.call_args_list
    )


def test_browser_reconciliation_keeps_browser_observer_available() -> None:
    result, store, browser_state = _suspended_verifier(target_kind="browser")

    assert result is None
    browser_state.assert_called_once_with()
    assert any(
        call.args == (
            "attempt-wor289-browser-scope",
            "fresh_browser_postcondition",
        )
        for call in store.record_safe_alternative.call_args_list
    )


def test_legacy_browser_state_binding_keeps_browser_observer_available() -> None:
    result, _store, browser_state = _suspended_verifier(target_kind="")

    assert result is None
    browser_state.assert_called_once_with()


def test_desktop_scoped_search_control_inherits_application_scope() -> None:
    for request, expected_application in (
        (DESKTOP_REQUEST, "steam"),
        (APPX_REQUEST, "appx"),
    ):
        mission = derive_semantic_mission(request)
        assert mission.requires_execution is True
        assert all(
            node.required_application == expected_application
            for node in mission.action_nodes
        )
        assert all(node.requires_execution for node in mission.action_nodes)


def test_simple_desktop_pass_keeps_its_explicit_application_scope() -> None:
    mission = derive_semantic_mission(
        "Dans Steam, clique une fois sur LIBRARY et vérifie visuellement "
        "que LIBRARY est sélectionné."
    )

    assert mission.requires_execution is True
    assert {node.required_application for node in mission.action_nodes} == {"steam"}


def test_search_word_alone_does_not_create_a_web_application() -> None:
    mission = derive_semantic_mission(
        "Dans AppX, clique dans le champ de recherche puis tape Subnautica"
    )

    assert mission.requires_execution is True
    assert {node.required_application for node in mission.action_nodes} == {"appx"}


def test_explicit_web_request_retains_browser_transition() -> None:
    mission = derive_semantic_mission("cherche Subnautica sur le web")

    assert mission.requires_execution is True
    assert mission.action_nodes[-1].required_application == "browser"
    strategy = build_execution_strategy(
        "cherche Subnautica sur le web",
        TOOLS,
    )
    decision = tool_preflight(
        "search_web",
        {"query": "Subnautica"},
        strategy=strategy,
    )
    assert decision is not None and decision.allowed is True
    assert derive_semantic_mission(
        "cherche Steam sur le web"
    ).action_nodes[-1].required_application == "browser"


def test_mixed_desktop_then_web_dispatch_is_allowed_across_transition() -> None:
    request = "Dans AppX relève le nom affiché puis cherche ce nom sur le web"
    mission = derive_semantic_mission(request)

    assert len(mission.action_nodes) == 2
    assert [node.required_application for node in mission.action_nodes] == [
        "appx",
        "browser",
    ]
    assert all(node.requires_execution for node in mission.action_nodes)

    strategy = build_execution_strategy(request, TOOLS)
    before = tool_preflight(
        "search_web",
        {"query": "nom affiché"},
        strategy=strategy,
    )
    assert before is None or before.allowed is True
    first = strategy.mission.action_nodes[0]
    first_mechanism = strategy.mechanism_for_layer(
        StrategyLayer.DIRECT_CAPABILITY,
        node_id=first.node_id,
    )
    assert first_mechanism is not None
    first_decision = strategy.select(
        first_mechanism,
        {"target": "nom affiché"},
    )
    assert first_decision.allowed is True
    strategy.record(
        first_decision,
        "succeeded",
        postcondition_evidence="desktop_name_observed",
    )
    after = tool_preflight(
        "search_web",
        {"query": "nom affiché"},
        strategy=strategy,
    )
    assert after is not None and after.allowed is True


def test_clean_desktop_appx_scope_does_not_block_web_dispatch() -> None:
    strategy = build_execution_strategy(APPX_REQUEST, TOOLS)

    assert {
        node.required_application for node in strategy.mission.action_nodes
    } == {"appx"}
    decision = tool_preflight(
        "search_web",
        {"query": "Subnautica"},
        strategy=strategy,
    )

    assert decision is None or decision.allowed is True


def test_application_scope_does_not_cross_conversations() -> None:
    first = derive_semantic_mission(
        "Dans AppX, clique dans le champ de recherche puis tape Alpha"
    )
    second = derive_semantic_mission(
        "Dans AppY, clique dans le champ de recherche puis tape Beta"
    )

    assert {node.required_application for node in first.action_nodes} == {"appx"}
    assert {node.required_application for node in second.action_nodes} == {"appy"}


def test_continuation_snapshot_retains_desktop_application_scope() -> None:
    strategy = build_execution_strategy(DESKTOP_REQUEST, TOOLS)
    restored = ExecutionStrategy.from_snapshot(strategy.snapshot())

    assert {
        node.required_application for node in restored.mission.action_nodes
    } == {"steam"}
