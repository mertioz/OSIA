"""Use short private staging names even in a deeply nested Windows profile."""

import json
import os
from pathlib import Path

import pytest

from osia import conversations
from osia.durable_transport import DurableTransportStore
from osia.tool_attempts import ToolAttemptStore
from osia.turn_terminality import TurnTerminalityController


def directory_at_depth(root: Path, target: int) -> Path:
    # Keep the canonical file and its lock below the Windows path limit.
    # A temporary name that repeats the full filename will exceed it.
    path = root / ("d" * max(1, target - len(str(root)) - 1))
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.mark.parametrize("kind", ["attempt", "conversation", "transport", "turn"])
def test_short_private_staging_under_deep_profiles(kind, tmp_path, monkeypatch):
    seen = []
    real_replace = os.replace

    def observe(source, target):
        source, target = Path(source), Path(target)
        assert source.parent == target.parent
        assert len(source.name) < 32
        if os.name != "nt":
            assert source.stat().st_mode & 0o077 == 0
        seen.append((source, target))
        real_replace(source, target)

    monkeypatch.setattr(os, "replace", observe)
    payload = {"name": "Mémoire", "context": ["東京", "café"]}
    if kind == "turn":
        root = directory_at_depth(tmp_path, 181)
        controller = TurnTerminalityController(
            turn_id="deep", objective="Test the journal", storage_dir=root, execution_required=True,
        )
        assert controller.snapshot()["turn_id"] == "deep"
    elif kind == "attempt":
        store = ToolAttemptStore(directory_at_depth(tmp_path, 186))
        with store._store_lock():
            store._write_atomic(store.attempts_dir / ("attempt_" + "a" * 32 + ".json"), payload)
    elif kind == "conversation":
        conversations._write_atomic(directory_at_depth(tmp_path, 209) / ("b" * 32 + ".json"), payload)
    else:
        DurableTransportStore._write_atomic(
            directory_at_depth(tmp_path, 182) / ("c" * 64 + ".json"), payload,
        )
    assert seen
    for source, target in seen:
        assert not source.exists()
        stored = json.loads(target.read_text(encoding="utf-8"))
        if kind == "turn":
            assert stored["turn_id"] == "deep"
        else:
            assert stored == payload


@pytest.mark.parametrize("failure", ["encode", "replace"])
def test_transport_cleanup_keeps_last_checkpoint(tmp_path, monkeypatch, failure):
    path = tmp_path / "checkpoint.json"
    original = b'{"revision":7}'
    path.write_bytes(original)

    def deny(*args):
        raise PermissionError("test")

    if failure == "replace":
        monkeypatch.setattr(os, "replace", deny)
    with pytest.raises(PermissionError if failure == "replace" else TypeError):
        DurableTransportStore._write_atomic(
            path, {"revision": 8, "payload": object() if failure == "encode" else "new"},
        )
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]
