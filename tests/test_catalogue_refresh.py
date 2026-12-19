"""Provider discovery and PC-owned catalogue projection operate without inference."""
import json
import threading
from unittest.mock import patch

import pytest

from osia import models, reasoning
from osia import mobile_model_catalogue as mobile
from osia.local_model_discovery import _lmstudio_metadata, _ollama_metadata
from osia.server.server import _model_catalogue_frame


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(models, "_DISCOVERY", {})
    monkeypatch.setattr(models, "_DISCOVERY_INVALIDATED", set())
    monkeypatch.setattr(models, "_DISCOVERY_WORKERS", {})
    monkeypatch.setattr(models, "_LAST_DISCOVERY_START", None)
    monkeypatch.setattr(models, "_LOCAL_CACHE", [])
    monkeypatch.setattr("osia.utils.key_chain.iter_keys", lambda _: [])
    monkeypatch.setattr(mobile, "account_snapshot", lambda **_: {})
    monkeypatch.setattr(mobile, "load_api_keys", lambda: {})
    monkeypatch.setattr(mobile, "configured_api_providers", lambda _: {"openai"})
    monkeypatch.setattr(mobile, "load_settings", lambda: {})


def test_transient_discovery_keeps_last_listing_until_recovery_or_denial(monkeypatch):
    listed = {"provider": "openai", "id": "future-id", "source": "provider_discovery",
              "inputModalities": ["text"], "available": True}
    answers = iter([[listed], models.ModelDiscoveryError(503), [listed], models.ModelDiscoveryError(401)])

    def fetch(*_):
        value = next(answers)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(models, "_fetch_remote_models", fetch)
    def refresh():
        models.discover_all_remote_models({"openai": "fixture"})
        return mobile.build_catalogue(cached_only=True)["models"]

    first, = refresh()
    assert first["selectable"]
    first["inputModalities"].append("image")
    stale, = refresh()
    assert not stale["selectable"] and stale["availability"] == "stale"
    assert stale["inputModalities"] == ["text"]
    assert models.model_metadata("openai", "future-id")["available"] is False
    recovered, = refresh()
    assert recovered["selectable"]
    assert not refresh()
    assert models.model_metadata("openai", "future-id") is None


def test_overlapping_refreshes_share_work_and_reset_on_key_change(monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls, delivered = [], []
    def fetch(*_):
        calls.append(True)
        started.set()
        assert release.wait(5)
        return [{"provider": "openai", "id": "fixture", "capabilities": {"tools": True}}]

    monkeypatch.setattr("osia.utils.key_chain.iter_keys", lambda p: ["fixture"] if p == "openai" else [])
    monkeypatch.setattr(models, "_fetch_remote_models", fetch)
    worker = models.discover_models_async(delivered.append)
    try:
        assert started.wait(3)
        assert models.discover_models_async(delivered.append) is worker
    finally:
        release.set()
        worker.join(timeout=5)
    assert len(calls) == 1 and len(delivered) == 2
    delivered[0][0]["capabilities"].clear()
    assert delivered[1][0]["capabilities"]["tools"]
    notified = []
    mobile.request_remote_refresh(lambda: notified.append(True))
    assert notified == [True] and len(calls) == 1
    models.invalidate_remote_models("openai")
    assert models.remote_refresh_due() and not models.model_metadata("openai", "fixture")


def test_catalogue_projection_never_rewrites_or_reprobes_preferences(monkeypatch):
    # A missing capability in one snapshot cannot invalidate a saved preference.
    settings = {"selected_model": "not-listed", "selected_model_provider": "openai",
                "reasoning": {"models": {"gpt-6.3-astra": "persistent", "not-listed": "max"}}}
    rows = [{"provider": "openai", "id": f"future-{i}"} for i in range(500)]
    rows.append({"provider": "openai", "id": "gpt-6.3-astra"})
    monkeypatch.setattr(mobile, "get_all_models_cached", lambda **_: rows)
    def forbidden(*args, **kwargs):
        pytest.fail("catalogue lookup went outside its snapshot")
    monkeypatch.setattr(reasoning, "get_reasoning_settings", forbidden)
    monkeypatch.setattr(reasoning, "set_reasoning_settings", forbidden)
    monkeypatch.setattr(models, "model_metadata", forbidden)
    with patch.object(mobile, "load_settings", return_value=settings) as read:
        result = mobile.build_catalogue(cached_only=True)
    assert read.call_count == 1 and result["current"] == "not-listed"
    assert result["models"][-1]["reasoning"]["selected"] == "persistent"
    old = _model_catalogue_frame(result)
    compact = _model_catalogue_frame(result, catalogue_only=True, refreshing=True)
    assert old["catalogue"]["providers"] == compact["catalogue"]["providers"]
    assert compact["catalogue"]["refreshing"] and "models" not in compact
    assert len(json.dumps(compact)) < 0.55 * len(json.dumps(old))


def test_unreported_capabilities_and_training_limits_do_not_become_runtime_facts():
    for row in (
        _lmstudio_metadata({"max_context_length": 131072}),
        _ollama_metadata({"model_info": {"general.architecture": "sample", "sample.context_length": 131072}}),
    ):
        assert row["max_context_length"] == 131072
        assert "context_window" not in row
    row = models._discovered_model("groq", {"id": "future"})
    assert "streaming" not in row and "tool_calls" not in row
    row = models._discovered_model("anthropic", {
        "id": "claude-fixture", "lifecycle": "deprecated",
        "capabilities": {"tool_use": {"supported": True}, "thinking": True},
    })
    entry = mobile.build_model_inventory([row], {"anthropic"})[0]
    phone = mobile._mobile_model(entry)
    assert phone["lifecycle"] == "deprecated" and phone["capabilities"]["tool_calls"] is True
    assert not models._discovered_model("anthropic", {**row, "lifecycle": "retired"})
    assert not models._discovered_model("google", {"name": "models/chat", "supportedGenerationMethods": 3})


def test_local_probe_is_shared_by_turn_and_background_reader(monkeypatch):
    started, release = threading.Event(), threading.Event()
    rows = [{"id": "actual", "provider": "lmstudio", "available": True}]
    monkeypatch.setattr(models, "_LOCAL_CACHE", None)
    monkeypatch.setattr(models, "_LOCAL_CACHE_AT", 0)
    monkeypatch.setattr(models, "_LOCAL_REFRESH_IN_FLIGHT", False)
    monkeypatch.setattr(models, "_LOCAL_REFRESH_CALLBACKS", [])
    monkeypatch.setattr(models, "_LOCAL_REFRESH_PENDING", False)
    def discover():
        started.set()
        assert release.wait(5)
        return rows
    with patch.object(models, "_query_local_models", side_effect=discover) as probe:
        background = models.refresh_local_models_async()
        assert started.wait(3)
        delivered = []
        reader = threading.Thread(target=lambda: delivered.extend(models.get_local_models()))
        reader.start()
        release.set()
        reader.join(timeout=5)
        background.join(timeout=5)
    assert delivered == rows and probe.call_count == 1
    delivered[0].clear()
    assert models.cached_local_models() == rows


def test_account_catalogue_pages_and_capacity_are_projected_once(tmp_path, monkeypatch):
    from osia.chatgpt_account.app_server_client import AppServerClient, AppServerError

    client = AppServerClient(base_dir=tmp_path)
    client.home_dir.mkdir(parents=True, exist_ok=True)
    (client.home_dir / "models_cache.json").write_text(json.dumps({"models": [
        {"slug": "one", "context_window": 32000, "effective_context_window_percent": 90},
    ]}), encoding="utf-8")
    page = {"data": [{"id": "one", "inputModalities": ["text", "image"],
                      "supportedReasoningEfforts": [{"reasoningEffort": "high"}]}], "nextCursor": "again"}
    with patch.object(client, "_request", side_effect=[page, page]) as request:
        with pytest.raises(AppServerError, match="pagination"):
            client.list_models()
        assert request.call_count == 2

    final = {"data": [{"id": "one"}, {"id": "two"}, {"id": "hidden", "hidden": True}]}
    with (patch.object(client, "_request", side_effect=[page, final]),
          patch.object(client, "_model_context_capacities", wraps=client._model_context_capacities) as read):
        rows = client.list_models()
    assert read.call_count == 1
    assert [row["id"] for row in rows] == ["one", "two"]
    assert rows[0]["context_window"] == 28800
    assert "context_window" not in rows[1]
    monkeypatch.setattr(reasoning, "_account_capability", lambda _: pytest.fail("second catalogue read"))
    projected = [mobile._safe_model(row, "chatgpt_account", reasoning={}) for row in rows]
    entries = mobile.build_model_inventory([], set(), {"connected": True, "available": True, "models": projected})
    assert entries[0]["capabilities"]["context_window"] == 28800
    assert [option["id"] for option in entries[0]["reasoning_options"]] == ["auto", "high"]
    assert not entries[1]["reasoning_options"]


def test_local_reasoning_uses_only_exact_reported_levels_and_separate_settings():
    from osia.local_model_discovery import _compatible_metadata

    ollama = _ollama_metadata({"thinking": {"values": [False, True], "default": True}})
    assert not _ollama_metadata({"thinking": {"values": [False]}}).get("supportedReasoningEfforts")
    llama = _compatible_metadata({"id": "same"}, {
        "model_alias": "same",
        "chat_template_caps": {
            "supports_reasoning_effort": True, "reasoning_effort_levels": ["low", "high", "max", "high"],
            "reasoning_effort_rejected": ["max"],
        },
    })
    models._LOCAL_CACHE.extend([
        {"id": "same", "provider": "ollama", "runtime": "ollama", **ollama},
        {"id": "same", "provider": "lmstudio", **llama},
    ])
    levels = {"models": {"same": "max", "ollama:same": "off", "lmstudio:same": "high"}}
    assert reasoning.build_reasoning_kwargs("ollama", "same", levels) == {"reasoning_effort": "none"}
    assert reasoning.build_reasoning_kwargs("ollama", "same", {"default": "on"}) == {"reasoning_effort": "medium"}
    assert reasoning.build_reasoning_kwargs("lmstudio", "same", levels) == {"reasoning_effort": "high"}
    assert not reasoning.build_reasoning_kwargs("lmstudio", "same", {"default": "max"})
    assert not reasoning.build_reasoning_kwargs("ollama", "unknown", levels)
    entries = mobile.build_model_inventory(models._LOCAL_CACHE, set())
    projected = [mobile._mobile_model(entry, levels) for entry in entries]
    assert [row["reasoning"]["selected"] for row in projected] == ["off", "high"]
    assert [o["id"] for o in projected[1]["reasoning"]["options"]] == ["auto", "low", "high"]


@pytest.mark.parametrize(("status", "available", "attempts"), [(401, True, 2), (429, True, 2), (404, False, 1)])
def test_lmstudio_discovery_rotates_on_technical_failures_only(monkeypatch, tmp_path, status, available, attempts):
    from types import SimpleNamespace
    from osia import local_model_discovery as discovery

    monkeypatch.setenv("LMSTUDIO_HOME", str(tmp_path))
    monkeypatch.setattr(models, "endpoint_for_provider", lambda _: "http://127.0.0.1:19090/v1")
    monkeypatch.setattr("osia.utils.key_chain.iter_keys", lambda _: ["first", "second"])
    seen = []
    def fetch(session, url, *, headers, allow_redirects, **_):
        assert not session.trust_env and not allow_redirects
        if url.endswith("/api/v1/models"):
            return SimpleNamespace(status_code=404)
        seen.append(headers["Authorization"])
        return SimpleNamespace(status_code=status if len(seen) == 1 else 200,
                               json=lambda: {"data": [{"id": "test"}]})

    monkeypatch.setattr(discovery.requests.Session, "get", fetch)
    result = models._query_lmstudio_models()
    assert bool(result) is available
    assert seen == ["Bearer first", "Bearer second"][:attempts]
