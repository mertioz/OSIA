"""Local-first Chat works through the same PC binding and tool lifecycle."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from osia import agent, config, conversation_context, models, personality, scheduled_tasks
from osia import mobile_model_catalogue as catalogue
from osia import tool_contracts
from osia.main import _bind_console_turn, _new_desktop_turn_meta
from osia.mcp_client import registry
from osia.server import server
from osia.task_router import resolve_chat_route_binding


def local(name="local:1", provider="lmstudio", **facts):
    return {"id": name, "provider": provider, "available": True, **facts}


@pytest.fixture
def inventory(monkeypatch, tmp_path):
    settings = {}
    monkeypatch.setattr(config, "load_settings", lambda: settings)
    monkeypatch.setattr(catalogue, "load_settings", lambda: settings)
    monkeypatch.setattr(catalogue, "load_api_keys", lambda: {})
    monkeypatch.setattr(catalogue, "configured_api_providers", lambda _: set())
    monkeypatch.setattr(catalogue, "account_snapshot", lambda **_: {})
    monkeypatch.setattr(models, "_LOCAL_CACHE", [
        local("offline", available=False),
        local("cold", "ollama", context_window=32768, tool_calls=True),
        local("gpt-4.1", context_window=4096, loaded=True, runtime="llamacpp"),
        local("image", "ollama", vision=True, context_window=16384),
    ])
    monkeypatch.setattr(models, "_LOCAL_CACHE_AT", time.monotonic())
    monkeypatch.setattr(personality, "load_personality", lambda: "")
    monkeypatch.setattr(personality, "load_enabled_skills_text", lambda *args: "")
    monkeypatch.setattr(registry, "mcp_tool_prompt_block", lambda: "")
    monkeypatch.setattr("osia.turn_terminality.CONFIG_DIR", str(tmp_path / "turns"))
    return settings


def test_binding_picker_console_and_schedule_share_a_local_default(inventory):
    # The loaded local instance has an ID also used by a cloud provider.
    phone = catalogue.build_catalogue(cached_only=True)
    assert (phone["currentProvider"], phone["current"]) == ("lmstudio", "gpt-4.1")
    assert phone["currentIsDefault"]
    console = NS(set_model=lambda mid, provider: setattr(console, "pair", (provider, mid)))
    for meta in (
        _new_desktop_turn_meta("test", task_text="debug a long program"),
        server._prepare_turn_meta("test", "request"),
        _bind_console_turn(console, "test"),
    ):
        assert (meta["_pinned_provider_id"], meta["_pinned_model_id"]) == ("lmstudio", "gpt-4.1")
    assert console.pair == ("lmstudio", "gpt-4.1")
    assert scheduled_tasks.scheduled_model_selection(None) == ("gpt-4.1", "lmstudio")
    assert _new_desktop_turn_meta("test", require_vision=True)["model_id"] == "image"
    assert server._new_turn_meta("test", "req", require_vision=True)["model_id"] == "image"
    assert inventory == {}


def test_explicit_and_unavailable_choices_never_silently_switch(inventory, monkeypatch):
    inventory.update(selected_model="saved", selected_model_provider="openai")
    monkeypatch.setattr(models, "_query_local_models", lambda: pytest.fail("unnecessary probe"))
    assert server._prepare_turn_meta("test", "req")["model_id"] == "saved"
    assert scheduled_tasks.scheduled_model_selection(None) == ("saved", "openai")
    assert not catalogue.build_catalogue(cached_only=True)["currentIsDefault"]
    direct = NS(model_override=NS(provider_id="ollama", model_id="other:latest"))
    assert resolve_chat_route_binding(inventory, "", direct)["model_id"] == "other:latest"
    assert scheduled_tasks.scheduled_model_selection({"provider": "lmstudio", "id": "pinned"}) == ("pinned", "lmstudio")


def test_off_machine_endpoint_and_installed_only_models_require_a_choice(inventory):
    inventory["api_fallbacks"] = {"lmstudio": {"primary": "https://example.invalid/v1"}}
    assert models.preferred_local_model(inventory) == ("ollama", "cold")
    inventory["api_fallbacks"]["ollama"] = {"fallback": "https://example.invalid/v1"}
    assert models.preferred_local_model(inventory) is None
    assert models.preferred_local_model({}, models=[local(available=False)]) is None
    assert models.preferred_local_model({}, models=[local()], require_vision=True) is None


@pytest.mark.parametrize("stream", [False, True])
def test_local_completion_uses_exact_native_tool_ids_and_no_second_schema_copy(inventory, tmp_path, stream):
    models._LOCAL_CACHE[:] = [local(loaded=True, tool_calls=True, context_window=131072, runtime="llamacpp")]
    source = tmp_path / "fixture.txt"
    source.write_text("ERROR is data", encoding="utf-8")
    requests = []

    def create(**kwargs):
        requests.append(kwargs)
        if len(requests) > 2:
            pytest.fail(f"unexpected repeat after {requests[1]['messages'][-1]!r}")
        assert kwargs["model"] == "local:1"
        assert "stop" not in kwargs
        assert {tool["function"]["name"] for tool in kwargs["tools"]} == {
            spec.name for spec in (*tool_contracts.effective_static_tool_specs(), *tool_contracts.dynamic_tool_specs())
        }
        system = kwargs["messages"][0]["content"]
        assert "The native functions" in system and "- read_file(" not in system
        if len(requests) == 1:
            function = NS(name="read_file", arguments=json.dumps({"path": str(source)}))
            message = NS(content=None, tool_calls=[NS(index=0, type="function", id="local-read", function=function)])
            finish = "tool_calls"
        else:
            message, finish = NS(content="Read the fixture.", tool_calls=[]), "stop"
        choice = NS(delta=message, message=message, finish_reason=finish)
        response = NS(choices=[choice])
        return [response] if kwargs.get("stream") else response

    runtime = agent.OSIAAgent("local:1", lang="en")
    runtime.provider = "lmstudio"
    runtime.client = NS(chat=NS(completions=NS(create=create)))
    if stream:
        runtime.configure_execution_trace(conversation_id="local-fixture", request_id="req", turn_id="local-native")
    answer = runtime.run_terminal_turn("Read the fixture file.", history=[], turn_id="local-native",
                                       current_conversation_id="local-fixture",
                                       on_sentence=(lambda _: None) if stream else None)
    assert answer == "Read the fixture."
    assert len(requests) == 2 and all(r.get("stream", False) is stream for r in requests)
    proposal, output = requests[-1]["messages"][-2:]
    assert proposal["tool_calls"][0]["id"] == output["tool_call_id"] == "local-read"
    assert output["role"] == "tool" and "ERROR is data" in output["content"]
    assert runtime.last_context_receipt["estimated_tool_schema_tokens"] > 0
    assert "local-read" not in str(runtime.exported_history())


@pytest.mark.parametrize("limit", [2048, 4096])
def test_small_runtime_keeps_tools_and_receipt_when_earlier_steps_overflow(inventory, limit):
    models._LOCAL_CACHE[:] = [local(tool_calls=True, context_window=limit, runtime="llamacpp")]
    runtime = agent.OSIAAgent("local:1", lang="en")
    runtime.provider = "lmstudio"
    runtime.client = NS(timeout=45)
    runtime.reset()
    prompt = runtime.messages[0]["content"]
    for spec in tool_contracts.effective_static_tool_specs():
        assert spec.name + "(" in prompt
    runtime.messages.extend([
        {"role": "user", "content": "Read notes.txt."},
        {"role": "assistant", "content": '<tool_call>{"tool":"read_file","path":"notes.txt"}</tool_call>'},
        {"role": "user", "content": "<tool_result>\nread_file completed. Output follows:\n" + "abc" * 4100 + "END\n</tool_result>"},
    ])
    wire = agent._completion_request(runtime)
    assert "tools" not in wire and wire["stop"] == ["</tool_call>"]
    assert "Read notes.txt." in str(wire["messages"])
    assert "read_file completed" in wire["messages"][-1]["content"]
    assert "END" in wire["messages"][-1]["content"]
    assert "partial output" in wire["messages"][-1]["content"]
    assert "partial output" not in runtime.messages[-1]["content"]
    assert runtime.last_context_receipt["partial_tool_results"] == 1
    assert runtime.last_context_receipt["estimated_tokens_after"] <= runtime.last_context_receipt["input_budget"] < limit


def test_a_malformed_history_cannot_be_made_valid_by_retrying_with_fewer_rows(inventory):
    runtime = agent.OSIAAgent("local:1", lang="en")
    runtime.messages.extend([{"role": "user", "content": "wrong owner", "_conversation_id": "other"}])
    runtime.messages.extend([{"role": "user", "content": str(i)} for i in range(20)])
    runtime._chatgpt_conversation_id = "mine"
    with patch.object(conversation_context, "build_context", wraps=conversation_context.build_context) as build:
        with pytest.raises(conversation_context.ContextBuildError, match="conversation_scope_mismatch"):
            runtime._wire_messages()
        assert build.call_count == 1


def test_loopback_transport_ignores_proxy_and_refuses_redirects(inventory):
    import httpx

    runtime = agent.OSIAAgent("local:1")
    assert "client" not in vars(runtime)
    with runtime.client as client:
        assert isinstance(client._client, httpx.Client)
        assert not client._client.trust_env and not client._client.follow_redirects


def test_remote_prompts_leave_directory_disclosure_to_explicit_tool_calls(inventory, monkeypatch):
    monkeypatch.setattr(agent, "_PROJECT_DIR", "private-project-marker")
    monkeypatch.setattr(agent, "get_desktop_path", lambda: "private-desktop-marker")
    for provider in (*models.API_PROVIDERS, "chatgpt_account"):
        prompt = agent.get_system_prompt("en", "sample", provider)
        assert "private-project-marker" not in prompt and "private-desktop-marker" not in prompt
        assert "get_system_info" in prompt
    assert agent.tool_get_system_info(path="project") == "private-project-marker"
    assert agent.tool_get_system_info(path="desktop") == "private-desktop-marker"


def test_compact_mcp_inventory_follows_registration_and_disconnection(inventory):
    tool = {
        "name": "lookup",
        "description": "Look up a test value",
        "inputSchema": {"type": "object", "required": ["key"], "properties": {
            "key": {"type": "string"}, "extra": {"type": "boolean"},
        }},
    }
    names = registry.register_server_tools(NS(), "fixture_local", [tool])
    try:
        assert len(names) == 1
        prompt = agent.get_system_prompt("en", "gpt-4.1", "lmstudio")
        assert prompt.count(names[0]) == 1
        assert names[0] + "(key,extra?)" in prompt
        assert "Look up a test value" in prompt
    finally:
        registry.unregister_server_tools("fixture_local")
    assert names[0] not in agent.get_system_prompt("en", "gpt-4.1", "lmstudio")


def test_small_local_vision_keeps_the_exact_owner_checked_upload(inventory, tmp_path, monkeypatch):
    import base64
    import io
    from PIL import Image
    from osia import image_inputs

    monkeypatch.setattr(image_inputs, "CONFIG_DIR", str(tmp_path))
    models._LOCAL_CACHE[:] = [local(vision=True, context_window=4096, runtime="llamacpp")]
    data = io.BytesIO()
    Image.new("RGB", (432, 256), "red").save(data, format="PNG")
    content = image_inputs.content_with_images(
        "Describe the picture.",
        [image_inputs.create_image_artifact(
            data.getvalue(), "image/png", image_inputs.ImageSourceType.USER_UPLOAD,
        )], owner_id="fixture-owner",
    )
    try:
        runtime = agent.OSIAAgent("local:1")
        runtime.provider = "lmstudio"
        runtime.reset()
        runtime._chatgpt_conversation_id = "fixture-owner"
        runtime.messages.append({"role": "user", "content": content})
        wire = runtime._wire_messages()
        img = next(part for part in wire[-1]["content"] if part["type"] == "image_url")
        raw = base64.b64decode(img["image_url"]["url"].split(",", 1)[1])
        assert Image.open(io.BytesIO(raw)).size == (432, 256)
        assert "base64" not in str(runtime.last_context_receipt)
        assert runtime.last_context_receipt["estimated_tokens_after"] < 4096
        runtime._chatgpt_conversation_id = "another-owner"
        with pytest.raises(image_inputs.ImageInputError):
            runtime._wire_messages()
    finally:
        image_inputs.release_media_owner("fixture-owner")


def test_command_alias_checks_its_own_preflight_once_and_counts_bytes(tmp_path, monkeypatch):
    import subprocess

    calls = []
    monkeypatch.setattr(agent, "_authorized_shell_deletion", lambda name, *_: (calls.append(name) or False, ""))
    def done(*args, **kwargs):
        return subprocess.CompletedProcess("sample", 0, "ERROR is data\n", "")
    monkeypatch.setattr(agent, "_run_windows_powershell", done)
    monkeypatch.setattr(agent.subprocess, "run", done)
    result = agent.tool_run_command("synthetic")
    assert calls == ["run_command"] and result.process_facts["exit_code"] == 0
    assert result.process_facts["stdout"] == "ERROR is data\n"
    path = tmp_path / "multibyte.txt"
    output = agent.tool_write_file(str(path), "é\n東京")
    assert f"wrote {path.stat().st_size} bytes" in output


@pytest.mark.parametrize("reply", [
    '{"code":"AUBE-9632"}',
    '## Commands\n\n```js\nconst f = (a) => {\n  return a * 2;\n};\n```',
    'I will use this sentence. **Keep the formatting.**',
])
def test_valid_assistant_content_survives_speech_cleanup_without_another_request(inventory, reply):
    runtime = agent.OSIAAgent("gpt-4.1", lang="fr")
    runtime.provider = "lmstudio"
    calls = []

    def create(**kwargs):
        if calls:
            pytest.fail("valid model answer caused another inference")
        calls.append(kwargs)
        return NS(choices=[NS(message=NS(content="<think>private</think>" + reply, tool_calls=None),
                              finish_reason="stop")])

    runtime.client = NS(chat=NS(completions=NS(create=create)))
    result = runtime.run_terminal_turn("Reply exactly.", turn_id="structured", history=[])
    assert result == reply == runtime.exported_history()[-1]["content"]
    assert agent.strip_tool_artifacts(result) == reply and len(calls) == 1
    assert "private" not in str(runtime.exported_history())
