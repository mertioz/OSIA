"""GPT-6.3 Astra persistence across OSIA's two independent transports."""
from itertools import count
from types import SimpleNamespace

import pytest

from osia import mobile_model_catalogue as mobile, reasoning, slash_commands
from osia.chatgpt_account import app_server_client as server
from osia.chatgpt_account import provider
from osia.responses_api import ResponsesClient
from osia.task_router import resolve_chat_route_binding


MODEL = "gpt-6.3-astra"
ACCOUNT = "chatgpt_account"


@pytest.fixture
def catalogue(monkeypatch):
    models = [{
        "id": MODEL, "defaultReasoningEffort": "medium",
        "supportedReasoningEfforts": [{"id": x} for x in ("medium", "max", "ultra", "persistent")],
    }]
    monkeypatch.setattr(provider, "get_cached_account_models", lambda: models)
    return models


@pytest.mark.parametrize("selected", [ACCOUNT, "openai"])
def test_persistent_is_provider_scoped_in_catalogue_and_slash(monkeypatch, catalogue, selected):
    settings = {"models": {
        reasoning.model_reasoning_settings_key(p, MODEL): "persistent" if selected == p else "max"
        for p in (ACCOUNT, "openai")
    }}
    monkeypatch.setattr(reasoning, "get_reasoning_settings", lambda: settings)
    models = [mobile._safe_model(catalogue[0], ACCOUNT), mobile._safe_model({"id": MODEL}, "openai")]
    monkeypatch.setattr(slash_commands, "model_availability", lambda **_: tuple(models))
    monkeypatch.setattr(slash_commands, "connector_availability", lambda: ())
    for model in models:
        p = model["providerId"]
        assert model["reasoning"]["selected"] == ("persistent" if selected == p else "max")
        options = model["reasoning"]["options"]
        assert [o["id"] for o in options].count("persistent") == 1
        assert all("kwargs" not in o for o in options)
    directives = slash_commands.SlashTurnDirectivesV1.from_wire({
        "schema_version": 1, "reasoning_override": "persistent",
        "model_override": {"provider_id": selected, "model_id": MODEL},
    })
    slash_commands.validate_live(directives)
    route = resolve_chat_route_binding({}, "", directives)
    assert (route["provider_id"], route["model_id"], route["effective_reasoning"]) == (
        selected, MODEL, "persistent",
    )
    request = reasoning.build_reasoning_request(selected, MODEL)
    assert request["diagnostic"]["effective_reasoning"] == "persistent"
    if selected == ACCOUNT:
        assert request["kwargs"] == {"effort": "persistent"}
        default = reasoning.build_reasoning_request(ACCOUNT, MODEL, {"default": "auto"})
        assert default["diagnostic"]["effective_reasoning"] == "auto"
        assert default["kwargs"] == {"effort": "medium"}
    else:
        assert request["diagnostic"]["provider_parameter_name"] == "reasoning.experimental.persistent.deadline"
        assert request["diagnostic"]["provider_parameter_value"] == "24h"


def test_account_requires_live_support_and_never_substitutes_max(monkeypatch, catalogue):
    catalogue[0]["supportedReasoningEfforts"].pop()
    monkeypatch.setattr(provider, "get_account_provider", lambda: SimpleNamespace(list_models=lambda **_: catalogue))
    assert "persistent" not in {o["id"] for o in reasoning.get_reasoning_options(ACCOUNT, MODEL)}
    with pytest.raises(ValueError, match="does not support"):
        reasoning.build_reasoning_request(ACCOUNT, MODEL, {"default": "persistent"})
    assert "persistent" not in {o["id"] for o in reasoning.get_reasoning_options("openai", "gpt-6.2-astra")}


@pytest.mark.parametrize("target,model,effort", [
    ("openai", MODEL, "max"), ("openai", "gpt-6.2-astra", None), ("xai", "grok-4.7", None),
])
def test_invalid_persistent_combinations_never_reach_the_wire(target, model, effort):
    client = ResponsesClient(SimpleNamespace(timeout=1), target)
    kwargs = reasoning.build_reasoning_kwargs("openai", MODEL, {"default": "persistent"})
    with pytest.raises(ValueError, match="Persistent"):
        client.create(model=model, messages=[], reasoning_effort=effort, **kwargs)


def test_persistent_is_never_an_openai_fixed_effort():
    client = ResponsesClient(SimpleNamespace(timeout=1), "openai")
    with pytest.raises(ValueError, match="Persistent"):
        client.create(model=MODEL, messages=[], reasoning_effort="persistent")
    with pytest.raises(ValueError, match="Persistent"):
        client.create(model=MODEL, messages=[], reasoning={
            "experimental": {"persistent": {"deadline": "48h"}},
        })


@pytest.mark.parametrize("cancel", [False, True])
def test_account_survives_long_clock_wait_and_can_interrupt_exact_turn(tmp_path, monkeypatch, catalogue, cancel):
    client = server.AppServerClient(base_dir=tmp_path)
    interrupts = []
    correlation = {"threadId": "thread", "turnId": "turn"}
    # Each clock read advances by more than the ordinary five-minute timeout.
    monkeypatch.setattr(server, "time", SimpleNamespace(monotonic=count(0, 360).__next__))

    def request(method, params, **kwargs):
        if method == "turn/interrupt":
            interrupts.append(params)
            return {}
        assert method == "turn/start"
        assert params["effort"] == "persistent" and "reasoning" not in params
        client._attempts["thread"].turn_id = "turn"
        sleep = {"id": "pause", "type": "sleep", "durationMs": 600000}
        client._dispatch_notification("item/started", {**correlation, "item": sleep})
        client._dispatch_notification("item/completed", {**correlation, "turnId": "stale", "item": sleep})
        if cancel:
            client.cancel_turn(thread_id="thread", turn_id="turn")
        else:
            client._dispatch_notification("item/completed", {**correlation, "item": sleep})
            client._dispatch_notification("item/agentMessage/delta", {**correlation, "delta": "Done."})
        client._dispatch_notification("turn/completed", {
            "threadId": "thread",
            "turn": {"id": "turn", "status": "interrupted" if cancel else "completed"},
        })
        return {"turn": {"id": "turn"}}

    monkeypatch.setattr(client, "_request", request)
    kwargs = reasoning.build_reasoning_kwargs(ACCOUNT, MODEL, {"default": "persistent"})
    if cancel:
        with pytest.raises(server.AppServerError, match="cancelled"):
            client.run_turn(thread_id="thread", model=MODEL, text="Wait.", **kwargs)
        assert interrupts == [correlation]
    else:
        result = client.run_turn(thread_id="thread", model=MODEL, text="Wait.", **kwargs)
        assert result.text == "Done."
        assert not interrupts
    assert not client._attempts


@pytest.mark.parametrize("persistent,duration", [(False, 50), (True, -1), (True, True)])
def test_unexpected_or_malformed_sleep_remains_rejected(monkeypatch, tmp_path, persistent, duration):
    client = server.AppServerClient(base_dir=tmp_path)
    attempt = server._TurnAttempt("thread", turn_id="turn", persistent_reasoning=persistent)
    client._attempts["thread"] = attempt
    monkeypatch.setattr(client, "_send_request_no_wait", lambda *args: None)
    client._dispatch_notification("item/started", {
        "threadId": "thread", "turnId": "turn",
        "item": {"id": "pause", "type": "sleep", "durationMs": duration},
    })
    assert attempt.unsafe_category == "native_item:sleep"
