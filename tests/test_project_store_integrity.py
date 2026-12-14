"""A damaged revision is not evidence that a Project or a chat was deleted."""

import json
from pathlib import Path

import pytest

from osia import conversations as store


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "CONVERSATIONS_DIR", tmp_path)
    conversation = store.create_conversation("Within the project")
    folder = store.create_folder("Work")["folder"]
    assert store.move_conversation_to_folder(conversation["id"], folder["id"])["success"]
    return conversation["id"], folder["id"], tmp_path / "_folders" / "state.json"


@pytest.mark.parametrize("damage", ["truncated", "unsupported", "missing_members", "malformed", "bad_flag", "bad_id"])
def test_unreadable_index_cannot_expose_project_chats_or_be_overwritten(project, damage):
    chat_id, folder_id, path = project
    valid = path.read_bytes()
    state = json.loads(valid)
    if damage == "unsupported":
        state["schema_version"] = 100
    elif damage == "missing_members":
        state.pop("memberships")
    elif damage == "malformed":
        state["folders"] = ["broken"]
    elif damage == "bad_flag":
        state["folders"][0]["allow_folder_context"] = "false"
    elif damage == "bad_id":
        state["memberships"][chat_id] = "unknown"
    bad = b'{"memberships":' if damage == "truncated" else json.dumps(state).encode()
    path.write_bytes(bad)
    frame = store.conversation_snapshot()
    assert frame.get("snapshot_error") == "project_index_unavailable"
    assert "items" not in frame and "folders" not in frame
    assert store.folder_for_conversation(chat_id) is None
    assert store.list_folders() == []
    assert store.list_conversations() == []
    for operation in (
        lambda: store.create_folder("New"),
        lambda: store.delete_confirmed_ungrouped_conversations(1),
        lambda: store.delete_folder_with_conversations(folder_id, 1),
        lambda: store.create_conversation_in_folder(folder_id),
        lambda: store.delete_conversation_with_receipt(chat_id),
        lambda: store.move_conversation_to_folder(chat_id, None),
    ):
        receipt = operation()
        assert receipt["success"] is False
        assert receipt["error"] == "project_index_unavailable"
        assert path.read_bytes() == bad
        assert store.get_conversation(chat_id)["id"] == chat_id
    path.write_bytes(valid)
    assert store.conversation_snapshot()["items"][0]["folder_id"] == folder_id


def test_index_access_error_cannot_turn_a_project_into_a_bulk_delete_target(project, monkeypatch):
    chat_id, _, state = project
    original = state.read_bytes()
    read = Path.read_text

    def denied(path, *args, **kwargs):
        if path == state:
            raise PermissionError("private-location")
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)
    result = store.delete_confirmed_ungrouped_conversations(1, operation_id="bulk")
    assert result["success"] is False
    assert result["operation_id"] == "bulk"
    assert "private-location" not in str(result)
    assert state.read_bytes() == original
    assert store.get_conversation(chat_id)["id"] == chat_id


@pytest.mark.parametrize("data", [b'[1]', b'{', b'\xff', b'{"messages":42}', b'{"id":"other","revision":"bad"}'])
def test_one_unreadable_chat_keeps_other_summaries_and_marks_the_list_incomplete(project, data):
    chat_id, folder_id, path = project
    broken = path.parents[1] / "other.json"
    broken.write_bytes(data)
    snapshot = store.conversation_snapshot()
    assert snapshot["snapshot_error"] == "history_incomplete"
    assert snapshot["unavailable_count"] == 1
    assert [item["id"] for item in snapshot["items"]] == [chat_id]
    assert snapshot["items"][0]["folder_id"] == folder_id
    assert not store.delete_confirmed_ungrouped_conversations(0)["success"]
    assert broken.read_bytes() == data
    broken.write_text('{"id":"other","messages":[]}', encoding="utf-8")
    fixed = store.conversation_snapshot()
    assert len(fixed["items"]) == 2 and "snapshot_error" not in fixed


@pytest.mark.parametrize("value", [False, True, 1.5, -1, "1.5", None])
def test_invalid_confirmed_count_never_authorizes_delete(project, value):
    chat_id, folder_id, _ = project
    ungrouped = store.create_conversation("Other")["id"]
    assert not store.delete_confirmed_ungrouped_conversations(value)["success"]
    assert not store.delete_folder_with_conversations(folder_id, value)["success"]
    assert store.get_conversation(chat_id) and store.get_conversation(ungrouped)


def test_invalid_project_flags_do_not_enable_shared_context(project):
    _, folder_id, state = project
    before = state.read_bytes()
    for key, operation in (("allow_folder_context", "set_conversation_folder_context"),
                           ("collapsed", "set_conversation_folder_state")):
        for value in ("false", {}, [], 1, None):
            receipt = store.apply_folder_mutation({
                "type": operation, "folder_id": folder_id,
                "operation_id": "edit", key: value,
            })
            assert not receipt["success"] and receipt["operation_id"] == "edit"
            assert state.read_bytes() == before


@pytest.mark.parametrize("kind", ["single", "project", "bulk"])
def test_unfinished_rollback_keeps_the_manifest_until_files_are_restored(project, monkeypatch, kind):
    chat_id, folder_id, path = project
    if kind == "bulk":
        chat_id = store.create_conversation("Outside")["id"]
    source = path.parents[1] / f"{chat_id}.json"
    original = source.read_bytes()
    state = path.read_bytes()
    replace = store.os.replace

    def block_rollback(src, dst):
        if Path(dst) == source:
            raise PermissionError("temporarily in use")
        replace(src, dst)

    def fail_commit(*args):
        raise OSError("disk full")

    with monkeypatch.context() as fault:
        fault.setattr(store, "_write_folder_state_unlocked", fail_commit)
        fault.setattr(store.os, "replace", block_rollback)
        result = {
            "single": lambda: store.delete_conversation_with_receipt(chat_id),
            "bulk": lambda: store.delete_confirmed_ungrouped_conversations(1),
            "project": lambda: store.delete_folder_with_conversations(folder_id, 1),
        }[kind]()
        assert not result["success"]
        assert path.read_bytes() == state
        assert list(path.parent.glob("*/manifest.json"))
    recovered = store.conversation_snapshot()
    assert chat_id in {item["id"] for item in recovered["items"]}
    assert source.read_bytes() == original
    assert not list(path.parent.glob("*/manifest.json"))


def test_unreadable_index_does_not_destroy_a_staged_creation(project):
    _, folder_id, path = project
    directory = path.parent / "project-create-incomplete"
    directory.mkdir()
    data = b'{"id":"pending","messages":[]}'
    (directory / "pending.json").write_bytes(data)
    (directory / "manifest.json").write_text(json.dumps({
        "operation_id": "pending", "files": ["pending.json"], "kind": "create_in_folder",
    }), encoding="utf-8")
    valid = json.loads(path.read_bytes())
    path.write_bytes(b'{')
    store.conversation_snapshot()
    assert (directory / "pending.json").read_bytes() == data
    valid["recent_operations"].append({
        "id": "pending", "kind": "create_in_folder", "result": {"success": True},
    })
    valid["memberships"]["pending"] = folder_id
    path.write_text(json.dumps(valid), encoding="utf-8")
    store.conversation_snapshot()
    assert (path.parents[1] / "pending.json").read_bytes() == data


def test_same_count_different_selection_is_rejected_by_both_bulk_operations(project):
    chat_id, folder_id, _ = project
    outside = store.create_conversation("Outside")["id"]
    assert store.move_conversation_to_folder(chat_id, None)["success"]
    assert store.move_conversation_to_folder(outside, folder_id)["success"]
    bulk = store.delete_confirmed_ungrouped_conversations(1, expected_ids=[outside])
    assert not bulk["success"] and bulk["error"] == "ungrouped_count_changed"
    deletion = store.apply_folder_mutation({
        "type": "delete_conversation_project", "folder_id": folder_id,
        "expected_count": 1, "expected_ids": [chat_id], "operation_id": "project-change",
    })
    assert not deletion["success"] and deletion["error"] == "folder_count_changed"
    assert store.get_conversation(chat_id) and store.get_conversation(outside)
    assert store.delete_folder_with_conversations(folder_id, 1, expected_ids=[outside])["success"]
    assert store.delete_confirmed_ungrouped_conversations(1, expected_ids=[chat_id])["success"]


@pytest.mark.parametrize("kind", ["single", "project", "bulk"])
def test_committed_delete_retries_only_staged_cleanup_after_restart(project, monkeypatch, kind):
    chat_id, folder_id, path = project
    if kind == "bulk":
        chat_id = store.create_conversation("Outside")["id"]
    with monkeypatch.context() as fault:
        fault.setattr(store, "_remove_committed_chat_files", lambda paths: False)
        result = {
            "single": lambda: store.delete_conversation_with_receipt(chat_id),
            "bulk": lambda: store.delete_confirmed_ungrouped_conversations(1),
            "project": lambda: store.delete_folder_with_conversations(folder_id, 1),
        }[kind]()
        assert result["success"]
        assert list(path.parent.glob("*/manifest.json"))
    assert chat_id not in {item["id"] for item in store.conversation_snapshot()["items"]}
    assert not list(path.parent.glob("*/manifest.json"))
    assert not (path.parents[1] / f"{chat_id}.json").exists()


def test_failed_list_read_cannot_cancel_a_chat_or_broadcast_a_delete(project, monkeypatch):
    import asyncio
    from osia.server import server

    chat_id, _, state = project
    state.write_bytes(b'{')
    monkeypatch.setattr(server, "_CONVERSATION_BROADCAST_LOCK", None)
    monkeypatch.setattr(server, "_WS_CLIENTS", set())
    async def cancel(*args):
        pytest.fail("Unknown presence must never cancel an active chat")
    monkeypatch.setattr(server, "_cancel_deleted_chat_turn", cancel)
    assert not asyncio.run(server._broadcast_canonical_conversation_change(chat_id, action="delete"))


def test_ws_reports_unreadable_then_recovers_on_the_same_connection(project, monkeypatch):
    from fastapi.testclient import TestClient
    from starlette.applications import Starlette
    from starlette.routing import WebSocketRoute
    from osia.server import server
    from osia.durable_transport import DurableTransportStore
    from tools.test_attachment_server_transaction import _idle_heartbeat

    chat_id, _, path = project
    original = path.read_bytes()
    path.write_text("{", encoding="utf-8")
    monkeypatch.setattr(server, "MOBILE_TOKEN", "test-only")
    monkeypatch.setattr(server, "_DURABLE_TRANSPORT", DurableTransportStore(path.parents[1] / "transport"))
    monkeypatch.setattr(server, "_WS_CLIENTS", set())
    monkeypatch.setattr(server, "_pending_cron_notifications", lambda: [])
    monkeypatch.setattr(server, "_active_conversation_busy_ids", lambda: [])
    monkeypatch.setattr(server, "_heartbeat_push_loop", _idle_heartbeat)
    app = Starlette(routes=[WebSocketRoute("/ws", server.websocket_endpoint)])
    with TestClient(app, client=("127.0.0.1", 54321)) as api, api.websocket_connect("/ws") as ws:
        def receive(kind):
            for _ in range(24):
                frame = ws.receive_json()
                if frame["type"] == kind:
                    return frame
            pytest.fail("Missing response")

        ws.send_json({"type": "auth", "token": "test-only", "device_id": "integrity"})
        first = receive("conversations")
        assert first["snapshot_error"] == "project_index_unavailable" and "items" not in first
        ws.send_json({"type": "create_conversation_folder", "name": "Other", "operation_id": "edit"})
        assert not receive("conversation_folder_mutated")["success"]
        assert receive("conversations")["operation_id"] == "edit"
        path.write_bytes(original)
        ws.send_json({"type": "get_conversation_snapshot", "operation_id": "retry"})
        latest = receive("conversations")
        assert latest["operation_id"] == "retry"
        assert latest["items"][0]["id"] == chat_id
        assert "snapshot_error" not in latest
