"""WOR-299 turn-persistence regressions.

The deterministic provider sequence runs through the production-composed
runtime (`run_terminal_turn` -> terminality controller -> `_run_turn` with the
real tool-call parser and strategy binding).  Only the provider boundary and
the irreducible tool side effects are stubbed; no real file-system or UI
effect is performed.
"""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from osia.agent import OSIAAgent, TOOL_MAP
from osia.execution_strategy import build_execution_strategy


class _SequenceCompletions:
    def __init__(self, responses, on_exhausted=None):
        self.responses = list(responses)
        self.calls = 0
        self.messages_by_call = []
        # WOR-303: the canonical turn no longer terminalizes just because the
        # scripted provider stopped producing new material.  The harness ends
        # the run with the exact factual Stop once the script is exhausted.
        self.on_exhausted = on_exhausted

    def create(self, **kwargs):
        self.messages_by_call.append(copy.deepcopy(kwargs.get("messages") or []))
        if self.calls >= len(self.responses) and self.on_exhausted is not None:
            callback, self.on_exhausted = self.on_exhausted, None
            callback()
        index = min(self.calls, len(self.responses) - 1)
        content = self.responses[index]
        self.calls += 1
        message = SimpleNamespace(content=content, tool_calls=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def _stub_tools(monkeypatch):
    monkeypatch.setitem(
        TOOL_MAP, "create_directory",
        lambda path: f"Created directory {path}",
    )
    monkeypatch.setitem(
        TOOL_MAP, "write_file",
        lambda path, content: f"Wrote {path}",
    )
    monkeypatch.setitem(
        TOOL_MAP, "list_files",
        lambda path: "a.txt, b.txt",
    )


def _run_agent(monkeypatch, tmp_path, responses, request, turn_id):
    _stub_tools(monkeypatch)
    agent = OSIAAgent(model="wor299-model", lang="en")
    agent.provider = "ollama"
    completions = _SequenceCompletions(
        responses,
        on_exhausted=lambda: agent.request_turn_cancellation(
            turn_id, effect_possible=False,
        ),
    )
    agent.client = SimpleNamespace(
        chat=SimpleNamespace(completions=completions),
        timeout=None,
    )
    with patch("osia.turn_terminality.CONFIG_DIR", str(tmp_path)):
        final = agent.run_terminal_turn(
            request,
            turn_id=turn_id,
            current_conversation_id="wor299-conversation",
            canonical_output=True,
        )
    return agent, completions, final


_COMPOUND = (
    "Create a folder called ProjectX, write two files inside it, "
    "then list the folder contents."
)
_CREATE = (
    '<tool_call>{"tool":"create_directory","path":"C:/Temp/ProjectX"}</tool_call>'
)
_WRITE_A = (
    '<tool_call>{"tool":"write_file","path":"C:/Temp/ProjectX/a.txt",'
    '"content":"a"}</tool_call>'
)
_WRITE_B = (
    '<tool_call>{"tool":"write_file","path":"C:/Temp/ProjectX/b.txt",'
    '"content":"b"}</tool_call>'
)
_LIST = (
    '<tool_call>{"tool":"list_files","path":"C:/Temp/ProjectX"}</tool_call>'
)


def _persisted_snapshot(root, turn_id):
    path = (
        root / "turn_terminality"
        / (hashlib.sha256(turn_id.encode("utf-8")).hexdigest() + ".json")
    )
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def test_single_step_execution_still_verifies(monkeypatch, tmp_path):
    agent, completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            '<tool_call>{"tool":"create_directory","path":"C:/Temp/reports"}</tool_call>',
            "The reports directory was created.",
        ],
        "Create a directory called reports.",
        turn_id="wor299-single",
    )
    result = agent.terminality_result("wor299-single") or {}
    assert result["terminal_state"] == "success_verified"
    assert final == "The reports directory was created."
    assert completions.calls == 2


def test_partial_prose_after_one_step_cannot_claim_global_success(
    monkeypatch, tmp_path,
):
    agent, _completions, final = _run_agent(
        monkeypatch, tmp_path,
        [_CREATE, _WRITE_A, "ProjectX has been created and everything is done."],
        _COMPOUND,
        turn_id="wor299-partial",
    )
    result = agent.terminality_result("wor299-partial") or {}
    assert result["terminal_state"] != "success_verified"
    # WOR-303: the same canonical turn stays active on partial prose; the
    # harness ends it with the exact factual Stop when its script is exhausted.
    assert result["terminal_state"] == "user_cancelled"
    assert _persisted_snapshot(tmp_path, "wor299-partial")["remaining_work"]
    assistants = [
        item for item in agent.exported_history()
        if item.get("role") == "assistant"
    ]
    assert "ProjectX has been created and everything is done." not in [
        item.get("content") for item in assistants
    ]


def test_partial_then_continuation_completes_with_one_final(
    monkeypatch, tmp_path,
):
    agent, completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _CREATE,
            "The folder is created.",
            _WRITE_A,
            _WRITE_B,
            _LIST,
            "ProjectX contains a.txt and b.txt.",
        ],
        _COMPOUND,
        turn_id="wor299-continue",
    )
    result = agent.terminality_result("wor299-continue") or {}
    assert result["terminal_state"] == "success_verified"
    assert final == "ProjectX contains a.txt and b.txt."
    assert completions.calls == 6
    assistants = [
        item for item in agent.exported_history()
        if item.get("role") == "assistant"
    ]
    assert [item.get("content") for item in assistants] == [final]


def test_unclassified_clause_is_required_work_not_prose_provable():
    strategy = build_execution_strategy(
        _COMPOUND,
        {"create_directory", "write_file", "list_files"},
    )
    assert strategy.mission.action_nodes
    assert all(
        node.requires_execution for node in strategy.mission.action_nodes
    )
    assert strategy.prove_informational_nodes(
        "provider_answer:premature-claim",
    ) == ()
    assert strategy.succeeded is False


def test_tool_receipt_binds_to_its_matching_node_only():
    strategy = build_execution_strategy(
        "Create a folder called ProjectX, then list the folder contents.",
        {"create_directory", "write_file", "list_files"},
    )
    create_node = strategy.match_action_node(
        "create_directory", {"path": "C:/Temp/ProjectX"},
    )
    list_node = strategy.match_action_node(
        "list_files", {"path": "C:/Temp/ProjectX"},
    )
    assert create_node is not None
    assert create_node.source_clause == "Create a folder called ProjectX"
    assert list_node is not None
    assert list_node.source_clause == "list the folder contents"
    assert create_node is not list_node


def test_execution_required_prose_answer_is_not_terminal():
    from pathlib import Path

    from osia.turn_terminality import TurnTerminalityController

    with tempfile.TemporaryDirectory() as tmp:
        controller = TurnTerminalityController(
            turn_id="wor299-controller",
            objective="Create a folder and list it",
            required_postconditions=("the folder exists",),
            execution_required=True,
            storage_dir=Path(tmp),
        )
        decision = controller.evaluate(
            informational_answer_satisfied=True,
            provider_route="probe:model",
        )
        assert decision.terminal_state != "success_verified"
        assert controller.snapshot()["remaining_work"] == ["the folder exists"]
