"""Recall costs and learning projections must remain bounded by actual changes."""
from unittest.mock import patch

from osia import memory, memory_runtime
from osia.continuous_learning import LearningEngine, LearningStore
from tests.test_memory_consistency import fact
from tests.test_wor270_continuous_learning import _engine, _terminal_attempt


def test_recall_does_not_send_private_rows_for_grammatical_overlap(tmp_path):
    store = memory.MemoryStore(tmp_path / "memory.json")
    store.upsert_entry(fact("family", value={"kind": "text", "data": "The family knows my address"}))
    assert memory_runtime.build_memory_context("What is the temperature?", store=store) is None
    assert "address" in memory_runtime.build_memory_context("What is my address?", store=store)
    assert store.search("the")  # Manual settings search is independent of Chat recall.


def test_recent_memory_uses_the_same_order_without_copying_other_rows(tmp_path):
    store = memory.MemoryStore(tmp_path / "memory.json")
    entries = [store.upsert_entry(fact(f"project-{i}")) for i in range(10)]
    assert store.mark_used(entries[0]["id"])
    initial = memory.MemoryEntry.to_dict
    copied = []
    def observe(entry):
        copied.append(entry.id)
        return initial(entry)
    with patch.object(memory.MemoryEntry, "to_dict", observe):
        text = memory_runtime.build_memory_context(
            "What do you know about me?", store=store, max_entries=2,
        )
    assert copied == [entries[0]["id"], entries[-1]["id"]]
    assert text.index("project-0") < text.index("project-9")
    other = memory.MemoryStore(store.path)
    other.delete_entry(entries[0]["id"])
    assert store.recent_entries(1)[0]["id"] == entries[-1]["id"]


def test_new_agent_reuses_file_revisions_and_retries_failed_reads(tmp_path):
    engine, learning, attempts = _engine(tmp_path)
    _terminal_attempt(attempts, "a")
    assert engine.ingest_terminal_attempts() == 1
    other = LearningEngine(learning, attempts)
    with patch.object(attempts, "get_attempt", wraps=attempts.get_attempt) as read:
        assert not other.ingest_terminal_attempts()
        assert read.call_count == 0
    _terminal_attempt(attempts, "b", outcome="unknown")
    with patch.object(attempts, "get_attempt", side_effect=OSError):
        assert not other.ingest_terminal_attempts()
    with patch.object(attempts, "get_attempt", wraps=attempts.get_attempt) as read:
        assert other.ingest_terminal_attempts() == 1
        assert read.call_count == 1
    assert {row["outcome"] for row in learning.snapshot()["observations"]} == {
        "success_verified", "outcome_unknown",
    }
    independent = LearningEngine(LearningStore(tmp_path / "separate.json"), attempts)
    assert independent.ingest_terminal_attempts() == 2


def test_project_recall_is_turn_local_and_invalidated_by_membership_or_content(tmp_path, monkeypatch):
    from osia import conversation_context as context, conversations as store

    monkeypatch.setattr(store, "CONVERSATIONS_DIR", tmp_path)
    folder_id = store.create_folder("Active")["folder"]["id"]
    current = store.create_conversation_in_folder(folder_id)["conversation_id"]
    sibling = store.create_conversation_in_folder(folder_id)["conversation_id"]
    outside = store.create_conversation()["id"]
    store.set_folder_context_policy(folder_id, True)
    store.add_message(sibling, "user", "Launch code ALPHA.")
    store.add_message(outside, "user", "Launch code SECRET.")
    cache = {}
    def build(**kwargs):
        return context.build_context(
            [{"role": "user", "content": "Launch code?"}], provider="lmstudio", model="test",
            conversation_id=current, folder_cache=cache, **kwargs,
        )

    with patch.object(store, "get_conversation", wraps=store.get_conversation) as calls:
        one = build()
        two = build()
        assert one.messages == two.messages and "ALPHA" in str(two.messages)
        assert "SECRET" not in str(one.messages)
        assert [args[0][0] for args in calls.call_args_list] == [sibling]
    assert "ALPHA" not in str(build(explicit_conversation_id="missing").messages)
    store.add_message(sibling, "assistant", "Launch code BETA.")
    assert "BETA" in str(build().messages)
    store.move_conversation_to_folder(sibling, None)
    assert "BETA" not in str(build().messages)
    assert not cache
