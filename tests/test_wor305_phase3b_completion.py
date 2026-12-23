"""Canonical model completion with real receipts and no procedural predicates."""
import json
import sys
from types import SimpleNamespace

import pytest

from osia import agent as runtime
from osia.outcome_contract import OutcomeContract, completion_instruction
from osia.turn_terminality import TurnTerminalityController
from osia.tool_contracts import ProcessOutput
from tests.test_wor305_phase3a_no_replay import dispatch
from tests.test_wor305_phase2_controller_facts import record


def controller(tmp_path, objective="Create and build the requested project", required=()):
    c = TurnTerminalityController(turn_id="phase3b", objective=objective,
        execution_required=True, storage_dir=tmp_path / "turn")
    c.bind_outcome_contract(required)
    return c


def scripted(monkeypatch, responses):
    calls = []
    class Client:
        def __init__(self):
            self.chat = SimpleNamespace(completions=self)
        def create(self, **kwargs):
            a._test_controller = a._terminality_controller
            calls.append(kwargs)
            assert responses, "Completion added an unexpected provider round"
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content=responses.pop(0), tool_calls=None))])
    a = runtime.OSIAAgent(lang="en")
    a.provider, a.model, a.client = "ollama", "fixture", Client()
    monkeypatch.setattr(a, "_resolve_route", lambda _: ("medium", []))
    a.configure_tool_attempts(conversation_id="3b", turn_id="3b", request_id="3b", final_response_message_id="3b-final")
    return a, calls


def call(tool, **arguments):
    return "<tool_call>" + json.dumps({"tool": tool, **arguments}) + "</tool_call>"


@pytest.mark.parametrize("objective,answer", [
    ("Write an invitation to dinner.", "Please join us for dinner on Friday."),
    ("What is two plus two?", "Two plus two is four."),
])
def test_plain_text_one_provider_round(dispatch, monkeypatch, objective, answer):
    a, calls = scripted(monkeypatch, [answer])
    spoken = []
    assert a.run_terminal_turn(objective, turn_id="3b", on_sentence=spoken.append) == answer
    assert len(calls) == 1 and spoken == [answer]
    state = a._test_controller.snapshot()
    assert state["terminal_reason"] == "selected_model_completed"
    assert not state["proven_postconditions"]  # Model judgment is not a fabricated fact.


def test_create_modify_and_repeat_without_declaration(dispatch, monkeypatch, tmp_path):
    path = tmp_path / "alpha.txt"
    responses = [call("write_file", path=str(path), content="hello"),
                 call("write_file", path=str(path), content="changed"),
                 call("write_file", path=str(path), content="changed"),
                 call("read_file", path=str(path)), "The file now contains changed."]
    a, calls = scripted(monkeypatch, responses)
    result = a.run_terminal_turn("Create alpha.txt containing hello, then change it to changed.", turn_id="3b")
    assert result == "The file now contains changed." and len(calls) == 5
    assert path.read_text() == "changed"
    state = a._test_controller.snapshot()
    assert not state["outcome_contract"]["declared"]
    assert state["terminal_state"] == "success_verified"
    assert sum(bool(e.get("facts")) for e in state["typed_evidence"]) >= 4


def test_real_build_failure_repair_success(dispatch, monkeypatch, tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("broken")
    script = "import pathlib,sys; sys.exit(0 if pathlib.Path(" + repr(str(source)) + ").read_text() == 'fixed' else 1)"
    command = ("& " if sys.platform == "win32" else "") + f'"{sys.executable}" -c "{script}"'
    if sys.platform == "win32":
        command += "; exit $LASTEXITCODE"
    a, calls = scripted(monkeypatch, [call("run_command", command=command),
        call("write_file", path=str(source), content="fixed"),
        call("run_command", command=command), "The build check succeeded after the correction."])
    assert a.run_terminal_turn("Run the build check and fix any failure.", turn_id="3b") == "The build check succeeded after the correction."
    assert len(calls) == 4
    state = a._test_controller.snapshot()
    codes = [f["properties"]["exit_code"] for e in state["typed_evidence"]
             for f in e.get("facts", []) if f.get("kind") == "process"]
    assert codes == [1, 0]
    assert not state["completion_errors"]


def process(c, tmp_path, code, identity="process", output="done\r\n"):
    args = {"command": "wrapper --different-build-command"}
    result = ProcessOutput(output, command=args["command"], cwd=str(tmp_path),
                           stdout=output, stderr="", exit_code=code)
    c.record_execution_record("run_command", record("run_command", result, args,
        identity=identity, failure=code != 0), arguments=args)


def legacy_row():
    return {"id": "build", "result": "project builds", "kind": "process",
            "target": {"command": "exact original command", "cwd": "different/cwd"},
            "expected": {"exit_code": 0, "output_equals": "done\n"}}


def test_command_cwd_wrapper_crlf_predicates_have_no_authority(tmp_path):
    c = controller(tmp_path)
    c.declare_outcomes([legacy_row()])
    process(c, tmp_path, 0)
    assert c.accept_completion("The project built successfully.") == "The project built successfully."
    assert c.evaluate().terminal_state == "success_verified"
    assert c.snapshot()["outcome_contract"]["requirements"] == [{"id": "build", "result": "project builds"}]


def test_invented_observation_and_omitted_metadata_cannot_replace_objective(tmp_path):
    objective = "Create alpha.txt containing hello and create beta.txt containing goodbye."
    c = controller(tmp_path, objective, ["alpha exists", "beta exists"])
    c.declare_outcomes([{"id": "invented", "result": "optional note", "kind": "observation",
                         "target": {"resource": "no producer"}, "expected": {"property": "magic", "equals": True}}])
    c.declare_outcomes([])
    restored = controller(tmp_path, objective)
    state = restored.snapshot()
    assert state["objective"] == state["outcome_contract"]["objective"] == objective
    assert [r["result"] for r in state["outcome_contract"]["requirements"]] == ["alpha exists", "beta exists", "optional note"]
    assert objective in restored.completion_instruction()
    for name, content in (("alpha.txt", "hello"), ("beta.txt", "goodbye")):
        path = tmp_path / name
        path.write_text(content)
        args = {"path": str(path), "content": content}
        restored.record_execution_record("write_file", record("write_file", "written " + name,
            args, identity=name), arguments=args)
    assert restored.accept_completion("Both requested files have been created.")
    assert restored.evaluate().terminal_state == "success_verified"
    assert not restored.snapshot()["proven_postconditions"]


def test_notes_can_be_added_after_execution(tmp_path):
    c = controller(tmp_path)
    process(c, tmp_path, 0)
    assert c.declare_outcomes([{"id": "build", "result": "build completed"}])["declared"]
    assert c.accept_completion("Build completed.") == "Build completed."


def test_contradictory_process_receipts_cannot_prove_success(tmp_path):
    c = controller(tmp_path)
    process(c, tmp_path, 1, "first")
    process(c, tmp_path, 2, "second")
    text = c.accept_completion("Compilation succeeded.")
    assert "Compilation succeeded" not in text
    assert "1, 2" in text and text.startswith("ERROR:")
    assert c.evaluate().terminal_state == "blocked_verified"
    state = c.snapshot()
    assert not state["proven_postconditions"] and len(state["typed_evidence"]) == 2
    # A failed final proposal does not lock execution or require identical commands.
    process(c, tmp_path, 0, "repair")
    assert c.accept_completion("The corrected build succeeded.") == "The corrected build succeeded."
    assert c.evaluate().terminal_state == "success_verified"


def test_failure_report_finishes_without_extra_provider_round(dispatch, monkeypatch, tmp_path):
    a, calls = scripted(monkeypatch, ["Compilation succeeded."])
    original = a.run
    def run(*args, **kwargs):
        process(a._terminality_controller, tmp_path, 1)
        return original(*args, **kwargs)
    monkeypatch.setattr(a, "run", run)
    result = a.run_terminal_turn("Build the project.", turn_id="3b")
    assert result.startswith("ERROR:") and "Compilation succeeded" not in result
    assert len(calls) == 1
    assert a.terminality_result("3b")["terminal_state"] == "blocked_verified"


def test_legacy_contract_recovery_discards_predicates(tmp_path):
    contract = OutcomeContract.from_dict({"objective": "build", "requirements": [legacy_row()], "declared": True})
    assert contract.to_dict()["requirements"] == [{"id": "build", "result": "project builds"}]
    assert "exact original command" not in completion_instruction(contract)


def test_stale_artifact_remains_unverified(tmp_path):
    c = controller(tmp_path)
    path = tmp_path / "alpha.txt"
    path.write_text("before")
    args = {"path": str(path), "content": "before"}
    c.record_execution_record("write_file", record("write_file", "written", args), arguments=args)
    path.write_text("after")
    assert c.accept_completion("The file contains before.").startswith("ERROR:")
    assert c.snapshot()["typed_evidence"][0]["stale"]
    assert c.evaluate().terminal_state == "blocked_verified"


def test_unknown_is_factual_and_cancellation_still_wins(tmp_path):
    c = controller(tmp_path)
    c.record_typed_evidence(outcome="outcome_unknown", evidence="response lost", attempt_id="unknown", effectful=True)
    assert c.accept_completion("The result could not be confirmed.") == "The result could not be confirmed."
    assert "unknown" in c.snapshot()["unknown_effects"]
    c.try_request_cancellation(effect_possible=True)
    assert not c.accept_completion("Done.")
    assert c.snapshot()["cancellation"]["requested"]


def test_provider_native_execution_is_rejected_without_predeclaration(tmp_path):
    from osia.chatgpt_account.app_server_client import AppServerClient, _TurnAttempt
    from osia.tool_attempts import ToolAttemptStore
    c = controller(tmp_path)
    client = AppServerClient(base_dir=tmp_path / "native", tool_attempt_store=ToolAttemptStore(tmp_path / "attempts"))
    sent = []
    client._send = sent.append
    attempt = _TurnAttempt(thread_id="thread", turn_id="native", conversation_id="conversation",
        osia_turn_id="phase3b", client_request_id="request", model_id="selected", user_request="Run the build check")
    # A real neutral strategy carries the canonical controller in production.
    from osia.execution_strategy import ExecutionStrategy, SemanticMission, SemanticActionNode
    node = SemanticActionNode(target_object="", required_application="", required_surface="",
        required_account="", requested_action="", observable_success_postcondition="",
        fingerprint="3b", node_id="objective", source_clause="")
    attempt.execution_strategy = ExecutionStrategy(SemanticMission(objective="Run the build check",
        action_nodes=(node,), fingerprint="3b"), available_tools=tuple(runtime._active_chat_tool_names()))
    attempt.execution_strategy._outcome_controller = c
    item = {"id": "build", "type": "commandExecution", "status": "inProgress",
            "command": "build-check", "cwd": str(client.workspace_dir)}
    client._resolve_native_approval(attempt, {"method": "item/commandExecution/requestApproval", "request_id": 1,
        "params": {"threadId": "thread", "turnId": "native", "itemId": "build", "command": "build-check", "cwd": item["cwd"]}})
    assert sent[-1]["result"]["decision"] == "decline"
    assert not c.outcomes_declared
    assert attempt.capability_events[-1].reason_code == "CANONICAL_OSIA_TOOL_REQUIRED"
    assert attempt.capability_events[-1].outcome == "rejected_before_execution"
    assert not list(client._attempt_store().attempts_dir.glob("attempt_*.json"))


def test_literal_completion_tags_are_ordinary_writing(tmp_path):
    c = controller(tmp_path, "Explain these tags")
    answer = "The syntax is <osia_completion>text</osia_completion>"
    assert c.accept_completion(answer) == answer


def test_legacy_envelope_is_optional_not_a_predicate(tmp_path):
    c = controller(tmp_path)
    process(c, tmp_path, 0)
    answer = "The build succeeded."
    envelope = answer + '<osia_completion>' + json.dumps({"outcomes": [legacy_row()]}) + '</osia_completion>'
    assert c.accept_completion(envelope) == answer


def test_active_owner_still_prevents_terminal_delivery(tmp_path):
    c = controller(tmp_path)
    c.set_attempt_state("pending", status="running")
    assert c.accept_completion("Done.") == "Done."
    assert c.evaluate().action == "wait"
    assert c.snapshot()["active_attempts"]
