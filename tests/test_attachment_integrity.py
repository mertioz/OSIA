"""Reproduce late upload frames and changes between selection and ingestion."""

import asyncio
import base64
import io
import json
from unittest.mock import patch

import pytest

from osia import attachments, desktop_attachments, document_sources
from tools.test_attachments import _Harness


@pytest.fixture
def batch(tmp_path, monkeypatch):
    sources = document_sources.DocumentSourceStore(tmp_path / "sources")
    monkeypatch.setattr(document_sources, "_STORE", sources)
    return _Harness(tmp_path / "uploads")


def consume(h):
    return h.manager.consume_for_turn("batch_test", "conv_test", "request_test")


@pytest.mark.parametrize("window", [None, 0, 999, 16])
def test_optional_window_acknowledges_actual_bytes_across_files(batch, window):
    files = [b"a" * 17, b"b" * (attachments.ATTACHMENT_CHUNK_BYTES * 16)]
    frame = batch.prepare_frame([batch.metadata(data, i) for i, data in enumerate(files)])
    if window is not None:
        frame["ack_window"] = window
    accept = batch.manager.handle(frame)[0]
    assert ("ack_window" in accept) == (window == 16)
    receipts = []
    for i, data in enumerate(files):
        key = frame["files"][i]["file_id"]
        batch.event("attachment_file_begin", file_id=key)
        size = attachments.ATTACHMENT_CHUNK_BYTES
        for offset in range(0, len(data), size):
            part = data[offset:offset + size]
            sent, replies = batch.event("attachment_file_chunk", file_id=key,
                                        chunk_index=offset // size, byte_offset=offset,
                                        data=base64.b64encode(part).decode())
            for receipt in replies:
                assert receipt["type"] == "attachment_chunk_ack"
                for name in ("batch_id", "client_request_id", "request_id", "conversation_id", "sequence"):
                    assert receipt[name] == sent[name]
                assert batch.manager.handle(sent) == replies
                receipts.append(receipt["received_bytes"])
        batch.event("attachment_file_complete", file_id=key)
    assert receipts == ([17 + size * 15] if window == 16 else [])
    assert batch.event("attachment_batch_commit")[1][0]["type"] == "attachment_batch_commit_ack"
    assert [item.path.read_bytes() for item in consume(batch)] == files


@pytest.mark.parametrize("event", ["attachment_batch_cancel", "attachment_file_begin", "attachment_batch_commit"])
def test_late_upload_control_cannot_drop_a_file_owned_by_an_active_turn(batch, event):
    batch.upload([b"accepted payload"])
    item = consume(batch)[0]
    batch.event(event, file_id=item.file_id)
    assert item.path.read_bytes() == b"accepted payload"
    assert batch.manager.cleanup_disconnected() == 0
    assert batch.manager.release("batch_test")
    assert not item.path.exists()


def test_checked_expiry_at_consumption_does_not_depend_on_the_cleanup_timer(batch):
    batch.upload([b"not current"])
    batch.now += attachments.DEFAULT_BATCH_TTL_SECONDS
    with pytest.raises(attachments.AttachmentProtocolError, match="expired_batch"):
        consume(batch)
    assert not list(batch.manager.root.glob("batch-*"))


def test_accepted_or_committed_replay_never_claims_a_released_batch_is_ready(batch):
    prepare, accepted = batch.prepare([b"abc"])
    assert batch.manager.handle(prepare) == accepted
    batch.event("attachment_batch_cancel")
    replay = batch.manager.handle(prepare)
    assert not any(m["type"] == "attachment_batch_accept" for m in replay)
    batch.upload([b"abc"], batch_id="batch_two")
    duplicate, first = batch.event("attachment_batch_commit", batch_id="batch_two")
    assert first[0]["type"] == "attachment_batch_commit_ack"
    batch.manager.release("batch_two")
    replay = batch.manager.handle(duplicate)
    assert not any(m["type"] == "attachment_batch_commit_ack" for m in replay)


def test_fsync_failure_closes_partial_file_before_cleanup(batch):
    batch.prepare([b"abc"])
    key = "file_00000000"
    batch.event("attachment_file_begin", file_id=key)
    batch.event("attachment_file_chunk", file_id=key, chunk_index=0, byte_offset=0,
                data=base64.b64encode(b"abc").decode())
    handle = batch.manager._batches["batch_test"].files[key].handle
    with patch.object(attachments.os, "fsync", side_effect=OSError("test")):
        _, response = batch.event("attachment_file_complete", file_id=key)
    assert response[0]["category"] == "temporary_storage_failed"
    assert handle.closed
    assert not list(batch.manager.root.glob("batch-*"))


def test_prepare_storage_failure_is_a_safe_protocol_error(batch):
    with patch.object(attachments.tempfile, "mkdtemp", side_effect=PermissionError("private-path")):
        _, reply = batch.prepare([b"abc"])
    assert reply[0]["type"] == "attachment_batch_reject"
    assert reply[0]["category"] == "temporary_storage_failed"
    assert "private-path" not in str(reply)


def test_wrong_request_cannot_terminate_current_upload(batch):
    batch.prepare([b"abc"])
    _, failure = batch.event("attachment_batch_cancel", request_id="other_request")
    assert failure[0]["category"] == "request_id_mismatch"
    assert batch.manager.release("batch_test")


def test_changed_document_after_commit_rolls_back_only_unpublished_sources(batch):
    batch.upload([b"first", b"second"])
    items = consume(batch)
    items[1].path.write_bytes(b"SECRET")
    refs = []
    with pytest.raises(attachments.AttachmentProtocolError, match="hash_mismatch"):
        attachments.build_agent_input("Read", items, owner_id="test", source_refs_out=refs)
    assert not refs
    assert not list(document_sources.get_source_store().root.glob("src_*"))


def test_committed_image_cannot_be_substituted_after_ack(batch):
    from PIL import Image
    def png(color):
        data = io.BytesIO()
        Image.new("RGB", (4, 4), color).save(data, format="PNG")
        return data.getvalue()
    batch.upload([png("green")])
    items = consume(batch)
    items[0].path.write_bytes(png("blue"))
    with pytest.raises(attachments.AttachmentProtocolError, match="hash_mismatch"):
        attachments.build_agent_input("Inspect", items, owner_id="test")


def test_mixed_attachments_keep_original_positions(batch):
    from PIL import Image
    png = io.BytesIO()
    Image.new("RGB", (4, 4), "blue").save(png, format="PNG")
    batch.upload([png.getvalue(), b"second", b"third"])
    refs = []
    result = attachments.build_agent_input("Inspect", consume(batch), owner_id="test", source_refs_out=refs)
    assert len(refs) == 2
    assert f"2. source_ref={refs[0]}" in result[0]["text"]
    assert f"3. source_ref={refs[1]}" in result[0]["text"]
    assert result[1]["type"] == "image_ref"


def test_desktop_source_identity_is_verified_during_the_final_read(tmp_path, batch, monkeypatch):
    import os
    path = tmp_path / "report.txt"
    path.write_bytes(b"first")
    draft = desktop_attachments.stage_attachment(path, 0)
    sources = document_sources.get_source_store()
    read = sources._read_snapshot
    def replace_before_open(source):
        other = source.with_suffix(".new")
        other.write_bytes(b"other")
        os.utime(other, ns=(draft.modified_ns, draft.modified_ns))
        os.replace(other, source)
        return read(source)
    monkeypatch.setattr(sources, "_read_snapshot", replace_before_open)
    with pytest.raises(desktop_attachments.DesktopAttachmentError, match="changed_file"):
        desktop_attachments.prepare_desktop_turn("Inspect", [draft], provider="openai", model="fixture",
                                                 owner_id="same")
    assert not list(sources.root.glob("src_*"))


def test_desktop_failure_releases_only_this_drafts_new_sources(tmp_path, batch, monkeypatch):
    files = []
    for i in range(2):
        path = tmp_path / f"document-{i}.txt"
        path.write_text(f"Test {i}", encoding="utf-8")
        files.append(desktop_attachments.stage_attachment(path, i))
    sources = document_sources.get_source_store()
    previous = sources.create(files[0].source_path, owner_id="same", source_kind="desktop_attachment")
    create = sources.create
    def fail_second(path, **kwargs):
        if path == files[1].source_path:
            raise document_sources.DocumentSourceError("source_unavailable")
        return create(path, **kwargs)
    monkeypatch.setattr(sources, "create", fail_second)
    with pytest.raises(desktop_attachments.DesktopAttachmentError):
        desktop_attachments.prepare_desktop_turn("Inspect", files, provider="openai", model="fixture",
                                                 owner_id="same")
    assert [item.name for item in sources.root.glob("src_*")] == [previous["source_ref"]]


@pytest.mark.parametrize("reason", [
    "temporary_storage_failed", "conversation_not_found", "invalid_directives",
    "waiting_turn_command", "empty_message",
])
def test_failed_ingestion_does_not_close_socket_or_leak_prepared_bytes(
    tmp_path, monkeypatch, capsys, reason,
):
    from osia.server import server
    from tools.mobile_test_state import isolated_mobile_server_state
    from tools.test_attachment_server_transaction import _attachment_frames, _FakeWebSocket, _idle_heartbeat

    upload = tmp_path / "staging"
    with isolated_mobile_server_state(tmp_path / "app"):
        monkeypatch.setattr(server, "MOBILE_TOKEN", "test-only")
        monkeypatch.setattr(server, "ATTACHMENT_UPLOAD_DIR", upload)
        monkeypatch.setattr(server, "_WS_CLIENTS", set())
        monkeypatch.setattr(server, "_pending_cron_notifications", lambda: [])
        monkeypatch.setattr(server, "_active_conversation_busy_ids", lambda: [])
        monkeypatch.setattr(server, "_heartbeat_push_loop", _idle_heartbeat)
        def unavailable(*args, **kwargs):
            raise OSError("private-file-path")
        monkeypatch.setattr(server, "build_agent_input", unavailable)
        target = "missing_conversation" if reason == "conversation_not_found" else ""
        incoming = [dict(frame, conversation_id=target) for frame in _attachment_frames(b"fixture")]
        retry = dict(
            _attachment_frames(b"next")[0], event_id="event_next", batch_id="batch_next",
            request_id="request_next", client_request_id="request_next",
        )
        turn = {
            "type": "text", "content": "Read", "conversation_id": target,
            "request_id": "request_public", "client_request_id": "request_public",
            "attachment_batch_id": "batch_public",
        }
        if reason == "invalid_directives":
            turn["turn_directives"] = "broken"
        elif reason == "waiting_turn_command":
            turn["waiting_turn_command"] = True
        elif reason == "empty_message":
            turn["content"] = "  "
        frames = [
            {"type": "auth", "token": "test-only"},
            *incoming, turn, retry,
            {"type": "get_conversation_snapshot", "operation_id": "after-file"},
        ]
        socket = _FakeWebSocket(frames)
        asyncio.run(server.websocket_endpoint(socket))
        failures = [item for item in socket.sent if item.get("type") == "attachment_batch_failed"]
        assert len(failures) == 1 and failures[0]["batch_id"] == "batch_public"
        assert failures[0]["client_request_id"] == "request_public"
        assert failures[0]["conversation_id"] == target or not target
        assert any(
            item.get("type") == "attachment_batch_accept" and item["batch_id"] == "batch_next"
            for item in socket.sent
        )
        assert not any(item.get("type") == "turn_accepted" for item in socket.sent)
        assert any(item.get("operation_id") == "after-file" for item in socket.sent)
        assert "private-file-path" not in json.dumps(socket.sent)
        captured = capsys.readouterr()
        assert "private-file-path" not in captured.err + captured.out
        assert not list(upload.glob("batch-*"))
