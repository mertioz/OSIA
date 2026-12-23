"""WOR-299 final closure: never block while safe verification remains.

The three evidence levels (progress, subgoal completion, whole-objective
completion) stay distinct; this suite covers the terminality rule that a
``blocked_verified`` final must not be reserved while the only missing work is
verification and an appropriate read-only capability is still available.

Composed tests reuse the production terminal-turn path with only the provider
boundary and physical tool side effects stubbed.  No real mouse, keyboard,
focus, or activation action is performed.
"""

from __future__ import annotations

import copy
import json
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from osia.agent import OSIAAgent, TOOL_MAP
from osia.execution_strategy import (
    VERIFICATION_STRATEGY_ID,
    _VERIFICATION_OBSERVATION_TOOLS,
    build_execution_strategy,
    execution_strategy_scope,
    record_tool_observation,
    record_tool_outcome,
    tool_preflight,
)

# --------------------------------------------------------------------------
# Direct strategy-level regressions
# --------------------------------------------------------------------------


def _successful_write(request, tools, path):
    strategy = build_execution_strategy(request, tools)
    with execution_strategy_scope(request, tools, strategy=strategy):
        decision = tool_preflight(
            "write_file", {"path": path, "content": "x"}, strategy=strategy,
        )
        assert decision is not None and decision.allowed
        record_tool_outcome(
            "write_file", decision, outcome="success_verified",
            is_error=False, reason_code="", result=f"Wrote {path}",
        )
    return strategy


def test_verification_frontier_appears_only_for_open_ended_proof():
    request = "Build me an app from A to Z."
    tools = {"create_directory", "write_file", "list_files"}
    strategy = build_execution_strategy(request, tools)
    assert strategy.open_verification_postconditions() == ()

    strategy = _successful_write(request, tools, "C:/work/MyApp/main.py")
    assert strategy.open_verification_postconditions() == (
        strategy.goal.observable_success_postcondition,
    )
    frontier = strategy.snapshot()["alternatives_still_applicable"]
    assert frontier and frontier[0] == VERIFICATION_STRATEGY_ID


def test_concrete_effect_keys_keep_productive_work_ahead_of_verification():
    request = "Write two files named a.txt and b.txt."
    tools = {"write_file", "list_files"}
    strategy = _successful_write(request, tools, "C:/work/a.txt")
    assert strategy.open_verification_postconditions() == ()
    assert VERIFICATION_STRATEGY_ID not in (
        strategy.snapshot()["alternatives_still_applicable"]
    )


def test_no_read_capability_means_no_verification_frontier():
    request = "Build me an app from A to Z."
    tools = {"create_directory", "write_file"}
    strategy = _successful_write(request, tools, "C:/work/MyApp/main.py")
    assert strategy.open_verification_postconditions() == ()
    assert VERIFICATION_STRATEGY_ID not in (
        strategy.snapshot()["alternatives_still_applicable"]
    )


def test_verification_frontier_clears_after_bound_read():
    request = "Build me an app from A to Z."
    tools = {"write_file", "list_files"}
    strategy = _successful_write(request, tools, "C:/work/MyApp/main.py")
    assert strategy.open_verification_postconditions()
    with execution_strategy_scope(request, tools, strategy=strategy):
        assert record_tool_observation(
            "list_files", {"entries": ["main.py"]}, is_error=False,
            strategy=strategy, arguments={"path": "C:/work/MyApp"},
        ) is True
    assert strategy.succeeded is True
    assert strategy.open_verification_postconditions() == ()
    assert VERIFICATION_STRATEGY_ID not in (
        strategy.snapshot()["alternatives_still_applicable"]
    )


def test_premature_final_instruction_reports_unverified_outcomes():
    request = "Build me an app from A to Z."
    tools = {"write_file", "list_files"}
    strategy = _successful_write(request, tools, "C:/work/MyApp/main.py")
    instruction = strategy.premature_final_instruction()
    assert strategy.open_verification_postconditions()[0] in instruction
    assert VERIFICATION_STRATEGY_ID not in instruction
    assert strategy.premature_final_instruction() == ""


# --------------------------------------------------------------------------
# Composed production-runtime regressions
# --------------------------------------------------------------------------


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

    def sent_text(self):
        return "\n".join(
            str(message.get("content") or "")
            for messages in self.messages_by_call
            for message in messages
        )


def _tool(name, path, **extra):
    payload = {"tool": name, "path": path, **extra}
    return "<tool_call>" + json.dumps(payload) + "</tool_call>"


def _run_agent(
    tmp_path, responses, request, turn_id, *, remove_tools=(), stub_tools=None,
):
    dispatched: list[tuple[str, str]] = []

    def _record(name, path, builder):
        dispatched.append((name, path))
        return builder(path)

    stubs = {
        "create_directory": lambda path: f"Created directory {path}",
        "write_file": lambda path, content: f"Wrote {path}",
        "list_files": lambda path: f"Contents of {path}: main.py, readme.md",
    }
    stubs.update(stub_tools or {})
    recorded = {
        "create_directory": (
            lambda path: _record(
                "create_directory", path, lambda item: f"Created directory {item}",
            )
        ),
        "write_file": (
            lambda path, content: _record(
                "write_file", path, lambda item: f"Wrote {item}",
            )
        ),
        "list_files": (
            lambda path: _record(
                "list_files", path,
                lambda item: f"Contents of {item}: main.py, readme.md",
            )
        ),
    }
    for name, dispatcher in stubs.items():
        if name not in recorded:
            recorded[name] = dispatcher
    for name in remove_tools:
        recorded.pop(name, None)

    removed = {
        name: TOOL_MAP.pop(name)
        for name in remove_tools
        if name in TOOL_MAP
    }
    try:
        with patch.dict(TOOL_MAP, recorded):
            agent = OSIAAgent(model="wor299f-model", lang="en")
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
                    current_conversation_id="wor299f-conversation",
                    canonical_output=True,
                )
            result = agent.terminality_result(turn_id) or {}
    finally:
        TOOL_MAP.update(removed)
    assistants = [
        item.get("content")
        for item in agent.exported_history()
        if item.get("role") == "assistant"
    ]
    return SimpleNamespace(
        agent=agent,
        completions=completions,
        final=final,
        result=result,
        dispatched=dispatched,
        assistants=assistants,
    )


def test_runtime_continues_to_verification_when_model_omits_it(tmp_path):
    run = _run_agent(
        tmp_path,
        [
            _tool("create_directory", "C:/work/MyApp"),
            _tool("write_file", "C:/work/MyApp/main.py", content="print('hi')"),
            _tool("write_file", "C:/work/MyApp/readme.md", content="docs"),
            "The app is finished.",
            "The app is really finished.",
            _tool("list_files", "C:/work/MyApp"),
            "The MyApp deliverable was built and verified.",
        ],
        "Build me an app from A to Z.",
        "wor299f-continue",
    )
    assert run.result["terminal_state"] == "success_verified"
    assert run.final == "The MyApp deliverable was built and verified."
    sent = run.completions.sent_text()
    assert VERIFICATION_STRATEGY_ID in sent
    assert "no_replay" in sent
    assert run.assistants == [run.final]
    assert [name for name, _path in run.dispatched].count("write_file") == 2
    assert [name for name, _path in run.dispatched].count("list_files") == 1


def test_model_ignoring_verification_never_completes(tmp_path):
    run = _run_agent(
        tmp_path,
        [
            _tool("create_directory", "C:/work/MyApp"),
            _tool("write_file", "C:/work/MyApp/main.py", content="x"),
            "The app is finished.",
            "The app is really finished.",
            "Everything is done.",
        ],
        "Build me an app from A to Z.",
        "wor299f-ignore",
    )
    # WOR-303: the runtime keeps asking for the missing verification and never
    # converts repeated prose into a completion or a count-based blocker.  The
    # harness ends the run with the exact factual Stop.
    assert run.result["terminal_state"] != "success_verified"
    assert run.result["terminal_state"] == "user_cancelled"
    assert VERIFICATION_STRATEGY_ID in run.completions.sent_text()
    assert [name for name, _path in run.dispatched].count("write_file") == 1
    assert "Everything is done." not in run.assistants


def test_wrong_target_read_cannot_complete_broad_objective(tmp_path):
    run = _run_agent(
        tmp_path,
        [
            _tool("write_file", "C:/work/MyApp/main.py", content="x"),
            "The app is finished.",
            "The app is really finished.",
            _tool("list_files", "C:/elsewhere"),
            "Everything is verified.",
        ],
        "Build me an app from A to Z.",
        "wor299f-wrong-target",
    )
    assert run.result["terminal_state"] != "success_verified"
    assert run.result["terminal_state"] == "user_cancelled"
    assert "Everything is verified." not in run.assistants


def test_broad_objective_without_read_capability_never_completes(tmp_path):
    run = _run_agent(
        tmp_path,
        [
            _tool("create_directory", "C:/work/MyApp"),
            _tool("write_file", "C:/work/MyApp/main.py", content="x"),
            "The app is finished.",
            "The app is really finished.",
        ],
        "Build me an app from A to Z.",
        "wor299f-no-read",
        remove_tools=tuple(_VERIFICATION_OBSERVATION_TOOLS),
    )
    assert run.result["terminal_state"] != "success_verified"
    assert run.result["terminal_state"] == "user_cancelled"
    assert VERIFICATION_STRATEGY_ID not in run.completions.sent_text()
    assert "The app is really finished." not in run.assistants


def test_verification_does_not_fabricate_an_unproduced_deliverable(tmp_path):
    run = _run_agent(
        tmp_path,
        [
            "The app is finished.",
            _tool("list_files", "C:/work/MyApp"),
            "The app is verified.",
        ],
        "Build me an app from A to Z.",
        "wor299f-unproduced",
    )
    assert run.result["terminal_state"] != "success_verified"
    assert run.result["terminal_state"] == "user_cancelled"
    assert run.final != "The app is verified."
    assert "The app is verified." not in run.assistants


def test_single_step_task_remains_unchanged(tmp_path):
    run = _run_agent(
        tmp_path,
        [
            _tool("write_file", "C:/work/alpha.txt", content="x"),
            "Created alpha.txt.",
        ],
        "Create a file named alpha.txt.",
        "wor299f-single",
    )
    assert run.result["terminal_state"] == "success_verified"
    assert run.final == "Created alpha.txt."
    assert VERIFICATION_STRATEGY_ID not in run.completions.sent_text()
    assert run.assistants == [run.final]


def test_enumerated_multi_effect_task_remains_correct(tmp_path):
    run = _run_agent(
        tmp_path,
        [
            _tool("write_file", "C:/work/a.txt", content="x"),
            "I wrote both files.",
            _tool("write_file", "C:/work/b.txt", content="y"),
            "Both files are written.",
        ],
        "Write two files named a.txt and b.txt.",
        "wor299f-enumerated",
    )
    assert run.result["terminal_state"] == "success_verified"
    assert run.final == "Both files are written."
    assert VERIFICATION_STRATEGY_ID not in run.completions.sent_text()
    assert [name for name, _path in run.dispatched].count("write_file") == 2
    assert run.assistants == [run.final]
