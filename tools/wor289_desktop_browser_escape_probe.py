"""Deterministic reproducer for the WOR-289 Desktop-to-Browser escape."""

from __future__ import annotations

import json
from unittest.mock import Mock, patch


REQUEST = (
    "clique sur library dans steam puis sur la barre de recherche "
    "puis tape subnautica"
)


def main() -> int:
    from osia import agent as agent_module
    from osia.execution_strategy import derive_semantic_mission

    attempt_id = "attempt_wor289_desktop_browser_escape"
    durable = {
        "dispatch_state": "owner_settled_unverified",
        "action_truth": {
            "action_id": "",
            "operation": "computer_click",
            "target": {
                "kind": "desktop",
                "application": "v4_fixture_appx",
                "surface_ref": "v4_fixture_appx",
            },
        },
        "browser_state_ref": None,
    }
    store = Mock()
    store.get_attempt.return_value = durable
    browser_state_calls: list[str] = []

    def _capture_browser_escape() -> dict:
        browser_state_calls.append("get_browser_state")
        return {"data": {"state": {}}}

    agent = object.__new__(agent_module.OSIAAgent)
    agent._pending_tool_runtime = {
        "attempt_id": attempt_id,
        "tool_name": "computer_click",
        "wait_spec": None,
    }
    agent._verify_local_reconciliation_probe = Mock(return_value=None)

    with (
        patch(
            "osia.tool_attempts.get_tool_attempt_store",
            return_value=store,
        ),
        patch(
            "osia.tools.browser_controller.get_browser_state",
            side_effect=_capture_browser_escape,
        ),
    ):
        result = agent._verify_suspended_tool(attempt_id)

    mission = derive_semantic_mission(REQUEST)
    report = {
        "request": REQUEST,
        "active_tool": "computer_click",
        "action_target_kind": "desktop",
        "local_desktop_reconciliation": "inconclusive",
        "browser_state_calls": len(browser_state_calls),
        "browser_safe_alternative_recorded": any(
            call.args == (attempt_id, "fresh_browser_postcondition")
            for call in store.record_safe_alternative.call_args_list
        ),
        "verifier_result": result,
        "semantic_nodes": [
            {
                "node_id": node.node_id,
                "source_clause": node.source_clause,
                "required_application": node.required_application,
                "required_surface": node.required_surface,
                "requires_execution": node.requires_execution,
            }
            for node in mission.action_nodes
        ],
    }
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
