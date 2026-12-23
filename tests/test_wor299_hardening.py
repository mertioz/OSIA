"""WOR-299 final hardening regressions.

Three false-proof/continuation classes are covered:

* an unclassified required clause must never be proven by word/target overlap;
* a read-only observation must bind the exact target it observed;
* a broad creation objective must keep accepting verified progress and may
  only complete once a produced deliverable is covered by fresh verification
  evidence.

The composed-runtime tests reuse the production terminal-turn path with only
the provider boundary and physical tool side effects stubbed.
"""

from __future__ import annotations

import copy
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import patch

from osia.agent import OSIAAgent, TOOL_MAP
from osia.execution_strategy import (
    ExecutionStrategy,
    build_execution_strategy,
    execution_strategy_scope,
    record_tool_observation,
    record_tool_outcome,
    tool_preflight,
)

# --------------------------------------------------------------------------
# Direct strategy-level regressions
# --------------------------------------------------------------------------


def test_unclassified_required_clause_is_not_proven_by_target_overlap():
    request = "Create a folder called ProjectX. Organize the remaining items."
    strategy = build_execution_strategy(
        request, {"create_directory", "write_file", "list_files"},
    )
    unclassified = strategy.mission.action_nodes[1]
    assert unclassified.requested_action == ""
    assert unclassified.requires_execution is True
    keys = strategy.required_effect_keys(unclassified)
    assert len(keys) == 1 and keys[0].startswith("unresolved:")

    with execution_strategy_scope(
        request, {"create_directory", "write_file", "list_files"},
        strategy=strategy,
    ):
        created = tool_preflight(
            "create_directory", {"path": "C:/Temp/ProjectX"}, strategy=strategy,
        )
        assert created is not None and created.allowed
        record_tool_outcome(
            "create_directory", created, outcome="success_verified",
            is_error=False, reason_code="", result="Created ProjectX",
        )
        overlapped = tool_preflight(
            "write_file",
            {"path": "C:/Temp/ProjectX/remaining-items.txt", "content": "x"},
            strategy=strategy,
        )
        assert overlapped is not None and overlapped.allowed
        record_tool_outcome(
            "write_file", overlapped, outcome="success_verified",
            is_error=False, reason_code="",
            result="Wrote C:/Temp/ProjectX/remaining-items.txt",
        )
    assert unclassified.status == "pending"
    assert strategy.succeeded is False
    assert (
        unclassified.observable_success_postcondition
        not in strategy.proven_postconditions
    )

    assert strategy.verify_postcondition(
        "explicit_check:remaining-items",
        postcondition=unclassified.observable_success_postcondition,
    )
    assert unclassified.status == "succeeded"
    assert strategy.succeeded is True


def test_require_execution_promotes_unclassified_clause_not_prose():
    strategy = build_execution_strategy(
        "Organize this project completely.", {"write_file", "list_files"},
    )
    assert strategy.requires_execution is False
    strategy.require_execution()
    node = strategy.mission.action_nodes[0]
    assert node.requires_execution is True
    assert node.requested_action == ""
    assert node.observable_success_postcondition not in (
        strategy.proven_postconditions
    )
    assert strategy.prove_informational_nodes(
        "provider_answer:premature-claim",
    ) == ()
    assert strategy.succeeded is False


def test_unclassified_clause_completes_only_with_fresh_bound_verification():
    request = "Organize this project completely."
    strategy = build_execution_strategy(request, {"write_file", "list_files"})
    strategy.require_execution()
    node = strategy.mission.action_nodes[0]
    with execution_strategy_scope(request, {"write_file", "list_files"}, strategy=strategy):
        mutate = tool_preflight(
            "write_file",
            {"path": "C:/work/project/notes.txt", "content": "sorted"},
            strategy=strategy,
        )
        assert mutate is not None and mutate.allowed
        record_tool_outcome(
            "write_file", mutate, outcome="success_verified", is_error=False,
            reason_code="", result="Wrote C:/work/project/notes.txt",
        )
        assert node.status == "pending"
        wrong = record_tool_observation(
            "list_files", {"entries": ["notes.txt"]}, is_error=False,
            strategy=strategy, arguments={"path": "C:/elsewhere"},
        )
        assert wrong is False
        assert node.status == "pending"
        right = record_tool_observation(
            "list_files", {"entries": ["notes.txt"]}, is_error=False,
            strategy=strategy, arguments={"path": "C:/work/project"},
        )
        assert right is True
    assert node.status == "succeeded"
    assert strategy.succeeded is True


def test_wrong_target_list_files_cannot_prove_observation_node():
    request = "List the contents of the folder Alpha."
    strategy = build_execution_strategy(request, {"list_files"})
    with execution_strategy_scope(request, {"list_files"}, strategy=strategy):
        assert record_tool_observation(
            "list_files", {"entries": ["beta.txt"]}, is_error=False,
            strategy=strategy, arguments={"path": "C:/beta"},
        ) is False
    assert strategy.goal.status == "pending"

    strategy = build_execution_strategy(request, {"list_files"})
    with execution_strategy_scope(request, {"list_files"}, strategy=strategy):
        assert record_tool_observation(
            "list_files", {"entries": ["alpha.txt"]}, is_error=False,
            strategy=strategy, arguments={"path": "C:/alpha"},
        ) is True
    assert strategy.goal.status == "succeeded"
    assert strategy.succeeded is True


def test_deictic_observation_binds_the_context_artifact_only():
    request = "Create a folder called ProjectX, then list the folder contents."
    strategy = build_execution_strategy(
        request, {"create_directory", "list_files"},
    )
    with execution_strategy_scope(
        request, {"create_directory", "list_files"}, strategy=strategy,
    ):
        created = tool_preflight(
            "create_directory", {"path": "C:/Temp/ProjectX"}, strategy=strategy,
        )
        assert created is not None and created.allowed
        record_tool_outcome(
            "create_directory", created, outcome="success_verified",
            is_error=False, reason_code="", result="Created ProjectX",
        )
        assert record_tool_observation(
            "list_files", {"entries": ["other.txt"]}, is_error=False,
            strategy=strategy, arguments={"path": "C:/Temp/Other"},
        ) is False
        assert record_tool_observation(
            "list_files", {"entries": ["a.txt"]}, is_error=False,
            strategy=strategy, arguments={"path": "C:/Temp/ProjectX"},
        ) is True
    assert strategy.succeeded is True


def test_unrelated_read_cannot_verify_broad_deliverable():
    request = "Build me an app from A to Z."
    strategy = build_execution_strategy(
        request, {"create_directory", "write_file", "read_file", "list_files"},
    )
    node = strategy.goal
    with execution_strategy_scope(
        request, {"create_directory", "write_file", "read_file", "list_files"},
        strategy=strategy,
    ):
        wrote = tool_preflight(
            "write_file", {"path": "C:/work/MyApp/main.py", "content": "x"},
            strategy=strategy,
        )
        assert wrote is not None and wrote.allowed
        record_tool_outcome(
            "write_file", wrote, outcome="success_verified", is_error=False,
            reason_code="", result="Wrote main.py",
        )
        assert strategy.verify_open_effects(
            node,
            evidence="unrelated_read",
            observed_targets=("C:/somewhere/else.txt",),
        ) is False
        assert node.status == "pending"
        assert node.observable_success_postcondition not in (
            strategy.proven_postconditions
        )
        assert strategy.verify_open_effects(
            node,
            evidence="exact_deliverable_read",
            observed_targets=("C:/work/MyApp/main.py",),
        ) is True
    assert node.status == "succeeded"
    assert strategy.succeeded is True


def test_parent_listing_without_artifact_name_cannot_verify():
    request = "Build me an app from A to Z."
    strategy = build_execution_strategy(request, {"write_file", "list_files"})
    node = strategy.goal
    with execution_strategy_scope(
        request, {"write_file", "list_files"}, strategy=strategy,
    ):
        wrote = tool_preflight(
            "write_file", {"path": "C:/work/MyApp/main.py", "content": "x"},
            strategy=strategy,
        )
        assert wrote is not None and wrote.allowed
        record_tool_outcome(
            "write_file", wrote, outcome="success_verified", is_error=False,
            reason_code="", result="Wrote main.py",
        )
        assert strategy.verify_open_effects(
            node,
            evidence="listing_without_artifact",
            observed_targets=("C:/work/MyApp",),
            observed_text="the directory is empty",
        ) is False
        assert node.status == "pending"
        assert strategy.verify_open_effects(
            node,
            evidence="listing_with_artifact",
            observed_targets=("C:/work/MyApp",),
            observed_text="Contents of C:/work/MyApp: main.py",
        ) is True
    assert node.status == "succeeded"


def test_open_effect_survives_snapshot_and_verifies_after_restore():
    request = "Build me an app from A to Z."
    strategy = build_execution_strategy(
        request, {"create_directory", "write_file", "list_files"},
    )
    with execution_strategy_scope(
        request, {"create_directory", "write_file", "list_files"},
        strategy=strategy,
    ):
        wrote = tool_preflight(
            "write_file", {"path": "C:/work/MyApp/main.py", "content": "x"},
            strategy=strategy,
        )
        assert wrote is not None and wrote.allowed
        record_tool_outcome(
            "write_file", wrote, outcome="success_verified", is_error=False,
            reason_code="", result="Wrote main.py",
        )
    restored = ExecutionStrategy.from_snapshot(strategy.snapshot())
    restored_node = restored.goal
    assert restored.deliverable_artifacts()
    with execution_strategy_scope(
        request, {"create_directory", "write_file", "list_files"},
        strategy=restored,
    ):
        assert record_tool_observation(
            "list_files", {"entries": ["main.py"]}, is_error=False,
            strategy=restored, arguments={"path": "C:/work/MyApp"},
        ) is True
    assert restored_node.status == "succeeded"
    assert restored.succeeded is True


def test_informational_requests_do_not_become_execution_requirements():
    for request in (
        "Tell me three benefits of walking.",
        "Create a list of 3 ideas.",
    ):
        strategy = build_execution_strategy(
            request, {"write_file", "list_files"},
        )
        assert strategy.requires_execution is False
        assert strategy.succeeded is False


# --------------------------------------------------------------------------
# Composed production-runtime regressions
# --------------------------------------------------------------------------


def _persisted_snapshot(root, turn_id):
    path = (
        root / "turn_terminality"
        / (hashlib.sha256(turn_id.encode("utf-8")).hexdigest() + ".json")
    )
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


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
        lambda path: f"Contents of {path}: main.py, readme.md",
    )


def _run_agent(monkeypatch, tmp_path, responses, request, turn_id):
    _stub_tools(monkeypatch)
    agent = OSIAAgent(model="wor299h-model", lang="en")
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
            current_conversation_id="wor299h-conversation",
            canonical_output=True,
        )
    return agent, completions, final


def _tool(name, path, **extra):
    import json

    payload = {"tool": name, "path": path, **extra}
    return "<tool_call>" + json.dumps(payload) + "</tool_call>"


def test_broad_creation_mission_continues_to_verified_deliverable(
    monkeypatch, tmp_path,
):
    agent, completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _tool("create_directory", "C:/work/MyApp"),
            "The directory is there.",
            _tool("write_file", "C:/work/MyApp/main.py", content="print('hi')"),
            _tool("write_file", "C:/work/MyApp/readme.md", content="docs"),
            _tool("list_files", "C:/work/MyApp"),
            "The MyApp deliverable was built and verified.",
        ],
        "Build me an app from A to Z.",
        turn_id="wor299h-broad",
    )
    result = agent.terminality_result("wor299h-broad") or {}
    assert result["terminal_state"] == "success_verified"
    assert completions.calls == 6
    assert final == "The MyApp deliverable was built and verified."
    assistants = [
        item for item in agent.exported_history()
        if item.get("role") == "assistant"
    ]
    assert [item.get("content") for item in assistants] == [final]


def test_broad_creation_without_verification_does_not_claim_success(
    monkeypatch, tmp_path,
):
    agent, _completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _tool("write_file", "C:/work/MyApp/main.py", content="x"),
            "The app is finished.",
        ],
        "Build me an app from A to Z.",
        turn_id="wor299h-unverified",
    )
    result = agent.terminality_result("wor299h-unverified") or {}
    assert result["terminal_state"] != "success_verified"
    assert result["terminal_state"] == "user_cancelled"
    persisted = _persisted_snapshot(tmp_path, "wor299h-unverified")
    assert persisted["remaining_work"]
    assert final != "The app is finished."


def test_website_deliverable_accepts_generic_local_capability(
    monkeypatch, tmp_path,
):
    agent, completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _tool("create_directory", "C:/work/site"),
            _tool("write_file", "C:/work/site/index.html", content="<html>"),
            _tool("list_files", "C:/work/site"),
            "The complete website is built and verified.",
        ],
        "Make me a complete website.",
        turn_id="wor299h-website",
    )
    result = agent.terminality_result("wor299h-website") or {}
    assert result["terminal_state"] == "success_verified"
    assert completions.calls == 4
    assert final == "The complete website is built and verified."
