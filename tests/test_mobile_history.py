"""Local Mobile connection history, tested without production accounts or devices."""

import asyncio
import json
import os
from types import SimpleNamespace

import pytest

from osia import mobile_history as history

PROFILE = {"platform": "android", "model": "Pixel 9a", "id": "b" * 64}


@pytest.fixture
def journal(tmp_path):
    token = tmp_path / "pairing"
    token.write_text("test-only-token")
    return history.ConnectionHistory(tmp_path / "history.json", token)


def rows(journal):
    return history.snapshot(journal.path, journal.token_path)


def test_current_and_past_devices_survive_handover_restart_and_revocation(journal, monkeypatch):
    assert not rows(journal)
    journal.connected("a", "temporary-one", PROFILE, "lan", 100)
    journal.connected("a", "temporary-one", PROFILE, "lan", 105)
    journal.connected("b", "temporary-two", PROFILE, "webrtc", 120)
    journal.disconnected("a")
    assert rows(journal) == [{
        "model": "Pixel 9a", "platform": "android", "first": 100,
        "last": 120, "sessions": [(120, "webrtc")],
    }]
    journal.connected("c", "temporary-three", dict(PROFILE, id="a" * 64), "lan", 140)
    assert len(rows(journal)) == 2  # Same display model, different installations.
    journal.disconnected("b")
    assert rows(journal)[0]["sessions"] == [(140, "lan")]
    assert not rows(journal)[1]["sessions"]
    with monkeypatch.context() as m:
        m.setattr("osia.turn_terminality.live_process_identity", lambda pid: (True, "recycled"))
        assert not any(row["sessions"] for row in rows(journal))
    os.utime(journal.token_path, (1000, 1000))
    assert not any(row["sessions"] for row in rows(journal))
    replacement = history.ConnectionHistory(journal.path, journal.token_path)
    replacement.connected("new", "after-repair", PROFILE, "relay", 200)
    journal.disconnected("c")  # Do not let a retiring server overwrite its successor.
    assert len(rows(replacement)) == 2
    assert rows(replacement)[0]["first"] == 100
    assert rows(replacement)[0]["sessions"] == [(200, "relay")]
    replacement.disconnected("new")
    assert not any(r["sessions"] for r in rows(replacement))


def test_untrusted_display_data_and_legacy_connections(journal):
    secret = "11223344556677889900"
    for value in (secret, "10.1.2.3", "<img src=x>", "name\naddress", "me@example.org"):
        journal.connected("socket", "old-device", dict(PROFILE, model=value), "lan", 100)
        journal.disconnected("socket")
        assert not rows(journal)[0]["model"]
        assert value not in journal.path.read_text()
    journal.connected(1, "", None, "", 130)
    journal.connected(2, "", None, "", 140)
    assert len(rows(journal)) == 3
    assert rows(journal)[0]["platform"] == rows(journal)[0]["model"] == ""
    assert rows(journal)[0]["sessions"] == [(140, "")]
    journal.disconnected(1)
    journal.disconnected(2)
    journal.connected(3, "old-device", None, "", 150)
    journal.disconnected(3)
    journal.connected(4, "old-device", None, "", 160)
    assert rows(journal)[0]["first"] == 150
    assert len(rows(journal)) == 4
    raw = journal.path.read_text()
    assert all(value not in raw for value in ("old-device", PROFILE["id"], "test-only-token"))


@pytest.mark.parametrize("transport", ["lan", "webrtc", "relay", ""])
def test_endpoint_only_records_authenticated_application_sessions(
    journal, monkeypatch, tmp_path, transport, capsys,
):
    from fastapi import WebSocketDisconnect
    from osia.server import server
    from tools.mobile_test_state import isolated_mobile_server_state
    from tools.test_attachment_server_transaction import _FakeWebSocket, _idle_heartbeat

    monkeypatch.setattr(server, "MOBILE_TOKEN", "test-only-token")
    monkeypatch.setattr(server, "_WS_CLIENTS", set())
    monkeypatch.setattr(server, "_pending_cron_notifications", lambda: [])
    monkeypatch.setattr(server, "_active_conversation_busy_ids", lambda: [])
    monkeypatch.setattr(server, "_heartbeat_push_loop", _idle_heartbeat)
    monkeypatch.setattr(server.conversations, "conversation_snapshot",
                        lambda: {"type": "conversations", "items": []})
    auth = {"type": "auth", "token": "test-only-token"}
    metadata = {"device_id": "temporary", "device_profile": PROFILE}
    if transport:
        auth["mobile_bridge"] = transport
    else:
        auth.update(metadata)

    class Socket(_FakeWebSocket):
        client = SimpleNamespace(host="127.0.0.1")

        async def iter_text(self):
            yield json.dumps(auth)
            if transport:
                assert not rows(journal)  # Authenticated standby without commit.
                yield json.dumps({"type": "get_browser_status", "schema_version": 1})
            yield json.dumps({"type": "get_document_status", **metadata,
                              "schema_version": 1, "scopes": []})
            current = rows(journal)
            assert len(current) == 1
            assert current[0]["sessions"] == [(current[0]["first"], transport)]
            assert current[0]["model"] == "Pixel 9a"
            self.observed = True
            raise WebSocketDisconnect(code=1006)

    with isolated_mobile_server_state(tmp_path / "fixtures"):
        server._MOBILE_HISTORY = journal
        rejected = _FakeWebSocket([dict(auth, token="wrong")])
        asyncio.run(server.websocket_endpoint(rejected))
        assert not journal.path.exists()
        sock = Socket([])
        asyncio.run(server.websocket_endpoint(sock))
        assert getattr(sock, "observed", False)
        assert not rows(journal)[0]["sessions"]
        assert not server._WS_CLIENTS
    output = capsys.readouterr()
    for part in ("test-only-token", PROFILE["id"], PROFILE["model"], "127.0.0.1"):
        assert part not in output.out + output.err
    for part in ("test-only-token", PROFILE["id"], "127.0.0.1", "temporary"):
        assert part not in journal.path.read_text()
