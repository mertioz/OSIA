"""Cloud discovery must not infer access, issue completions or switch models."""
import asyncio
import json
import threading
from types import SimpleNamespace as NS

import pytest
import requests

from osia import chat_status, mobile_model_catalogue as mobile, models, reasoning
from osia import openai_model_discovery as public
from osia.conversation_context import resolve_context_limit


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(models, "_DISCOVERY", {})
    monkeypatch.setattr(models, "_DISCOVERY_INVALIDATED", set())
    monkeypatch.setattr(models, "_LAST_DISCOVERY_START", None)
    monkeypatch.setattr("osia.utils.key_chain.iter_keys", lambda _: [])
    monkeypatch.setattr(models, "cached_local_models", lambda: [])
    monkeypatch.setattr(mobile, "resolve_reasoning_option_id", lambda *_: "auto")
    public._public_page.cache_clear()
    yield
    public._public_page.cache_clear()


def api(*rows):
    return NS(status_code=200, json=lambda: {"data": list(rows)})


def document(content, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = content.encode()
    response._content_consumed = True
    return response


INDEX = """## Flagship models
- [Example](/api/docs/models/example-future.md): Chat
- [Other](/api/docs/models/not-in-account.md): Chat
- [Invalid](https://other.invalid/api/docs/models/foreign.md)
- [Invalid](/api/docs/models/../unsafe.md)
## Image
- [Image](/api/docs/models/example-image.md)
"""
CARD = """# Example Future

Model ID: `example-future`

## Model details
- Input modalities: text, image
- Output modalities: text
- 256,000 context window

## Endpoints
| Responses | `v1/responses` | Supported |

## Supported features
- streaming
- function_calling

## Unsupported features
- fine_tuning
"""


def test_new_public_model_enters_and_leaves_both_pickers(monkeypatch):
    entries = [
        {"id": mid, "object": "model", "created": stamp}
        for stamp, mid in enumerate(("gpt-4.1", "example-future", "example-image", "foreign", "ft:org:private"))
    ]
    lookups = []

    def get(url, **kwargs):
        if url == models.PROVIDERS["openai"]["models_endpoint"]:
            assert kwargs["headers"]["Authorization"] == "Bearer fixture"
            return api(*entries)
        assert kwargs["headers"] == {"Accept": "text/markdown"}
        assert kwargs["allow_redirects"] is False
        lookups.append(url)
        assert url in {public._ROOT + "all.md", public._ROOT + "example-future.md"}
        return document(INDEX if url.endswith("/all.md") else CARD)

    monkeypatch.setattr(models.requests, "get", get)
    for _ in range(2):
        found = models.discover_all_remote_models({"openai": "fixture"})
        assert [m["id"] for m in found] == ["example-future", "gpt-4.1"]
    assert len(lookups) == 2
    assert resolve_context_limit("openai", "example-future") == 256000
    meta = models.model_metadata("openai", "example-future")
    assert meta["api_protocol"] == "responses" and not meta["request_reasoning_summary"]
    assert not reasoning.get_reasoning_options("openai", "example-future")
    rows = mobile.build_model_inventory(models.get_all_models_cached(), {"openai"})
    phone = mobile._mobile_model(rows[0])
    assert phone["id"] == "example-future" and phone["displayName"] == "Example Future"
    assert phone["selectable"] and phone["vision"] and phone["capabilities"]["tool_calls"]
    assert "fixture" not in json.dumps(phone)
    entries.clear()
    assert models.discover_all_remote_models({"openai": "fixture"}) == []
    assert not mobile.build_model_inventory(models.get_all_models_cached(), {"openai"})
    assert len(lookups) == 2


@pytest.mark.parametrize("old,new", [
    ("example-future", "some-other-id"),
    ("text, image", "image"),
    ("Output modalities: text", "Output modalities: audio"),
    ("| Supported |", "| Not supported |"),
    ("- function_calling", "- something_else"),
    ("## Supported features", "## Unsupported features"),
])
def test_unproven_contracts_are_excluded(old, new):
    assert public._contract("example-future", CARD.replace(old, new)) is None


def test_compact_card_only_advertises_the_documented_capabilities():
    card = """- Model ID: another
- Input modalities: text
- Output modalities: text
- Context window: 200,000 tokens
- Supported endpoints: responses
- Supported features: function_calling
"""
    result = public._contract("another", card)
    assert result["api_protocol"] == "responses"
    assert not result["streaming"] and not result["vision"]
    assert result["context_window"] == 200000


@pytest.mark.parametrize("fault", ["timeout", "redirect", "oversized", "invalid"])
def test_failed_public_docs_never_remove_known_entries_or_add_guesses(monkeypatch, fault):
    def get(url, **kwargs):
        if url.endswith("/v1/models"):
            return api({"id": "gpt-6.2-sol"}, {"id": "example-future", "object": "model"})
        if url.endswith("/all.md"):
            return document(INDEX)
        if fault == "timeout":
            raise requests.Timeout()
        if fault == "oversized":
            return document(CARD + "a" * public._MAX_BYTES)
        return document(CARD, 302) if fault == "redirect" else document("invalid")
    monkeypatch.setattr(models.requests, "get", get)
    assert [m["id"] for m in models.fetch_remote_models("openai", "fixture")] == ["gpt-6.2-sol"]


@pytest.mark.parametrize("mid,price", [
    ("gpt-6.3-astra", 8), ("gpt-6.2-astra", 8), ("gpt-6.2-sol", 2),
])
def test_recent_openai_contracts_are_api_only_and_preserve_efforts(mid, price):
    fallback = next(m for m in models.get_all_models_cached() if m["id"] == mid)
    assert not fallback["available"]
    assert not mobile.build_model_inventory([fallback], {"chatgpt_account"})
    found = models._discovered_model("openai", {"id": mid})
    assert found["vision"] and found["api_protocol"] == "responses"
    assert resolve_context_limit("openai", mid) == 1_050_000
    phone = mobile._mobile_model(mobile.build_model_inventory([found], {"openai"})[0])
    assert [item["id"] for item in phone["reasoning"]["options"]] == [
        "auto", "low", "medium", "high", "xhigh", "max",
        *(["persistent"] if mid == "gpt-6.3-astra" else []),
    ]
    assert reasoning.build_reasoning_kwargs("openai", mid, {"default": "max"}) == {"reasoning_effort": "max"}
    assert chat_status.model_pricing("openai", mid)["input_per_million"] == price
    assert not models._discovered_model("openai", {"id": mid, "shutdown_date": "2022-01-01"})


def test_all_configured_providers_refresh_concurrently_and_keep_order(monkeypatch):
    barrier = threading.Barrier(2, timeout=5)

    def fetch(provider, key, timeout):
        assert key == provider
        if provider in ("openai", "groq"):
            barrier.wait()
        if provider == "google":
            raise models.ModelDiscoveryError(401)
        return [{"provider": provider, "id": provider + "-fixture"}]

    monkeypatch.setattr(models, "_fetch_remote_models", fetch)
    found = models.discover_all_remote_models({p: p for p in ("groq", "google", "openai")})
    assert [m["provider"] for m in found] == ["openai", "groq"]
    assert models.discovery_status()["google"]["status"] == "error"
    assert not models.remote_refresh_due()
    models.invalidate_remote_models("groq")
    assert models.remote_refresh_due()


def test_superseded_catalogue_cannot_overwrite_a_newer_result(monkeypatch):
    started, release = threading.Event(), threading.Event()

    def fetch(provider, key, timeout):
        if key == "old":
            started.set()
            assert release.wait(5)
        return [{"provider": provider, "id": key}]

    monkeypatch.setattr(models, "_fetch_remote_models", fetch)
    stale = []
    first = models.discover_models_async(stale.extend, {"openai": "old"})
    try:
        assert started.wait(5)
        assert models.discover_all_remote_models({"openai": "new"})[0]["id"] == "new"
    finally:
        release.set()
        first.join(5)
    assert not first.is_alive() and not stale
    assert models.model_metadata("openai", "new")
    assert not models.model_metadata("openai", "old")


def test_mobile_waiters_receive_only_the_new_configuration(monkeypatch):
    callbacks, seen = [], []
    monkeypatch.setattr(mobile, "discover_models_async", callbacks.append)
    monkeypatch.setattr(mobile, "_remote_refreshing", False)
    monkeypatch.setattr(mobile, "_remote_callbacks", [])
    monkeypatch.setattr(mobile, "_remote_models", [])
    mobile.request_remote_refresh(lambda: seen.append(mobile.cached_remote_models()))
    models.invalidate_remote_models("openai")
    mobile.request_remote_refresh(lambda: seen.append(mobile.cached_remote_models()))
    assert len(callbacks) == 1
    callbacks.pop()([{"id": "stale"}])
    assert not seen and len(callbacks) == 1
    callbacks.pop()([{"id": "fresh"}])
    assert seen == [[{"id": "fresh"}], [{"id": "fresh"}]]


def test_desktop_key_change_invalidates_the_server_before_mobile_broadcast(monkeypatch):
    from osia.server import server

    async def run():
        published = asyncio.Event()
        callbacks = []

        async def broadcast(*, refresh_account):
            assert refresh_account is False
            published.set()

        monkeypatch.setattr(server, "_WS_CLIENTS", {object()})
        monkeypatch.setattr(server, "_broadcast_mobile_catalogue", broadcast)
        monkeypatch.setattr(mobile, "request_remote_refresh", callbacks.append)
        models._DISCOVERY["openai"] = {"models": [{"id": "old"}]}
        await server.internal_mobile_catalogue_changed(NS(client=NS(host="127.0.0.1")))
        assert not models.model_metadata("openai", "old")
        assert not published.is_set()
        await asyncio.to_thread(callbacks.pop())
        await asyncio.wait_for(published.wait(), timeout=2)

    asyncio.run(run())
