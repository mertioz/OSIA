"""Local Chat keeps the full tool inventory and the user's actual objective."""
from types import SimpleNamespace
import json
import re
import time

import pytest

from osia import agent, image_inputs, models, personality, tool_contracts
from osia.conversation_context import build_context
from osia.mcp_client import registry
from osia.outcome_contract import new_outcome_contract
from osia.turn_terminality import TurnTerminalityController


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(models, "_LOCAL_CACHE", [])
    monkeypatch.setattr(models, "_LOCAL_CACHE_AT", time.monotonic())
    monkeypatch.setattr(personality, "load_personality", lambda: "")
    monkeypatch.setattr(personality, "load_enabled_skills_text", lambda *args: "")
    monkeypatch.setattr(registry, "mcp_tool_prompt_block", lambda: "")
    monkeypatch.setattr("osia.turn_terminality.CONFIG_DIR", str(tmp_path / "turns"))


@pytest.mark.parametrize("provider", ["ollama", "lmstudio"])
@pytest.mark.parametrize("limit", [4096, 8192, 16384, 32768])
def test_local_tool_surface_and_active_exchange_fit(provider, limit, monkeypatch):
    models._LOCAL_CACHE.append({"id": "test", "provider": provider, "context_window": limit})
    monkeypatch.setattr(registry, "mcp_tool_prompt_block", lambda: "Connected: mcp__example__read")
    prompt = agent.get_system_prompt("fr", "test", provider)
    assert prompt == agent.get_system_prompt("en", "test", provider)
    assert prompt.count("mcp__example__read") == 1
    assert "OUTCOME_UNKNOWN" in prompt
    signatures = dict(re.findall(r"^- (\w+)\(([^)]*)\)", prompt, re.M))
    specs = tool_contracts.effective_static_tool_specs()
    assert set(signatures) == {s.name for s in specs}
    for spec in specs:
        for field in spec.input_schema.get("properties", {}):
            assert field in signatures[spec.name]
    exchange = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": "Read notes.txt and report the value."},
        {"role": "assistant", "content": '<tool_call>{"tool":"read_file","path":"notes.txt"}</tool_call>'},
        {"role": "user", "content": "<tool_result>\nread_file completed. Output follows:\nCODE_42\n</tool_result>"},
    ]
    ctx = build_context(exchange, provider=provider, model="test")
    assert ctx.messages == exchange
    assert ctx.receipt["estimated_tokens_after"] <= ctx.receipt["input_budget"] < limit


def test_local_vision_requires_actual_runtime_evidence():
    models._LOCAL_CACHE.append({"provider": "ollama", "id": "exact", "vision": True})
    decision = image_inputs.image_input_decision("ollama", "exact", ("image/png",))
    assert decision.usable and decision.encoding == "openai_image_url"
    assert not image_inputs.image_input_decision("ollama", "exact-other", ("image/png",)).usable
    assert not image_inputs.image_input_decision("lmstudio", "exact", ("image/png",)).usable


def test_only_exact_redundant_objective_is_omitted():
    def instruction(contract, text):
        stub = SimpleNamespace(snapshot=lambda: {"outcome_contract": contract.to_dict()})
        return TurnTerminalityController.completion_instruction(stub, inline_objective=text)
    contract = new_outcome_contract("user request")
    assert instruction(contract, "user request") == ""
    assert "user request" in instruction(contract, "resume")
    notes = new_outcome_contract("user request", ["other result"])
    assert "other result" in instruction(notes, "user request")


@pytest.mark.parametrize("provider", ["ollama", "lmstudio"])
def test_short_local_chat_reads_then_writes_with_same_model(monkeypatch, tmp_path, provider):
    source, dest = tmp_path / "source.txt", tmp_path / "dest.txt"
    source.write_text("ERROR is literal file data", encoding="utf-8")
    models._LOCAL_CACHE.append({"id": "small", "provider": provider, "context_window": 4096})
    requests = []

    def create(**kwargs):
        assert kwargs["model"] == "small"
        messages = kwargs["messages"]
        requests.append(messages)
        if len(requests) == 1:
            call = {"tool": "read_file", "path": str(source)}
        elif len(requests) == 2:
            text = messages[-1]["content"]
            assert "ERROR is literal file data" in text
            assert "read_file completed" in text and "[OSIA receipt:" not in text
            call = {"tool": "write_file", "path": str(dest), "content": "ERROR is literal file data"}
        else:
            assert len(requests) == 3 and dest.exists()
            assert "write_file" in messages[-1]["content"]
            call = None
        text = f"<tool_call>{json.dumps(call)}</tool_call>" if call else "Copied."
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=text, tool_calls=None), finish_reason="stop",
        )])

    client = agent.OSIAAgent(model="small", lang="en")
    client.provider = provider
    client.client.close()
    client.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    result = client.run_terminal_turn("Copy the code from source.txt to dest.txt.", turn_id="fixture", history=[])
    assert result == "Copied." and len(requests) == 3
    assert dest.read_bytes() == source.read_bytes()
    assert all("Copy the code" in request[1]["content"] for request in requests)
