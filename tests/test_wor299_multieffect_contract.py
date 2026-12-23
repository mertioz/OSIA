"""WOR-299 multi-effect/composite-objective proof-sufficiency regressions.

The proof model must let one receipt establish exactly the user-required
effect/postcondition its evidence demonstrates.  Quantified, enumerated and
mechanically unresolved requirements cannot collapse into one successful
primitive, and broad creation objectives may not terminate on partial
progress or on provider prose.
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
    record_tool_outcome,
    tool_preflight,
)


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


def _persisted_snapshot(root, turn_id):
    path = (
        root / "turn_terminality"
        / (hashlib.sha256(turn_id.encode("utf-8")).hexdigest() + ".json")
    )
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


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
            current_conversation_id="wor299-contract",
            canonical_output=True,
        )
    return agent, completions, final


def _tool(tool_name: str, **arguments) -> str:
    payload = {"tool": tool_name, **arguments}
    return "<tool_call>" + json.dumps(payload) + "</tool_call>"


# ---------------------------------------------------------------------------
# Single-effect objectives keep the historical proof model.
# ---------------------------------------------------------------------------


def test_single_effect_objective_still_completes_normally(monkeypatch, tmp_path):
    agent, completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _tool("write_file", path="C:/Temp/notes.txt", content="hello"),
            "notes.txt was written.",
        ],
        "Write a file called notes.txt with the content hello.",
        turn_id="contract-single-effect",
    )

    result = agent.terminality_result("contract-single-effect") or {}
    assert result.get("terminal_state") == "success_verified"
    assert final == "notes.txt was written."
    assert completions.calls == 2


# ---------------------------------------------------------------------------
# Quantified effects: every requested outcome is required.
# ---------------------------------------------------------------------------


def test_two_files_require_both_distinct_writes(monkeypatch, tmp_path):
    request = "Write two files named a.txt and b.txt."
    agent, completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _tool("write_file", path="C:/Temp/a.txt", content="a"),
            "Both files exist now.",
            _tool("write_file", path="C:/Temp/b.txt", content="b"),
            "a.txt and b.txt are written.",
        ],
        request,
        turn_id="contract-two-files",
    )

    result = agent.terminality_result("contract-two-files") or {}
    assert result.get("terminal_state") == "success_verified"
    # The first prose claim was not accepted as terminal: the turn needed the
    # second independently required write before it could finish.
    assert completions.calls == 4
    assert final == "a.txt and b.txt are written."


def test_one_of_two_writes_plus_prose_cannot_complete(monkeypatch, tmp_path):
    request = "Write two files named a.txt and b.txt."
    agent, completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _tool("write_file", path="C:/Temp/a.txt", content="a"),
            "Both files exist and the task is complete.",
        ],
        request,
        turn_id="contract-partial-prose",
    )

    result = agent.terminality_result("contract-partial-prose") or {}
    assert result.get("terminal_state") != "success_verified"
    # WOR-303: unfinished work is never terminated by a count; the harness
    # ends the run with the exact factual Stop once its script is exhausted.
    assert result.get("terminal_state") == "user_cancelled"
    snapshot = _persisted_snapshot(tmp_path, "contract-partial-prose")
    assert snapshot.get("proven_postconditions") in ({}, None)
    assert snapshot.get("remaining_work")
    assert final != "Both files exist and the task is complete."
    assert completions.calls > 2


def test_three_files_require_three_writes(monkeypatch, tmp_path):
    request = "Create these three files: a.txt, b.txt, c.txt."
    agent, completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _tool("write_file", path="C:/Temp/a.txt", content="a"),
            _tool("write_file", path="C:/Temp/b.txt", content="b"),
            "All three files are created.",
            _tool("write_file", path="C:/Temp/c.txt", content="c"),
            "a.txt, b.txt and c.txt exist.",
        ],
        request,
        turn_id="contract-three-files",
    )

    result = agent.terminality_result("contract-three-files") or {}
    assert result.get("terminal_state") == "success_verified"
    assert completions.calls == 5
    assert final == "a.txt, b.txt and c.txt exist."


def test_enumerated_targets_reject_duplicate_and_off_target_effects(
    monkeypatch, tmp_path,
):
    request = "Write two files named a.txt and b.txt."
    agent, _completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _tool("write_file", path="C:/Temp/a.txt", content="a"),
            _tool("write_file", path="C:/Temp/a.txt", content="a again"),
            "a.txt was written twice.",
        ],
        request,
        turn_id="contract-target-duplicates",
    )

    result = agent.terminality_result("contract-target-duplicates") or {}
    assert result.get("terminal_state") != "success_verified"
    assert result.get("terminal_state") == "user_cancelled"
    snapshot = _persisted_snapshot(tmp_path, "contract-target-duplicates")
    assert snapshot.get("proven_postconditions") in ({}, None)
    assert snapshot.get("remaining_work")


def test_long_creation_mission_continues_without_invocation_cap(
    monkeypatch, tmp_path,
):
    request = "Create five files."
    writes = [
        _tool("write_file", path=f"C:/Temp/file{i}.txt", content=str(i))
        for i in range(1, 6)
    ]
    responses = []
    for index, write in enumerate(writes):
        responses.append(write)
        responses.append(
            "Every requested file exists."
            if index == len(writes) - 1 else
            f"Progress report {index + 1}."
        )
    agent, completions, final = _run_agent(
        monkeypatch, tmp_path, responses, request,
        turn_id="contract-five-files",
    )

    result = agent.terminality_result("contract-five-files") or {}
    assert result.get("terminal_state") == "success_verified"
    assert completions.calls == 10
    assert final == "Every requested file exists."


def test_witnesses_survive_snapshot_restore_without_replay():
    request = "Write two files named a.txt and b.txt."
    tools = {"create_directory", "write_file", "list_files"}
    strategy = build_execution_strategy(request, tools)
    with execution_strategy_scope(request, tools, strategy=strategy):
        first = tool_preflight(
            "write_file", {"path": "C:/Temp/a.txt", "content": "a"},
        )
        assert first is not None and first.allowed
        record_tool_outcome(
            "write_file", first, outcome="success_verified", is_error=False,
            reason_code="", result="Wrote C:/Temp/a.txt",
        )
        node = strategy.pending_nodes()[0]
        assert strategy.effect_progress(node) == (1, 2)
        assert node.status == "pending"

        restored = ExecutionStrategy.from_snapshot(strategy.snapshot())
        restored_node = restored.pending_nodes()[0]
        assert restored.effect_progress(restored_node) == (1, 2)
        with execution_strategy_scope(request, tools, strategy=restored):
            second = tool_preflight(
                "write_file", {"path": "C:/Temp/b.txt", "content": "b"},
            )
            assert second is not None and second.allowed
            record_tool_outcome(
                "write_file", second, outcome="success_verified", is_error=False,
                reason_code="", result="Wrote C:/Temp/b.txt",
            )
        assert restored.pending_nodes() == []
        assert len(restored.proven_postconditions) == 1


# ---------------------------------------------------------------------------
# Repeated/quantified work in copied, moved and edited artifacts.
# ---------------------------------------------------------------------------


def test_multi_part_copies_keep_independent_outcomes():
    request = "Copy a.txt to backup/a.txt and copy b.txt to backup/b.txt."
    tools = {"copy_file"}
    strategy = build_execution_strategy(request, tools)
    first, second = strategy.mission.action_nodes
    assert first.requested_action == "copy"
    assert second.requested_action == "copy"
    with execution_strategy_scope(request, tools, strategy=strategy):
        first_decision = tool_preflight(
            "copy_file",
            {"source": "C:/Temp/a.txt", "destination": "C:/Temp/backup/a.txt"},
            strategy=strategy,
        )
        assert first_decision is not None and first_decision.allowed
        record_tool_outcome(
            "copy_file", first_decision, outcome="success_verified",
            is_error=False, reason_code="", result="Copied a.txt",
        )
        assert first.status == "succeeded"
        assert second.status == "pending"
        assert second.observable_success_postcondition not in (
            strategy.proven_postconditions
        )


def test_multi_part_edits_require_each_target():
    request = "Edit a.txt and b.txt."
    tools = {"write_file"}
    strategy = build_execution_strategy(request, tools)
    node = strategy.mission.action_nodes[0]
    assert node.requested_action == "type"
    with execution_strategy_scope(request, tools, strategy=strategy):
        first = tool_preflight(
            "write_file", {"path": "C:/Temp/a.txt", "content": "a"},
            strategy=strategy,
        )
        assert first is not None and first.allowed
        record_tool_outcome(
            "write_file", first, outcome="success_verified", is_error=False,
            reason_code="", result="Edited C:/Temp/a.txt",
        )
        assert strategy.effect_progress(node) == (1, 2)
        second = tool_preflight(
            "write_file", {"path": "C:/Temp/b.txt", "content": "b"},
            strategy=strategy,
        )
        assert second is not None and second.allowed
        record_tool_outcome(
            "write_file", second, outcome="success_verified", is_error=False,
            reason_code="", result="Edited C:/Temp/b.txt",
        )
    assert node.status == "succeeded"


def test_informational_requests_do_not_become_execution_requirements():
    request = "List three benefits of exercise."
    tools = {"list_files", "read_file"}
    strategy = build_execution_strategy(request, tools)

    assert strategy.requires_execution is False
    assert all(
        node.requires_execution is False
        for node in strategy.mission.action_nodes
    )
    proven = strategy.prove_informational_nodes(
        "Exercise improves health, mood and sleep.",
    )
    assert proven



# ---------------------------------------------------------------------------
# Compound deliverable: the complete requested structure is required.
# ---------------------------------------------------------------------------


def test_compound_folder_and_files_need_the_full_structure(
    monkeypatch, tmp_path,
):
    request = (
        "Create a folder called ProjectX, write two files inside it, "
        "then list the folder contents."
    )
    agent, completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _tool("create_directory", path="C:/Temp/ProjectX"),
            _tool("write_file", path="C:/Temp/ProjectX/a.txt", content="a"),
            "ProjectX was created and everything is done.",
            _tool("write_file", path="C:/Temp/ProjectX/b.txt", content="b"),
            _tool("list_files", path="C:/Temp/ProjectX"),
            "ProjectX contains a.txt and b.txt.",
        ],
        request,
        turn_id="contract-compound",
    )

    result = agent.terminality_result("contract-compound") or {}
    assert result.get("terminal_state") == "success_verified"
    assert completions.calls == 6
    assert final == "ProjectX contains a.txt and b.txt."


def test_compound_folder_plus_unresolved_structure_cannot_complete(
    monkeypatch, tmp_path,
):
    request = "Create a folder and build the requested structure inside it."
    agent, _completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _tool("create_directory", path="C:/Temp/anywhere"),
            "The folder and the requested structure are complete.",
        ],
        request,
        turn_id="contract-unresolved-structure",
    )

    result = agent.terminality_result("contract-unresolved-structure") or {}
    assert result.get("terminal_state") != "success_verified"
    assert result.get("terminal_state") == "user_cancelled"
    snapshot = _persisted_snapshot(tmp_path, "contract-unresolved-structure")
    assert snapshot.get("proven_postconditions") in ({}, None)
    assert snapshot.get("remaining_work")


# ---------------------------------------------------------------------------
# Broad creation objectives fail closed truthfully; prose is never proof.
# ---------------------------------------------------------------------------


def test_broad_creation_mission_is_not_discharged_by_first_effect_or_prose(
    monkeypatch, tmp_path,
):
    agent, completions, final = _run_agent(
        monkeypatch, tmp_path,
        [
            _tool("write_file", path="C:/Temp/app.py", content="print(1)"),
            "The full application is built from A to Z.",
        ],
        "Build me an app from A to Z.",
        turn_id="contract-broad-app",
    )

    result = agent.terminality_result("contract-broad-app") or {}
    assert result.get("terminal_state") != "success_verified"
    # WOR-303: brief prose alone is never a terminal either; the run ends only
    # on the harness's factual Stop, with the deliverable still unproven.
    assert result.get("terminal_state") == "user_cancelled"
    snapshot = _persisted_snapshot(tmp_path, "contract-broad-app")
    assert snapshot.get("proven_postconditions") in ({}, None)
    # Productive work was attempted before the objective stayed open.
    assert completions.calls > 2


def test_broad_creation_prose_only_stays_incomplete(monkeypatch, tmp_path):
    agent, _completions, final = _run_agent(
        monkeypatch, tmp_path,
        ["I have built the entire application from A to Z."],
        "Build me an app from A to Z.",
        turn_id="contract-broad-prose",
    )

    result = agent.terminality_result("contract-broad-prose") or {}
    assert result.get("terminal_state") != "success_verified"
    assert result.get("terminal_state") == "user_cancelled"
    snapshot = _persisted_snapshot(tmp_path, "contract-broad-prose")
    assert snapshot.get("remaining_work")


# ---------------------------------------------------------------------------
# Target matching is exact: a receipt proves only the artifact it names.
# ---------------------------------------------------------------------------


def _two_file_strategy():
    request = "Write two files named a.txt and b.txt."
    tools = {"write_file"}
    return request, tools, build_execution_strategy(request, tools)


def test_one_receipt_naming_both_targets_cannot_fill_both_slots():
    request, tools, strategy = _two_file_strategy()
    node = strategy.mission.action_nodes[0]
    with execution_strategy_scope(request, tools, strategy=strategy):
        decision = tool_preflight(
            "write_file", {"path": "a.txt b.txt", "content": "x"},
            strategy=strategy,
        )
        assert decision is not None and decision.allowed
        record_tool_outcome(
            "write_file", decision, outcome="success_verified", is_error=False,
            reason_code="", result="Wrote a.txt b.txt",
        )
    assert strategy.effect_progress(node) == (0, 2)
    assert node.status == "pending"
    assert node.observable_success_postcondition not in (
        strategy.proven_postconditions
    )


def test_lookalike_targets_do_not_discharge_enumerated_slots():
    request, tools, strategy = _two_file_strategy()
    node = strategy.mission.action_nodes[0]
    with execution_strategy_scope(request, tools, strategy=strategy):
        for path in ("nota.txt", "notb.txt", "a.txt.bak"):
            decision = tool_preflight(
                "write_file", {"path": path, "content": "x"},
                strategy=strategy,
            )
            assert decision is not None and decision.allowed
            record_tool_outcome(
                "write_file", decision, outcome="success_verified",
                is_error=False, reason_code="", result=f"Wrote {path}",
            )
    assert strategy.effect_progress(node) == (0, 2)
    assert node.status == "pending"


def test_tampered_reconcile_postcondition_without_exact_observation_stalls():
    request, tools, strategy = _two_file_strategy()
    node = strategy.mission.action_nodes[0]
    with execution_strategy_scope(request, tools, strategy=strategy):
        decision = tool_preflight(
            "write_file", {"path": "C:/Temp/a.txt", "content": "a"},
            strategy=strategy,
        )
        assert decision is not None and decision.allowed
        record_tool_outcome(
            "write_file", decision, outcome="outcome_unknown", is_error=True,
            reason_code="owner_still_running", result="ambiguous write",
        )
        assert strategy.effect_progress(node) == (0, 2)
        # A plain postcondition string claiming the whole node is not an exact
        # observation: reconciling it may resolve only the frozen attempt's
        # own target, never force every outstanding effect.
        strategy.reconcile(
            succeeded=True,
            evidence="claimed-all-files-exist",
            evidence_details={
                "postcondition": node.required_postconditions[0],
            },
        )
    assert strategy.effect_progress(node) == (1, 2)
    assert node.status == "pending"
    assert node.observable_success_postcondition not in (
        strategy.proven_postconditions
    )


# ---------------------------------------------------------------------------
# Content payloads, quantities and measures must not invent effects.
# ---------------------------------------------------------------------------


def test_file_content_numbers_do_not_create_effect_contracts():
    request = (
        "Create a file called report.txt with the content: "
        "10 rows and 3 columns"
    )
    tools = {"write_file"}
    strategy = build_execution_strategy(request, tools)
    node = strategy.mission.action_nodes[0]

    assert node.status == "pending"
    with execution_strategy_scope(request, tools, strategy=strategy):
        decision = tool_preflight(
            "write_file",
            {"path": "C:/Temp/report.txt", "content": "10 rows and 3 columns"},
            strategy=strategy,
        )
        assert decision is not None and decision.allowed
        record_tool_outcome(
            "write_file", decision, outcome="success_verified", is_error=False,
            reason_code="", result="Wrote C:/Temp/report.txt",
        )
    assert node.status == "succeeded"


def test_quantity_and_measure_classification_stays_honest():
    tools = {"move_file", "delete_file", "write_file"}
    three_moves = build_execution_strategy(
        "Move 3 files to the archive.", tools,
    )
    assert three_moves.mission.action_nodes[0].requires_execution is True

    two_deletions = build_execution_strategy(
        "Delete two old drafts.", tools,
    )
    assert two_deletions.mission.action_nodes[0].requires_execution is True

    pages = build_execution_strategy("Create 2 pages of content.", tools)
    assert pages.requires_execution is False
