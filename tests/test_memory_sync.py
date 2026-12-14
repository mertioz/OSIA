"""Memory changes cross the authenticated PC boundary once, with scoped results."""

import asyncio
import json
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import WebSocketRoute

from osia import memory
from osia.durable_transport import DurableTransportStore
from osia.server import server
from tools.test_attachment_server_transaction import _idle_heartbeat


@pytest.fixture
def pc(monkeypatch, tmp_path):
    monkeypatch.setattr(memory, "MEMORY_FILE", tmp_path / "memory.json")
    monkeypatch.setattr(memory, "_default_store", None)
    monkeypatch.setattr(server, "MOBILE_TOKEN", "test-only")
    monkeypatch.setattr(server, "_WS_CLIENTS", set())
    monkeypatch.setattr(server, "_DURABLE_TRANSPORT", DurableTransportStore(tmp_path / "transport"))
    monkeypatch.setattr(server, "_pending_cron_notifications", lambda: [])
    monkeypatch.setattr(server, "_active_conversation_busy_ids", lambda: [])
    monkeypatch.setattr(server, "_heartbeat_push_loop", _idle_heartbeat)
    monkeypatch.setattr(server.conversations, "CONVERSATIONS_DIR", tmp_path / "chats")
    app = Starlette(routes=[
        WebSocketRoute("/ws", server.websocket_endpoint),
    ])
    with TestClient(app, client=("127.0.0.1", 54321)) as client:
        yield client


def receive(ws, *types):
    for _ in range(24):
        frame = ws.receive_json()
        if frame.get("type") in types:
            return frame
    pytest.fail("Missing expected frame")


def connect(ws, device):
    ws.send_json({"type": "auth", "token": "test-only", "device_id": device})
    receive(ws, "conversations")
    ws.send_json({"type": "get_memory"})
    return receive(ws, "memory")["memory"]


def entry():
    return {"key": "office", "title": "Work", "type": "workflow", "category": "workflow",
            "value": {"kind": "steps", "data": ["Open notes", "Read calendar"]}}


def write(ws, operation, write_id, **fields):
    ws.send_json({"type": operation, "memory_write_id": write_id, **fields})
    first = receive(ws, "memory_updated", "memory_write_result", "memory_error")
    # Sending a read after the mutation also puts an ordering fence on the
    # stream, so an absent acknowledgement fails instead of hanging the test.
    ws.send_json({"type": "get_memory"})
    second = receive(ws, "memory_updated", "memory_write_result", "memory_error", "memory")
    frames = {f["type"]: f for f in (first, second)}
    assert set(frames) == {"memory_updated", "memory_write_result"}
    assert frames["memory_write_result"] == {
        "type": "memory_write_result", "operation": operation,
        "memory_write_id": write_id, "ok": True,
    }
    assert "memory_write_id" not in frames["memory_updated"]
    snapshot = frames["memory_updated"]["memory"]
    get = receive(ws, "memory", "memory_updated")
    assert get["type"] == "memory" and get["memory"] == snapshot
    return snapshot


def test_origin_only_receipts_and_reconnect(pc):
    with pc.websocket_connect("/ws") as mobile, pc.websocket_connect("/ws") as peer:
        assert connect(mobile, "first")["entries"] == []
        assert connect(peer, "second")["entries"] == []
        snapshot = write(mobile, "upsert_memory", "save1", entry=entry())
        saved = snapshot["entries"][0]
        assert saved["value"] == entry()["value"]
        event = receive(peer, "memory_updated", "memory_write_result")
        assert event["type"] == "memory_updated" and event["memory"] == snapshot
        assert "save1" not in json.dumps(event)
        changed = write(peer, "upsert_memory", "edit2", entry={**saved, "title": "My work"},
                        expected_updated_at=saved["updated_at"])
        assert receive(mobile, "memory_updated")["memory"] == changed
        for operation, extra, revision in (
            ("upsert_memory", {"entry": saved}, saved["updated_at"]),
            ("delete_memory", {"id": saved["id"]}, saved["updated_at"]),
            ("clear_memory", {}, snapshot["updated_at"]),
        ):
            mobile.send_json({"type": operation, "memory_write_id": "stale",
                              "expected_updated_at": revision, **extra})
            error = receive(mobile, "memory_error", "memory_updated", "memory_write_result")
            assert error["type"] == "memory_error" and error["code"] == "conflict"
            assert error["memory_write_id"] == "stale" and error["operation"] == operation
    with pc.websocket_connect("/ws") as again:
        assert connect(again, "first") == changed
        assert not write(again, "delete_memory", "delete1", id=saved["id"],
                         expected_updated_at=changed["entries"][0]["updated_at"])["entries"]
        again.send_json({"type": "upsert_memory", "entry": entry()})
        legacy = receive(again, "memory_updated", "memory_write_result")
        assert legacy["type"] == "memory_updated" and legacy["memory"]["entries"]
        assert not write(again, "clear_memory", "clear1",
                         expected_updated_at=legacy["memory"]["updated_at"])["entries"]


def test_storage_errors_are_correlated_and_do_not_disclose_the_profile_path(pc, monkeypatch):
    with pc.websocket_connect("/ws") as ws:
        connect(ws, "reader")
        def fail(*args):
            raise OSError("private-local-path")
        monkeypatch.setattr(memory.MemoryStore, "_write_json_atomic", fail)
        ws.send_json({"type": "upsert_memory", "memory_write_id": "write1", "entry": entry()})
        error = receive(ws, "memory_error")
        assert "private-local-path" not in str(error)
        assert error["code"] == "storage_error" and error["memory_write_id"] == "write1"
        ws.send_json({"type": "get_memory"})
        assert not receive(ws, "memory")["memory"]["entries"]


def test_malformed_requests_do_not_write_or_disclose_values(pc):
    with pc.websocket_connect("/ws") as ws:
        connect(ws, "reader")
        for extra in (
            {"memory_write_id": " invalid request "},
            {"memory_write_id": "bad1", "expected_updated_at": []},
            {"memory_write_id": "bad2", "entry": {**entry(), "device": {"password": "private"}}},
        ):
            ws.send_json({"type": "upsert_memory", "entry": entry(), **extra})
            response = receive(ws, "memory_error", "memory_updated", "memory_write_result")
            assert response["type"] == "memory_error"
            assert "private" not in str(response)
        assert not memory.MEMORY_FILE.exists()


def test_other_store_never_reaches_paired_clients(pc, tmp_path):
    with pc.websocket_connect("/ws") as mobile:
        connect(mobile, "first")
        memory.MemoryStore(tmp_path / "other.json").upsert_entry(entry())
        mobile.send_json({"type": "get_memory"})
        response = receive(mobile, "memory", "memory_updated")
        assert response["type"] == "memory"
        assert response["memory"]["entries"] == []


def test_desktop_signal_reads_the_canonical_file_without_accepting_posted_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "MEMORY_FILE", tmp_path / "memory.json")
    monkeypatch.setattr(memory, "_default_store", None)
    original = memory.MemoryStore().upsert_entry(entry())
    frames = []

    class Client:
        async def send_json(self, frame):
            frames.append(frame)

    monkeypatch.setattr(server, "_WS_CLIENTS", {Client()})
    def request(host):
        return SimpleNamespace(client=SimpleNamespace(host=host), memory={"entries": []})

    denied = asyncio.run(server.internal_memory_changed(request("192.0.2.1")))
    assert denied["ok"] is False and not frames
    result = asyncio.run(server.internal_memory_changed(request("127.0.0.1")))
    assert result == {"ok": True}
    assert len(frames) == 1 and frames[0]["memory"]["entries"] == [original]
    assert "memory_write_id" not in frames[0]


def test_busy_store_does_not_block_control_messages_and_reads_stay_ordered(pc, monkeypatch):
    started, release = threading.Event(), threading.Event()
    write_entry = memory.MemoryStore.upsert_entry

    def delayed(store, *args, **kwargs):
        started.set()
        assert release.wait(5)
        return write_entry(store, *args, **kwargs)

    monkeypatch.setattr(memory.MemoryStore, "upsert_entry", delayed)
    with pc.websocket_connect("/ws") as mobile:
        connect(mobile, "first")
        mobile.send_json({"type": "upsert_memory", "memory_write_id": "edit1", "entry": entry()})
        assert started.wait(3)
        try:
            mobile.send_json({"type": "get_memory"})
            mobile.send_json({"type": "get_api_keys"})
            first = receive(mobile, "api_keys", "memory", "memory_error", "memory_updated")
            assert first["type"] == "api_keys"
        finally:
            release.set()
        assert receive(mobile, "memory")["memory"]["entries"][0]["key"] == "office"
