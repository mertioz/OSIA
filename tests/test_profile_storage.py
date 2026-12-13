"""Verify local profile integrity with synthetic files only."""

import asyncio
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from osia import config
from osia.integrations import google_oauth
from osia.mcp_client.oauth import OsiaTokenStorage


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    for attr, name in (
        ("SETTINGS_FILE", "settings.json"), ("API_KEYS_FILE", "api_keys.json"),
        ("OAUTH_TOKENS_FILE", "oauth_tokens.json"), ("MOBILE_TOKEN_FILE", "mobile_token.txt"),
    ):
        monkeypatch.setattr(config, attr, str(tmp_path / name))
    return tmp_path


@pytest.mark.parametrize("data", [
    b'{"sentinel":', b'{"sentinel":"\xff"}', b'["sentinel"]', b"", b"null",
])
@pytest.mark.parametrize("name,write", [
    ("SETTINGS_FILE", lambda: config.set_setting("language", "es")),
    ("SETTINGS_FILE", lambda: config.save_settings({"language": "es"})),
    ("API_KEYS_FILE", lambda: config.set_api_key("fixture", "value")),
    ("API_KEYS_FILE", lambda: config.set_mcp_token("fixture", "value")),
    ("OAUTH_TOKENS_FILE", lambda: config.set_mcp_oauth("fixture", {"expires_at": 1})),
    ("OAUTH_TOKENS_FILE", lambda: config.set_oauth_client("fixture", {"client_id": "id"})),
])
def test_unreadable_profile_is_not_replaced_by_a_defaults_based_write(
    profile, name, write, data, capsys,
):
    path = Path(getattr(config, name))
    path.write_bytes(data)
    assert config.get_setting("language") == config.DEFAULT_SETTINGS["language"]
    assert config.load_api_keys() == {}
    assert config.get_mcp_oauth("fixture") == {}
    with pytest.raises(config.ProfileReadError) as error:
        write()
    assert path.read_bytes() == data
    assert "sentinel" not in str(error.value)
    assert "sentinel" not in str(capsys.readouterr())
    assert not list(profile.glob("*.tmp"))
    path.write_text('{"other":"preserve"}', encoding="utf-8-sig")
    write()
    saved = json.loads(path.read_text())
    if saved != {"language": "es"}:  # an explicit whole-settings replacement
        assert saved["other"] == "preserve"


@pytest.mark.parametrize("failure", ["replace", "fsync"])
def test_failed_writes_keep_original_bytes_and_do_not_signal_success(
    profile, monkeypatch, failure,
):
    config.set_api_key("fixture", "old")
    config.set_mcp_oauth("fixture", {"expires_at": 1})
    config.set_setting("language", "es")
    stores = {p: p.read_bytes() for p in profile.glob("*.json")}
    changes = []
    unsubscribe_key = config.add_api_key_change_listener(changes.append)
    unsubscribe_setting = config.add_setting_change_listener(changes.append)

    def fail(*args):
        raise OSError("synthetic write failure")

    try:
        with monkeypatch.context() as fault:
            fault.setattr(config.os, failure, fail)
            with pytest.raises(OSError):
                config.set_api_key("fixture", "new")
            with pytest.raises(OSError):
                config.set_mcp_oauth("fixture", {"expires_at": 2})
            with pytest.raises(OSError):
                config.set_setting("language", "de")
        assert changes == []
        assert all(path.read_bytes() == before for path, before in stores.items())
        assert not list(profile.glob("*.tmp"))
        config.set_api_key("fixture", "new")
        assert changes == ["fixture"]
        if os.name != "nt":
            assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in stores)
    finally:
        unsubscribe_key()
        unsubscribe_setting()


def test_cached_reads_copy_only_the_requested_setting_and_observe_external_writes(profile, monkeypatch):
    config.save_settings({
        "language": "fr",
        "cron_jobs": [{"task": "one"}],
        "reasoning": {"providers": {"Google": "High"}},
    })
    initial = config.load_settings()
    initial["cron_jobs"][0]["task"] = "changed"
    selected = config.get_setting("cron_jobs")
    assert selected[0]["task"] == "one"
    selected.clear()
    assert config.load_settings()["cron_jobs"] == [{"task": "one"}]
    assert config.get_setting("reasoning")["providers"] == {"google": "high"}
    untouched = object()
    assert config.get_setting("missing", untouched) is untouched
    actual_copy = config.copy.deepcopy

    def observe(value, *args, **kwargs):
        if isinstance(value, dict) and "cron_jobs" in value:
            pytest.fail("one scalar setting copied unrelated job history")
        return actual_copy(value, *args, **kwargs)

    with monkeypatch.context() as fast:
        fast.setattr(config.copy, "deepcopy", observe)
        assert config.get_setting("language") == "fr"
    changed = profile / "replacement.json"
    changed.write_text('{"language":"de"}', encoding="utf-8")
    os.replace(changed, config.SETTINGS_FILE)
    assert config.get_setting("language") == "de"
    assert config.get_setting("cron_jobs") == []


def test_pairing_first_run_and_legacy_upgrade_are_atomic(profile, monkeypatch):
    path = Path(config.MOBILE_TOKEN_FILE)
    path.write_bytes(b"\xff")
    with pytest.raises(config.ProfileReadError):
        config.ensure_mobile_token()
    assert path.read_bytes() == b"\xff"
    path.write_text("a" * 16)
    assert config.ensure_mobile_token() == "a" * 16
    monkeypatch.setattr(config.secrets, "token_hex", lambda _: "b" * 20)
    assert config.ensure_mobile_token(upgrade_legacy=True) == "b" * 20
    monkeypatch.setattr(config.secrets, "token_hex", lambda _: pytest.fail("duplicate creation"))
    assert config.ensure_mobile_token(upgrade_legacy=True) == path.read_text()


def test_desktop_and_server_updates_preserve_other_entries(profile):
    script = """
import sys
from pathlib import Path
from osia import config
root = Path(sys.argv[1])
config.CONFIG_DIR = str(root)
config.SETTINGS_FILE = str(root / "settings.json")
config.API_KEYS_FILE = str(root / "api_keys.json")
config.OAUTH_TOKENS_FILE = str(root / "oauth_tokens.json")
config.MOBILE_TOKEN_FILE = str(root / "mobile_token.txt")
print("ready", flush=True)
config.set_mcp_token("other", "second")
with config.edit_oauth_entry("same") as blob:
    blob["expires_at"] = 42
print(config.ensure_mobile_token() == sys.argv[2], flush=True)
"""
    proc = None
    try:
        with config.settings_transaction():
            proc = subprocess.Popen(
                [sys.executable, "-B", "-c", script, str(profile), "c" * 20],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            assert proc.stdout.readline().strip() == "ready"
            with pytest.raises(subprocess.TimeoutExpired):
                proc.wait(timeout=0.25)
            config.set_api_key("fixture", "first")
            config.set_oauth_client("same", {"client_id": "kept"})
            Path(config.MOBILE_TOKEN_FILE).write_text("c" * 20)
        stdout, stderr = proc.communicate(timeout=15)
        assert proc.returncode == 0, stderr
        assert stdout.strip() == "True"
    finally:
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait()
    assert config.load_api_keys() == {"fixture": "first", "mcp:other": "second"}
    assert config.get_mcp_oauth("same") == {"client": {"client_id": "kept"}, "expires_at": 42}
    assert not Path(config.SETTINGS_FILE).exists()


def test_independent_oauth_fields_survive_simultaneous_updates(profile):
    storage = OsiaTokenStorage("same")
    config.set_mcp_oauth("same", {"static_client": {"client_id": "preserved"}})

    async def write():
        await asyncio.gather(
            storage.set_tokens(SimpleNamespace(model_dump=lambda **_: {"expires_in": 60})),
            storage.set_client_info(SimpleNamespace(model_dump=lambda **_: {"client_id": "new"})),
        )

    asyncio.run(write())
    blob = config.get_mcp_oauth("same")
    assert blob["token"]["expires_in"] == 60 and blob["expires_at"] > 60
    assert blob["client"]["client_id"] == "new"
    assert blob["static_client"]["client_id"] == "preserved"
    google_oauth._store_token("same", {"scope": "fixture"})
    after = config.get_mcp_oauth("same")
    assert "expires_at" not in after
    assert after["client"] == blob["client"] and after["static_client"] == blob["static_client"]
    with pytest.raises(RuntimeError):
        with config.edit_oauth_entry("same") as pending:
            pending.clear()
            raise RuntimeError("cancel the transaction")
    assert config.get_mcp_oauth("same") == after


def test_provider_card_keeps_masked_draft_and_reports_storage_failure(profile):
    from PySide6.QtWidgets import QApplication, QLineEdit
    from osia.gui.main_popup import _ProviderCard

    app = QApplication.instance() or QApplication([])
    path = Path(config.API_KEYS_FILE)
    path.write_bytes(b'{"private":')
    card = _ProviderCard("openai")
    successes = []
    card.saved.connect(successes.append)
    try:
        card._key_input.setText("test-only")
        card._on_save()
        assert not card._storage_error.isHidden()
        assert not successes
        assert card.current_key() == "test-only"
        assert card._key_input.echoMode() == QLineEdit.EchoMode.Password
        assert "test-only" not in card._storage_error.text()
        path.write_text("{}")
        card._on_save()
        assert successes == ["openai"]
        assert card._storage_error.isHidden()
    finally:
        card.deleteLater()
        app.processEvents()


def test_fallback_dialog_never_clobbers_a_newer_chain_or_copies_an_unchanged_primary(profile):
    from PySide6.QtWidgets import QApplication, QWidget
    from osia.gui.main_popup import _ApiKeyFallbackDialog

    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    config.set_api_key("provider", "primary")
    editor = _ApiKeyFallbackDialog(parent, "provider", "Provider", [])
    try:
        assert editor._keys == ["primary"]
        assert editor._persist()
        assert config.get_setting("api_key_fallbacks") == {}
        assert config.update_api_fallback_slot("provider", -1, "other")
        editor._keys.append("secondary")
        assert not editor._persist()
        assert not editor._save_error.isHidden()
        assert config.get_setting("api_key_fallbacks") == {"provider": ["other"]}
    finally:
        editor.deleteLater()
        parent.deleteLater()
        app.processEvents()


def test_fallback_slot_updates_are_ordered_and_reject_missing_slots(profile):
    for value in ("first", "second"):
        assert config.update_api_fallback_slot("one", -1, value)
    assert config.update_api_fallback_slot("two", -1, "third")
    before = Path(config.SETTINGS_FILE).read_bytes()
    for index, value in ((-1, None), (True, "value"), (2, "value"), (0, " ")):
        assert not config.update_api_fallback_slot("one", index, value)
    assert Path(config.SETTINGS_FILE).read_bytes() == before
    assert config.update_api_fallback_slot("one", 1, "updated")
    assert config.update_api_fallback_slot("one", 0, None)
    assert config.get_setting("api_key_fallbacks") == {"one": ["updated"], "two": ["third"]}
    assert config.update_api_fallback_slot("one", 0, None)
    assert config.get_setting("api_key_fallbacks") == {"two": ["third"]}


def test_missing_key_fields_do_not_delete_a_valid_key_or_close_the_socket(profile, monkeypatch):
    from osia.durable_transport import DurableTransportStore
    from osia.server import server
    from tools.test_attachment_server_transaction import _FakeWebSocket, _idle_heartbeat

    calls = []
    monkeypatch.setattr(server, "MOBILE_TOKEN", "test-only")
    monkeypatch.setattr(server, "_WS_CLIENTS", set())
    monkeypatch.setattr(server, "_DURABLE_TRANSPORT", DurableTransportStore(profile / "transport"))
    monkeypatch.setattr(server, "_pending_cron_notifications", lambda: [])
    monkeypatch.setattr(server, "_active_conversation_busy_ids", lambda: [])
    monkeypatch.setattr(server, "_heartbeat_push_loop", _idle_heartbeat)
    monkeypatch.setattr(server.conversations, "conversation_snapshot",
                        lambda: {"type": "conversations", "items": []})
    monkeypatch.setattr(config, "set_api_key", lambda *args: calls.append(args))
    monkeypatch.setattr(server, "_build_config_snapshot", lambda: {"ui_theme": "osia"})
    socket = _FakeWebSocket([
        {"type": "auth", "token": "test-only"},
        {"type": "set_api_key", "provider": "openai"},
        {"type": "set_api_key", "provider": "openai", "key": {}},
        {"type": "delete_api_key", "provider": ["openai"]},
        {"type": "set_api_fallback_key", "provider": "openai", "index": 0},
        {"type": "get_config"},
    ])
    asyncio.run(server.websocket_endpoint(socket))
    assert not calls
    assert sum(f.get("status") == "error" for f in socket.sent) == 4
    assert any(f.get("config") == {"ui_theme": "osia"} for f in socket.sent)
