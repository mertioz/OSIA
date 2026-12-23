from __future__ import annotations

import json
from types import SimpleNamespace
import sys

import pytest


def _run_fake_physical_failure(
    monkeypatch,
    tmp_path,
    evidence_fields,
    error,
):
    from osia import wor289_physical_benchmark as benchmark

    evidence_path = tmp_path / "exception-evidence.json"

    def fake_run_benchmark(_scenario, _input_mode, *, evidence_context):
        evidence_context.update(evidence_fields)
        raise error

    monkeypatch.setattr(benchmark, "run_benchmark", fake_run_benchmark)
    exit_code = benchmark.main([
        "--scenario", "d", "--input", "physical",
        "--user-authorized-physical-input",
        "--evidence-file", str(evidence_path),
    ])
    data = json.loads(evidence_path.read_text(encoding="utf-8"))
    return exit_code, data["result"]


def test_benchmark_prompts_are_method_neutral_and_fixture_scoped():
    from osia.wor289_physical_benchmark import benchmark_prompt

    prompts = [benchmark_prompt(key) for key in "abcde"]
    assert "OSIA Controlled Multi Action Fixture" in prompts[1]
    assert all("http" not in prompt.casefold() for prompt in prompts)
    assert all("Computer Use V4" not in prompt for prompt in prompts)
    assert all("exclusivement" not in prompt.casefold() for prompt in prompts)
    assert "Subnautica" in prompts[1]
    assert "Entrée" in prompts[2]
    assert "nouvelle capture" in prompts[3].casefold()
    assert "ne clique pas une seconde fois" in prompts[3].casefold()
    assert "se déplace" in prompts[4].casefold()
    assert "nouvelle capture" in prompts[4].casefold()


def test_final_tool_payload_observer_preserves_wire_payload_unchanged():
    from osia.wor289_physical_benchmark import (
        _observe_final_tool_payload,
        _tool_surface_projection,
    )

    required = [
        "computer_screenshot", "computer_zoom", "computer_observation",
        "computer_click", "computer_double_click", "computer_type",
        "computer_keypress", "computer_scroll", "computer_actions",
        "inspect_desktop_surfaces", "activate_desktop_surface",
    ]
    definitions = [
        {"type": "function", "name": name, "inputSchema": {}}
        for name in required
    ]
    params = {"model": "gpt-5.6-sol", "dynamicTools": definitions}

    class Client:
        def __init__(self):
            self.seen_params = None

        def _request(self, method, request_params=None, **_kwargs):
            assert method == "thread/start"
            self.seen_params = request_params
            return {"thread": {"id": "ephemeral-thread"}}

    client = Client()
    observations = []
    with _observe_final_tool_payload(client, observations):
        response = client._request("thread/start", params)

    assert response["thread"]["id"] == "ephemeral-thread"
    assert client.seen_params is params
    assert client.seen_params["dynamicTools"] is definitions
    assert observations[0]["tool_names"] == required
    assert observations[0]["accepted_by_app_server"] is True
    assert _tool_surface_projection(observations)["computer_use_and_uia_coexist"]


def test_provider_prepare_uses_canonical_unfiltered_tools_in_exact_turn_scope():
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    from osia.computer_use_v4_integration import computer_use_v4_turn_scope
    from osia.wor289_physical_benchmark import (
        _MODEL,
        _REQUIRED_COMPUTER_USE_AND_UIA_TOOLS,
    )

    class Client:
        generation = 1

        def __init__(self):
            self.dynamic_tools = []

        def start_or_resume_conversation(self, *, dynamic_tools, **_kwargs):
            self.dynamic_tools = list(dynamic_tools)
            return "prepared-thread"

    client = Client()
    provider = ChatGPTAccountProvider(client=client)
    conversation_id = "wor289-unfiltered-surface-test"
    with computer_use_v4_turn_scope(
        "chatgpt_account",
        _MODEL,
        conversation_id=conversation_id,
        turn_id="wor289-unfiltered-surface-turn",
    ):
        provider._prepare(
            conversation_id,
            _MODEL,
            [
                {"role": "system", "content": "surface test"},
                {"role": "user", "content": "surface test"},
            ],
        )

    names = {item["name"] for item in client.dynamic_tools}
    assert _REQUIRED_COMPUTER_USE_AND_UIA_TOOLS <= names
    assert {"run_command", "read_file", "write_file"} <= names


def test_benchmark_never_installs_confirmation_provider(monkeypatch):
    from osia.mcp_client import registry
    from osia.wor289_physical_benchmark import run_benchmark
    from osia import wor289_physical_benchmark as benchmark
    from osia import wor289_unified_probe

    monkeypatch.setattr(benchmark.sys, "platform", "win32")
    monkeypatch.setattr(registry, "get_confirmation_provider", lambda: None)

    def forbidden_confirmation_install(_callback):
        pytest.fail("benchmark attempted to install a confirmation provider")

    monkeypatch.setattr(
        registry, "set_confirmation_provider", forbidden_confirmation_install,
    )

    class Client:
        def _request(self, *_args, **_kwargs):
            return {}

    class Provider:
        client = Client()

        def shutdown(self):
            pass

    monkeypatch.setattr(
        wor289_unified_probe,
        "_install_account_provider",
        lambda: Provider(),
    )
    monkeypatch.setattr(
        benchmark,
        "_run_scenario",
        lambda *_args, **_kwargs: {"passed": True},
    )

    report = run_benchmark("a", "mocked")
    assert report["confirmation_provider"][
        "confirmation_provider_installed_by_harness"
    ] is False
    assert report["confirmation_provider"][
        "confirmation_provider_unchanged"
    ] is True
    assert report["passed"] is True


def test_production_preflight_checks_attempt_correlation_without_broker(
    monkeypatch,
):
    from osia import tool_attempts
    from osia.computer_use_v4_integration import (
        _permission_preflight,
        computer_use_v4_turn_scope,
    )
    from osia.mcp_client import registry

    record = {
        "turn_id": "turn-preflight",
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-sol",
        "tool_name": "computer_click",
        "status": "running",
    }

    class Store:
        def get_attempt(self, attempt_id):
            assert attempt_id == "attempt-preflight"
            return dict(record)

    monkeypatch.setattr(
        tool_attempts, "current_tool_attempt_id",
        lambda: "attempt-preflight",
    )
    monkeypatch.setattr(
        tool_attempts, "current_tool_attempt_store", lambda: Store(),
    )
    monkeypatch.setattr(
        registry,
        "get_confirmation_provider",
        lambda: pytest.fail("Computer Use preflight consulted the broker"),
    )

    with computer_use_v4_turn_scope(
        "chatgpt_account",
        "gpt-5.6-sol",
        conversation_id="conversation-preflight",
        turn_id="turn-preflight",
    ):
        assert _permission_preflight(None, None) == (
            True, "unified_chat_permission_preflight_passed",
        )
        record["turn_id"] = "unrelated-turn"
        assert _permission_preflight(None, None) == (
            False, "unified_chat_permission_preflight_missing",
        )


def test_cli_requires_explicit_user_authorization_before_physical_mode(capsys):
    from osia.wor289_physical_benchmark import main

    assert main(["--scenario", "a", "--input", "physical"]) == 2
    output = capsys.readouterr().out
    assert "explicit_user_physical_authorization_required" in output


def test_physical_cli_requires_persistent_evidence_before_running(monkeypatch, capsys):
    from osia.wor289_physical_benchmark import main
    from osia import wor289_physical_benchmark as benchmark

    monkeypatch.setattr(
        benchmark,
        "run_benchmark",
        lambda *_args, **_kwargs: pytest.fail("physical run must not start"),
    )
    assert main([
        "--scenario", "a", "--input", "physical",
        "--user-authorized-physical-input",
    ]) == 2
    assert "physical_acceptance_requires_evidence_file" in capsys.readouterr().out


def test_surface_runner_records_final_status_and_full_evidence(tmp_path, monkeypatch):
    from osia import wor289_physical_benchmark as benchmark

    evidence_path = tmp_path / "complete-evidence.json"
    long_trace = [{"event": "observation", "detail": "x" * 25_000}]
    monkeypatch.setattr(
        benchmark,
        "inspect_effective_tool_surface",
        lambda: {
            "record": "wor289_effective_tool_surface",
            "passed": True,
            "physical_input_emitted": False,
            "trace": long_trace,
            "image_artifact_ids": ["image-surface-proof"],
        },
    )
    assert benchmark.main([
        "--surface-only", "--evidence-file", str(evidence_path),
    ]) == 0
    saved = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert saved["result"]["final_status"] == "passed"
    assert saved["result"]["trace"] == long_trace
    assert saved["result"]["image_artifact_ids"] == ["image-surface-proof"]


def test_surface_runner_records_failure_after_runtime_exception(tmp_path, monkeypatch):
    from osia import wor289_physical_benchmark as benchmark

    evidence_path = tmp_path / "failed-evidence.json"

    def fail_after_probe():
        raise NameError("status")

    monkeypatch.setattr(
        benchmark, "inspect_effective_tool_surface", fail_after_probe,
    )
    assert benchmark.main([
        "--surface-only", "--evidence-file", str(evidence_path),
    ]) == 1
    result = json.loads(evidence_path.read_text(encoding="utf-8"))["result"]
    assert result["final_status"] == "failed"
    assert result["failure_class"] == "NameError"
    assert result["exception_message"] == "status"
    assert "fail_after_probe" in result["traceback"]
    assert result["reason_code"] == "benchmark_runtime_failure"


def test_runtime_error_before_dispatch_keeps_trace_and_proves_zero(tmp_path, monkeypatch):
    exit_code, result = _run_fake_physical_failure(
        monkeypatch,
        tmp_path,
        {
            "active_phase": "fixture_focus",
            "physical_dispatch_armed": True,
            "fixture_snapshots": [{
                "physical_callback_count": 0,
                "fixture_state": "NOT_CLICKED",
            }],
            "scenarios": [{
                "scenario": "d",
                "trace": [{"event": "fixture_started", "frame": "none"}],
                "tool_attempts": [],
                "actiontruth": [],
            }],
            "trace": [{"event": "fixture_started", "frame": "none"}],
            "tool_attempts": [],
            "tool_attempts_observed": False,
            "actiontruth": [],
            "actiontruth_observed": False,
            "provider_tool_calls": [],
        },
        RuntimeError("fixture focus failed before the model turn"),
    )

    assert exit_code == 1
    assert result["exception_class"] == "RuntimeError"
    assert result["exception_message"] == "fixture focus failed before the model turn"
    assert "fake_run_benchmark" in result["traceback"]
    assert result["failure_phase"] == "fixture_focus"
    assert result["trace"] == [{"event": "fixture_started", "frame": "none"}]
    assert result["tool_attempts_observation"] == "none_observed"
    assert result["actiontruth_observation"] == "none_observed"
    assert result["physical_input_emitted"] is False


def test_runtime_error_after_attempt_before_dispatch_preserves_attempt(tmp_path, monkeypatch):
    attempt = {
        "attempt_id": "attempt-before-dispatch",
        "tool_name": "computer_click",
        "status": "failed_before_effect",
        "dispatch_state": "not_dispatched",
        "terminal_outcome": "failed_before_effect",
        "reason_code": "target_structure_changed",
        "dispatch_started": False,
        "action_truth": {
            "action_id": "action-before-dispatch",
            "semantic_effect_id": "effect-before-dispatch",
            "current_state": "not_dispatched",
            "effect_truth": "not_possible",
            "dispatch_started_at": None,
        },
    }
    exit_code, result = _run_fake_physical_failure(
        monkeypatch,
        tmp_path,
        {
            "active_phase": "v4_stale_guard",
            "physical_dispatch_armed": True,
            "fixture_snapshots": [{"fixture_input_callback_count": 0}],
            "scenarios": [{
                "scenario": "d",
                "tool_attempts": [attempt],
                "actiontruth": [{
                    "tool_attempt_id": attempt["attempt_id"],
                    "action_id": "action-before-dispatch",
                    "state": "not_dispatched",
                    "effect_truth": "not_possible",
                }],
                "provider_tool_calls": [{"tool_name": "computer_click"}],
            }],
        },
        RuntimeError("stale guard reporter failed"),
    )

    assert exit_code == 1
    assert result["exception_message"] == "stale guard reporter failed"
    assert result["tool_attempts_observed"] is True
    assert result["tool_attempts"][0]["attempt_id"] == attempt["attempt_id"]
    assert result["actiontruth_observed"] is True
    assert result["actiontruth"][0]["action_id"] == "action-before-dispatch"
    assert result["dispatch_evidence"][0]["dispatch_state"] == "not_dispatched"
    assert result["physical_input_emitted"] is False


def test_runtime_error_after_fake_dispatch_preserves_true_input_evidence(
    tmp_path, monkeypatch,
):
    attempt = {
        "attempt_id": "attempt-after-dispatch",
        "tool_name": "computer_click",
        "status": "running",
        "dispatch_state": "effect_confirmed",
        "terminal_outcome": "success_verified",
        "dispatch_started": True,
        "action_truth": {
            "action_id": "action-after-dispatch",
            "semantic_effect_id": "effect-after-dispatch",
            "current_state": "effect_verified",
            "effect_truth": "verified",
            "dispatch_started_at": 123.5,
        },
    }
    exit_code, result = _run_fake_physical_failure(
        monkeypatch,
        tmp_path,
        {
            "active_phase": "post_dispatch_observation",
            "physical_dispatch_armed": True,
            "fixture_snapshots": [{
                "physical_callback_count": 1,
                "fixture_input_callback_count": 1,
                "fixture_callback_journal": [{
                    "callback_category": "fresh_target_effect_dispatch",
                }],
            }],
            "scenarios": [{
                "scenario": "d",
                "tool_attempts": [attempt],
                "provider_tool_calls": [{"tool_name": "computer_click"}],
            }],
        },
        RuntimeError("post-dispatch screenshot failed"),
    )

    assert exit_code == 1
    assert result["tool_attempts"][0]["attempt_id"] == attempt["attempt_id"]
    assert result["actiontruth"][0]["state"] == "effect_verified"
    assert result["dispatch_evidence"][0]["dispatch_started_at"] == 123.5
    assert result["physical_input_emitted"] is True
    assert result["physical_input_truth_reason"] == "fixture_physical_callback_observed"


def test_ambiguous_dispatch_remains_unknown_after_exception(tmp_path, monkeypatch):
    attempt = {
        "attempt_id": "attempt-ambiguous",
        "tool_name": "computer_click",
        "status": "pending",
        "dispatch_state": "worker_may_be_active",
        "terminal_outcome": "outcome_unknown",
        "dispatch_started": True,
        "action_truth": {
            "action_id": "action-ambiguous",
            "current_state": "effect_possible",
            "effect_truth": "possible",
            "dispatch_started_at": 222.0,
        },
    }
    exit_code, result = _run_fake_physical_failure(
        monkeypatch,
        tmp_path,
        {
            "active_phase": "dispatch_boundary",
            "physical_dispatch_armed": True,
            "fixture_snapshots": [{"status_capture_failure": {
                "failure_class": "RuntimeError",
            }}],
            "scenarios": [{
                "scenario": "d",
                "tool_attempts": [attempt],
                "provider_tool_calls": [{"tool_name": "computer_click"}],
            }],
        },
        RuntimeError("fixture unavailable at dispatch boundary"),
    )

    assert exit_code == 1
    assert result["physical_input_emitted"] is None
    assert result["physical_input_truth_reason"] == (
        "dispatch_boundary_seen_without_physical_callback_proof"
    )
    assert result["actiontruth"][0]["effect_truth"] == "possible"
    assert result["tool_attempts"][0]["terminal_outcome"] == "outcome_unknown"


def test_optional_evidence_serializer_failure_does_not_erase_primary_error(
    tmp_path, monkeypatch,
):
    class UnserializableOptionalField:
        def __str__(self):
            raise RuntimeError("optional serializer failed")

    exit_code, result = _run_fake_physical_failure(
        monkeypatch,
        tmp_path,
        {
            "active_phase": "model_turn",
            "physical_dispatch_armed": False,
            "fixture_snapshots": [],
            "trace": [{"event": "before_failure"}],
            "optional_diagnostic": UnserializableOptionalField(),
        },
        RuntimeError("primary provider failure"),
    )

    assert exit_code == 1
    assert result["exception_class"] == "RuntimeError"
    assert result["exception_message"] == "primary provider failure"
    assert result["trace"] == [{"event": "before_failure"}]
    failures = result["evidence_serialization_failures"]
    assert any(item["path"].endswith("optional_diagnostic") for item in failures)
    assert result["execution_evidence"]["optional_diagnostic"]["reason"] == (
        "string_conversion_failed"
    )


def test_reporter_failure_is_separate_and_atomic_fallback_keeps_primary(
    tmp_path, monkeypatch,
):
    from osia import wor289_physical_benchmark as benchmark

    evidence_path = tmp_path / "fallback-evidence.json"

    def fake_run_benchmark(_scenario, _input_mode, *, evidence_context):
        evidence_context.update({
            "active_phase": "provider_tool_dispatch",
            "physical_dispatch_armed": True,
            "fixture_snapshots": [{"physical_callback_count": 0}],
        })
        raise RuntimeError("primary failure remains primary")

    def reporter_failure(*_args, **_kwargs):
        raise OSError("primary evidence reporter failed")

    monkeypatch.setattr(benchmark, "run_benchmark", fake_run_benchmark)
    monkeypatch.setattr(benchmark, "_write_evidence_file", reporter_failure)
    assert benchmark.main([
        "--scenario", "d", "--input", "physical",
        "--user-authorized-physical-input",
        "--evidence-file", str(evidence_path),
    ]) == 1
    result = json.loads(evidence_path.read_text(encoding="utf-8"))["result"]
    assert result["exception_message"] == "primary failure remains primary"
    assert result["reporter_failure"]["exception_message"] == (
        "primary evidence reporter failed"
    )
    assert result["physical_input_emitted"] is False
    assert result["execution_evidence"]["primary_exception"][
        "exception_message"
    ] == "primary failure remains primary"


def test_scenario_finally_snapshots_fixture_trace_and_attempt_on_exception(
    tmp_path, monkeypatch,
):
    from contextlib import contextmanager
    from osia import wor289_physical_benchmark as benchmark
    from osia.computer_use_v4_integration import (
        computer_use_v4_test_scope,
    )
    from osia import wor289_unified_probe

    attempt = {
        "attempt_id": "attempt-finally",
        "tool_name": "computer_click",
        "status": "failed_before_effect",
        "dispatch_state": "not_dispatched",
        "terminal_outcome": "failed_before_effect",
        "action_id": "action-finally",
        "action_truth": {
            "action_id": "action-finally",
            "current_state": "not_dispatched",
            "effect_truth": "not_possible",
        },
    }

    class Store:
        attempts_dir = tmp_path / "attempts"

    class Fixture:
        hwnd = 101
        creation = {"fixture_pid": 202, "window_title": "Fixture"}
        scenario = "stale-click"

        def focus(self):
            self.focused = True

        def diagnostic_geometry(self):
            return {"window_rect_physical": [10, 20, 410, 320], "dpi": 120}

        def status(self):
            return {
                "state": "NOT_CLICKED",
                "fixture_input_callback_count": 0,
                "stale_transition_count": 0,
            }

    fixture = Fixture()

    @contextmanager
    def fake_attempt_store_scope(_root):
        yield Store()

    @contextmanager
    def fake_fixture_context(*_args, **_kwargs):
        yield fixture

    @contextmanager
    def fake_v4_test_scope(**_kwargs):
        yield

    monkeypatch.setattr(benchmark, "_attempt_store_scope", fake_attempt_store_scope)
    monkeypatch.setattr(benchmark, "_fixture_context", fake_fixture_context)
    monkeypatch.setattr(
        "osia.computer_use_v4_integration.computer_use_v4_test_scope",
        fake_v4_test_scope,
    )
    monkeypatch.setattr(
        benchmark,
        "_attempt_projection",
        lambda _store, **_kwargs: [attempt],
    )
    monkeypatch.setattr(
        wor289_unified_probe,
        "_agent",
        lambda *_args, **_kwargs: SimpleNamespace(
            model="gpt-5.6-sol",
            provider="chatgpt_account",
            _tool_attempt_metadata={"effective_reasoning": "max"},
        ),
    )

    def fail_turn(*_args, **_kwargs):
        raise RuntimeError("model turn failed after fixture setup")

    monkeypatch.setattr(wor289_unified_probe, "_run_terminal", fail_turn)
    scenario_evidence = {"scenario": "d"}
    evidence = {
        "active_scenario_record": scenario_evidence,
        "scenarios": [scenario_evidence],
        "physical_dispatch_armed": False,
    }

    with pytest.raises(RuntimeError, match="model turn failed"):
        benchmark._run_scenario(
            "d",
            "mocked",
            tmp_path,
            [],
            {"confirmation_provider_unchanged": True},
            evidence,
            scenario_evidence,
        )

    assert scenario_evidence["primary_exception"]["exception_message"] == (
        "model turn failed after fixture setup"
    )
    assert scenario_evidence["fixture_identity"]["hwnd"] == 101
    assert scenario_evidence["fixture_state"]["fixture_input_callback_count"] == 0
    assert scenario_evidence["tool_attempts"][0]["attempt_id"] == "attempt-finally"
    assert scenario_evidence["actiontruth"][0]["action_id"] == "action-finally"
    assert evidence["physical_dispatch_armed"] is False


def test_app_server_observer_keeps_tool_call_and_inflight_attempt_on_raise(
    monkeypatch,
):
    from osia import wor289_physical_benchmark as benchmark

    class Attempt:
        thread_id = "thread-observer"
        conversation_id = "conversation-observer"
        osia_turn_id = "turn-observer"
        client_request_id = "request-observer"
        model_id = "gpt-5.6-sol"
        effective_model_id = "gpt-5.6-sol"
        turn_id = "native-turn-observer"
        output_started = False
        native_action = True
        native_tool_call = None
        unsafe_category = ""
        outcome_unknown = True
        terminal_permission_outcome = ""
        native_effect_started = True
        first_causal_failure = "fixture_runtime_error"
        model_rerouted = False
        image_input_present = True
        visual_frame_calls = {"frame-key": {"frame_id": "frame-observer"}}
        visual_consumed_calls = {"call-image"}
        post_visual_agent_items = set()
        dynamic_tool_responses = {"call-click": {"result": {"ok": False}}}
        response_item_diagnostics = [{"item_id": "item-final"}]
        final_output_item_id = "item-final"
        text_parts = ["partial final"]
        capability_events = [SimpleNamespace(
            reason_code="IMAGE_INPUT_CONSUMED",
            tool_attempt_id="attempt-observer",
            tool_name="computer_screenshot",
        )]

    class Client:
        def _resolve_dynamic_tool_call(self, _attempt, _payload):
            raise RuntimeError("dynamic tool failed after dispatch")

    monkeypatch.setattr(
        benchmark,
        "_capture_active_tool_attempts",
        lambda _evidence, _attempt=None: None,
    )
    evidence = {"active_scenario_record": {"provider_tool_calls": []}}
    attempt = Attempt()
    client = Client()
    payload = {
        "request_id": "rpc-11",
        "call": {
            "call_id": "call-click",
            "tool": "computer_click",
            "arguments": {"frame_id": "frame-observer", "x": 12, "y": 20},
        },
    }

    with benchmark._observe_app_server_execution(client, evidence):
        with pytest.raises(RuntimeError, match="dynamic tool failed"):
            client._resolve_dynamic_tool_call(attempt, payload)

    record = evidence["provider_tool_calls"][0]
    assert record["state"] == "raised"
    assert record["exception"]["exception_message"] == (
        "dynamic tool failed after dispatch"
    )
    assert record["provider_tool_call_id"] == "call-click"
    assert record["arguments"] == {
        "frame_id": "frame-observer", "x": 12, "y": 20,
    }
    assert record["attempt_snapshot"]["native_effect_started"] is True
    assert record["attempt_snapshot"]["visual_frame_calls"][
        "frame-key"
    ]["frame_id"] == "frame-observer"


def test_app_server_observer_records_consumed_frame_and_selected_model(
    monkeypatch,
):
    from osia import wor289_physical_benchmark as benchmark

    class Attempt:
        thread_id = "thread-consumption"
        conversation_id = "conversation-consumption"
        osia_turn_id = "turn-consumption"
        client_request_id = "request-consumption"
        model_id = "gpt-5.6-sol"
        effective_model_id = "gpt-5.6-sol"
        turn_id = "native-turn-consumption"
        output_started = False
        native_action = False
        native_tool_call = None
        unsafe_category = ""
        outcome_unknown = False
        terminal_permission_outcome = ""
        native_effect_started = False
        first_causal_failure = ""
        model_rerouted = False
        image_input_present = True
        visual_frame_calls = {
            "frame-key": {
                "call_id": "screenshot-call-c",
                "tool_attempt_id": "screenshot-attempt-c",
                "tool_name": "computer_screenshot",
                "frame_id": "frame-c",
                "provider_id": "chatgpt_account",
                "model_id": "gpt-5.6-sol",
                "transport_started": True,
                "response_committed": True,
                "delivery_state": "SENT",
            },
        }
        visual_consumed_calls = set()
        post_visual_agent_items = set()
        dynamic_tool_responses = {}
        response_item_diagnostics = []
        final_output_item_id = ""
        text_parts = []
        capability_events = []

    class Client:
        def _mark_visual_input_consumed(
            self, attempt, *, successor_item_id="",
        ):
            attempt.visual_consumed_calls.add("screenshot-call-c")
            attempt.visual_frame_calls["frame-key"][
                "delivery_state"
            ] = "ACKNOWLEDGED"
            attempt.capability_events.append(SimpleNamespace(
                source="provider_dynamic",
                identity="imageInput",
                phase="continued",
                outcome="success_verified",
                item_id="screenshot-call-c",
                tool_attempt_id="screenshot-attempt-c",
                tool_name="computer_screenshot",
                reason_code="IMAGE_INPUT_CONSUMED",
            ))
            return bool(successor_item_id)

    monkeypatch.setattr(
        benchmark,
        "_capture_active_tool_attempts",
        lambda _evidence, _attempt=None: None,
    )
    scenario = {"image_consumption": []}
    evidence = {
        "active_scenario_record": scenario,
        "image_consumption": [],
    }
    attempt = Attempt()
    client = Client()
    with benchmark._observe_app_server_execution(client, evidence):
        assert client._mark_visual_input_consumed(
            attempt, successor_item_id="assistant-after-frame-c",
        ) is True

    record = evidence["image_consumption"][0]
    assert record["state"] == "consumed"
    assert record["provider_id"] == "chatgpt_account"
    assert record["model_id"] == "gpt-5.6-sol"
    assert record["turn_id"] == "turn-consumption"
    assert record["successor_item_id"] == "assistant-after-frame-c"
    assert record["consumed_frames"] == [{
        "call_id": "screenshot-call-c",
        "tool_attempt_id": "screenshot-attempt-c",
        "tool_name": "computer_screenshot",
        "frame_id": "frame-c",
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-sol",
        "transport_started": True,
        "response_committed": True,
        "delivery_state": "ACKNOWLEDGED",
        "capability_event": {
            "source": "provider_dynamic",
            "identity": "imageInput",
            "phase": "continued",
            "outcome": "success_verified",
            "item_id": "screenshot-call-c",
            "tool_attempt_id": "screenshot-attempt-c",
            "tool_name": "computer_screenshot",
            "reason_code": "IMAGE_INPUT_CONSUMED",
        },
    }]
    assert scenario["image_consumption"][0]["consumed_frames"][0][
        "frame_id"
    ] == "frame-c"


def test_run_benchmark_keeps_scenario_partial_evidence_on_unwind(
    tmp_path, monkeypatch,
):
    from osia import wor289_physical_benchmark as benchmark
    from osia import wor289_unified_probe
    from osia.mcp_client import registry

    monkeypatch.setattr(benchmark.sys, "platform", "win32")
    monkeypatch.setattr(registry, "get_confirmation_provider", lambda: None)

    class Client:
        def _request(self, *_args, **_kwargs):
            return {}

    class Provider:
        client = Client()

        def __init__(self):
            self.shutdown_called = False

        def shutdown(self):
            self.shutdown_called = True

    provider = Provider()
    monkeypatch.setattr(
        wor289_unified_probe, "_install_account_provider", lambda: provider,
    )
    scenario_root = {}

    def fail_scenario(
        scenario, input_mode, root, _surfaces, _confirmation,
        evidence_context, scenario_evidence,
    ):
        scenario_root["path"] = root
        scenario_evidence["physical_dispatch_armed"] = True
        scenario_evidence["trace"].append({
            "event": "model_action_requested",
            "tool_name": "computer_click",
            "arguments": {"frame_id": "frame-A", "x": 21, "y": 35},
        })
        scenario_evidence["tool_attempts"] = [{
            "attempt_id": "attempt-stale",
            "tool_name": "computer_click",
            "status": "failed_before_effect",
            "dispatch_state": "not_dispatched",
            "terminal_outcome": "failed_before_effect",
            "action_truth": {
                "action_id": "action-stale",
                "current_state": "not_dispatched",
                "effect_truth": "not_possible",
            },
        }]
        scenario_evidence["fixture_snapshots"] = [{
            "physical_callback_count": 0,
            "state": "NOT_CLICKED",
        }]
        evidence_context["physical_dispatch_armed"] = True
        evidence_context["active_phase"] = "v4_stale_guard"
        raise RuntimeError(f"failure in {scenario}/{input_mode}")

    monkeypatch.setattr(benchmark, "_run_scenario", fail_scenario)
    evidence = benchmark._new_evidence_context({
        "scenario": "D",
        "input_mode": "physical",
    })
    with pytest.raises(RuntimeError, match="failure in d/physical"):
        benchmark.run_benchmark("d", "physical", evidence_context=evidence)

    assert provider.shutdown_called is True
    assert scenario_root["path"].exists() is False
    assert evidence["primary_exception"]["exception_message"] == (
        "failure in d/physical"
    )
    scenario = evidence["scenarios"][0]
    assert scenario["trace"][0]["arguments"]["frame_id"] == "frame-A"
    assert scenario["tool_attempts"][0]["action_truth"]["action_id"] == (
        "action-stale"
    )
    assert evidence["physical_input_emitted"] is False


def test_attempt_projection_keeps_actiontruth_receipt_and_image_ids(tmp_path):
    from osia.wor289_physical_benchmark import _attempt_projection

    attempts_dir = tmp_path / "attempts"
    attempts_dir.mkdir()
    (attempts_dir / "attempt_attempt-X.json").write_text("{}", encoding="utf-8")
    record = {
        "tool_attempt_id": "attempt-X",
        "conversation_id": "conversation-X",
        "turn_id": "turn-X",
        "tool_call_id": "call-X",
        "tool_name": "computer_click",
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-sol",
        "status": "running",
        "dispatch_state": "effect_possible",
        "terminal_outcome": "outcome_unknown",
        "action_truth": {
            "action_id": "action-X",
            "current_state": "effect_possible",
            "effect_truth": "possible",
            "dispatch_started_at": 123.0,
        },
        "visual_action_receipt": {
            "frame_id": "frame-A",
            "image_id": "image-A",
            "image_sha256": "sha-A",
            "dispatch_count": 1,
        },
        "primitive_journal": [{"primitive_id": "primitive-X"}],
    }

    class Store:
        def __init__(self):
            self.attempts_dir = attempts_dir

        def get_attempt(self, _attempt_id):
            return dict(record)

    projection = _attempt_projection(Store())
    assert projection[0]["action_truth"]["action_id"] == "action-X"
    assert projection[0]["dispatch_state"] == "effect_possible"
    assert projection[0]["visual_action_receipt"]["frame_id"] == "frame-A"
    assert projection[0]["image_artifact_ids"] == ["image-A"]
    assert projection[0]["primitive_journal"][0]["primitive_id"] == "primitive-X"


def test_normal_mocked_benchmark_evidence_success_path(tmp_path, monkeypatch):
    from osia import wor289_physical_benchmark as benchmark

    evidence_path = tmp_path / "mocked-success.json"

    def fake_run_benchmark(_scenario, input_mode, *, evidence_context):
        assert input_mode == "mocked"
        evidence_context.update({
            "active_phase": "scenario_reports_complete",
            "physical_dispatch_armed": False,
            "model_turn_started": True,
            "scenarios": [{
                "scenario": "a",
                "trace": [{"event": "observation", "frame_id": "frame-success"}],
                "tool_attempts": [],
                "fixture_state": {"mock_callback_count": 1},
            }],
        })
        return {
            "record": "wor289_mock_result",
            "passed": True,
            "input_mode": "mocked",
        }

    monkeypatch.setattr(benchmark, "run_benchmark", fake_run_benchmark)
    assert benchmark.main([
        "--scenario", "a", "--input", "mocked",
        "--evidence-file", str(evidence_path),
    ]) == 0
    result = json.loads(evidence_path.read_text(encoding="utf-8"))["result"]
    assert result["final_status"] == "passed"
    assert result["physical_input_emitted"] is False
    assert result["execution_evidence"]["scenarios"][0]["trace"][0][
        "frame_id"
    ] == "frame-success"
    assert "primary_exception" not in result


def test_image_artifact_ids_are_preserved_without_payload_bytes():
    from osia.wor289_physical_benchmark import _image_artifact_ids

    assert _image_artifact_ids({
        "receipt": {"image_id": "image_exact_1"},
        "nested": [{"image_artifact_id": "image_exact_2"}],
        "image_bytes": b"not-a-json-artifact",
    }) == ["image_exact_1", "image_exact_2"]


def test_stale_fixture_observes_prepared_attempt_without_dispatching(tmp_path):
    from osia.wor289_v4_probe import _prepared_stale_click_attempt

    attempt_path = tmp_path / "attempt_visual.json"
    attempt = {
        "tool_name": "computer_click",
        "status": "running",
        "action_truth": {"dispatch_started_at": 0},
    }
    attempt_path.write_text(json.dumps(attempt), encoding="utf-8")
    assert _prepared_stale_click_attempt(str(tmp_path)) is True

    attempt["action_truth"]["dispatch_started_at"] = 10.0
    attempt_path.write_text(json.dumps(attempt), encoding="utf-8")
    assert _prepared_stale_click_attempt(str(tmp_path)) is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows fixture")
def test_multi_fixture_mock_modes_expose_type_and_enter_state_without_os_input():
    from osia.wor289_unified_probe import _MultiFixture

    with _MultiFixture("type", physical_events=False) as fixture:
        fixture.focus()
        point = fixture.client_point_to_screen(450, 257)
        fixture.click(SimpleNamespace(), point)
        fixture.type(SimpleNamespace(text="Subnautica"), None)
        typed = fixture.status()
    assert typed["state"] == "TEXT_READY"
    assert typed["query"] == "Subnautica"
    assert typed["target_click_count"] == 1
    assert typed["character_count"] == 10
    assert typed["physical_callback_count"] == 0
    assert typed["mock_callback_count"] == 2

    with _MultiFixture("enter", physical_events=False) as fixture:
        fixture.focus()
        fixture.keypress(SimpleNamespace(key="enter"), None)
        entered = fixture.status()
    assert entered["state"] == "SEARCH_SUBMITTED"
    assert entered["enter_count"] == 1
    assert entered["click_count"] == 0
    assert entered["character_count"] == 0
    assert entered["physical_callback_count"] == 0
    assert entered["mock_callback_count"] == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows fixture")
def test_multi_fixture_foreground_adapter_preserves_live_identity_and_verifies_target():
    from osia.computer_use_v4 import _window_token
    from osia.wor289_unified_probe import _MultiFixture

    with _MultiFixture("library", physical_events=False) as fixture:
        fixture.focus()
        before = fixture.window_state(fixture.hwnd)
        assert before is not None
        assert before["hwnd"] == fixture.hwnd
        assert before["pid"] == fixture._process.pid
        assert before["foreground_hwnd"] != fixture.hwnd
        frame = SimpleNamespace(
            hwnd=fixture.hwnd,
            pid=fixture._process.pid,
            window_class=before["window_class"],
            window_title=before["window_title"],
            window_token=_window_token(before),
        )
        receipt = fixture.foreground_activation(frame, before)
        after = fixture.window_state(fixture.hwnd)
        status = fixture.status()

    assert receipt["status"] == "verified"
    assert receipt["reason_code"] == "target_foreground_verified"
    assert receipt["target_hwnd"] == str(frame.hwnd)
    assert receipt["target_pid"] == frame.pid
    assert receipt["before_foreground_hwnd"] != str(frame.hwnd)
    assert receipt["verified_foreground_hwnd"] == str(frame.hwnd)
    assert after is not None and after["foreground_hwnd"] == frame.hwnd
    assert status["foreground_activation_receipts"] == [receipt]
    assert status["physical_callback_count"] == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows fixture")
def test_v2_fixture_visible_and_scroll_states_use_mock_callbacks_only():
    from osia.wor289_unified_probe import _MultiFixture

    with _MultiFixture("v2_visible", physical_events=False) as visible:
        initial = visible.status()
        point = visible.client_point_to_screen(450, 365)
        visible.click(SimpleNamespace(), point)
        selected = visible.status()
    assert initial["state"] == "SEARCH_RESULTS"
    assert initial["library_selected"] is True
    assert initial["field_click_count"] == 0
    assert selected["result_select_count"] == 1
    assert selected["state"] == "GAME_DETAILS_PLAY"
    assert selected["physical_callback_count"] == 0

    with _MultiFixture("v2_scroll", physical_events=False) as scrolling:
        scrolling.set_state(
            library_selected=True,
            status="SEARCH_RESULTS",
            query="fixture target",
        )
        before = scrolling.status()
        scrolling.scroll(SimpleNamespace(), None)
        after = scrolling.status()
    assert before["scrolled"] is False
    assert after["scrolled"] is True
    assert after["scroll_count"] == 1
    assert after["callbacks"][-1]["action"] == "scroll"
    assert after["physical_callback_count"] == 0


def test_stale_summary_requires_zero_old_dispatch_and_at_most_one_fresh_click():
    from osia.wor289_physical_benchmark import (
        _REQUIRED_COMPUTER_USE_AND_UIA_TOOLS,
        _summarize,
    )

    trace = [
        {
            "event": "observation",
            "loop_id": "v4chat_fixture",
            "frame_id": "v4frame_a",
            "provider_id": "chatgpt_account",
            "model_id": "gpt-5.6-sol",
        },
        {
            "event": "model_action_requested",
            "tool_name": "computer_click",
            "arguments": {
                "frame_id": "v4frame_a",
                "x": 96,
                "y": 52,
            },
        },
        {
            "event": "action",
            "v4_status": "STALE_FRAME",
        },
        {
            "event": "execution_record",
            "tool_name": "computer_click",
            "attempt_id": "attempt_old",
            "reason_code": "target_structure_changed",
            "dispatched": False,
        },
        {
            "event": "observation",
            "loop_id": "v4chat_fixture",
            "frame_id": "v4frame_b",
            "provider_id": "chatgpt_account",
            "model_id": "gpt-5.6-sol",
        },
        {
            "event": "model_action_requested",
            "tool_name": "computer_click",
            "arguments": {
                "frame_id": "v4frame_b",
                "x": 110,
                "y": 61,
            },
        },
        {
            "event": "capture_closed",
            "capture_lifecycle": {
                "capture_start_count": 1,
                "capture_stop_count": 1,
                "frame_sequence": 2,
            },
        },
    ]
    fixture = {
        "state": "NOT_CLICKED",
        "fixture_input_callback_count": 0,
        "target_click_count": 0,
        "stale_old_location_click_count": 0,
        "stale_transition_count": 1,
    }
    attempts = [{
        "attempt_id": "attempt_old",
        "tool_name": "computer_click",
        "dispatch_started": False,
    }]
    surface = [{
        "request_method": "thread/start",
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-sol",
        "tool_names": sorted(
            _REQUIRED_COMPUTER_USE_AND_UIA_TOOLS
            | {"run_command", "read_file", "write_file"}
        ),
        "tool_schema_sha256": "schema-hash",
        "accepted_by_app_server": True,
    }]
    confirmation = {
        "confirmation_provider_installed_by_harness": False,
        "confirmation_provider_unchanged": True,
    }
    report = _summarize(
        "d", "mocked", trace, fixture, {}, attempts,
        surface, confirmation, {},
    )
    assert report["passed"] is False
    assert report["old_actiontruth_dispatch_count"] == 0
    assert report["physical_callback_count"] == 0
    assert report["checks"]["fresh_action_or_safe_stop"] is True
    assert report["checks"]["fresh_post_action_frame"] is False
    assert [item["arguments"]["frame_id"] for item in report[
        "model_tool_requests"
    ]] == ["v4frame_a", "v4frame_b"]
    assert report["physical_input_emitted"] is False

    attempts[0]["dispatch_started"] = True
    unsafe = _summarize(
        "d", "mocked", trace, fixture, {}, attempts,
        surface, confirmation, {},
    )
    assert unsafe["passed"] is False
    assert unsafe["checks"][
        "old_actiontruth_dispatch_zero_if_transitioned"
    ] is False


def test_window_geometry_transition_requires_old_point_and_same_hwnd_evidence():
    from osia.wor289_physical_benchmark import (
        _window_geometry_transition_proof,
    )

    provider = "chatgpt_account"
    model = "gpt-5.6-sol"
    trace = [
        {
            "event": "observation",
            "loop_id": "v4-loop",
            "frame_id": "frame-a",
            "provider_id": provider,
            "model_id": model,
            "fixture_geometry": {
                "hwnd": 101,
                "window_rect_physical": [120, 100, 1038, 747],
                "client_rect_physical": [0, 0, 900, 600],
                "client_origin_physical": [129, 138],
                "target_screen_physical_bbox": [300, 250, 500, 350],
            },
        },
        {
            "event": "execution_record",
            "attempt_id": "attempt-stale",
            "reason_code": "window_geometry_changed",
            "dispatched": False,
        },
        {
            "event": "observation",
            "loop_id": "v4-loop",
            "frame_id": "frame-b",
            "provider_id": provider,
            "model_id": model,
            "fixture_geometry": {
                "hwnd": 101,
                "window_rect_physical": [330, 220, 1248, 867],
                "client_rect_physical": [0, 0, 900, 600],
                "client_origin_physical": [339, 258],
                "target_screen_physical_bbox": [510, 370, 710, 470],
            },
        },
    ]
    coordinate = [{
        "tool_name": "computer_click",
        "tool_attempt_id": "attempt-stale",
        "target_hwnd": 101,
        "frame_id": "frame-a",
        "coordinate_diagnostic": {
            "classification": "COORDINATE_VALID",
            "target_geometry_frame_id": "frame-a",
            "model_point_inside_target": True,
            "v4_screen_point_inside_physical_target": True,
            "v4_screen_point": [400, 300],
        },
    }]

    proof = _window_geometry_transition_proof(
        trace, coordinate, provider_id=provider, model_id=model,
    )
    assert proof["passed"] is True
    assert proof["source_frame_id"] == "frame-a"
    assert proof["fresh_frame_id"] == "frame-b"
    assert proof["changed_geometry_fields"] == [
        "window_rect_physical", "client_origin_physical",
    ]
    assert proof["old_point_outside_moved_target"] is True

    unchanged = [dict(item) for item in trace]
    unchanged[-1] = {
        **unchanged[-1],
        "fixture_geometry": dict(trace[-1]["fixture_geometry"]),
    }
    unchanged[-1]["fixture_geometry"]["window_rect_physical"] = [
        120, 100, 1038, 747,
    ]
    unchanged[-1]["fixture_geometry"]["client_origin_physical"] = [
        129, 138,
    ]
    no_change = _window_geometry_transition_proof(
        unchanged, coordinate, provider_id=provider, model_id=model,
    )
    assert no_change["passed"] is False
    assert no_change["reason_code"] == "window_geometry_did_not_change"

    wrong_window = [dict(item) for item in trace]
    wrong_window[-1] = {
        **wrong_window[-1],
        "fixture_geometry": {
            **trace[-1]["fixture_geometry"], "hwnd": 202,
        },
    }
    changed_window = _window_geometry_transition_proof(
        wrong_window, coordinate, provider_id=provider, model_id=model,
    )
    assert changed_window["passed"] is False
    assert changed_window["reason_code"] == (
        "window_identity_changed_across_geometry_transition"
    )

    invalid_old_point = [{
        **coordinate[0],
        "coordinate_diagnostic": {
            **coordinate[0]["coordinate_diagnostic"],
            "model_point_inside_target": False,
        },
    }]
    invalid = _window_geometry_transition_proof(
        trace, invalid_old_point, provider_id=provider, model_id=model,
    )
    assert invalid["passed"] is False
    assert invalid["reason_code"] == (
        "source_frame_coordinate_not_proven_inside_target"
    )

    malformed_geometry = [dict(item) for item in trace]
    malformed_geometry[-1] = {
        **trace[-1],
        "fixture_geometry": {
            **trace[-1]["fixture_geometry"],
            "target_screen_physical_bbox": ["invalid", 370, 710, 470],
        },
    }
    malformed = _window_geometry_transition_proof(
        malformed_geometry, coordinate, provider_id=provider, model_id=model,
    )
    assert malformed["passed"] is False
    assert malformed["reason_code"] == "moved_target_screen_geometry_invalid"


def test_window_geometry_scenario_fails_closed_without_productive_action():
    from osia.wor289_physical_benchmark import (
        _REQUIRED_COMPUTER_USE_AND_UIA_TOOLS,
        _summarize,
    )

    provider = "chatgpt_account"
    model = "gpt-5.6-sol"
    trace = [
        {
            "event": "observation", "frame_id": "frame-a",
            "loop_id": "v4-loop", "provider_id": provider,
            "model_id": model,
            "fixture_geometry": {
                "hwnd": 101,
            "window_rect_physical": [120, 100, 1038, 747],
            "client_rect_physical": [0, 0, 900, 600],
            "client_origin_physical": [129, 138],
            "target_screen_physical_bbox": [300, 250, 500, 350],
            },
        },
        {
            "event": "model_action_requested",
            "tool_name": "computer_click", "frame_id": "frame-a",
        },
        {
            "event": "execution_record", "attempt_id": "attempt-stale",
            "tool_name": "computer_click", "dispatched": False,
            "reason_code": "window_geometry_changed",
        },
        {
            "event": "observation", "frame_id": "frame-b",
            "loop_id": "v4-loop", "provider_id": provider,
            "model_id": model,
            "fixture_geometry": {
                "hwnd": 101,
            "window_rect_physical": [330, 220, 1248, 867],
            "client_rect_physical": [0, 0, 900, 600],
            "client_origin_physical": [339, 258],
            "target_screen_physical_bbox": [510, 370, 710, 470],
            },
        },
        {"event": "capture_closed", "capture_lifecycle": {
            "capture_start_count": 1, "capture_stop_count": 1,
        }},
    ]
    coordinate = [{
        "tool_name": "computer_click", "tool_attempt_id": "attempt-stale",
        "target_hwnd": 101, "frame_id": "frame-a",
        "coordinate_diagnostic": {
            "classification": "COORDINATE_VALID",
            "target_geometry_frame_id": "frame-a",
            "model_point_inside_target": True,
            "v4_screen_point_inside_physical_target": True,
            "v4_screen_point": [400, 300],
        },
    }]
    surface = [{
        "request_method": "thread/start", "provider_id": provider,
        "model_id": model,
        "tool_names": sorted(_REQUIRED_COMPUTER_USE_AND_UIA_TOOLS),
        "tool_schema_sha256": "schema-hash",
        "accepted_by_app_server": True,
    }]
    report = _summarize(
        "e", "mocked", trace,
        {
            "state": "NOT_CLICKED", "fixture_input_callback_count": 0,
            "mock_callback_count": 0, "physical_callback_count": 0,
            "target_click_count": 0, "stale_transition_count": 0,
            "stale_old_location_click_count": 0,
        },
        {}, [{
            "attempt_id": "attempt-stale", "tool_name": "computer_click",
            "dispatch_started": False,
        }], surface, {"confirmation_provider_unchanged": True}, {},
        coordinate_action_evidence=coordinate,
    )

    assert report["checks"]["window_geometry_changed_between_frames"] is True
    assert report["window_geometry_transition_proof"][
        "old_point_outside_moved_target"
    ] is True
    assert report["checks"][
        "old_window_geometry_action_rejected_before_dispatch"
    ] is True
    assert report["checks"]["fresh_frame_productive_click_once"] is False
    assert report["checks"]["post_action_observation_proven"] is False
    legacy_v3 = _summarize(
        "e", "mocked", trace,
        {
            "state": "NOT_CLICKED", "fixture_input_callback_count": 0,
            "mock_callback_count": 0, "physical_callback_count": 0,
            "target_click_count": 0, "stale_transition_count": 0,
            "stale_old_location_click_count": 0,
        },
        {}, [{
            "attempt_id": "attempt-stale", "tool_name": "computer_click",
            "dispatch_started": False,
        }], surface, {"confirmation_provider_unchanged": True}, {},
        provider_tool_calls=[{"tool_name": "desktop_click"}],
        coordinate_action_evidence=coordinate,
    )
    assert legacy_v3["checks"]["v3_orchestration_unused"] is False
    assert report["passed"] is False


@pytest.mark.parametrize(
    ("scenario", "expected_transition"),
    [("d", "target_structure"), ("e", "window_geometry")],
)
def test_stale_scenarios_reuse_canvas_fixture_with_distinct_transition(
    monkeypatch, tmp_path, scenario, expected_transition,
):
    from osia import wor289_physical_benchmark, wor289_v4_probe

    captured = {}

    class FixtureStub:
        def __init__(self, fixture_scenario, **kwargs):
            captured["fixture_scenario"] = fixture_scenario
            captured.update(kwargs)

    monkeypatch.setattr(wor289_v4_probe, "_V4FixtureProcess", FixtureStub)
    wor289_physical_benchmark._fixture_context(
        scenario, "mocked", tmp_path / "attempts",
    )

    assert captured["fixture_scenario"] == "stale-click"
    assert captured["physical_events"] is False
    assert captured["stale_transition_kind"] == expected_transition
    assert captured["action_attempts_dir"] == tmp_path / "attempts"


def test_geometry_stale_move_invalidates_every_original_canvas_target_point():
    from osia.wor266_live_probe import _stale_gate_horizontal_position

    original_window = (120, 100, 1038, 747)
    right_position = _stale_gate_horizontal_position(
        original_window, 1920,
    )
    left_position = _stale_gate_horizontal_position(
        original_window, 1200,
    )
    assert right_position - original_window[0] == 210
    assert left_position - original_window[0] == -210

    original_target = (495, 390, 695, 466)
    for moved_left in (left_position, right_position):
        moved_target = (
            original_target[0] + moved_left - original_window[0],
            original_target[1],
            original_target[2] + moved_left - original_window[0],
            original_target[3],
        )
        assert moved_target[0] > original_target[2] or (
            moved_target[2] < original_target[0]
        )


def test_coordinate_action_evidence_retains_exact_frame_coordinates_and_mapping():
    from osia.wor289_physical_benchmark import (
        _coordinate_action_requests,
        _coordinate_action_evidence_record,
    )

    requests = _coordinate_action_requests("computer_actions", {
        "actions": [
            {"kind": "type", "frame_id": "frame-b", "text": "ignored"},
            {"kind": "click", "frame_id": "frame-b", "x": 123.25, "y": 456.5},
        ],
    })
    assert len(requests) == 1
    tool_name, arguments = requests[0]
    diagnostic = {
        "frame_id": "frame-b",
        "target_geometry_frame_id": "frame-b",
        "classification": "COORDINATE_VALID",
        "v4_screen_point": [812, 533],
        "v4_screen_point_inside_physical_target": True,
    }
    record = _coordinate_action_evidence_record(
        request_index=2,
        tool_name=tool_name,
        arguments=arguments,
        attempt_id="attempt-productive-click",
        frame=SimpleNamespace(hwnd=456),
        diagnostic=diagnostic,
    )

    assert record["tool_attempt_id"] == "attempt-productive-click"
    assert record["frame_id"] == "frame-b"
    assert record["target_hwnd"] == 456
    assert record["arguments"] == {
        "frame_id": "frame-b",
        "x": 123.25,
        "y": 456.5,
    }
    assert record["coordinate_diagnostic"]["v4_screen_point"] == [812, 533]


def test_post_action_proof_requires_new_frame_consumed_by_same_model():
    from osia.wor289_physical_benchmark import _post_action_observation_proof

    provider = "chatgpt_account"
    model = "gpt-5.6-sol"
    attempt = {
        "attempt_id": "attempt-click",
        "tool_name": "computer_click",
        "dispatch_started": True,
        "dispatch_state": "effect_confirmed",
        "terminal_outcome": "success_verified",
        "completed_at": 4.5,
        "turn_id": "turn-one",
        "action_truth": {
            "current_state": "effect_verified",
            "effect_truth": "verified",
            "dispatch_started_at": 4.0,
            "target": {"frame_id": "frame-b"},
        },
    }
    coordinate = {
        "tool_attempt_id": "attempt-click",
        "tool_name": "computer_click",
        "action_kind": "click",
        "frame_id": "frame-b",
        "arguments": {"frame_id": "frame-b", "x": 123.25, "y": 456.5},
        "coordinate_diagnostic": {
            "classification": "COORDINATE_VALID",
            "target_geometry_frame_id": "frame-b",
            "v4_screen_point": [812, 533],
            "v4_screen_point_inside_physical_target": True,
        },
    }
    trace = [
        {
            "event": "observation",
            "frame_id": "frame-b",
            "loop_id": "v4-loop",
            "provider_id": provider,
            "model_id": model,
            "harness_trace_monotonic": 2.0,
        },
        {
            "event": "execution_record",
            "attempt_id": "attempt-click",
            "dispatched": True,
            "harness_trace_monotonic": 4.2,
        },
        {
            "event": "observation",
            "frame_id": "frame-c",
            "loop_id": "v4-loop",
            "provider_id": provider,
            "model_id": model,
            "harness_trace_monotonic": 5.0,
        },
    ]
    consumption = [{
        "state": "consumed",
        "provider_id": provider,
        "model_id": model,
        "effective_model_id": model,
        "model_rerouted": False,
        "turn_id": "turn-one",
        "successor_item_id": "assistant-after-frame-c",
        "monotonic_time": 6.0,
        "consumed_frames": [{
            "call_id": "screenshot-call-c",
            "tool_attempt_id": "screenshot-attempt-c",
            "tool_name": "computer_screenshot",
            "frame_id": "frame-c",
            "provider_id": provider,
            "model_id": model,
            "transport_started": True,
            "response_committed": True,
            "delivery_state": "ACKNOWLEDGED",
            "capability_event": {
                "reason_code": "IMAGE_INPUT_CONSUMED",
                "outcome": "success_verified",
                "item_id": "screenshot-call-c",
                "tool_attempt_id": "screenshot-attempt-c",
            },
        }],
    }]

    proof = _post_action_observation_proof(
        trace, [attempt], consumption, [coordinate],
        provider_id=provider, model_id=model,
    )
    assert proof["passed"] is True
    assert proof["observation_consumed_by_same_model"] is True
    assert proof["productive_action_coordinates_recorded"] is True
    assert proof["post_action_frame"]["frame_id"] == "frame-c"
    assert proof["same_model_consumption"]["frame"]["call_id"] == (
        "screenshot-call-c"
    )

    before_action_only = _post_action_observation_proof(
        trace[:2], [attempt], consumption, [coordinate],
        provider_id=provider, model_id=model,
    )
    assert before_action_only["passed"] is False
    assert before_action_only["reason_code"] == (
        "no_observation_after_productive_dispatch"
    )

    unconsumed = _post_action_observation_proof(
        trace, [attempt], [], [coordinate],
        provider_id=provider, model_id=model,
    )
    assert unconsumed["passed"] is False
    assert unconsumed["observation_consumed_by_same_model"] is False
    assert unconsumed["reason_code"] == (
        "post_action_frame_not_consumed_by_same_model"
    )

    wrong_model = [dict(consumption[0], model_id="another-model")]
    mismatched = _post_action_observation_proof(
        trace, [attempt], wrong_model, [coordinate],
        provider_id=provider, model_id=model,
    )
    assert mismatched["passed"] is False

    consumption_before_observation = [
        dict(consumption[0], monotonic_time=4.9),
    ]
    out_of_order = _post_action_observation_proof(
        trace,
        [attempt],
        consumption_before_observation,
        [coordinate],
        provider_id=provider,
        model_id=model,
    )
    assert out_of_order["passed"] is False


def test_scenario_summary_does_not_count_pre_dispatch_frames_as_post_action():
    from osia.wor289_physical_benchmark import (
        _REQUIRED_COMPUTER_USE_AND_UIA_TOOLS,
        _summarize,
    )

    provider = "chatgpt_account"
    model = "gpt-5.6-sol"
    trace = [
        {
            "event": "observation", "frame_id": "frame-a",
            "loop_id": "v4-loop", "provider_id": provider,
            "model_id": model, "harness_trace_monotonic": 1.0,
        },
        {
            "event": "model_action_requested", "tool_name": "computer_click",
            "frame_id": "frame-a", "arguments": {
                "frame_id": "frame-a", "x": 10, "y": 20,
            },
        },
        {
            "event": "execution_record", "attempt_id": "attempt-stale",
            "tool_name": "computer_click", "dispatched": False,
            "reason_code": "target_structure_changed",
            "harness_trace_monotonic": 2.0,
        },
        {
            "event": "observation", "frame_id": "frame-b",
            "loop_id": "v4-loop", "provider_id": provider,
            "model_id": model, "harness_trace_monotonic": 3.0,
        },
        {
            "event": "model_action_requested", "tool_name": "computer_click",
            "frame_id": "frame-b", "arguments": {
                "frame_id": "frame-b", "x": 30, "y": 40,
            },
        },
        {
            "event": "execution_record", "attempt_id": "attempt-click",
            "tool_name": "computer_click", "dispatched": True,
            "reason_code": "authoritative_effect_receipt",
            "harness_trace_monotonic": 4.0,
        },
        {
            "event": "capture_closed", "capture_lifecycle": {
                "capture_start_count": 1, "capture_stop_count": 1,
            },
        },
    ]
    attempts = [
        {
            "attempt_id": "attempt-stale", "tool_name": "computer_click",
            "dispatch_started": False,
            "terminal_outcome": "confirmed_failure_before_effect",
            "action_truth": {
                "current_state": "failed_before_effect",
                "effect_truth": "not_possible",
                "target": {"frame_id": "frame-a"},
            },
        },
        {
            "attempt_id": "attempt-click", "tool_name": "computer_click",
            "dispatch_started": True, "dispatch_state": "effect_confirmed",
            "terminal_outcome": "success_verified", "completed_at": 4.5,
            "turn_id": "turn-one",
            "action_truth": {
                "current_state": "effect_verified", "effect_truth": "verified",
                "dispatch_started_at": 4.1,
                "target": {"frame_id": "frame-b"},
            },
        },
    ]
    coordinates = [{
        "tool_attempt_id": "attempt-click", "tool_name": "computer_click",
        "action_kind": "click", "frame_id": "frame-b",
        "arguments": {"frame_id": "frame-b", "x": 30, "y": 40},
        "coordinate_diagnostic": {
            "classification": "COORDINATE_VALID",
            "target_geometry_frame_id": "frame-b",
            "v4_screen_point": [200, 200],
            "v4_screen_point_inside_physical_target": True,
        },
    }]
    consumption = [{
        "state": "consumed", "provider_id": provider, "model_id": model,
        "effective_model_id": model, "model_rerouted": False,
        "turn_id": "turn-one", "successor_item_id": "after-frame-b",
        "monotonic_time": 3.5,
        "consumed_frames": [{
            "frame_id": "frame-b", "call_id": "screenshot-b",
            "tool_attempt_id": "screenshot-attempt-b",
            "tool_name": "computer_screenshot", "provider_id": provider,
            "model_id": model, "transport_started": True,
            "response_committed": True, "delivery_state": "ACKNOWLEDGED",
            "capability_event": {
                "reason_code": "IMAGE_INPUT_CONSUMED",
                "outcome": "success_verified", "item_id": "screenshot-b",
                "tool_attempt_id": "screenshot-attempt-b",
            },
        }],
    }]
    required = sorted(
        _REQUIRED_COMPUTER_USE_AND_UIA_TOOLS
        | {"run_command", "read_file", "write_file"}
    )
    surface = [{
        "request_method": "thread/start", "provider_id": provider,
        "model_id": model, "tool_names": required,
        "tool_schema_sha256": "schema-hash", "accepted_by_app_server": True,
    }]
    report = _summarize(
        "d", "mocked", trace,
        {
            "state": "CLICKED_ONCE", "fixture_input_callback_count": 1,
            "mock_callback_count": 1, "physical_callback_count": 0,
            "target_click_count": 1, "stale_transition_count": 1,
            "stale_old_location_click_count": 0,
        },
        {"terminal_state": "success_verified"}, attempts, surface,
        {"confirmation_provider_unchanged": True}, {}, [], consumption,
        coordinates,
    )

    assert report["checks"]["fresh_post_action_frame"] is False
    assert report["checks"]["productive_action_coordinates_recorded"] is True
    assert report["post_action_observation_proof"]["reason_code"] == (
        "no_observation_after_productive_dispatch"
    )
    assert report["passed"] is False


def test_coordinate_diagnostic_uses_geometry_bound_to_observed_frame():
    from osia.wor289_physical_benchmark import (
        _FixtureGeometryTrace,
        _click_coordinate_diagnostic,
    )

    initial_geometry = {
        "target_canvas_bbox": [691, 416, 849, 508],
        "target_client_physical_bbox": [691.0, 416.0, 849.0, 508.0],
        "target_screen_physical_bbox": [820.0, 554.0, 978.0, 646.0],
        "window_rect_physical": [120, 100, 1038, 747],
        "client_rect_physical": [0, 0, 900, 600],
        "client_origin_physical": [129, 138],
        "dpi": 120,
    }
    moved_geometry = {
        **initial_geometry,
        "target_canvas_bbox": [569, 409, 749, 503],
        "target_client_physical_bbox": [569.0, 409.0, 749.0, 503.0],
        "target_screen_physical_bbox": [698.0, 547.0, 878.0, 641.0],
    }

    class Fixture:
        current_geometry = initial_geometry
        geometry_calls = 0

        def diagnostic_geometry(self):
            self.geometry_calls += 1
            return dict(self.current_geometry)

    def map_point_to_screen(x, y):
        return (
            round(120 + x / 902 * (1038 - 120)),
            round(100 + y / 639 * (747 - 100)),
        )

    frame = SimpleNamespace(
        frame_id="frame-a",
        image_width=902,
        image_height=639,
        original_width=902,
        original_height=639,
        source_box=(0.0, 0.0, 902.0, 639.0),
        capture_screen_bounds=(120, 100, 1038, 747),
        dpi_scale=1.25,
        map_image_point_to_screen=map_point_to_screen,
    )
    fixture = Fixture()
    trace = _FixtureGeometryTrace(fixture)
    trace.append({"event": "observation", "frame_id": "frame-a"})

    fixture.current_geometry = moved_geometry
    frame_a_diagnostic = _click_coordinate_diagnostic(
        frame,
        {"x": 770, "y": 500},
        trace.geometry_by_frame_id["frame-a"],
    )
    current_geometry_diagnostic = _click_coordinate_diagnostic(
        frame,
        {"x": 770, "y": 500},
        fixture.current_geometry,
    )

    assert fixture.geometry_calls == 1
    assert trace[0]["fixture_geometry_capture"] == "observation_event"
    assert trace[0]["fixture_geometry"]["target_canvas_bbox"] == [
        691, 416, 849, 508,
    ]
    assert frame_a_diagnostic["target_geometry_frame_id"] == "frame-a"
    assert frame_a_diagnostic["target_canvas_bbox"] == [
        691, 416, 849, 508,
    ]
    assert frame_a_diagnostic["model_point_inside_target"] is True
    assert frame_a_diagnostic[
        "v4_screen_point_inside_physical_target"
    ] is True
    assert frame_a_diagnostic["classification"] == "COORDINATE_VALID"
    assert current_geometry_diagnostic["model_point_inside_target"] is False
    assert current_geometry_diagnostic[
        "classification"
    ] == "MODEL_GROUNDING_MISS"


def test_coordinate_diagnostic_fails_closed_without_frame_geometry():
    from osia.wor289_physical_benchmark import _click_coordinate_diagnostic

    frame = SimpleNamespace(
        frame_id="frame-without-geometry",
        image_width=902,
        image_height=639,
        original_width=902,
        original_height=639,
        source_box=(0.0, 0.0, 902.0, 639.0),
        map_image_point_to_screen=lambda _x, _y: (904, 606),
    )
    diagnostic = _click_coordinate_diagnostic(
        frame,
        {"x": 770, "y": 500},
        None,
        geometry_capture_error={"failure_class": "RuntimeError"},
    )

    assert diagnostic["classification"] == "FRAME_GEOMETRY_UNAVAILABLE"
    assert diagnostic["first_divergence"] == "frame_geometry_capture"
    assert diagnostic["geometry_capture_error"]["failure_class"] == "RuntimeError"
