"""Memory is shared by the GUI, Chat and the paired WebSocket process."""

import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest

from osia import memory, memory_runtime
from osia.memory import MemoryStore
from tests.test_wor305_phase3a_no_replay import dispatch
from wor305_test_support import call, scripted


def fact(key, **fields):
    return {
        "key": key,
        "title": key,
        "value": {"kind": "text", "data": "Notes for " + key},
        **fields,
    }


def test_stale_reader_cannot_erase_or_resurrect_entries(tmp_path):
    path = tmp_path / "memory.json"
    desktop, server = MemoryStore(path), MemoryStore(path)
    desktop.load()
    server.load()
    one = desktop.upsert_entry(fact("first"))
    two = server.upsert_entry(fact("second"))
    assert desktop.get_entry(two["id"]) == two
    assert server.get_entry(one["id"]) == one
    assert {e["key"] for e in MemoryStore(path).list_entries()} == {"first", "second"}
    desktop.clear()
    assert not server.mark_used(two["id"])
    server.save()
    assert not MemoryStore(path).list_entries()


def test_two_processes_preserve_independent_additions(tmp_path):
    program = """
import sys
from osia.memory import MemoryStore
store = MemoryStore(sys.argv[1])
store.load()
print("ready", flush=True)
input()
for i in range(6):
    key = sys.argv[2] + str(i)
    store.upsert_entry(key=key, title=key, value={"kind": "text", "data": key})
"""
    path = tmp_path / "memory.json"
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", program, str(path), label],
            cwd=Path(__file__).resolve().parents[1],
            env=dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path)),
            text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )
        for label in ("desktop", "phone")
    ]
    try:
        for process in writers:
            assert process.stdout.readline().strip() == "ready"
        for process in writers:
            process.stdin.write("\n")
            process.stdin.close()
        for process in writers:
            assert process.wait(timeout=30) == 0
    finally:
        for process in writers:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
    assert len(MemoryStore(path).list_entries()) == 12
    assert path.read_bytes() == path.with_name("memory.json.bak").read_bytes()


@pytest.mark.parametrize("operation", ["create", "delete", "clear", "mark"])
def test_failed_writes_never_become_visible_or_get_saved_later(tmp_path, operation):
    store = MemoryStore(tmp_path / "memory.json")
    saved = store.upsert_entry(fact("one"))
    original = store.export_snapshot()
    notifications = []
    unsubscribe = memory.add_memory_change_listener(notifications.append)
    try:
        with patch.object(store, "_write_json_atomic", side_effect=OSError("disk full")):
            with pytest.raises(OSError):
                {
                    "create": lambda: store.upsert_entry(fact("two")),
                    "delete": lambda: store.delete_entry(saved["id"]),
                    "clear": store.clear,
                    "mark": lambda: store.mark_used(saved["id"]),
                }[operation]()
        assert not notifications
        assert store.export_snapshot() == original
        store.save()
        assert MemoryStore(store.path).list_entries() == [saved]
    finally:
        unsubscribe()


def test_unreadable_or_newer_profile_is_not_replaced_by_an_old_backup(tmp_path):
    path = tmp_path / "memory.json"
    store = MemoryStore(path)
    store.upsert_entry(fact("known"))
    original = path.read_bytes()
    with patch.object(MemoryStore, "_read_snapshot", side_effect=PermissionError()):
        with pytest.raises(PermissionError):
            MemoryStore(path).upsert_entry(fact("other"))
    assert path.read_bytes() == original
    for data in ({"schema_version": 2, "entries": []}, {"schema_version": 1},
                 {"schema_version": 1, "entries": [fact("broken", value=None)]}):
        later = json.dumps(data).encode()
        path.write_bytes(later)
        with pytest.raises(memory.MemoryError):
            MemoryStore(path).upsert_entry(fact("new"))
        assert path.read_bytes() == later
        assert store.backup_path.read_bytes() == original


def test_recall_reacts_to_replace_and_delete_without_leaking_mutable_state(tmp_path):
    path = tmp_path / "memory.json"
    reader = MemoryStore(path)
    writer = MemoryStore(path)
    row = writer.upsert_entry(fact("alpha"))
    reader.search("alpha")[0]["value"]["data"] = "modified locally"
    assert reader.get_entry(row["id"]) == row
    writer.upsert_entry({**row, **fact("bravo")})
    assert reader.search("alpha") == []
    assert reader.search("bravo")[0]["id"] == row["id"]
    path.unlink()
    assert not reader.export_snapshot()["entries"]


def test_expired_entries_remain_editable_but_are_not_recalled(tmp_path):
    store = MemoryStore(tmp_path / "memory.json")
    old = store.upsert_entry(fact("yesterday", expires_at="2000-01-02T03:04:05+02:00"))
    store.upsert_entry(fact("today", expires_at="2999-01-02T03:04:05Z"))
    assert store.get_entry(old["id"]) == old and len(store.list_entries()) == 2
    assert not store.search("yesterday")
    about = memory_runtime.build_memory_context("tu sais quoi de moi ?", store=store)
    assert "today" in about and "yesterday" not in about


def test_recall_matches_natural_punctuation_and_not_json_field_names(tmp_path):
    store = MemoryStore(tmp_path / "memory.json")
    entry = store.upsert_entry(fact("Café", tags=["Lyon"]))
    assert not store.search("data")
    assert not store.search("kind")
    assert store.search("CAFE?") == [entry]
    assert store.search("Lyon,") == [entry]
    assert store.search("a") == []
    assert store.search("et") == []
    store.upsert_entry(fact("京都"))
    assert store.search("京都。")[0]["key"] == "京都"


def test_oversized_memory_does_not_hide_a_short_relevant_result(tmp_path):
    store = MemoryStore(tmp_path / "memory.json")
    store.upsert_entry(fact("short", tags=["coffee"]))
    store.upsert_entry(fact("coffee", value={"kind": "text", "data": "X" * 8000}))
    text = memory_runtime.build_memory_context("coffee", store=store, max_total_chars=300)
    assert text and "Notes for short" in text and len(text) <= 300


def test_nested_metadata_cannot_bypass_secret_check(tmp_path):
    store = MemoryStore(tmp_path / "memory.json")
    with pytest.raises(memory.MemorySecretError):
        store.upsert_entry(fact("private", device={"id": {"password": "private"}}))
    assert not store.path.exists()


def test_model_cannot_downgrade_manual_memory_on_an_identical_save(tmp_path):
    store = MemoryStore(tmp_path / "memory.json")
    data = fact("coffee", type="fact", category="user")
    original = store.upsert_entry({**data, "source": "explicit_user", "tags": ["morning"]})
    memory_runtime.execute_save_memory_tool(data, store=store, user_text="")
    assert store.get_entry(original["id"])["source"] == "explicit_user"
    assert store.get_entry(original["id"])["tags"] == ["morning"]
    updated = {**data, "value": {"kind": "text", "data": "changed"}}
    assert not memory_runtime.execute_save_memory_tool(updated, store=store, user_text="")["ok"]
    assert store.get_entry(original["id"])["value"] == original["value"]


def test_default_recall_reuses_one_revision_and_observes_external_updates(tmp_path, monkeypatch):
    path = tmp_path / "memory.json"
    monkeypatch.setattr(memory, "MEMORY_FILE", path)
    monkeypatch.setattr(memory, "_default_store", None)
    writer = MemoryStore(path)
    first = writer.upsert_entry(fact("projets"))
    assert not memory_runtime.build_memory_context("et")
    assert not memory_runtime.build_memory_context("")
    with patch.object(memory.default_store(), "_read_snapshot", side_effect=AssertionError):
        assert "projets" in memory_runtime.build_memory_context("projets")
    writer.delete_entry(first["id"])
    assert not memory_runtime.build_memory_context("projets")
    memory.save()
    memory.clear()
    assert memory.list_entries() == []


def test_stale_edit_delete_and_clear_cannot_destroy_fresh_data(tmp_path):
    desktop = MemoryStore(tmp_path / "memory.json")
    server = MemoryStore(desktop.path)
    old = desktop.upsert_entry(fact("draft"))
    old_version = desktop.export_snapshot()["updated_at"]
    fresh = server.upsert_entry({**old, **fact("revised")})
    with pytest.raises(memory.MemoryConflictError):
        desktop.upsert_entry(old, expected_updated_at=old["updated_at"])
    with pytest.raises(memory.MemoryConflictError):
        desktop.delete_entry(old["id"], expected_updated_at=old["updated_at"])
    with pytest.raises(memory.MemoryConflictError):
        desktop.clear(expected_updated_at=old_version)
    assert desktop.list_entries() == [fresh]
    server.clear()
    with pytest.raises(memory.MemoryConflictError):
        desktop.upsert_entry(fresh, expected_updated_at=fresh["updated_at"])
    assert not desktop.list_entries()


def test_unavailable_backup_cannot_restore_an_intentionally_removed_record(tmp_path, monkeypatch):
    store = MemoryStore(tmp_path / "memory.json")
    store.upsert_entry(fact("sensitive"))
    write = store._write_json_atomic

    def fail_backup(path, snapshot):
        if path == store.backup_path:
            raise OSError("no space")
        write(path, snapshot)

    monkeypatch.setattr(store, "_write_json_atomic", fail_backup)
    store.clear()
    store.path.write_text("{", encoding="utf-8")
    assert not MemoryStore(store.path).list_entries()


def test_command_receipt_is_not_a_new_memory_request(dispatch, monkeypatch, tmp_path):
    """A path/output in the review segment cannot be used for recall."""
    objective = "Print a diagnostic."
    final = "The marker was printed."
    agent, calls = scripted(monkeypatch, [
        call("run_command", command="echo memory_report_marker"), final, final,
    ])
    agent._memory_store = MemoryStore(tmp_path / "memory.json")
    agent._memory_store.upsert_entry(fact("memory_report_marker"))
    queries = []
    recall = memory_runtime.build_memory_context

    def observe(text, **kwargs):
        queries.append(text)
        return recall(text, **kwargs)

    monkeypatch.setattr(memory_runtime, "build_memory_context", observe)
    assert agent.run_terminal_turn(objective, turn_id="memory-marker") == final
    assert queries and set(queries) == {objective}
    assert len(calls) == 3
    assert "Notes for memory_report_marker" not in str(calls)


def test_question_about_memory_does_not_invent_a_save_request(dispatch, monkeypatch, tmp_path):
    answer = "RAM holds the working data of running programs."
    agent, calls = scripted(monkeypatch, [answer])
    agent._memory_store = MemoryStore(tmp_path / "memory.json")
    assert agent.run_terminal_turn("What does computer memory do?", turn_id="memory-info") == answer
    assert len(calls) == 1
    assert not agent._memory_store.list_entries()


def test_memory_receipt_survives_review_but_not_the_next_turn(dispatch, monkeypatch, tmp_path):
    final = "I saved this to memory and printed the diagnostic."
    agent, calls = scripted(monkeypatch, [
        call("save_memory", type="fact", category="user", **fact("coffee"))
        + call("run_command", command="echo DIAGNOSTIC"),
        final, final,
    ])
    agent._memory_store = MemoryStore(tmp_path / "memory.json")
    assert agent.run_terminal_turn(
        "Remember my coffee notes and print a diagnostic.", turn_id="coffee-save",
    ) == final
    assert len(calls) == 3
    assert len(agent._memory_store.list_entries()) == 1
    assert "No save_memory tool result" not in str(calls)
    from osia import agent as runtime

    assert runtime._CURRENT_WRITE_RECEIPTS.get() is None


def test_direct_entry_keeps_the_selected_model_with_a_legacy_profile(monkeypatch):
    from osia import config

    agent, calls = scripted(monkeypatch, ["The answer is four."])
    agent.clear_tool_attempts()
    get_setting = config.get_setting
    monkeypatch.setattr(config, "get_setting", lambda key, default=None:
                        True if key == "ai_hierarchy_enabled" else get_setting(key, default))
    monkeypatch.setattr(agent, "_resolve_route", lambda *_: pytest.fail("Legacy routing"))
    assert agent.run("Two plus two?") == "The answer is four."
    assert len(calls) == 1 and calls[0]["model"] == "fixture"


def test_unbacked_claim_stays_with_model_without_fabrication_or_locale_rewrite(monkeypatch, tmp_path):
    final = "No local memory was saved."
    agent, calls = scripted(monkeypatch, ["C’est mémorisé.", "I saved this to memory.", final])
    agent.clear_tool_attempts()
    agent._memory_store = MemoryStore(tmp_path / "memory.json")
    assert agent.run("Remember my note.") == final
    assert len(calls) == 3
    assert str(calls[-1]["messages"]).count("No save_memory tool result") == 1
    assert agent._memory_store.list_entries() == []
    assert not memory_runtime.claims_memory_saved("I have saved the file locally.")
    assert not memory_runtime.claims_memory_saved("J’ai enregistré le document.")
