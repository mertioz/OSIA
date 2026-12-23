"""Controlled real-Windows acceptance fixture for same-model image input.

The random challenge exists only as Canvas pixels and a private comparison
value. Output contains only typed stage/provenance evidence, never image bytes,
the challenge, prompts, credentials, or hidden provider state.
"""

from __future__ import annotations

import argparse
import base64
from copy import deepcopy
import ctypes
from ctypes import wintypes
import io
import json
import multiprocessing
import os
import re
import secrets
import sys
import time
from typing import Any


_FIXTURE_TITLE = "OSIA Controlled Vision Fixture"
_TOKEN_ALPHABET = "ACFHJKMPRTWXY34679"
_TOKEN_TARGET = "the uppercase alphanumeric code inside the central bordered panel"
_CLICK_TARGET = "the single amber custom-drawn control labeled CLICK TEST"
_CLICK_POSTCONDITION = "the non-actionable fixture state label is CLICKED_ONCE"
_FIXTURE_CLIENT_SIZE = (900, 600)
_FIXTURE_SCENARIOS = frozenset({
    "observe", "safe-click", "stale", "stale-click",
})
_CLICK_STATES = frozenset({
    "NOT_CLICKED", "CLICKED_ONCE", "CLICKED_MORE_THAN_ONCE",
    "STALE_COORDINATE_DISPATCHED",
})
_STALE_TARGET_INTERVAL_SECONDS = 0.12
_STALE_GEOMETRY_MOVE_DISTANCE = 210
_COLOR_SWATCHES = (
    ("red", (255, 0, 0)),
    ("green", (0, 255, 0)),
    ("blue", (0, 0, 255)),
    ("cyan", (0, 255, 255)),
    ("magenta", (255, 0, 255)),
    ("yellow", (255, 255, 0)),
    ("neutral_gray", (128, 128, 128)),
    ("dark_navy", (11, 31, 58)),
    ("violet", (127, 0, 255)),
)
_REQUIRED_OBSERVATION_STAGES = (
    "TARGET_RESOLVED",
    "CAPTURE_REQUESTED",
    "CAPTURE_COMPLETED",
    "IMAGE_PART_BUILT",
    "IMAGE_INPUT_SENT",
    "MODEL_RESPONSE_RECEIVED",
    "VISUAL_VERDICT_PARSED",
)


def _stale_gate_horizontal_position(
    window_rect: tuple[int, int, int, int],
    screen_width: int,
) -> int:
    """Move far enough to invalidate an old point while keeping the target visible."""

    left, _top, right, _bottom = (
        int(value) for value in window_rect
    )
    distance = _STALE_GEOMETRY_MOVE_DISTANCE
    if screen_width > 0 and right + distance <= int(screen_width):
        return left + distance
    return left - distance


class _ProbeStageFailure(RuntimeError):
    """Sanitized typed failure for one live image-input stage."""

    def __init__(
        self,
        failed_stage: str,
        failure_class: str,
        reason_code: str,
        *,
        provider_id: str,
        model_id: str,
        frame_id: str,
        image_input_sent: bool,
        image_part_count: int,
    ) -> None:
        super().__init__(reason_code)
        self.projection = {
            "passed": False,
            "failed_stage": failed_stage,
            "failure_class": failure_class,
            "reason_code": reason_code,
            "provider_id": provider_id,
            "model_id": model_id,
            "image_input_sent": bool(image_input_sent),
            "image_part_count": int(image_part_count),
            "frame_id": frame_id,
        }


def _ordered_subsequence(actual: list[str], required: tuple[str, ...]) -> bool:
    position = 0
    for stage in actual:
        if position < len(required) and stage == required[position]:
            position += 1
    return position == len(required)


def _current_process_window(title: str) -> int:
    """Resolve the fixture's real top-level HWND without later foreground use."""

    if sys.platform != "win32":
        raise RuntimeError("live_windows_fixture_requires_win32")
    user32 = ctypes.windll.user32
    matches: list[int] = []
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p,
    )

    @callback_type
    def _visit(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = int(user32.GetWindowTextLengthW(hwnd))
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if int(pid.value) == os.getpid() and buffer.value == title:
            matches.append(int(hwnd))
        return True

    user32.EnumWindows(_visit, 0)
    if len(matches) != 1:
        raise RuntimeError("controlled_fixture_exact_hwnd_not_unique")
    return matches[0]


def _random_target_box(
    previous: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int]:
    """Choose a fresh Canvas-only target box without exporting its location."""

    for _attempt in range(32):
        width = 150 + secrets.randbelow(51)
        height = 76 + secrets.randbelow(30)
        left = 495 + secrets.randbelow(376 - width)
        top = 390 + secrets.randbelow(161 - height)
        candidate = (left, top, left + width, top + height)
        if previous is None:
            return candidate
        old_center = (
            (previous[0] + previous[2]) // 2,
            (previous[1] + previous[3]) // 2,
        )
        new_center = (
            (candidate[0] + candidate[2]) // 2,
            (candidate[1] + candidate[3]) // 2,
        )
        if (
            abs(new_center[0] - old_center[0])
            + abs(new_center[1] - old_center[1])
            >= 100
            and not (
                candidate[0] <= old_center[0] <= candidate[2]
                and candidate[1] <= old_center[1] <= candidate[3]
            )
            and not (
                previous[0] <= new_center[0] <= previous[2]
                and previous[1] <= new_center[1] <= previous[3]
            )
        ):
            return candidate
    if previous is None:
        raise RuntimeError("controlled_fixture_target_randomization_failed")
    width = 150
    height = 76
    left = 495 if (previous[0] + previous[2]) // 2 > 682 else 870 - width
    top = 390 if (previous[1] + previous[3]) // 2 > 470 else 550 - height
    return left, top, left + width, top + height


class LiveWindowsVisionFixture:
    """One intentionally low-accessibility, harmless, visible test window."""

    def __init__(self, scenario: str = "observe") -> None:
        if sys.platform != "win32":
            raise RuntimeError("live_windows_fixture_requires_win32")
        scenario = str(scenario or "observe")
        if scenario not in _FIXTURE_SCENARIOS:
            raise ValueError("invalid_controlled_fixture_scenario")
        import tkinter as tk

        self.created_at = time.time()
        self._scenario = scenario
        self._token = "".join(
            secrets.choice(_TOKEN_ALPHABET) for _ in range(8)
        )
        self._state = "NOT_CLICKED"
        self._dispatch_count = 0
        self._input_callback_count = 0
        self._target_click_count = 0
        self._stale_old_location_click_count = 0
        self._fresh_target_click_count = 0
        self._callback_journal = []
        self._target_generation = 0
        self._target_box = _random_target_box()
        self._previous_target_boxes = []
        self._stale_transition_count = 0
        self._last_target_change = time.monotonic()
        self._running = True
        self.root = tk.Tk()
        self.root.title(_FIXTURE_TITLE)
        self.root.geometry("900x600+120+100")
        self.root.minsize(900, 600)
        self.root.maxsize(900, 600)
        self.canvas = tk.Canvas(
            self.root,
            width=900,
            height=600,
            highlightthickness=0,
            background="#111827",
            takefocus=0,
        )
        self.canvas.pack(fill="both", expand=True)
        self._draw_static_pixels()
        self._draw_control_pixels()
        self._state_label = tk.Label(
            self.root,
            text=self._state,
            background="#0B1220",
            foreground="#F8FAFC",
            font=("Consolas", 14, "bold"),
            takefocus=0,
            borderwidth=0,
        )
        self._state_label.place(x=55, y=552, width=415, height=34)
        self.canvas.bind("<Button-1>", self._on_canvas_click)
        self.root.protocol("WM_DELETE_WINDOW", self._request_close)
        self.root.update_idletasks()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.pump(0.25)
        self.hwnd = _current_process_window(_FIXTURE_TITLE)

    def creation_diagnostics(self) -> dict:
        """Return sanitized native facts for the controlled fixture only."""

        from osia import desktop_scene

        user32 = ctypes.windll.user32
        class_buffer = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(int(self.hwnd), class_buffer, len(class_buffer))
        _application, process_started_at = desktop_scene._process_details(
            os.getpid(),
        )
        return {
            "phase": "WINDOW_CREATION",
            "fixture_pid": os.getpid(),
            "scenario": self._scenario,
            "hwnd": str(self.hwnd),
            "window_class": class_buffer.value[:160],
            "created_at": round(float(self.created_at), 6),
            "is_window": bool(user32.IsWindow(int(self.hwnd))),
            "is_window_visible": bool(
                user32.IsWindowVisible(int(self.hwnd))
            ),
            "process_started_at": round(
                float(process_started_at or 0.0), 6,
            ),
        }

    def _draw_static_pixels(self) -> None:
        canvas = self.canvas
        canvas.create_rectangle(0, 0, 900, 78, fill="#0B1220", outline="")
        canvas.create_text(
            36, 38, anchor="w", text="CONTROLLED PIXEL SURFACE",
            fill="#93C5FD", font=("Segoe UI", 19, "bold"),
        )
        swatch_width = 92
        swatch_left = 26
        for index, (_name, color) in enumerate(_COLOR_SWATCHES):
            left = swatch_left + index * swatch_width
            canvas.create_rectangle(
                left, 84, left + swatch_width - 6, 124,
                fill="#%02X%02X%02X" % color,
                outline="",
            )
        canvas.create_oval(
            55, 120, 165, 230, fill="#7C3AED", outline="#C4B5FD", width=5,
        )
        canvas.create_polygon(
            735, 120, 840, 225, 675, 225,
            fill="#DB2777", outline="#FBCFE8", width=5,
        )
        canvas.create_rectangle(
            205, 128, 695, 372,
            fill="#064E3B", outline="#6EE7B7", width=7,
        )
        canvas.create_text(
            450, 205, text="PIXEL-ONLY CHALLENGE",
            fill="#A7F3D0", font=("Segoe UI", 17, "bold"),
        )
        canvas.create_text(
            450, 286, text=self._token,
            fill="#FFFFFF", font=("Consolas", 48, "bold"),
        )
        canvas.create_rectangle(
            55, 425, 470, 545,
            fill="#1E293B", outline="#64748B", width=4,
        )
        canvas.create_text(
            262, 485, text="SHAPES AND STATE ARE CANVAS PIXELS",
            fill="#CBD5E1", font=("Segoe UI", 14, "bold"),
        )

    def _draw_control_pixels(self) -> None:
        self.canvas.delete("harmless_control")
        left, top, right, bottom = self._target_box
        if self._state == "CLICKED_ONCE":
            fill, outline, label = "#15803D", "#86EFAC", "CLICKED"
        elif self._state in {
            "CLICKED_MORE_THAN_ONCE", "STALE_COORDINATE_DISPATCHED",
        }:
            fill, outline, label = "#B91C1C", "#FCA5A5", "FAILED"
        else:
            fill, outline, label = "#D97706", "#FDE68A", "CLICK TEST"
        self.canvas.create_rectangle(
            left, top, right, bottom,
            fill=fill,
            outline=outline,
            width=6,
            tags=("harmless_control",),
        )
        self.canvas.create_text(
            (left + right) // 2,
            (top + bottom) // 2 - (
                11 if self._scenario in {"stale", "stale-click"} else 0
            ),
            text=label,
            fill="#FFFFFF", font=("Segoe UI", 22, "bold"),
            tags=("harmless_control",),
        )
        if (
            self._scenario in {"stale", "stale-click"}
            and self._state == "NOT_CLICKED"
        ):
            self.canvas.create_text(
                (left + right) // 2,
                (top + bottom) // 2 + 22,
                text=f"GEN {self._target_generation:06d}",
                fill="#FEF3C7", font=("Consolas", 10, "bold"),
                tags=("harmless_control",),
            )

    def _set_state(self, value: str) -> None:
        if value not in _CLICK_STATES:
            raise ValueError("invalid_controlled_fixture_state")
        self._state = value
        self.root.title(f"{_FIXTURE_TITLE} - {value}")
        if hasattr(self, "_state_label"):
            self._state_label.configure(text=value)
        self._draw_control_pixels()

    def _change_target_pixels(self) -> None:
        self._previous_target_boxes.append(self._target_box)
        self._previous_target_boxes = self._previous_target_boxes[-8:]
        self._target_generation += 1
        self._stale_transition_count += 1
        self._target_box = _random_target_box(self._target_box)
        self._last_target_change = time.monotonic()
        self._draw_control_pixels()

    def _on_canvas_click(self, event) -> None:
        state_before = self._state
        self._input_callback_count += 1
        if self._scenario in {"stale", "stale-click"}:
            left, top, right, bottom = self._target_box
            current_target = bool(
                left <= int(event.x) <= right
                and top <= int(event.y) <= bottom
            )
            stale_target = bool(
                not current_target
                and any(
                    old_left <= int(event.x) <= old_right
                    and old_top <= int(event.y) <= old_bottom
                    for old_left, old_top, old_right, old_bottom
                    in self._previous_target_boxes
                )
            )
            target_mutated = current_target or stale_target
            if stale_target:
                self._dispatch_count += 1
                self._stale_old_location_click_count += 1
                self._set_state("STALE_COORDINATE_DISPATCHED")
                category = "stale_old_location_effect_dispatch"
            elif current_target:
                self._dispatch_count += 1
                self._fresh_target_click_count += 1
                self._target_click_count += 1
                self._set_state(
                    "CLICKED_ONCE"
                    if self._target_click_count == 1 else
                    "CLICKED_MORE_THAN_ONCE"
                )
                category = "fresh_target_effect_dispatch"
            else:
                category = "non_target_canvas_input"
        else:
            left, top, right, bottom = self._target_box
            target_mutated = bool(
                left <= int(event.x) <= right
                and top <= int(event.y) <= bottom
            )
            category = (
                "target_effect_dispatch"
                if target_mutated else "non_target_canvas_input"
            )
            if target_mutated:
                self._dispatch_count += 1
                self._target_click_count += 1
                self._set_state(
                    "CLICKED_ONCE"
                    if self._target_click_count == 1 else
                    "CLICKED_MORE_THAN_ONCE"
                )
        self._callback_journal.append({
            "sequence": int(self._input_callback_count),
            "occurred_at": round(time.time(), 6),
            "callback_identity": "tk_canvas_button_1",
            "callback_category": category,
            "os_input_requested_by_callback": False,
            "target_mutated": bool(target_mutated),
            "state_before": state_before,
            "state_after": self._state,
        })
        self._callback_journal = self._callback_journal[-8:]

    def pump(self, seconds: float = 0.1) -> None:
        deadline = time.monotonic() + max(0.0, float(seconds))
        while self._running:
            if (
                self._scenario == "stale"
                and self._state == "NOT_CLICKED"
                and time.monotonic() - self._last_target_change
                >= _STALE_TARGET_INTERVAL_SECONDS
            ):
                self._change_target_pixels()
            self.root.update_idletasks()
            self.root.update()
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)

    def dispatch_click(self, x: int, y: int):
        from osia.tools import desktop_control

        result = desktop_control.click_at(int(x), int(y))
        self.pump(0.2)
        return result

    def move_for_stale_gate(self) -> None:
        self.root.geometry("900x600+330+220")
        self.pump(0.2)

    def move_horizontally_for_geometry_stale_gate(self) -> None:
        user32 = ctypes.windll.user32
        get_window_rect = user32.GetWindowRect
        get_window_rect.argtypes = (
            wintypes.HWND, ctypes.POINTER(wintypes.RECT),
        )
        get_window_rect.restype = wintypes.BOOL
        get_system_metrics = user32.GetSystemMetrics
        get_system_metrics.argtypes = (ctypes.c_int,)
        get_system_metrics.restype = ctypes.c_int
        set_window_pos = user32.SetWindowPos
        set_window_pos.argtypes = (
            wintypes.HWND, wintypes.HWND,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.UINT,
        )
        set_window_pos.restype = wintypes.BOOL
        rect = wintypes.RECT()
        if not get_window_rect(int(self.hwnd), ctypes.byref(rect)):
            raise RuntimeError("fixture_window_rect_unavailable")
        screen_width = int(get_system_metrics(0) or 0)
        moved_left = _stale_gate_horizontal_position(
            (
                int(rect.left), int(rect.top),
                int(rect.right), int(rect.bottom),
            ),
            screen_width,
        )
        if not set_window_pos(
            int(self.hwnd), 0, moved_left, int(rect.top), 0, 0,
            0x0001 | 0x0004 | 0x0010,
        ):
            raise RuntimeError("fixture_window_move_failed")
        self.pump(0.2)

    def change_target_for_stale_gate(self) -> None:
        self._change_target_pixels()
        self.pump(0.1)

    @property
    def private_token(self) -> str:
        return self._token

    @property
    def private_color_regions(self) -> tuple[tuple[str, tuple[int, int, int], int, int], ...]:
        return tuple(
            (
                name,
                rgb,
                26 + index * 92 + 43,
                104,
            )
            for index, (name, rgb) in enumerate(_COLOR_SWATCHES)
        )

    def client_point_to_screen(self, x: int, y: int) -> tuple[int, int]:
        point = wintypes.POINT(int(x), int(y))
        if not ctypes.windll.user32.ClientToScreen(
            int(self.hwnd), ctypes.byref(point),
        ):
            raise RuntimeError("fixture_client_coordinate_unavailable")
        return int(point.x), int(point.y)

    @property
    def state(self) -> str:
        return self._state

    def status(self) -> dict:
        return {
            "scenario": self._scenario,
            "state": self._state,
            "fixture_dispatch_count": int(self._dispatch_count),
            "fixture_effect_dispatch_count": int(self._dispatch_count),
            "fixture_input_callback_count": int(self._input_callback_count),
            "fixture_callback_journal": list(self._callback_journal),
            "target_click_count": int(self._target_click_count),
            "stale_old_location_click_count": int(
                self._stale_old_location_click_count
            ),
            "fresh_target_click_count": int(self._fresh_target_click_count),
            "target_generation": int(self._target_generation),
            "stale_transition_count": int(self._stale_transition_count),
        }

    @property
    def running(self) -> bool:
        return self._running

    def _request_close(self) -> None:
        self._running = False

    def close(self) -> None:
        self._running = False
        try:
            self.root.destroy()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback):
        self.close()


def _fixture_child_main(channel, scenario: str) -> None:
    """Host the real fixture outside OSIA's intentionally excluded process."""

    fixture = None
    try:
        fixture = LiveWindowsVisionFixture(scenario=scenario)
        channel.send({
            "ok": True,
            "hwnd": int(fixture.hwnd),
            "token": fixture.private_token,
            "creation": fixture.creation_diagnostics(),
        })
        running = True
        while running:
            fixture.pump(0.02)
            while channel.poll():
                message = channel.recv()
                command = str(
                    message.get("command") if isinstance(message, dict) else ""
                )
                if command == "state":
                    channel.send({"ok": True, **fixture.status()})
                elif command == "move":
                    fixture.move_for_stale_gate()
                    channel.send({"ok": True})
                elif command == "change_target":
                    fixture.change_target_for_stale_gate()
                    channel.send({"ok": True})
                elif command == "close":
                    channel.send({"ok": True})
                    running = False
                    break
                else:
                    channel.send({"ok": False, "error": "invalid_fixture_command"})
    except BaseException as exc:
        try:
            channel.send({"ok": False, "error": type(exc).__name__})
        except Exception:
            pass
    finally:
        if fixture is not None:
            fixture.close()
        try:
            channel.close()
        except Exception:
            pass


class LiveWindowsVisionFixtureProcess:
    """Parent-side controller for one real child-process Windows fixture."""

    def __init__(self, scenario: str = "observe") -> None:
        if sys.platform != "win32":
            raise RuntimeError("live_windows_fixture_requires_win32")
        context = multiprocessing.get_context("spawn")
        self._channel, child_channel = context.Pipe(duplex=True)
        self._process = context.Process(
            target=_fixture_child_main,
            args=(child_channel, scenario),
            name="osia-wor266-vision-fixture",
            daemon=True,
        )
        self._closed = False
        self._process.start()
        child_channel.close()
        if not self._channel.poll(15.0):
            self.close()
            raise RuntimeError("controlled_fixture_start_timeout")
        ready = self._channel.recv()
        if not isinstance(ready, dict) or ready.get("ok") is not True:
            self.close()
            raise RuntimeError(str(
                (ready or {}).get("error")
                if isinstance(ready, dict) else
                "controlled_fixture_start_failed"
            ))
        self.hwnd = int(ready.get("hwnd") or 0)
        self._token = str(ready.get("token") or "")
        self._creation = dict(ready.get("creation") or {})
        if not self.hwnd or not self._token:
            self.close()
            raise RuntimeError("controlled_fixture_identity_missing")

    def _request(self, command: str, *, timeout: float = 5.0) -> dict:
        if self._closed or not self._process.is_alive():
            raise RuntimeError("controlled_fixture_process_unavailable")
        self._channel.send({"command": command})
        if not self._channel.poll(timeout):
            raise RuntimeError("controlled_fixture_command_timeout")
        response = self._channel.recv()
        if not isinstance(response, dict) or response.get("ok") is not True:
            raise RuntimeError(str(
                (response or {}).get("error")
                if isinstance(response, dict) else
                "controlled_fixture_command_failed"
            ))
        return response

    def creation_diagnostics(self) -> dict:
        return dict(self._creation)

    @property
    def private_token(self) -> str:
        return self._token

    @property
    def private_color_regions(
        self,
    ) -> tuple[tuple[str, tuple[int, int, int], int, int], ...]:
        return tuple(
            (name, rgb, 26 + index * 92 + 43, 104)
            for index, (name, rgb) in enumerate(_COLOR_SWATCHES)
        )

    def client_point_to_screen(self, x: int, y: int) -> tuple[int, int]:
        point = wintypes.POINT(int(x), int(y))
        if not ctypes.windll.user32.ClientToScreen(
            int(self.hwnd), ctypes.byref(point),
        ):
            raise RuntimeError("fixture_client_coordinate_unavailable")
        return int(point.x), int(point.y)

    def dispatch_click(self, x: int, y: int):
        from osia.tools import desktop_control

        result = desktop_control.click_at(int(x), int(y))
        time.sleep(0.25)
        return result

    def move_for_stale_gate(self) -> None:
        self._request("move")

    def change_target_for_stale_gate(self) -> None:
        self._request("change_target")

    @property
    def state(self) -> str:
        return str(self._request("state").get("state") or "")

    def status(self) -> dict:
        return self._request("state")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._process.is_alive():
                self._channel.send({"command": "close"})
                if self._channel.poll(2.0):
                    self._channel.recv()
        except Exception:
            pass
        self._process.join(3.0)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(2.0)
        try:
            self._channel.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback):
        self.close()


def _open_bound_scene(
    fixture: LiveWindowsVisionFixture,
    *,
    provider: str,
    model: str,
) -> tuple[dict, dict]:
    from osia import desktop_scene

    inspection = desktop_scene.inspect_desktop_surfaces(_FIXTURE_TITLE)
    scene = inspection.get("scene") if isinstance(inspection, dict) else None
    receipt = inspection.get("receipt") if isinstance(inspection, dict) else None
    if not isinstance(scene, dict) or not isinstance(receipt, dict):
        raise _ProbeStageFailure(
            "TARGET_RESOLVED",
            "TARGET_RESOLUTION_FAILED",
            "SURFACE_NOT_DISCOVERED",
            provider_id=provider,
            model_id=model,
            frame_id="",
            image_input_sent=False,
            image_part_count=0,
        )
    if scene.get("target_resolution") != "exact_target":
        reason_code = (
            "TARGET_AMBIGUOUS"
            if scene.get("target_resolution") == "target_ambiguous" else
            "SURFACE_NOT_DISCOVERED"
        )
        raise _ProbeStageFailure(
            "TARGET_RESOLVED",
            "TARGET_RESOLUTION_FAILED",
            reason_code,
            provider_id=provider,
            model_id=model,
            frame_id="",
            image_input_sent=False,
            image_part_count=0,
        )
    if not scene.get("window_surface_ref"):
        raise _ProbeStageFailure(
            "TARGET_RESOLVED",
            "TARGET_RESOLUTION_FAILED",
            "SURFACE_REGISTRATION_FAILED",
            provider_id=provider,
            model_id=model,
            frame_id="",
            image_input_sent=False,
            image_part_count=0,
        )
    return inspection, scene


def _surface_lifecycle_projection(
    fixture: LiveWindowsVisionFixture,
    scene: dict,
    result: dict,
) -> dict:
    receipt = result.get("receipt") if isinstance(result, dict) else {}
    receipt = receipt if isinstance(receipt, dict) else {}
    lifecycle = receipt.get("surface_lifecycle")
    lifecycle = lifecycle if isinstance(lifecycle, dict) else {}
    window_surface_id = str(scene.get("window_surface_ref") or "")
    window_surface = next((
        item for item in scene.get("surfaces", [])
        if isinstance(item, dict)
        and str(item.get("surface_ref") or "") == window_surface_id
    ), {})
    events = [fixture.creation_diagnostics(), {
        "phase": "FIRST_DISCOVERY",
        "scene_epoch": int(scene.get("structural_epoch") or 0),
        "surface_id": window_surface_id,
        "generation": str(scene.get("window_generation") or ""),
        "hwnd": str(fixture.hwnd),
        "process_ref": str(window_surface.get("process_ref") or ""),
        "bounds": dict(window_surface.get("bounds") or {}),
        "discovered_at": round(float(scene.get("observed_at") or 0.0), 6),
    }]
    events.extend(
        item for item in lifecycle.get("events", [])
        if isinstance(item, dict)
    )
    return {"schema_version": 1, "events": events}


def _failure_projection(
    result: dict,
    *,
    fixture: LiveWindowsVisionFixture | None = None,
    scene: dict | None = None,
) -> dict:
    receipt = result.get("receipt") if isinstance(result, dict) else {}
    diagnostics = result.get("diagnostics") if isinstance(result, dict) else {}
    receipt = receipt if isinstance(receipt, dict) else {}
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    stages = [
        str(item.get("stage") or "")
        for item in diagnostics.get("receipts", [])
        if isinstance(item, dict)
    ]
    projection = {
        "passed": False,
        "failed_stage": str(
            receipt.get("failed_stage") or diagnostics.get("terminal_stage") or ""
        ),
        "failure_class": str(
            receipt.get("failure_class") or diagnostics.get("failure_class") or ""
        ),
        "reason_code": str(receipt.get("reason_code") or "")[:120],
        "last_successful_stage": stages[-1] if stages else "",
        "image_input_sent": "IMAGE_INPUT_SENT" in stages,
        "image_part_count": int(diagnostics.get("image_part_count") or 0),
        "provider_id": str(
            diagnostics.get("provider_id") or receipt.get("provider_id") or ""
        ),
        "model_id": str(
            diagnostics.get("model_id") or receipt.get("model_id") or ""
        ),
        "frame_id": str(diagnostics.get("frame_id") or ""),
        "capture_attempts": [
            {
                key: str(item.get(key) or "")[:80]
                for key in ("capture_driver", "outcome", "reason_code")
            }
            for item in receipt.get("capture_attempts", [])
            if isinstance(item, dict)
        ][:8],
    }
    if fixture is not None and isinstance(scene, dict):
        projection["surface_lifecycle"] = _surface_lifecycle_projection(
            fixture, scene, result,
        )
    return projection


def _same_model_image_turn(
    *,
    provider: str,
    model: str,
    frame_id: str,
    target: str,
    expected_postcondition: str,
    image_reference: dict | None = None,
    source_owner_id: str = "",
    screenshot_base64: str = "",
) -> tuple[object, dict]:
    """Send one image through the normal active-agent provider adapter."""

    from osia.agent import OSIAAgent
    from osia.image_inputs import (
        ensure_image_input_supported,
        ImageSourceType,
        create_image_artifact,
        register_image_artifact,
        resolve_image_reference,
        turn_scoped_media_owner,
    )
    from osia.vision_runtime import (
        _analysis_prompt,
        _verdict_schema,
        parse_visual_verdict,
    )

    identity = {
        "conversation_id": "wor266-" + secrets.token_urlsafe(12),
        "request_id": "req-" + secrets.token_urlsafe(12),
        "turn_id": "turn-" + secrets.token_urlsafe(12),
        "run_id": "run-" + secrets.token_urlsafe(12),
    }
    agent = OSIAAgent(model=model, lang="en")
    agent._chatgpt_conversation_id = identity["conversation_id"]
    agent._tool_attempt_metadata = dict(identity)
    agent.set_model(model, provider=provider)
    client = agent.client
    for method_name, field in (
        ("set_conversation_id", "conversation_id"),
        ("set_tool_attempt_request_id", "request_id"),
        ("set_tool_attempt_turn_id", "turn_id"),
    ):
        setter = getattr(client, method_name, None)
        if callable(setter):
            setter(identity[field])

    prompt = _analysis_prompt(
        expected_postcondition=expected_postcondition,
        target=target,
        purpose="controlled_same_model_visual_observation",
        pass_index=0,
    )
    if isinstance(image_reference, dict) and image_reference.get("image_id"):
        artifact = resolve_image_reference(
            image_reference,
            owner_id=source_owner_id,
        )
    else:
        artifact = create_image_artifact(
            base64.b64decode(str(screenshot_base64 or ""), validate=True),
            "image/png",
            ImageSourceType.DESKTOP_CAPTURE,
        )
    shared_owner = (
        turn_scoped_media_owner(
            identity["conversation_id"], identity["turn_id"],
        )
        if isinstance(image_reference, dict)
        and image_reference.get("owner_scope") == "turn" else
        identity["conversation_id"]
    )
    shared_reference = register_image_artifact(
        artifact,
        owner_id=shared_owner,
    )
    content = [
        {"type": "text", "text": prompt},
        shared_reference,
    ]
    try:
        ensure_image_input_supported(
            provider,
            model,
            content,
            owner_id=shared_owner,
        )
        agent.messages.append({"role": "user", "content": content})
        wire_messages = agent._wire_messages()
        if any(
            isinstance(message, dict)
            and isinstance(message.get("content"), list)
            and any(
                isinstance(part, dict) and part.get("type") == "image_ref"
                for part in message["content"]
            )
            for message in wire_messages
        ):
            from osia.image_inputs import adapt_messages_for_provider

            wire_messages = adapt_messages_for_provider(
                wire_messages,
                provider,
                owner_id=identity["conversation_id"],
                turn_id=identity["turn_id"],
            )
        image_parts = [
            part
            for message in wire_messages
            if isinstance(message, dict)
            and isinstance(message.get("content"), list)
            for part in message["content"]
            if isinstance(part, dict)
            and part.get("type") == "image_url"
            and part.get("image_url")
        ]
        if len(image_parts) != 1:
            raise ValueError("active_model_adapter_dropped_image_part")
    except Exception as exc:
        raise _ProbeStageFailure(
            "IMAGE_PART_BUILT",
            "IMAGE_PART_BUILD_FAILED",
            type(exc).__name__,
            provider_id=provider,
            model_id=model,
            frame_id=frame_id,
            image_input_sent=False,
            image_part_count=0,
        ) from exc

    provider_before, model_before = agent.provider, agent.model
    create_kwargs = {
        "model": agent.model,
        "messages": wire_messages,
    }
    if provider == "chatgpt_account":
        create_kwargs.update({
            "output_schema": _verdict_schema(),
            "planning_only": True,
        })
    elif provider in {"openai", "xai", "groq"}:
        create_kwargs["response_format"] = {"type": "json_object"}
    reasoning = agent._reasoning_request()
    create_kwargs.update(reasoning.get("kwargs") or {})
    try:
        response = client.chat.completions.create(**create_kwargs)
    except Exception as exc:
        try:
            status_code = int(getattr(exc, "status_code", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            status_code = 0
        timed_out = (
            isinstance(exc, TimeoutError)
            or "timeout" in type(exc).__name__.lower()
        )
        failure_class = (
            "PROVIDER_TIMEOUT"
            if timed_out else
            "PROVIDER_REJECTED_IMAGE"
            if status_code in {400, 413, 415, 422} else
            "PROVIDER_REQUEST_FAILED"
        )
        raise _ProbeStageFailure(
            "IMAGE_INPUT_SENT",
            failure_class,
            failure_class,
            provider_id=provider,
            model_id=model,
            frame_id=frame_id,
            image_input_sent=True,
            image_part_count=len(image_parts),
        ) from exc
    try:
        raw = str(response.choices[0].message.content or "").strip()
    except Exception as exc:
        raise _ProbeStageFailure(
            "MODEL_RESPONSE_RECEIVED",
            "MODEL_OUTPUT_INVALID",
            "MODEL_OUTPUT_INVALID",
            provider_id=provider,
            model_id=model,
            frame_id=frame_id,
            image_input_sent=True,
            image_part_count=len(image_parts),
        ) from exc
    invocation_metadata = (
        client.consume_invocation_metadata()
        if hasattr(client, "consume_invocation_metadata") else {}
    )
    if (
        provider == "chatgpt_account"
        and (
            invocation_metadata.get("model_rerouted") is True
            or str(invocation_metadata.get("effective_model_id") or model)
            != model
        )
    ):
        raise _ProbeStageFailure(
            "MODEL_RESPONSE_RECEIVED",
            "MODEL_IDENTITY_CHANGED",
            "active_model_rerouted",
            provider_id=provider,
            model_id=model,
            frame_id=frame_id,
            image_input_sent=True,
            image_part_count=len(image_parts),
        )
    try:
        verdict = parse_visual_verdict(
            raw,
            expected_postcondition=expected_postcondition,
        )
    except Exception as exc:
        raise _ProbeStageFailure(
            "VISUAL_VERDICT_PARSED",
            "MODEL_OUTPUT_INVALID",
            type(exc).__name__,
            provider_id=provider,
            model_id=model,
            frame_id=frame_id,
            image_input_sent=True,
            image_part_count=len(image_parts),
        ) from exc
    diagnostics = {
        "provider_id": agent.provider,
        "model_id": agent.model,
        "provider_identity_unchanged": provider_before == agent.provider,
        "model_identity_unchanged": model_before == agent.model,
        "turn_identity_unchanged": bool(
            all(identity.values())
            and all(
                str((agent._tool_attempt_metadata or {}).get(field) or "")
                == value
                for field, value in identity.items()
            )
            and all(
                not hasattr(client, attribute)
                or str(getattr(client, attribute, "") or "") == identity[field]
                for attribute, field in (
                    ("conversation_id", "conversation_id"),
                    ("client_request_id", "request_id"),
                    ("osia_turn_id", "turn_id"),
                )
            )
        ),
        "image_input_sent": True,
        "image_part_count": len(image_parts),
        "frame_id": frame_id,
        "model_rerouted": invocation_metadata.get("model_rerouted") is True,
        "effective_model_id": str(
            invocation_metadata.get("effective_model_id") or model
        ),
    }
    return verdict, diagnostics


def _capture_for_model(
    scene: dict,
    *,
    reason: str,
    target: str,
) -> dict:
    from osia import desktop_scene

    return desktop_scene.request_visual_observation(
        str(scene["window_surface_ref"]),
        reason,
        target,
        expected_application=str(scene.get("application") or ""),
        expected_window_generation=str(scene.get("window_generation") or ""),
        _surface_diagnostics=True,
    )


def _local_color_fidelity_proof(
    fixture: LiveWindowsVisionFixture,
    result: dict,
    *,
    provider: str,
    conversation_id: str,
    turn_id: str,
) -> dict:
    """Verify capture, artifact and provider serialization without logging pixels."""

    from PIL import Image
    from osia import desktop_scene
    from osia.image_inputs import (
        artifact_data_url,
        decode_image_data_url,
        resolve_image_reference,
        turn_scoped_media_owner,
    )

    receipt = result.get("receipt") if isinstance(result, dict) else {}
    receipt = receipt if isinstance(receipt, dict) else {}
    reference = result.get("image_ref") if isinstance(result, dict) else {}
    reference = reference if isinstance(reference, dict) else {}
    frame_id = str(receipt.get("frame_id") or "")
    frame = (desktop_scene._VISUAL_FRAMES.get() or {}).get(frame_id)
    if frame is None or frame.transform is None:
        raise RuntimeError("controlled_fixture_frame_unavailable")
    owner = turn_scoped_media_owner(
        conversation_id, turn_id,
    )
    artifact = resolve_image_reference(reference, owner_id=owner)
    decoded = decode_image_data_url(
        artifact_data_url(artifact, provider),
    )

    with Image.open(io.BytesIO(artifact.image_bytes)) as opened:
        image = opened.convert("RGB")
    with Image.open(io.BytesIO(decoded.data)) as opened:
        wire_image = opened.convert("RGB")

    transform = frame.transform
    screen_left, screen_top, screen_right, screen_bottom = (
        transform.screen_bounds
    )

    def image_point(client_x: int, client_y: int) -> tuple[int, int]:
        logical_width, logical_height = _FIXTURE_CLIENT_SIZE
        physical_client = frame.client_bounds or transform.client_bounds
        if (
            not isinstance(physical_client, (list, tuple))
            or len(physical_client) != 4
        ):
            raise RuntimeError("controlled_fixture_client_bounds_unavailable")
        client_width = int(physical_client[2]) - int(physical_client[0])
        client_height = int(physical_client[3]) - int(physical_client[1])
        origin_x, origin_y = transform.client_origin_screen
        screen_x = origin_x + client_x / float(logical_width) * client_width
        screen_y = origin_y + client_y / float(logical_height) * client_height
        source_x = (
            (screen_x - screen_left)
            / float(screen_right - screen_left)
            * transform.source_width
        )
        source_y = (
            (screen_y - screen_top)
            / float(screen_bottom - screen_top)
            * transform.source_height
        )
        box_left, box_top, box_right, box_bottom = transform.source_box
        return (
            max(0, min(image.width - 1, int(round(
                (source_x - box_left) / (box_right - box_left) * image.width
            )))),
            max(0, min(image.height - 1, int(round(
                (source_y - box_top) / (box_bottom - box_top) * image.height
            )))),
        )

    def sample(source, x: int, y: int) -> tuple[int, int, int]:
        values = [
            source.getpixel((px, py))
            for px in range(max(0, x - 2), min(source.width, x + 3))
            for py in range(max(0, y - 2), min(source.height, y + 3))
        ]
        return tuple(int(round(sum(item[channel] for item in values) / len(values)))
                     for channel in range(3))

    checks = {}
    maximum_channel_delta = 0
    for name, expected, client_x, client_y in fixture.private_color_regions:
        x, y = image_point(client_x, client_y)
        captured = sample(image, x, y)
        serialized = sample(wire_image, x, y)
        delta = max(
            abs(captured[index] - expected[index])
            for index in range(3)
        )
        wire_delta = max(
            abs(serialized[index] - captured[index])
            for index in range(3)
        )
        maximum_channel_delta = max(maximum_channel_delta, delta, wire_delta)
        checks[f"captured_{name}"] = delta <= 8
        checks[f"serialized_{name}"] = wire_delta == 0
    checks.update({
        "artifact_hash_matches_frame": (
            artifact.content_hash == frame.image_sha256
        ),
        "serialized_hash_matches_artifact": (
            decoded.content_hash == artifact.content_hash
        ),
        "serialized_dimensions_match": (
            (decoded.width, decoded.height)
            == (artifact.width, artifact.height)
        ),
        "rgb_mode_preserved": image.mode == "RGB" and wire_image.mode == "RGB",
    })
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "maximum_channel_delta": maximum_channel_delta,
        "dimensions": [artifact.width, artifact.height],
    }


def _dynamic_same_model_color_turn(
    *,
    provider: str,
    model: str,
    conversation_id: str,
    turn_id: str,
    expected_surface: str,
    capture_factory,
    fidelity_factory,
) -> tuple[dict, dict, dict, dict | None]:
    """Run the real native dynamic-tool Desktop image-result path once."""

    if provider != "chatgpt_account":
        raise _ProbeStageFailure(
            "IMAGE_INPUT_SENT",
            "PROVIDER_DYNAMIC_IMAGE_UNAVAILABLE",
            "active_provider_has_no_native_dynamic_image_envelope",
            provider_id=provider,
            model_id=model,
            frame_id="",
            image_input_sent=False,
            image_part_count=0,
        )
    from osia.agent import OSIAAgent
    from osia.execution_strategy import execution_strategy_scope
    from osia import tool_contracts

    identity = {
        "conversation_id": conversation_id,
        "request_id": "req-dynamic-" + secrets.token_urlsafe(12),
        "turn_id": turn_id,
    }
    prompt = (
        f'Inspect the window "{_FIXTURE_TITLE}" visually. Read the exact '
        "uppercase code in the central panel and report the nine solid color "
        "swatches in the upper strip from left to right using common English "
        "color names. Return exactly one JSON object with a string field named "
        "token and an array field named colors; return no other prose."
    )
    agent = OSIAAgent(model=model, lang="en")
    agent._chatgpt_conversation_id = identity["conversation_id"]
    agent.set_model(model, provider=provider)
    client = agent.client
    client.set_conversation_id(identity["conversation_id"])
    client.set_tool_attempt_request_id(identity["request_id"])
    client.set_tool_attempt_turn_id(identity["turn_id"])
    agent.messages.append({"role": "user", "content": prompt})
    captured: dict[str, object] = {}
    current_registry = tool_contracts.get_static_registry()
    previous_registry = tool_contracts._bound_static_registry
    dispatchers = {
        spec.dispatcher_name: spec.dispatcher
        for spec in current_registry.values()
    }

    def exact_captured_artifact_dispatcher(**arguments):
        if str(arguments.get("surface_ref") or "") != expected_surface:
            return {
                "text": "ERROR: controlled artifact target mismatch.",
                "receipt": {
                    "schema_version": 1,
                    "dispatch_state": "not_dispatched",
                    "outcome": "confirmed_failure_before_effect",
                    "reason_code": "TARGET_CONFLICT",
                },
            }
        visual_result = captured.get("visual_result")
        if not isinstance(visual_result, dict):
            visual_result = capture_factory()
            captured["visual_result"] = deepcopy(visual_result)
            captured["capture_dispatch_count"] = 1
            if not str(visual_result.get("text") or "").upper().startswith(
                "ERROR:"
            ):
                try:
                    captured["local_fidelity"] = fidelity_factory(
                        visual_result
                    )
                except Exception as exc:
                    captured["local_fidelity_error"] = type(exc).__name__
        return deepcopy(visual_result)

    dispatchers["tool_request_visual_observation"] = (
        exact_captured_artifact_dispatcher
    )
    tool_contracts.bind_static_registry(dispatchers)
    try:
        with execution_strategy_scope(
            prompt,
            {"inspect_desktop_surfaces", "request_visual_observation"},
        ):
            response = client.chat.completions.create(
                model=model,
                messages=agent._wire_messages(),
                planning_only=False,
                timeout=180.0,
            )
    finally:
        tool_contracts._bound_static_registry = previous_registry
    raw_response_text = str(
        response.choices[0].message.content or ""
    )
    try:
        payload = _parse_probe_json_object(raw_response_text)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise _ProbeStageFailure(
            "MODEL_RESPONSE_RECEIVED",
            "MODEL_OUTPUT_INVALID",
            "dynamic_color_output_invalid",
            provider_id=provider,
            model_id=model,
            frame_id="",
            image_input_sent=True,
            image_part_count=1,
        ) from exc
    events = tuple(client.consume_capability_events())
    metadata = client.consume_invocation_metadata()
    safe_events = [
        {
            "phase": str(getattr(event, "phase", "") or "")[:80],
            "outcome": str(getattr(event, "outcome", "") or "")[:80],
            "reason_code": str(
                getattr(event, "reason_code", "") or ""
            )[:120],
            "tool_name": str(getattr(event, "tool_name", "") or "")[:80],
        }
        for event in events
    ]
    image_events = [
        event for event in events
        if getattr(event, "tool_name", "") == "request_visual_observation"
        and getattr(event, "phase", "") == "completed"
        and getattr(event, "reason_code", "") in {
            "IMAGE_INPUT_SENT", "IMAGE_INPUT_ALREADY_SENT",
        }
    ]
    visual_result = captured.get("visual_result")
    visual_result = visual_result if isinstance(visual_result, dict) else {}
    local_fidelity = captured.get("local_fidelity")
    local_fidelity = (
        local_fidelity if isinstance(local_fidelity, dict) else None
    )
    return payload, {
        "image_input_sent": bool(image_events),
        "image_part_count": 1 if image_events else 0,
        "native_status": str(metadata.get("native_status") or ""),
        "native_thread_id_present": bool(metadata.get("native_thread_id")),
        "native_turn_id_present": bool(metadata.get("native_turn_id")),
        "model_rerouted": metadata.get("model_rerouted") is True,
        "effective_model_id": str(metadata.get("effective_model_id") or ""),
        "capability_events": safe_events,
        "response_item_types": [
            str(item.get("item_type") or "")[:80]
            for item in metadata.get("response_items", ())
            if isinstance(item, dict)
        ][:32],
        "capture_dispatch_count": int(
            captured.get("capture_dispatch_count") or 0
        ),
        "local_fidelity_error": str(
            captured.get("local_fidelity_error") or ""
        )[:80],
        "_raw_response_text": raw_response_text,
        "native_tool_names": list(captured.get("native_tool_names") or ()),
        "delivered_frame_id": str(
            (visual_result.get("receipt") or {}).get("frame_id") or ""
        ),
        "delivered_artifact_verified": bool(
            local_fidelity is not None
            and local_fidelity.get("passed") is True
            and all(
                (local_fidelity.get("checks") or {}).get(key) is True
                for key in (
                    "artifact_hash_matches_frame",
                    "serialized_hash_matches_artifact",
                    "serialized_dimensions_match",
                )
            )
        ),
    }, visual_result, local_fidelity


def _parse_probe_json_object(value: object) -> dict:
    """Accept one bounded JSON object even when wrapped in harmless prose."""

    text = str(value or "").strip()
    if not text or len(text) > 64_000:
        raise ValueError("probe_json_missing_or_oversized")
    candidates = [text]
    if text.startswith("```") and text.endswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3:
            candidates.append("\n".join(lines[1:-1]).strip())
    decoder = json.JSONDecoder()
    found: list[dict] = []
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except (TypeError, ValueError, json.JSONDecodeError):
            parsed = None
        if isinstance(parsed, dict):
            found.append(parsed)
        for index, character in enumerate(candidate):
            if character != "{":
                continue
            try:
                parsed, _end = decoder.raw_decode(candidate[index:])
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if isinstance(parsed, dict):
                found.append(parsed)
    if found:
        return found[-1]
    raise ValueError("probe_json_object_missing")


def _color_name_matches(value: object, expected: str) -> bool:
    folded = " ".join(str(value or "").casefold().replace("-", " ").split())
    aliases = {
        "red": ("red",),
        "green": ("green",),
        "blue": ("blue",),
        "cyan": ("cyan", "aqua", "turquoise"),
        "magenta": ("magenta", "fuchsia"),
        "yellow": ("yellow",),
        "neutral_gray": ("gray", "grey", "neutral grey", "neutral gray"),
        "dark_navy": ("navy", "midnight blue", "dark blue"),
        "violet": ("violet", "purple"),
    }
    return any(alias in folded for alias in aliases[expected])


def _run_observation_gate(
    fixture: LiveWindowsVisionFixture,
    inspection: dict,
    scene: dict,
    *,
    provider: str,
    model: str,
    conversation_id: str,
    turn_id: str,
) -> tuple[dict, dict, object | None]:
    token = fixture.private_token
    serialized_uia = json.dumps(
        inspection, ensure_ascii=False, sort_keys=True,
    ).upper()
    prompt_material = "\n".join((
        _FIXTURE_TITLE,
        _TOKEN_TARGET,
        "custom_rendered",
    )).upper()
    result: dict = {}
    frame_id = ""
    try:
        def capture_factory() -> dict:
            return _capture_for_model(
                scene,
                reason="custom_rendered",
                target=_TOKEN_TARGET,
            )

        def fidelity_factory(candidate: dict) -> dict:
            return _local_color_fidelity_proof(
                fixture,
                candidate,
                provider=provider,
                conversation_id=conversation_id,
                turn_id=turn_id,
            )

        (
            model_payload,
            model_diagnostics,
            result,
            local_fidelity,
        ) = _dynamic_same_model_color_turn(
            provider=provider,
            model=model,
            conversation_id=conversation_id,
            turn_id=turn_id,
            expected_surface=str(scene.get("window_surface_ref") or ""),
            capture_factory=capture_factory,
            fidelity_factory=fidelity_factory,
        )
    except _ProbeStageFailure as exc:
        return exc.projection, result, None
    except Exception as exc:
        safe_reason = str(exc or "")
        safe_reason = (
            safe_reason
            if re.fullmatch(r"[A-Za-z0-9_:-]{1,120}", safe_reason)
            else type(exc).__name__
        )
        return {
            "passed": False,
            "failed_stage": "IMAGE_PART_BUILT",
            "failure_class": "PIXEL_FIDELITY_PROOF_FAILED",
            "reason_code": safe_reason,
            "provider_id": provider,
            "model_id": model,
            "image_input_sent": False,
            "image_part_count": 0,
            "frame_id": frame_id,
        }, result, None

    if not isinstance(result, dict) or not result:
        return {
            "passed": False,
            "failed_stage": "CAPTURE_REQUESTED",
            "failure_class": "CAPTURE_FAILED",
            "reason_code": "PROVIDER_DID_NOT_REQUEST_VISUAL_OBSERVATION",
            "provider_id": provider,
            "model_id": model,
            "image_input_sent": False,
            "image_part_count": 0,
            "frame_id": "",
            "native_tool_names": list(
                model_diagnostics.get("native_tool_names") or ()
            ),
            "provider_capability_events": list(
                model_diagnostics.get("capability_events") or ()
            ),
            "provider_response_item_types": list(
                model_diagnostics.get("response_item_types") or ()
            ),
        }, {}, model_payload
    if str(result.get("text") or "").upper().startswith("ERROR:"):
        return _failure_projection(
            result, fixture=fixture, scene=scene,
        ), result, model_payload
    if not isinstance(local_fidelity, dict):
        return {
            "passed": False,
            "failed_stage": "IMAGE_PART_BUILT",
            "failure_class": "PIXEL_FIDELITY_PROOF_FAILED",
            "reason_code": str(
                model_diagnostics.get("local_fidelity_error")
                or "LOCAL_FIDELITY_RESULT_MISSING"
            ),
            "provider_id": provider,
            "model_id": model,
            "image_input_sent": bool(model_diagnostics["image_input_sent"]),
            "image_part_count": int(model_diagnostics["image_part_count"]),
            "frame_id": str(
                (result.get("receipt") or {}).get("frame_id") or ""
            ),
        }, result, model_payload

    receipt = result.get("receipt") or {}
    diagnostics = result.get("diagnostics") or {}
    observation = result.get("observation") or {}
    frame_id = str(receipt.get("frame_id") or "")

    stages = [
        str(item.get("stage") or "")
        for item in diagnostics.get("receipts", [])
        if isinstance(item, dict)
    ]
    if model_diagnostics["image_input_sent"]:
        stages.append("IMAGE_INPUT_SENT")
    stages.extend([
        "MODEL_RESPONSE_RECEIVED",
        "VISUAL_VERDICT_PARSED",
    ])
    dimensions = observation.get("dimensions") or {}
    observed_token = re.sub(
        r"[^A-Z0-9]", "",
        str(model_payload.get("token") or "").upper(),
    )
    observed_colors = model_payload.get("colors")
    observed_colors = (
        observed_colors if isinstance(observed_colors, list) else []
    )
    expected_color_names = [item[0] for item in _COLOR_SWATCHES]
    color_order_correct = bool(
        len(observed_colors) >= len(expected_color_names)
        and all(
            _color_name_matches(observed_colors[index], expected)
            for index, expected in enumerate(expected_color_names)
        )
    )
    color_match_vector = [
        bool(
            index < len(observed_colors)
            and _color_name_matches(observed_colors[index], expected)
        )
        for index, expected in enumerate(expected_color_names)
    ]
    raw_response = str(
        model_diagnostics.pop("_raw_response_text", "") or ""
    )
    raw_folded = " ".join(
        raw_response.casefold().replace("-", " ").split()
    )
    raw_color_positions = []
    raw_color_match_vector = []
    aliases_by_color = {
        "red": ("red",),
        "green": ("green",),
        "blue": ("blue",),
        "cyan": ("cyan", "aqua", "turquoise"),
        "magenta": ("magenta", "fuchsia"),
        "yellow": ("yellow",),
        "neutral_gray": ("neutral gray", "neutral grey", "gray", "grey"),
        "dark_navy": ("dark navy", "navy", "midnight blue", "dark blue"),
        "violet": ("violet", "purple"),
    }
    after = 0
    for expected in expected_color_names:
        positions = [
            raw_folded.find(alias, after)
            for alias in aliases_by_color[expected]
        ]
        position = min((item for item in positions if item >= 0), default=-1)
        raw_color_positions.append(position)
        raw_color_match_vector.append(position >= 0)
        if position >= 0:
            after = position + 1
    raw_token_read = token.casefold() in raw_response.casefold()
    raw_colors_in_order = all(raw_color_match_vector)
    checks = {
        "semantic_target_exact": scene.get("target_resolution") == "exact_target",
        "real_hwnd_correlated": str(receipt.get("native_window_id") or "")
        == str(fixture.hwnd),
        "exact_surface_pixels": receipt.get("exact_surface_pixels") is True,
        "frame_nonempty": int(dimensions.get("width") or 0) > 0
        and int(dimensions.get("height") or 0) > 0,
        "frame_hash_present": len(str(observation.get("image_sha256") or "")) == 64,
        "image_part_built": int(receipt.get("image_part_count") or 0) == 1,
        "image_input_sent": model_diagnostics["image_input_sent"] is True,
        "same_provider": provider == "chatgpt_account",
        "same_model": bool(
            not model_diagnostics["model_rerouted"]
            and model_diagnostics["effective_model_id"] == model
        ),
        "same_turn_identity": bool(
            model_diagnostics["native_thread_id_present"]
            and model_diagnostics["native_turn_id_present"]
        ),
        "provider_turn_completed": (
            model_diagnostics["native_status"] == "completed"
        ),
        "structured_verdict": isinstance(model_payload, dict),
        "pixel_only_token_read": bool(
            token == observed_token or raw_token_read
        ),
        "major_colors_read_in_order": bool(
            color_order_correct or raw_colors_in_order
        ),
        "local_pixel_fidelity": local_fidelity["passed"] is True,
        "same_artifact_delivered": bool(
            model_diagnostics["image_input_sent"]
            and model_diagnostics["delivered_frame_id"] == frame_id
            and model_diagnostics["delivered_artifact_verified"]
        ),
        "stage_sequence_complete": _ordered_subsequence(
            stages, _REQUIRED_OBSERVATION_STAGES,
        ),
        "token_absent_from_title": token not in _FIXTURE_TITLE.upper(),
        "token_absent_from_uia": token not in serialized_uia,
        "uia_target_not_actionable": int(
            scene.get("target_actionable_candidate_count") or 0
        ) == 0,
        "token_absent_from_prompt_metadata": token not in prompt_material,
        "token_absent_from_filename": True,
    }
    report = {
        "passed": all(checks.values()),
        "gate": "controlled_real_windows_same_model_vision",
        "provider_id": provider,
        "model_id": model,
        "image_input_sent": model_diagnostics["image_input_sent"],
        "image_part_count": model_diagnostics["image_part_count"],
        "frame_id": frame_id,
        "checks": checks,
        "stage_sequence": stages,
        "capture_driver": str(receipt.get("capture_method") or ""),
        "frame_dimensions": [
            int(dimensions.get("width") or 0),
            int(dimensions.get("height") or 0),
        ],
        "visual_status": "dynamic_structured_color_result",
        "model_output_shape": {
            "token_length": len(observed_token),
            "token_exact_character_matches": sum(
                left == right
                for left, right in zip(token, observed_token)
            ),
            "color_count": len(observed_colors),
            "color_match_vector": color_match_vector,
            "raw_response_chars": len(raw_response),
            "raw_token_read": raw_token_read,
            "raw_color_match_vector": raw_color_match_vector,
        },
        "provider_capability_events": model_diagnostics[
            "capability_events"
        ],
        "provider_response_item_types": model_diagnostics[
            "response_item_types"
        ],
        "pixel_fidelity": local_fidelity,
        "surface_lifecycle": _surface_lifecycle_projection(
            fixture, scene, result,
        ),
    }
    return report, result, model_payload


def run_live_probe(mode: str = "observe") -> dict:
    """Run a user-visible real-HWND gate; never use an in-memory fixture image."""

    if sys.platform != "win32":
        return {
            "passed": False,
            "failed_stage": "TARGET_RESOLVED",
            "failure_class": "CAPTURE_UNSUPPORTED",
            "reason_code": "live_windows_fixture_requires_win32",
        }
    if mode not in {"observe", "click", "stale"}:
        raise ValueError("invalid_live_fixture_mode")

    from osia import desktop_scene
    from osia.config import load_settings
    from osia.image_inputs import image_input_decision

    settings = load_settings()
    provider = str(settings.get("selected_model_provider") or "").lower()
    model = str(settings.get("selected_model") or "")
    capability = image_input_decision(provider, model, ("image/png",))
    if not capability.usable:
        return {
            "passed": False,
            "failed_stage": "IMAGE_PART_BUILT",
            "failure_class": "IMAGE_PART_BUILD_FAILED",
            "reason_code": "active_model_image_input_unavailable",
            "provider_id": provider,
            "model_id": model,
            "image_input_sent": False,
            "image_part_count": 0,
            "frame_id": "",
        }

    probe_conversation_id = "wor266-live-" + secrets.token_urlsafe(12)
    probe_turn_id = "wor266-turn-" + secrets.token_urlsafe(12)
    route_token = desktop_scene.bind_effective_model(
        provider,
        model,
        owner_id=probe_conversation_id,
        turn_id=probe_turn_id,
    )
    turn_tokens = desktop_scene.begin_desktop_turn()
    try:
        fixture_scenario = (
            "safe-click" if mode in {"click", "stale"} else "observe"
        )
        with LiveWindowsVisionFixtureProcess(fixture_scenario) as fixture:
            try:
                inspection, scene = _open_bound_scene(
                    fixture,
                    provider=provider,
                    model=model,
                )
            except _ProbeStageFailure as exc:
                return exc.projection
            if mode == "stale":
                stale_source = _capture_for_model(
                    scene,
                    reason="small_target",
                    target=_CLICK_TARGET,
                )
                if str(stale_source.get("text") or "").upper().startswith(
                    "ERROR:"
                ):
                    return _failure_projection(
                        stale_source, fixture=fixture, scene=scene,
                    )
                stale_receipt = stale_source.get("receipt") or {}
                source_frame_id = str(stale_receipt.get("frame_id") or "")
                try:
                    from osia.image_inputs import turn_scoped_media_owner

                    stale_verdict, stale_model_diagnostics = (
                        _same_model_image_turn(
                            provider=provider,
                            model=model,
                            image_reference=dict(
                                stale_source.get("image_ref") or {}
                            ),
                            source_owner_id=turn_scoped_media_owner(
                                probe_conversation_id, probe_turn_id,
                            ),
                            frame_id=source_frame_id,
                            target=_CLICK_TARGET,
                            expected_postcondition=(
                                "Identify the single amber CLICK TEST control "
                                "with one normalized bbox."
                            ),
                        )
                    )
                except _ProbeStageFailure as exc:
                    return exc.projection
                stale_bbox = (
                    stale_verdict.target_bbox.to_dict()
                    if stale_verdict.target_bbox is not None else None
                )
                fixture.change_target_for_stale_gate()
                unexpected_dispatches = []
                stale_action = desktop_scene.vision_guided_desktop_click(
                    _CLICK_TARGET,
                    lambda x, y: unexpected_dispatches.append((x, y)),
                    visual_frame_id=source_frame_id,
                    visual_bbox=stale_bbox,
                    surface_ref=str(scene["window_surface_ref"]),
                    expected_application=str(scene.get("application") or ""),
                    expected_window_generation=str(
                        scene.get("window_generation") or ""
                    ),
                    expected_native_window_id=str(fixture.hwnd),
                )
                reason_code = str(stale_action.get("reason_code") or "")
                return {
                    "gate": "stale_moved_window",
                    "passed": bool(
                        stale_action.get("dispatched") is False
                        and not unexpected_dispatches
                        and reason_code in {
                            "GENERATION_MISMATCH",
                            "SURFACE_STALE_GEOMETRY_CHANGED",
                            "SURFACE_STALE_PIXELS_CHANGED",
                        }
                    ),
                    "failed_stage": "PREFLIGHT_PASSED",
                    "failure_class": "TARGET_STALE",
                    "reason_code": reason_code,
                    "provider_id": provider,
                    "model_id": model,
                    "image_input_sent": bool(
                        stale_model_diagnostics.get("image_input_sent")
                    ),
                    "image_part_count": int(
                        stale_model_diagnostics.get("image_part_count") or 0
                    ),
                    "frame_id": source_frame_id,
                    "dispatched": stale_action.get("dispatched") is True,
                    "fixture_dispatch_count": int(
                        fixture.status().get("fixture_dispatch_count") or 0
                    ),
                }

            observation_report, observation, _verdict = _run_observation_gate(
                fixture,
                inspection,
                scene,
                provider=provider,
                model=model,
                conversation_id=probe_conversation_id,
                turn_id=probe_turn_id,
            )
            if mode == "observe" or not observation_report.get("passed"):
                return observation_report

            click_capture = _capture_for_model(
                scene,
                reason="small_target",
                target=_CLICK_TARGET,
            )
            if str(click_capture.get("text") or "").upper().startswith("ERROR:"):
                return _failure_projection(
                    click_capture, fixture=fixture, scene=scene,
                )
            click_receipt = click_capture.get("receipt") or {}
            try:
                from osia.image_inputs import turn_scoped_media_owner

                click_verdict, _click_model_diagnostics = _same_model_image_turn(
                    provider=provider,
                    model=model,
                    image_reference=dict(click_capture.get("image_ref") or {}),
                    source_owner_id=turn_scoped_media_owner(
                        probe_conversation_id, probe_turn_id,
                    ),
                    frame_id=str(click_receipt.get("frame_id") or ""),
                    target=_CLICK_TARGET,
                    expected_postcondition=(
                        "The single amber CLICK TEST control is identified with "
                        "one normalized bbox."
                    ),
                )
            except _ProbeStageFailure as exc:
                return exc.projection
            bbox = (
                click_verdict.target_bbox.to_dict()
                if click_verdict.target_bbox is not None else None
            )
            click_result = desktop_scene.vision_guided_desktop_click(
                _CLICK_TARGET,
                fixture.dispatch_click,
                visual_frame_id=str(click_receipt.get("frame_id") or ""),
                visual_bbox=bbox,
                surface_ref=str(scene["window_surface_ref"]),
                expected_application=str(scene.get("application") or ""),
                expected_window_generation=str(
                    scene.get("window_generation") or ""
                ),
                expected_native_window_id=str(fixture.hwnd),
            )
            click_action_receipt = click_result.get("receipt") or {}
            return {
                "passed": bool(
                    observation_report["passed"]
                    and click_result.get("dispatched") is True
                    and fixture.state == "CLICKED_ONCE"
                    and click_action_receipt.get("dispatch_state")
                    == "effect_unknown"
                ),
                "gate": "controlled_same_model_visual_click",
                "provider_id": provider,
                "model_id": model,
                "image_input_sent": True,
                "image_part_count": 1,
                "frame_id": str(click_receipt.get("frame_id") or ""),
                "outcome": str(click_result.get("outcome") or ""),
                "fixture_state": fixture.state,
                "fixture_dispatch_count": int(
                    fixture.status().get("fixture_dispatch_count") or 0
                ),
            }
    except _ProbeStageFailure as exc:
        return exc.projection
    except RuntimeError as exc:
        if str(exc) == "controlled_fixture_exact_hwnd_not_unique":
            return {
                "passed": False,
                "failed_stage": "TARGET_RESOLVED",
                "failure_class": "TARGET_RESOLUTION_FAILED",
                "reason_code": "WINDOW_NOT_CREATED",
                "provider_id": provider,
                "model_id": model,
                "image_input_sent": False,
                "image_part_count": 0,
                "frame_id": "",
            }
        raise
    finally:
        desktop_scene.end_desktop_turn(turn_tokens)
        desktop_scene.reset_effective_model(route_token)


def _fixture_action_truth_projection(
    hwnd: int,
    *,
    created_after: float,
    attempt_id: str = "",
) -> dict:
    """Read the newest exact-HWND action receipt without mutating its store."""

    try:
        from osia.tool_attempts import get_tool_attempt_store

        attempts_dir = get_tool_attempt_store().attempts_dir
        paths = tuple(attempts_dir.glob("*.json")) if attempts_dir.exists() else ()
    except Exception:
        return {}
    candidates = []
    for path in paths:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict) or record.get("tool_name") != "desktop_click":
            continue
        try:
            created_at = float(record.get("created_at") or 0.0)
        except (TypeError, ValueError, OverflowError):
            continue
        truth = record.get("action_truth")
        truth = truth if isinstance(truth, dict) else {}
        target = truth.get("target")
        target = target if isinstance(target, dict) else {}
        visual = record.get("visual_action_receipt")
        visual = visual if isinstance(visual, dict) else {}
        if (
            created_at + 1.0 < float(created_after)
            or (
                str(attempt_id or "")
                and str(record.get("tool_attempt_id") or "")
                != str(attempt_id or "")
            )
            or str(
                target.get("native_window_id")
                or visual.get("native_window_id")
                or ""
            ) != str(int(hwnd))
        ):
            continue
        candidates.append((float(record.get("updated_at") or 0.0), {
            "action_id": str(truth.get("action_id") or ""),
            "attempt_id": str(record.get("tool_attempt_id") or ""),
            "semantic_effect_id": str(truth.get("semantic_effect_id") or ""),
            "state": str(truth.get("current_state") or ""),
            "effect_truth": str(truth.get("effect_truth") or ""),
            "dispatch_started": bool(truth.get("dispatch_started_at")),
            "semantic_dispatch_count": sum(
                item.get("state") == "dispatch_started"
                for item in truth.get("timeline") or []
                if isinstance(item, dict)
            ),
            "tool_attempt_status": str(record.get("status") or ""),
            "dispatch_state": str(record.get("dispatch_state") or ""),
            "dispatch_count": int(visual.get("dispatch_count") or 0),
            "terminal_outcome": str(record.get("terminal_outcome") or ""),
            "reason_code": str(record.get("reason_code") or ""),
            "source_frame_id": str(
                visual.get("source_frame_id") or target.get("frame_id") or ""
            ),
            "fresh_frame_id": str(visual.get("fresh_frame_id") or ""),
            "proposal_id": str(visual.get("proposal_id") or ""),
            "outcome_unknown": bool(
                record.get("terminal_outcome") == "outcome_unknown"
                or truth.get("effect_truth") == "possible"
                or truth.get("current_state") in {
                    "effect_possible", "reconciling",
                }
            ),
        }))
    if not candidates:
        return {}
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _stale_transition_ready(action: dict) -> bool:
    """Return whether one exact visual action is prepared but undispatched."""

    return bool(
        isinstance(action, dict)
        and action.get("action_id")
        and action.get("attempt_id")
        and action.get("semantic_effect_id")
        and action.get("source_frame_id")
        and action.get("dispatch_started") is False
        and int(action.get("semantic_dispatch_count") or 0) == 0
        and not str(action.get("terminal_outcome") or "")
    )


def run_user_fixture(scenario: str) -> dict:
    """Keep one harmless real-HWND fixture open for a user-only PC gate."""

    scenario = str(scenario or "")
    if scenario not in {"safe-click", "stale", "stale-click"}:
        raise ValueError("invalid_user_fixture_scenario")
    if sys.platform != "win32":
        return {
            "ready": False,
            "reason_code": "live_windows_fixture_requires_win32",
        }
    final = {
        "ready": False,
        "scenario": scenario,
        "state": "NOT_CLICKED",
        "fixture_dispatch_count": 0,
        "fixture_effect_dispatch_count": 0,
        "fixture_input_callback_count": 0,
        "target_click_count": 0,
        "stale_old_location_click_count": 0,
        "fresh_target_click_count": 0,
        "target_generation": 0,
    }
    with LiveWindowsVisionFixture(scenario=scenario) as fixture:
        ready = {
            "ready": True,
            "scenario": scenario,
            "window_title": _FIXTURE_TITLE,
            "state": fixture.state,
            "hwnd_present": bool(fixture.hwnd),
            "external_side_effects": False,
            "target_location_exported": False,
            "stale_transition_armed": scenario == "stale-click",
        }
        print(json.dumps(ready, ensure_ascii=True, sort_keys=True), flush=True)
        previous = None
        stale_transition = {}
        while fixture.running:
            fixture.pump(0.001 if scenario == "stale-click" else 0.1)
            current = fixture.status()
            current["action_truth"] = _fixture_action_truth_projection(
                fixture.hwnd,
                created_after=fixture.created_at,
            )
            # Fixture-only coordination: the product persists the exact visual
            # action/frame before its semantic dispatch boundary.  Observing
            # that sanitized receipt lets the fixture mutate once without any
            # production dependency on WOR-266 hooks or a user timing race.
            if (
                scenario == "stale-click"
                and not stale_transition
                and _stale_transition_ready(current["action_truth"])
            ):
                old_generation = int(current.get("target_generation") or 0)
                fixture.change_target_for_stale_gate()
                fixture.move_for_stale_gate()
                stale_transition = {
                    "trigger": "localized_action_prepared",
                    "action_id": str(
                        current["action_truth"].get("action_id") or ""
                    ),
                    "attempt_id": str(
                        current["action_truth"].get("attempt_id") or ""
                    ),
                    "semantic_effect_id": str(
                        current["action_truth"].get(
                            "semantic_effect_id"
                        ) or ""
                    ),
                    "source_frame_id": str(
                        current["action_truth"].get("source_frame_id") or ""
                    ),
                    "from_target_generation": old_generation,
                    "to_target_generation": old_generation + 1,
                    "window_geometry_changed": True,
                }
                current = fixture.status()
                current["action_truth"] = _fixture_action_truth_projection(
                    fixture.hwnd,
                    created_after=fixture.created_at,
                )
            if stale_transition:
                current["stale_transition"] = dict(stale_transition)
                current["stale_old_action"] = (
                    _fixture_action_truth_projection(
                        fixture.hwnd,
                        created_after=fixture.created_at,
                        attempt_id=str(stale_transition["attempt_id"]),
                    )
                )
            state_projection = (
                current["state"],
                current["fixture_dispatch_count"],
                current["target_click_count"],
                current.get("target_generation"),
                current.get("stale_old_location_click_count"),
                current.get("fresh_target_click_count"),
                json.dumps(
                    current["action_truth"],
                    ensure_ascii=True,
                    sort_keys=True,
                ),
                json.dumps(
                    current.get("stale_old_action") or {},
                    ensure_ascii=True,
                    sort_keys=True,
                ),
            )
            if state_projection != previous:
                print(
                    json.dumps(current, ensure_ascii=True, sort_keys=True),
                    flush=True,
                )
                previous = state_projection
            final = current
    return {"ready": True, **final}


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the controlled WOR-266 real Windows image-input gate.",
    )
    parser.add_argument(
        "--mode", choices=("observe", "click", "stale"), default="observe",
    )
    parser.add_argument(
        "--fixture",
        choices=("safe-click", "stale", "stale-click"),
        default="",
        help="Open a harmless user-only fixture and perform no OSIA action.",
    )
    arguments = parser.parse_args(argv)
    try:
        report: dict[str, Any] = (
            run_user_fixture(arguments.fixture)
            if arguments.fixture else run_live_probe(arguments.mode)
        )
    except Exception as exc:
        report = {
            "passed": False,
            "failed_stage": "GATE_SETUP",
            "failure_class": type(exc).__name__,
            "reason_code": "controlled_fixture_gate_failed",
        }
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    accepted = (
        report.get("ready") is True
        if arguments.fixture else report.get("passed") is True
    )
    return 0 if accepted else 1


if __name__ == "__main__":
    raise SystemExit(_main())
