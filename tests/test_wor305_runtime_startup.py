"""Canonical source-runtime startup accepts health and generation, not a port."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path

import pytest

from osia import runtime
from osia.utils import systemd_manager as manager


def _expected(root):
    return {
        "checkout_root": str(root),
        "entrypoint": str(root / "osia" / "server" / "server.py"),
        "executable": str(root / "venv" / "Scripts" / "python.exe"),
        "source_fingerprint": "generation-b",
    }


def _health(expected, *, pid=321):
    return {
        "status": "healthy",
        "service": "osia-mobile-server",
        "runtime": {
            "pid": pid,
            "checkout_root": expected["checkout_root"],
            "entrypoint": expected["entrypoint"],
            "executable": expected["executable"],
            "source_mode": "source",
            "source_fingerprint": expected["source_fingerprint"],
            "runtime_id": f"{pid}:{expected['source_fingerprint']}",
        },
    }


def test_source_fingerprint_is_stable_and_tracks_source_generation(tmp_path):
    (tmp_path / "osia" / "server").mkdir(parents=True)
    (tmp_path / "windows").mkdir()
    (tmp_path / "osia" / "runtime.py").write_text("generation = 'A'\n")
    (tmp_path / "osia" / "server" / "server.py").write_text("app = 'A'\n")
    (tmp_path / "windows" / "run_service.py").write_text("service = 'A'\n")
    (tmp_path / "start.bat").write_text("start A\n")

    first = runtime.source_tree_fingerprint(tmp_path)
    assert len(first) == 64
    assert runtime.source_tree_fingerprint(tmp_path) == first

    (tmp_path / "osia" / "server" / "server.py").write_text("app = 'B'\n")
    assert runtime.source_tree_fingerprint(tmp_path) != first


@pytest.mark.parametrize("change", [
    {"pid": 322},
    {"checkout_root": "C:/other/osia"},
    {"entrypoint": "C:/other/osia/server.py"},
    {"executable": "C:/Python/python.exe"},
    {"source_mode": "frozen"},
    {"source_fingerprint": "stale-generation"},
])
def test_health_requires_exact_pid_checkout_entrypoint_and_generation(tmp_path, change):
    expected = _expected(tmp_path)
    payload = _health(expected)
    payload["runtime"].update(change)
    assert not manager._server_health_matches_current_source(
        payload, owner_pid=321, expected=expected,
    )


def test_health_accepts_only_the_listener_pid_for_this_checkout(tmp_path):
    expected = _expected(tmp_path)
    assert manager._server_health_matches_current_source(
        _health(expected), owner_pid=321, expected=expected,
    )


def test_probe_accepts_current_source_and_rejects_stale_health(monkeypatch, tmp_path):
    expected = _expected(tmp_path)
    snapshot = [{
        "pid": 321, "ppid": 10, "create_time": time.time() - 10,
        "cmdline": ["python.exe", str(tmp_path / "osia/server/run_server.py")],
    }]
    monkeypatch.setattr(manager, "_win_listener_pids", lambda _ports: {321})
    monkeypatch.setattr(manager, "_win_process_snapshot", lambda: snapshot)
    monkeypatch.setattr(
        manager, "_win_is_service_owner", lambda _info, _kind: True,
    )
    monkeypatch.setattr(manager, "_read_local_server_health", lambda: _health(expected))
    assert manager._win_probe_source_server(expected)["kind"] == "current"

    monkeypatch.setattr(
        manager, "_read_local_server_health", lambda: {"_http_status": 404},
    )
    stale = manager._win_probe_source_server(expected)
    assert stale["kind"] == "stale"
    assert stale["owner_identities"] == {321: snapshot[0]["create_time"]}


def test_probe_fails_closed_for_an_unrelated_port_owner(monkeypatch, tmp_path):
    expected = _expected(tmp_path)
    snapshot = [{
        "pid": 999, "ppid": 1, "create_time": time.time(),
        "cmdline": ["unrelated.exe"],
    }]
    monkeypatch.setattr(manager, "_win_listener_pids", lambda _ports: {999})
    monkeypatch.setattr(manager, "_win_process_snapshot", lambda: snapshot)
    monkeypatch.setattr(
        manager, "_win_is_service_owner", lambda _info, _kind: False,
    )
    monkeypatch.setattr(
        manager, "_win_terminate_identities",
        lambda *_args, **_kwargs: pytest.fail("foreign owner must not be killed"),
    )
    assert manager._win_probe_source_server(expected)["kind"] == "foreign"


def _patch_source_ensure(monkeypatch, state, *, replacement=None, wait=True):
    expected = {"source_fingerprint": "generation-b"}
    monkeypatch.setattr(manager, "_expected_source_server_identity", lambda: expected)
    monkeypatch.setattr(manager, "_win_task_registered", lambda _task: True)
    monkeypatch.setattr(manager, "_win_probe_source_server", lambda _expected: state)
    monkeypatch.setattr(
        manager,
        "_wait_for_current_source_server",
        lambda _expected, _timeout: wait,
    )
    calls = []

    def replace(_task, _expected):
        calls.append(True)
        return bool(replacement)

    monkeypatch.setattr(manager, "_replace_source_server", replace)
    monkeypatch.setattr(
        manager, "_win_cleanup_duplicate_source_servers", lambda _ids: True,
    )
    return calls


def test_stale_canonical_runtime_is_replaced(monkeypatch):
    state = {"kind": "stale", "owner_identities": {1: 1.0}}
    calls = _patch_source_ensure(monkeypatch, state, replacement=True)
    assert manager._ensure_source_server_runtime("OSIA Server")
    assert calls == [True]


def test_duplicate_non_authoritative_runtime_is_cleaned_without_restart(monkeypatch):
    state = {
        "kind": "duplicate",
        "authoritative_pid": 1,
        "duplicate_identities": {2: 2.0},
    }
    calls = _patch_source_ensure(monkeypatch, state, replacement=True)
    assert manager._ensure_source_server_runtime("OSIA Server")
    assert calls == []


def test_healthy_current_runtime_is_reused_without_churn(monkeypatch):
    calls = _patch_source_ensure(monkeypatch, {"kind": "current"})
    assert manager._ensure_source_server_runtime("OSIA Server")
    assert calls == []


def test_foreign_or_unattributed_runtime_fails_closed(monkeypatch):
    for state in ({"kind": "foreign"}, {"kind": "unknown"}):
        calls = _patch_source_ensure(monkeypatch, state, replacement=True)
        assert not manager._ensure_source_server_runtime("OSIA Server")
        assert calls == []


def test_no_server_starts_task_then_requires_current_health(monkeypatch):
    state = {"kind": "stopped"}
    expected = {"source_fingerprint": "generation-b"}
    started = []
    monkeypatch.setattr(manager, "_expected_source_server_identity", lambda: expected)
    monkeypatch.setattr(manager, "_win_task_registered", lambda _task: True)
    monkeypatch.setattr(manager, "_win_probe_source_server", lambda _expected: state)
    monkeypatch.setattr(
        manager, "_start_server_task_if_idle",
        lambda _task: started.append(True) or True,
    )
    monkeypatch.setattr(manager, "_wait_for_current_source_server", lambda *_args: True)
    assert manager._ensure_source_server_runtime("OSIA Server")
    assert started == [True]


def test_start_failure_and_unhealthy_post_bind_never_return_success(monkeypatch):
    expected = {"source_fingerprint": "generation-b"}
    monkeypatch.setattr(manager, "_expected_source_server_identity", lambda: expected)
    monkeypatch.setattr(manager, "_win_task_registered", lambda _task: True)
    monkeypatch.setattr(manager, "_win_probe_source_server", lambda _expected: {"kind": "stopped"})
    monkeypatch.setattr(manager, "_start_server_task_if_idle", lambda _task: False)
    assert not manager._ensure_source_server_runtime("OSIA Server")

    monkeypatch.setattr(manager, "_start_server_task_if_idle", lambda _task: True)
    monkeypatch.setattr(manager, "_wait_for_current_source_server", lambda *_args: False)
    monkeypatch.setattr(manager, "_replace_source_server", lambda *_args: False)
    assert not manager._ensure_source_server_runtime("OSIA Server")


def test_supervisor_health_check_rejects_wrong_source_generation(monkeypatch, tmp_path):
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "windows" / "run_service.py"
    spec = importlib.util.spec_from_file_location("wor305_run_service", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "application_dir", lambda: tmp_path)
    monkeypatch.setattr(module, "_REPO", tmp_path)
    monkeypatch.setattr(module, "source_tree_fingerprint", lambda: "generation-b")

    class Response:
        status = 200

        def __init__(self, payload):
            self.payload = json.dumps(payload).encode()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return self.payload

    expected = _health({
        "checkout_root": str(tmp_path),
        "entrypoint": str(tmp_path / "osia" / "server" / "server.py"),
        "executable": str(tmp_path / "venv" / "Scripts" / "python.exe"),
        "source_fingerprint": "generation-b",
    })
    monkeypatch.setattr(module, "urlopen", lambda *_a, **_k: Response(expected))
    assert module._server_health_ready()
    expected["runtime"]["source_fingerprint"] = "generation-a"
    monkeypatch.setattr(module, "urlopen", lambda *_a, **_k: Response(expected))
    assert not module._server_health_ready()


def test_startup_readiness_windows_allow_bounded_recovery_to_finish():
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "windows" / "run_service.py"
    spec = importlib.util.spec_from_file_location("wor305_run_service_timeout", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)

    assert manager._SERVER_READY_TIMEOUT == 240.0
    assert manager._SERVER_STARTUP_GRACE_SEC >= manager._SERVER_READY_TIMEOUT
    assert module._HANG_TIMEOUT > manager._SERVER_READY_TIMEOUT


def test_health_endpoint_exposes_current_runtime_generation():
    from osia.server import server

    paths = {getattr(route, "path", None) for route in server.app.routes}
    assert "/health" in paths
    payload = asyncio.run(server.health())
    assert payload["status"] == "healthy"
    assert payload["runtime"]["pid"] > 0
    assert payload["runtime"]["source_fingerprint"] == runtime.source_tree_fingerprint()


def test_two_concurrent_start_checks_share_one_replacement(monkeypatch, tmp_path):
    lock = threading.Lock()
    replacements = []
    state = {"kind": "stale"}

    class Mutex:
        def __init__(self):
            self.held = False

        def acquire(self, timeout):
            self.held = lock.acquire(timeout=timeout)
            return self.held

        def close(self):
            if self.held:
                self.held = False
                lock.release()

    monkeypatch.setattr(manager, "_IS_WINDOWS", True)
    monkeypatch.setattr(manager, "is_frozen", lambda: False)
    monkeypatch.setattr(manager, "_SERVER_DISABLED_MARKER", tmp_path / "disabled")
    monkeypatch.setattr(manager, "_new_server_ensure_mutex", Mutex)
    monkeypatch.setattr(manager, "_expected_source_server_identity", lambda: {"source_fingerprint": "B"})
    monkeypatch.setattr(manager, "_win_task_registered", lambda _task: True)

    def ensure_source(_task):
        if state["kind"] == "stale":
            replacements.append(True)
            time.sleep(0.05)
            state["kind"] = "current"
        return state["kind"] == "current"

    monkeypatch.setattr(manager, "_ensure_source_server_runtime", ensure_source)
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(
            lambda _index: manager.ensure_service_running("osia-server.service"),
            range(2),
        ))
    assert results == [True, True]
    assert replacements == [True]


def test_start_batch_keeps_canonical_detached_launcher_and_readiness_message():
    root = Path(__file__).resolve().parents[1]
    script = (root / "start.bat").read_text(encoding="utf-8")
    assert '"%VENV_PY%" -m osia.relaunch --launch-desktop' in script
    assert "Verification du serveur canonique" in script
    assert "Runtime canonique sain" in script
