"""Child-isolated native WGC lifecycle matrix for WOR-289.

This probe captures only an OSIA-controlled local fixture. It never emits
mouse or keyboard input and never prints pixels.
"""

from __future__ import annotations

import argparse
import ctypes
import gc
import json
import os
import subprocess
import sys
import threading
import time
from typing import Any


_CHILD_MODES = (
    "current_restart",
    "current_restart_gc",
    "current_restart_live_callers",
    "wait_restart",
    "persistent_restart",
    "persistent_120",
    "persistent_close",
)


def _emit(event: str, **payload: Any) -> None:
    print(json.dumps(
        {"event": event, **payload},
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ), flush=True)


def _owned_pixels(frame):
    pixels = frame.frame_buffer.copy()
    shape = getattr(pixels, "shape", ())
    if (
        len(shape) != 3
        or int(shape[0]) <= 0
        or int(shape[1]) <= 0
        or int(shape[2]) < 4
    ):
        raise RuntimeError("invalid_wgc_frame")
    return pixels


def _current_restart(hwnd: int, *, collect_between: bool = False) -> dict[str, Any]:
    from windows_capture import WindowsCapture
    from osia import desktop_scene

    original = WindowsCapture.start_free_threaded
    counts = {"capture_start_count": 0, "successful_frame_count": 0,
              "teardown_completed_count": 0}

    def start(capture):
        counts["capture_start_count"] += 1
        _emit("capture_start", sequence=counts["capture_start_count"])
        return original(capture)

    WindowsCapture.start_free_threaded = start
    try:
        for sequence in (1, 2):
            image, _provenance = desktop_scene._capture_window_graphics_image(
                hwnd,
            )
            counts["successful_frame_count"] += 1
            counts["teardown_completed_count"] += 1
            _emit(
                "snapshot_complete",
                sequence=sequence,
                width=int(image.width),
                height=int(image.height),
            )
            del image
            if sequence == 1 and collect_between:
                collected = gc.collect()
                _emit("garbage_collected", object_count=int(collected))
    finally:
        WindowsCapture.start_free_threaded = original
    return counts


def _current_restart_live_callers(hwnd: int) -> dict[str, Any]:
    from concurrent.futures import ThreadPoolExecutor
    from windows_capture import WindowsCapture
    from osia import desktop_scene

    original = WindowsCapture.start_free_threaded
    lock = threading.Lock()
    counts = {"capture_start_count": 0, "successful_frame_count": 0,
              "teardown_completed_count": 0}

    def start(capture):
        with lock:
            counts["capture_start_count"] += 1
            sequence = counts["capture_start_count"]
        _emit("capture_start", sequence=sequence)
        return original(capture)

    def capture_once():
        image, _provenance = desktop_scene._capture_window_graphics_image(hwnd)
        del image
        with lock:
            counts["successful_frame_count"] += 1
            counts["teardown_completed_count"] += 1

    WindowsCapture.start_free_threaded = start
    first = ThreadPoolExecutor(max_workers=1)
    second = ThreadPoolExecutor(max_workers=1)
    try:
        first.submit(capture_once).result(timeout=5.0)
        second.submit(capture_once).result(timeout=5.0)
    finally:
        first.shutdown(wait=True)
        second.shutdown(wait=True)
        WindowsCapture.start_free_threaded = original
    return counts


def _one_waited_session(hwnd: int, sequence: int) -> dict[str, int]:
    from windows_capture import WindowsCapture

    ready = threading.Event()
    owned = {"pixels": None, "successful_frame_count": 0}
    capture = WindowsCapture(cursor_capture=False, window_hwnd=int(hwnd))

    @capture.event
    def on_frame_arrived(frame, capture_control):
        owned["pixels"] = _owned_pixels(frame)
        owned["successful_frame_count"] += 1
        capture_control.stop()
        ready.set()

    @capture.event
    def on_closed():
        ready.set()

    _emit("capture_start", sequence=sequence)
    control = capture.start_free_threaded()
    if not ready.wait(2.0):
        control.stop()
        control.wait()
        raise RuntimeError("waited_session_frame_timeout")
    control.stop()
    control.wait()
    if not control.is_finished():
        raise RuntimeError("waited_session_not_finished")
    if owned["pixels"] is None:
        raise RuntimeError("waited_session_no_owned_frame")
    owned["pixels"] = None
    capture.frame_handler = None
    capture.closed_handler = None
    del control
    del capture
    gc.collect()
    _emit("teardown_complete", sequence=sequence)
    return {"successful_frame_count": int(owned["successful_frame_count"])}


def _wait_restart(hwnd: int) -> dict[str, Any]:
    frames = 0
    for sequence in (1, 2):
        result = _one_waited_session(hwnd, sequence)
        frames += int(result["successful_frame_count"] > 0)
    return {
        "capture_start_count": 2,
        "successful_frame_count": frames,
        "teardown_completed_count": 2,
    }


def _persistent(hwnd: int, requests: int) -> dict[str, Any]:
    from osia import desktop_scene

    bounds = desktop_scene._window_bounds(hwnd)
    if bounds is None:
        raise RuntimeError("persistent_window_bounds_unavailable")
    session = desktop_scene.PersistentWgcWindowCapture(hwnd)
    _emit("capture_start", sequence=1)
    sequence = 0
    length = int(ctypes.windll.user32.GetWindowTextLengthW(int(hwnd)))
    title = ctypes.create_unicode_buffer(max(1, length + 1))
    ctypes.windll.user32.GetWindowTextW(int(hwnd), title, len(title))
    original_title = title.value
    try:
        for request in range(1, requests + 1):
            if request > 1:
                if not ctypes.windll.user32.SetWindowTextW(
                    int(hwnd), f"OSIA WGC Stress {request % 2}",
                ):
                    raise RuntimeError("persistent_fixture_update_failed")
            image, _method, provenance = session.snapshot(bounds)
            next_sequence = int(
                provenance.get("wgc_session_sequence") or 0
            )
            if next_sequence <= sequence:
                raise RuntimeError("persistent_sequence_not_fresh")
            sequence = next_sequence
            del image
            if request in {1, requests}:
                _emit("snapshot_complete", request=request, sequence=sequence)
    finally:
        ctypes.windll.user32.SetWindowTextW(int(hwnd), original_title)
        session.close()
        _emit("teardown_complete", sequence=1)
    lifecycle = session.lifecycle_snapshot()
    return {
        "capture_start_count": lifecycle["capture_start_count"],
        "successful_frame_count": requests,
        "teardown_completed_count": lifecycle["capture_stop_count"],
        "last_sequence": sequence,
        "bounded_latest_frame": lifecycle["latest_frame_retained"] is False,
    }


def _persistent_restart(hwnd: int) -> dict[str, Any]:
    from osia import desktop_scene

    bounds = desktop_scene._window_bounds(hwnd)
    if bounds is None:
        raise RuntimeError("persistent_window_bounds_unavailable")
    starts = 0
    stops = 0
    frames = 0
    for sequence in (1, 2):
        session = desktop_scene.PersistentWgcWindowCapture(hwnd)
        _emit("capture_start", sequence=sequence)
        image, _method, _provenance = session.snapshot(bounds)
        del image
        frames += 1
        session.close()
        lifecycle = session.lifecycle_snapshot()
        starts += int(lifecycle.get("capture_start_count") or 0)
        stops += int(lifecycle.get("capture_stop_count") or 0)
        _emit("teardown_complete", sequence=sequence)
    return {
        "capture_start_count": starts,
        "successful_frame_count": frames,
        "teardown_completed_count": stops,
    }


def _persistent_close(hwnd: int) -> dict[str, Any]:
    from osia import desktop_scene

    bounds = desktop_scene._window_bounds(hwnd)
    if bounds is None:
        raise RuntimeError("persistent_window_bounds_unavailable")
    session = desktop_scene.PersistentWgcWindowCapture(hwnd)
    _emit("capture_start", sequence=1)
    image, _method, provenance = session.snapshot(bounds)
    sequence = int(provenance.get("wgc_session_sequence") or 0)
    del image
    _emit("snapshot_complete", request=1, sequence=sequence)
    closed = session.wait_closed(3.0)
    session.close()
    _emit("teardown_complete", sequence=1)
    lifecycle = session.lifecycle_snapshot()
    return {
        "capture_start_count": lifecycle["capture_start_count"],
        "successful_frame_count": 1,
        "teardown_completed_count": lifecycle["capture_stop_count"],
        "last_sequence": sequence,
        "window_closed_observed": bool(closed),
    }


def _run_child(mode: str, hwnd: int) -> int:
    _emit("child_start", mode=mode, hwnd_present=bool(hwnd))
    if mode == "current_restart":
        result = _current_restart(hwnd)
    elif mode == "current_restart_gc":
        result = _current_restart(hwnd, collect_between=True)
    elif mode == "current_restart_live_callers":
        result = _current_restart_live_callers(hwnd)
    elif mode == "wait_restart":
        result = _wait_restart(hwnd)
    elif mode == "persistent_restart":
        result = _persistent_restart(hwnd)
    elif mode == "persistent_120":
        result = _persistent(hwnd, 120)
    elif mode == "persistent_close":
        result = _persistent_close(hwnd)
    else:
        raise ValueError("invalid_wgc_child_mode")
    _emit("child_result", mode=mode, passed=True, **result)
    return 0


def _parse_child_lines(stdout: str) -> list[dict[str, Any]]:
    events = []
    for line in str(stdout or "").splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            events.append(value)
    return events


def _parent_case(mode: str) -> dict[str, Any]:
    from osia.wor289_v4_probe import _V4FixtureProcess

    with _V4FixtureProcess("safe-click") as fixture:
        fixture.focus()
        command = [
            sys.executable,
            "-m",
            "osia.wor289_wgc_lifecycle_probe",
            "--child-mode",
            mode,
            "--hwnd",
            str(fixture.hwnd),
        ]
        environment = dict(os.environ)
        environment["PYTHONFAULTHANDLER"] = "1"
        try:
            if mode == "persistent_close":
                process = subprocess.Popen(
                    command,
                    cwd=os.getcwd(),
                    env=environment,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                lines: list[str] = []
                target_ready = threading.Event()

                def read_stdout():
                    for line in process.stdout or ():
                        lines.append(line)
                        try:
                            event = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if event.get("event") == "snapshot_complete":
                            target_ready.set()

                reader = threading.Thread(target=read_stdout, daemon=True)
                reader.start()
                if not target_ready.wait(8.0):
                    process.kill()
                    raise RuntimeError("persistent_close_snapshot_timeout")
                fixture.close()
                try:
                    exit_code = int(process.wait(timeout=8.0))
                    timed_out = False
                except subprocess.TimeoutExpired:
                    process.kill()
                    exit_code = -1
                    timed_out = True
                reader.join(timeout=2.0)
                stdout = "".join(lines)
                stderr = (process.stderr.read() if process.stderr else "")
            else:
                completed = subprocess.run(
                    command,
                    cwd=os.getcwd(),
                    env=environment,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=20.0,
                )
                exit_code = int(completed.returncode)
                stdout = completed.stdout
                stderr = completed.stderr
                timed_out = False
        except subprocess.TimeoutExpired as exc:
            exit_code = -1
            stdout = str(exc.stdout or "")
            stderr = str(exc.stderr or "")
            timed_out = True
        events = _parse_child_lines(stdout)
        result = next(
            (
                event for event in reversed(events)
                if event.get("event") == "child_result"
            ),
            {},
        )
        return {
            "mode": mode,
            "child_command": "python -m osia.wor289_wgc_lifecycle_probe",
            "exit_code": exit_code,
            "timed_out": timed_out,
            "fatal_access_violation": bool(
                exit_code in {-1073741819, 3221225477}
                or "access violation" in stderr.casefold()
            ),
            "capture_start_count": sum(
                1 for event in events if event.get("event") == "capture_start"
            ),
            "successful_frame_count": int(
                result.get("successful_frame_count") or sum(
                    1 for event in events
                    if event.get("event") == "snapshot_complete"
                )
            ),
            "teardown_completed_count": int(
                result.get("teardown_completed_count") or sum(
                    1 for event in events
                    if event.get("event") == "teardown_complete"
                )
            ),
            "result": {
                key: value for key, value in result.items()
                if key not in {"event", "mode"}
            },
        }


def run_matrix() -> dict[str, Any]:
    if sys.platform != "win32":
        return {"passed": False, "reason_code": "wgc_probe_requires_win32"}
    cases = [_parent_case(mode) for mode in _CHILD_MODES]
    return {
        "record": "wor289_wgc_native_lifecycle_matrix",
        "passed": all(
            case["exit_code"] == 0 and not case["timed_out"]
            for case in cases
        ),
        "cases": cases,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child-mode", choices=_CHILD_MODES)
    parser.add_argument("--hwnd", type=int, default=0)
    args = parser.parse_args(argv)
    if args.child_mode:
        if args.hwnd <= 0:
            raise SystemExit(2)
        return _run_child(args.child_mode, args.hwnd)
    report = run_matrix()
    print(json.dumps(report, ensure_ascii=True, sort_keys=True), flush=True)
    return 0 if report.get("passed") is True else 1


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    raise SystemExit(main())


__all__ = ["run_matrix"]
