"""Windows run_command must expose the requested PowerShell script result."""

import base64
import sys

import pytest

from osia import agent
from osia.action_truth import action_target_for_tool
from osia.tool_attempts import ToolAttemptStore
from osia.tool_contracts import (
    ExecutionOutcome,
    effective_contract,
    get_tool_spec,
)
from tests.test_wor305_phase3a_no_replay import dispatch


pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="PowerShell process-boundary regressions are Windows-specific",
)


def _native_python(code):
    executable = sys.executable.replace("'", "''")
    source = code.replace("'", "''")
    return f"& '{executable}' -c '{source}'"


def test_native_exit_zero_and_nonzero_are_process_truth():
    success = agent.tool_run_command(_native_python("raise SystemExit(0)"))
    failure = agent.tool_run_command(_native_python("raise SystemExit(7)"))

    assert success.process_facts["exit_code"] == 0
    record = agent._completed_process_execution_record(
        failure,
        effective_contract(
            get_tool_spec("run_command"),
            {"command": failure.process_facts["command"]},
        ),
    )
    assert record.is_error
    assert record.outcome is ExecutionOutcome.FAILED_AFTER_EFFECT
    assert record.process_facts["exit_code"] == 7


def test_native_failure_followed_by_osia_cleanup_keeps_exit_seven():
    # The OSIA epilogue snapshots shell status; Python-side temp-file cleanup
    # then succeeds without changing the completed subprocess receipt.
    result = agent.tool_run_command(_native_python("raise SystemExit(7)"))

    assert result.process_facts["exit_code"] == 7
    assert "[exit code 7]" in result


def test_long_running_popen_path_keeps_native_exit_code(monkeypatch):
    monkeypatch.setattr(agent, "_is_long_running_command", lambda _command: True)
    result = agent.tool_run_command(_native_python("raise SystemExit(7)"))

    assert result.process_facts["exit_code"] == 7


def test_syntax_error_fails_even_when_script_launcher_has_an_epilogue():
    result = agent.tool_run_command("if (True { Write-Output unreachable }")

    assert result.process_facts["exit_code"] != 0
    assert "ParserError" in result.process_facts["stderr"]


def test_stderr_warning_with_zero_exit_is_success():
    result = agent.tool_run_command(
        _native_python("import sys; print('warning', file=sys.stderr)")
    )

    assert result.process_facts["exit_code"] == 0
    assert "warning" in result.process_facts["stderr"]


def test_output_text_never_overrides_process_exit_code():
    failed_text = agent.tool_run_command(
        'Write-Output "BUILD FAILED"; exit 0'
    )
    successful_text = agent.tool_run_command(
        'Write-Output "everything successful"; exit 9'
    )

    assert "BUILD FAILED" in failed_text.process_facts["stdout"]
    assert failed_text.process_facts["exit_code"] == 0
    assert "everything successful" in successful_text.process_facts["stdout"]
    assert successful_text.process_facts["exit_code"] == 9


def test_caller_authored_compound_script_keeps_final_shell_semantics():
    # The failed native child is followed by a successful PowerShell command;
    # the launcher reports the final requested script status, not first-nonzero.
    result = agent.tool_run_command(
        _native_python("raise SystemExit(7)") + "; Write-Output followup"
    )

    assert result.process_facts["stdout"] == "followup\n"
    assert result.process_facts["exit_code"] == 0


def test_direct_last_exitcode_check_and_nested_encoded_invocation_survive():
    direct = agent.tool_run_command(
        _native_python("raise SystemExit(7)")
        + "\nif ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\nexit 0"
    )

    inner_script = (
        _native_python("raise SystemExit(7)")
        + "\nif ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\nexit 0"
    )
    encoded = base64.b64encode(inner_script.encode("utf-16le")).decode("ascii")
    nested = agent.tool_run_command(
        f"& powershell.exe -NoProfile -EncodedCommand {encoded}"
    )

    assert direct.process_facts["exit_code"] == 7
    assert nested.process_facts["exit_code"] == 7


def test_cmd_exit_code_is_preserved_through_windows_powershell():
    result = agent._run_windows_powershell("cmd.exe /d /c exit 7", 10)

    assert result.returncode == 7


def test_cwd_set_location_and_environment_inheritance_are_unchanged(monkeypatch):
    marker = "WOR305_PROCESS_TRUTH_ENV"
    monkeypatch.setenv(marker, "preserved-value")
    result = agent.tool_run_command(
        f"Set-Location $env:TEMP; Write-Output $env:{marker}"
    )

    assert result.process_facts["cwd"] == agent._PROJECT_DIR
    assert "preserved-value" in result.process_facts["stdout"]


def test_nonzero_status_agrees_with_toolattempt_actiontruth_and_turn_evidence(
    monkeypatch, tmp_path,
):
    from osia.turn_terminality import TurnTerminalityController

    store = ToolAttemptStore(tmp_path / "attempts")
    monkeypatch.setattr(
        "osia.tool_attempts.get_tool_attempt_store", lambda: store,
    )
    arguments = {"command": _native_python("raise SystemExit(7)")}
    controller = TurnTerminalityController(
        turn_id="process-truth",
        objective="Run a deterministic process failure",
        execution_required=True,
        storage_dir=tmp_path / "turn",
    )
    controller.bind_outcome_contract()
    record = agent._execute_tool_with_policy(
        "run_command",
        arguments,
        lang="en",
        allow_retry=False,
        attempt_context={
            "enabled": True,
            "store": store,
            "conversation_id": "process-truth",
            "turn_id": "process-truth",
            "tool_call_id": "native-exit-7",
            "provider_id": "deepseek",
            "model_id": "synthetic-process-truth",
            "action_binding": {
                "operation": "run_command",
                "target": action_target_for_tool("run_command", arguments),
            },
        },
    )
    saved = store.get_attempt(record.tool_attempt_id)
    controller.record_execution_record(
        "run_command", record, arguments=arguments,
    )
    action = saved["action_truth"]
    evidence = controller.snapshot()["typed_evidence"][-1]["facts"][0]

    assert record.is_error
    assert record.outcome is ExecutionOutcome.FAILED_AFTER_EFFECT
    assert record.process_facts["exit_code"] == 7
    assert saved["status"] == "failed_after_effect"
    assert saved["terminal_outcome"] == "command_completed"
    assert saved["process_facts"]["exit_code"] == 7
    assert action["effect_truth"] == "observed"
    assert evidence["kind"] == "process"
    assert evidence["properties"]["exit_code"] == 7


def test_same_turn_provider_receives_authoritative_nonzero_receipt(
    dispatch, monkeypatch, tmp_path,
):
    from tests.test_wor305_phase3b_completion import call, scripted

    store = ToolAttemptStore(tmp_path / "provider-attempts")
    monkeypatch.setattr(
        "osia.tool_attempts.get_tool_attempt_store", lambda: store,
    )
    command = _native_python("raise SystemExit(7)")
    run, calls = scripted(monkeypatch, [
        call("run_command", command=command),
        "The command's authoritative exit code was 7.",
    ])
    run.provider = "chatgpt_account"
    run.model = "gpt-5.6-sol"

    final = run.run_terminal_turn(
        "Run the harmless process that exits 7, then report its exit code.",
        turn_id="process-truth-provider",
    )

    assert final.startswith("ERROR: Recorded commands exited with codes: 7.")
    assert len(calls) == 2
    assert all(item["model"] == "gpt-5.6-sol" for item in calls)
    assert "[exit code 7]" in str(calls[1]["messages"])
    rows = list(store.attempts_dir.glob("attempt_*.json"))
    assert len(rows) == 1
    saved = store.get_attempt(rows[0].stem)
    assert saved["process_facts"]["exit_code"] == 7
