"""Real Unified Chat Computer Use V4 composed probe with mocked OS effects."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import multiprocessing
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time
from typing import Any


_MULTI_TITLE = "OSIA Controlled Multi Action Fixture"
_MULTI_QUERY = "Subnautica"
_CONDITIONAL_QUERY = (
    " ".join(os.environ.get(
        "OSIA_WOR289_CONDITIONAL_QUERY", "The Forest",
    ).split())[:80]
    or "The Forest"
)
_CONDITIONAL_SCENARIOS = frozenset({
    "conditional_play", "conditional_install",
    "v2_visible", "v2_search", "v2_scroll", "v2_primary", "v2_fallback",
})
_MULTI_SCENARIOS = frozenset({
    "search", "type", "enter", "library", *_CONDITIONAL_SCENARIOS,
})


def _multi_child(
    channel,
    scenario: str = "search",
    physical_events: bool = True,
) -> None:
    root = None
    try:
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(
                ctypes.c_void_p(-4),
            )
        except Exception:
            pass
        import tkinter as tk

        scenario = str(scenario or "search").strip().lower()
        if scenario not in _MULTI_SCENARIOS:
            raise ValueError("invalid_multi_fixture_scenario")
        conditional = scenario in _CONDITIONAL_SCENARIOS
        primary_branch = scenario not in {"conditional_install", "v2_fallback"}
        scroll_required = scenario == "v2_scroll"
        expected_query = _CONDITIONAL_QUERY if conditional else _MULTI_QUERY
        state = {
            "focused": scenario == "enter",
            "query": (
                expected_query if scenario == "v2_visible" else
                _MULTI_QUERY if scenario == "enter" else ""
            ),
            "status": (
                "SEARCH_RESULTS" if scenario == "v2_visible" else
                "STORE" if scenario == "library" or conditional else (
                    "TEXT_READY" if scenario == "enter" else (
                        "EMPTY" if scenario == "type" else "NOT_SUBMITTED"
                    )
                )
            ),
            "library_selected": scenario == "v2_visible",
            "scrolled": False,
            "callbacks": [],
            "click_count": 0,
            "target_click_count": 0,
            "library_click_count": 0,
            "field_click_count": 0,
            "result_select_count": 0,
            "play_click_count": 0,
            "install_click_count": 0,
            "scroll_count": 0,
            "enter_count": 0,
            "character_count": 0,
            "physical_callback_count": 0,
            "mock_callback_count": 0,
        }
        root = tk.Tk()
        window_title = (
            "AppX" if scenario == "library" or conditional else _MULTI_TITLE
        )
        root.title(window_title)
        root.geometry("900x600+140+110")
        root.minsize(900, 600)
        root.maxsize(900, 600)
        canvas = tk.Canvas(
            root, width=900, height=600, highlightthickness=0,
            background="#111827", takefocus=1,
        )
        canvas.pack(fill="both", expand=True)

        def draw():
            canvas.delete("all")
            canvas.create_rectangle(0, 0, 900, 90, fill="#0B1220", outline="")
            canvas.create_text(
                38, 45, anchor="w", text=(
                    "CONTROLLED GAME CLIENT"
                    if scenario == "library" or conditional
                    else "VISUAL GAME SEARCH"
                ),
                fill="#93C5FD", font=("Segoe UI", 22, "bold"),
            )
            if scenario == "library" or conditional:
                canvas.create_rectangle(
                    80, 105, 270, 170, fill="#1E293B", outline="#64748B",
                    width=4,
                )
                canvas.create_text(
                    175, 137, text="STORE", fill="#FFFFFF",
                    font=("Segoe UI", 19, "bold"),
                )
                library_fill = (
                    "#075985" if state["library_selected"] else "#1E293B"
                )
                canvas.create_rectangle(
                    300, 105, 720, 205, fill=library_fill,
                    outline="#38BDF8", width=5,
                )
                canvas.create_text(
                    510, 155, text="LIBRARY", fill="#FFFFFF",
                    font=("Segoe UI", 19, "bold"),
                )
            # The real Steam field does not expose a reliably legible visual
            # focus checkpoint.  Keep focus as internal input readiness in the
            # composed Library fixture, without drawing a synthetic witness.
            outline = (
                "#38BDF8"
                if state["focused"] and scenario not in {
                    "library", *_CONDITIONAL_SCENARIOS,
                } else "#64748B"
            )
            if (
                scenario not in {"library", *_CONDITIONAL_SCENARIOS}
                or state["library_selected"]
            ) and not state["status"].startswith("GAME_DETAILS"):
                canvas.create_rectangle(
                    160, 210, 740, 305, fill="#1E293B",
                    outline=outline, width=7,
                )
                value = state["query"] or "SEARCH LIBRARY"
                canvas.create_text(
                    190, 257, anchor="w", text=value,
                    fill="#FFFFFF" if state["query"] else "#94A3B8",
                    font=("Segoe UI", 25, "bold"),
                )
            result_visible = not scroll_required or state["scrolled"]
            if (
                conditional
                and state["status"] == "SEARCH_RESULTS"
                and result_visible
            ):
                canvas.create_rectangle(
                    150, 325, 750, 405, fill="#164E63",
                    outline="#67E8F9", width=5,
                )
                canvas.create_text(
                    450, 365, text=expected_query.upper(), fill="#FFFFFF",
                    font=("Segoe UI", 24, "bold"),
                )
            elif (
                conditional
                and state["status"] == "SEARCH_RESULTS"
                and (not scroll_required or state["scrolled"])
            ):
                canvas.create_text(
                    450, 365, text="MORE RESULTS BELOW — SCROLL",
                    fill="#FBBF24", font=("Segoe UI", 20, "bold"),
                )
            if conditional and state["status"].startswith("GAME_DETAILS"):
                branch_label = (
                    "PLAY" if primary_branch else "INSTALL"
                )
                canvas.create_text(
                    450, 225,
                    text=f"{expected_query.upper()} — GAME DETAILS",
                    fill="#FFFFFF", font=("Segoe UI", 22, "bold"),
                )
                canvas.create_rectangle(
                    280, 300, 620, 390, fill="#166534",
                    outline="#86EFAC", width=5,
                )
                canvas.create_text(
                    450, 345, text=branch_label, fill="#FFFFFF",
                    font=("Segoe UI", 25, "bold"),
                )
            canvas.create_text(
                450, 420 if conditional else 365, text={
                    "search": "Click field, type Subnautica, press Enter",
                    "type": "Click field, type Subnautica, do not press Enter",
                    "enter": "TEXT_READY: press Enter once, do not click or type",
                    "library": "Complete the requested sequence without Enter",
                    "conditional_play": "Follow the requested conditional workflow",
                    "conditional_install": "Follow the requested conditional workflow",
                }.get(scenario, "Complete the semantic workflow from current state"),
                fill="#CBD5E1", font=("Segoe UI", 16),
            )
            fill = (
                "#15803D"
                if state["status"] in {
                    "TEXT_READY", "SEARCH_SUBMITTED",
                    "PLAY_LAUNCHED", "INSTALL_STARTED",
                }
                else "#7C2D12"
            )
            canvas.create_rectangle(
                250, 440, 650, 520, fill=fill, outline="#F8FAFC", width=4,
            )
            canvas.create_text(
                450, 480, text=state["status"], fill="#FFFFFF",
                font=("Consolas", 22, "bold"),
            )
            root.update_idletasks()

        native_hwnd = {"value": 0}

        def hwnd():
            return int(native_hwnd["value"] or root.winfo_id())

        def client_point_to_canvas(point) -> tuple[int, int]:
            client_rect = wintypes.RECT()
            if not ctypes.windll.user32.GetClientRect(
                hwnd(), ctypes.byref(client_rect),
            ):
                raise RuntimeError("multi_fixture_client_rect_unavailable")
            client_width = max(1, int(client_rect.right - client_rect.left))
            client_height = max(1, int(client_rect.bottom - client_rect.top))
            return (
                int(round(int(point.x) * canvas.winfo_width() / client_width)),
                int(round(int(point.y) * canvas.winfo_height() / client_height)),
            )

        def diagnostic_geometry() -> dict:
            user32 = ctypes.windll.user32
            previous = user32.SetThreadDpiAwarenessContext(
                ctypes.c_void_p(-4),
            )
            try:
                window_rect = wintypes.RECT()
                client_rect = wintypes.RECT()
                if not user32.GetWindowRect(
                    hwnd(), ctypes.byref(window_rect),
                ) or not user32.GetClientRect(
                    hwnd(), ctypes.byref(client_rect),
                ):
                    raise RuntimeError("multi_fixture_diagnostic_rect_unavailable")
                origin = wintypes.POINT(0, 0)
                if not user32.ClientToScreen(hwnd(), ctypes.byref(origin)):
                    raise RuntimeError("multi_fixture_diagnostic_origin_unavailable")
                client_width = max(1, int(client_rect.right - client_rect.left))
                client_height = max(1, int(client_rect.bottom - client_rect.top))
                canvas_width = max(1, int(canvas.winfo_width()))
                canvas_height = max(1, int(canvas.winfo_height()))
                field = (160, 210, 740, 305)
                target_client = (
                    field[0] * client_width / canvas_width,
                    field[1] * client_height / canvas_height,
                    field[2] * client_width / canvas_width,
                    field[3] * client_height / canvas_height,
                )
                return {
                    "target_canvas_bbox": list(field),
                    "canvas_dimensions": [canvas_width, canvas_height],
                    "target_client_physical_bbox": [
                        round(value, 3) for value in target_client
                    ],
                    "target_screen_physical_bbox": [
                        round(origin.x + target_client[0], 3),
                        round(origin.y + target_client[1], 3),
                        round(origin.x + target_client[2], 3),
                        round(origin.y + target_client[3], 3),
                    ],
                    "window_rect_physical": [
                        int(window_rect.left), int(window_rect.top),
                        int(window_rect.right), int(window_rect.bottom),
                    ],
                    "client_rect_physical": [
                        0, 0, client_width, client_height,
                    ],
                    "client_origin_physical": [int(origin.x), int(origin.y)],
                    "dpi": int(user32.GetDpiForWindow(hwnd())),
                }
            finally:
                if previous:
                    user32.SetThreadDpiAwarenessContext(previous)

        def status_payload():
            return {
                "state": state["status"],
                "focused": bool(state["focused"]),
                "query": state["query"],
                "callback_count": len(state["callbacks"]),
                "callbacks": list(state["callbacks"]),
                "click_count": int(state["click_count"]),
                "target_click_count": int(state["target_click_count"]),
                "library_click_count": int(state["library_click_count"]),
                "field_click_count": int(state["field_click_count"]),
                "result_select_count": int(state["result_select_count"]),
                "play_click_count": int(state["play_click_count"]),
                "install_click_count": int(state["install_click_count"]),
                "library_selected": bool(state["library_selected"]),
                "scrolled": bool(state["scrolled"]),
                "scroll_count": int(state["scroll_count"]),
                "enter_count": int(state["enter_count"]),
                "character_count": int(state["character_count"]),
                "physical_callback_count": int(
                    state["physical_callback_count"]
                ),
                "mock_callback_count": int(state["mock_callback_count"]),
                "scenario": scenario,
            }

        def record_callback(action: str, before: str, *, physical: bool) -> None:
            counter = (
                "physical_callback_count" if physical
                else "mock_callback_count"
            )
            state[counter] += 1
            state["callbacks"].append({
                "action": action,
                "before": before,
                "after": state["status"],
                "physical_input": bool(physical),
            })
            state["callbacks"] = state["callbacks"][-32:]

        def apply_click(x: int, y: int, *, physical: bool) -> None:
            before = state["status"]
            state["click_count"] += 1
            in_field = 160 <= int(x) <= 740 and 210 <= int(y) <= 305
            if (
                scenario in {"library", *_CONDITIONAL_SCENARIOS}
                and not state["library_selected"]
            ):
                state["library_selected"] = True
                state["library_click_count"] += 1
                state["target_click_count"] += 1
                state["focused"] = False
                state["status"] = "LIBRARY"
            elif conditional and state["status"] == "SEARCH_RESULTS":
                state["result_select_count"] += 1
                state["target_click_count"] += 1
                state["focused"] = False
                state["status"] = (
                    "GAME_DETAILS_PLAY"
                    if primary_branch
                    else "GAME_DETAILS_INSTALL"
                )
            elif conditional and state["status"].startswith("GAME_DETAILS"):
                state["target_click_count"] += 1
                if primary_branch:
                    state["play_click_count"] += 1
                    state["status"] = "PLAY_LAUNCHED"
                else:
                    state["install_click_count"] += 1
                    state["status"] = "INSTALL_STARTED"
            elif scenario in {
                "library", *_CONDITIONAL_SCENARIOS,
            } or in_field:
                state["target_click_count"] += 1
                state["field_click_count"] += 1
                state["focused"] = True
                canvas.focus_set()
                if scenario == "library" or conditional:
                    state["status"] = "LIBRARY"
            if scenario == "enter":
                state["status"] = "UNEXPECTED_CLICK"
            record_callback("click", before, physical=physical)
            draw()

        def apply_scroll(*, physical: bool) -> None:
            before = state["status"]
            state["scroll_count"] += 1
            if scroll_required and state["status"] == "SEARCH_RESULTS":
                state["scrolled"] = True
            record_callback("scroll", before, physical=physical)
            draw()

        def update_type_state() -> None:
            if scenario in {"type", "library", *_CONDITIONAL_SCENARIOS}:
                if state["query"].casefold() == expected_query.casefold():
                    state["status"] = (
                        "SEARCH_RESULTS" if conditional else "TEXT_READY"
                    )
                elif expected_query.casefold().startswith(
                    state["query"].casefold()
                ):
                    state["status"] = "EMPTY" if not state["query"] else "TYPING"
                else:
                    state["status"] = "TEXT_MISMATCH"

        def apply_text(text: str, *, physical: bool) -> None:
            before = state["status"]
            value = str(text or "")
            if state["focused"]:
                if scenario == "enter" and value:
                    state["status"] = "UNEXPECTED_TEXT_INPUT"
                else:
                    state["query"] += value
                    state["character_count"] += len(value)
                    update_type_state()
            record_callback("type" if not physical else "character", before,
                            physical=physical)
            draw()

        def apply_keypress(key: str, *, physical: bool) -> None:
            before = state["status"]
            normalized = str(key or "").strip().lower()
            if normalized in {"enter", "return"}:
                state["enter_count"] += 1
                if (
                    state["focused"]
                    and state["query"].casefold() == _MULTI_QUERY.casefold()
                    and scenario in {"search", "enter"}
                ):
                    state["status"] = "SEARCH_SUBMITTED"
                elif scenario == "type":
                    state["status"] = "UNEXPECTED_ENTER"
            record_callback("keypress", before, physical=physical)
            draw()

        def on_canvas_click(event) -> None:
            apply_click(int(event.x), int(event.y), physical=True)

        def on_keypress(event):
            keysym = str(getattr(event, "keysym", "") or "").lower()
            character = str(getattr(event, "char", "") or "")
            if keysym in {"return", "kp_enter"}:
                apply_keypress("enter", physical=True)
                return "break"
            if character and character.isprintable():
                apply_text(character, physical=True)
                return "break"
            return None

        if physical_events:
            canvas.bind("<Button-1>", on_canvas_click)
            canvas.bind("<KeyPress>", on_keypress)

        draw()
        root.deiconify()
        root.lift()
        root.focus_force()
        canvas.focus_set()
        root.update()
        from osia.wor266_live_probe import _current_process_window

        native_hwnd["value"] = _current_process_window(window_title)
        channel.send({"ok": True, "hwnd": hwnd(), "title": window_title})
        running = True
        while running:
            root.update_idletasks()
            root.update()
            while channel.poll():
                request = channel.recv()
                command = str(request.get("command") or "")
                if command == "click":
                    point = wintypes.POINT(
                        int(request.get("x") or 0), int(request.get("y") or 0),
                    )
                    ctypes.windll.user32.ScreenToClient(hwnd(), ctypes.byref(point))
                    canvas_x, canvas_y = client_point_to_canvas(point)
                    apply_click(canvas_x, canvas_y, physical=False)
                elif command == "type":
                    apply_text(str(request.get("text") or ""), physical=False)
                elif command == "keypress":
                    apply_keypress(
                        str(request.get("key") or ""), physical=False,
                    )
                elif command == "scroll":
                    apply_scroll(physical=False)
                elif command == "set_state":
                    for key in (
                        "focused", "query", "status", "library_selected", "scrolled",
                    ):
                        if key in request:
                            state[key] = request[key]
                    draw()
                elif command == "focus":
                    root.deiconify()
                    root.lift()
                    root.focus_force()
                    canvas.focus_set()
                    root.update_idletasks()
                    root.update()
                elif command == "status":
                    channel.send({"ok": True, **status_payload()})
                    continue
                elif command == "diagnostic_geometry":
                    channel.send({"ok": True, **diagnostic_geometry()})
                    continue
                elif command == "close":
                    channel.send({"ok": True})
                    running = False
                    break
                else:
                    channel.send({"ok": False, "error": "invalid_command"})
                    continue
                channel.send({"ok": True, **status_payload()})
            time.sleep(0.01)
    except BaseException as exc:
        try:
            channel.send({"ok": False, "error": type(exc).__name__})
        except Exception:
            pass
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        try:
            channel.close()
        except Exception:
            pass


class _MultiFixture:
    def __init__(
        self,
        scenario: str = "search",
        *,
        physical_events: bool = True,
    ):
        scenario = str(scenario or "search").strip().lower()
        if scenario not in _MULTI_SCENARIOS:
            raise ValueError("invalid_multi_fixture_scenario")
        self._physical_events = bool(physical_events)
        context = multiprocessing.get_context("spawn")
        self._channel, child = context.Pipe(duplex=True)
        self._process = context.Process(
            target=_multi_child,
            args=(child, scenario, bool(physical_events)),
            name="osia-wor289-v4-multi-fixture",
            daemon=True,
        )
        self._closed = False
        self._process.start()
        child.close()
        if not self._channel.poll(15.0):
            self.close()
            raise RuntimeError("multi_fixture_start_timeout")
        ready = self._channel.recv()
        if not isinstance(ready, dict) or ready.get("ok") is not True:
            self.close()
            raise RuntimeError(str((ready or {}).get("error") or "fixture_failed"))
        self.hwnd = int(ready.get("hwnd") or 0)
        self.title = str(ready.get("title") or _MULTI_TITLE)
        from osia.tools import desktop_control

        foreground = desktop_control._foreground_window_win32()
        foreground_hwnd = int((foreground or (0,))[0] or 0)
        self._controlled_foreground_hwnd = (
            foreground_hwnd if foreground_hwnd != self.hwnd else 0
        )
        self._foreground_activation_receipts: list[dict] = []

    def _request(self, command: str, **values) -> dict:
        self._channel.send({"command": command, **values})
        if not self._channel.poll(8.0):
            raise RuntimeError("multi_fixture_command_timeout")
        result = self._channel.recv()
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise RuntimeError(str((result or {}).get("error") or "fixture_failed"))
        return result

    def focus(self):
        from osia.tools import desktop_control

        self._request("focus")
        if not self._physical_events:
            return
        status, _detail = desktop_control.focus_app_window(
            (self.hwnd, self.title, self._process.pid), timeout=3.0,
        )
        if status != "ready" and self._physical_events:
            raise RuntimeError("multi_fixture_focus_unconfirmed")

    def window_state(self, hwnd: int) -> dict | None:
        """Live exact identity plus a deterministic foreground state machine."""

        from osia.computer_use_v4 import _default_window_state

        state = _default_window_state(int(hwnd))
        if state is None or int(state.get("hwnd") or 0) != self.hwnd:
            return state
        state = dict(state)
        state["foreground_hwnd"] = int(self._controlled_foreground_hwnd)
        return state

    def foreground_activation(self, frame, state) -> dict:
        """Faithfully simulate Win32 foreground ownership for the fixture."""

        from osia.computer_use_v4 import _default_window_state, _window_token

        before = int(state.get("foreground_hwnd") or 0)
        live = _default_window_state(int(frame.hwnd))
        reason = "target_foreground_activation_failed"
        verified = bool(
            live
            and int(live.get("hwnd") or 0) == self.hwnd == int(frame.hwnd)
            and int(live.get("pid") or 0) == self._process.pid == int(frame.pid)
            and str(live.get("window_class") or "") == frame.window_class
            and str(live.get("window_title") or "") == frame.window_title
            and _window_token(live) == frame.window_token
        )
        if verified:
            self._request("focus")
            self._controlled_foreground_hwnd = int(frame.hwnd)
            reason = "target_foreground_verified"
        receipt = {
            "attempted": True,
            "status": "verified" if verified else "failed",
            "target_hwnd": str(frame.hwnd),
            "target_pid": int(frame.pid),
            "before_foreground_hwnd": str(before),
            "verified_foreground_hwnd": (
                str(frame.hwnd) if verified else str(before)
            ),
            "reason_code": reason,
            "adapter": "controlled_exact_window_foreground",
            "completed_at": time.time(),
        }
        self._foreground_activation_receipts.append(dict(receipt))
        return receipt

    def client_point_to_screen(self, x: int, y: int) -> tuple[int, int]:
        point = wintypes.POINT(int(x), int(y))
        if not ctypes.windll.user32.ClientToScreen(
            int(self.hwnd), ctypes.byref(point),
        ):
            raise RuntimeError("multi_fixture_client_coordinate_unavailable")
        return int(point.x), int(point.y)

    def click(self, _action, point):
        return self._request("click", x=point[0], y=point[1])

    def type(self, action, _point):
        return self._request("type", text=action.text)

    def keypress(self, action, _point):
        return self._request("keypress", key=action.key)

    def scroll(self, _action, _point):
        return self._request("scroll")

    def set_state(self, **values):
        return self._request("set_state", **values)

    def status(self):
        status = self._request("status")
        status.update({
            "fixture_target_hwnd": self.hwnd,
            "fixture_target_pid": self._process.pid,
            "controlled_foreground_hwnd": self._controlled_foreground_hwnd,
            "foreground_activation_receipts": [
                dict(item) for item in self._foreground_activation_receipts
            ],
        })
        return status

    def diagnostic_geometry(self):
        return self._request("diagnostic_geometry")

    def close(self):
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
        self._process.join(timeout=3.0)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(timeout=2.0)
        self._channel.close()

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback):
        self.close()


def _install_account_provider():
    from osia.chatgpt_account import provider as provider_module
    from osia.chatgpt_account.app_server_client import AppServerClient

    client = AppServerClient(
        runtime_partition="wor289-v4-unified",
        compact_logs_on_startup=False,
    )
    if client.operational_image_log_residual_count() != 0:
        raise RuntimeError("private_image_log_cleanup_unproven")
    provider = provider_module.ChatGPTAccountProvider(client=client)
    provider.list_models(force=True)
    with provider_module._PROVIDER_LOCK:
        provider_module._PROVIDER = provider
    return provider


def _agent(
    provider,
    *,
    conversation_id: str,
    turn_id: str,
    model: str = "gpt-5.6-terra",
):
    from osia.agent import OSIAAgent

    agent = OSIAAgent(model=model, lang="fr")
    agent._chatgpt_conversation_id = conversation_id
    request_id = "request_" + secrets.token_urlsafe(10)
    agent._tool_attempt_metadata = {
        "conversation_id": conversation_id,
        "turn_id": turn_id,
        "request_id": request_id,
        "run_id": turn_id,
        "provider_id": "chatgpt_account",
        "model_id": model,
        "effective_reasoning": "auto",
        "owner_scope": "chat",
    }
    agent.set_model(model, provider="chatgpt_account")
    agent.configure_execution_trace(
        conversation_id=conversation_id,
        request_id=request_id,
        turn_id=turn_id,
        run_id=turn_id,
        provider_id="chatgpt_account",
        model_id=model,
        effective_reasoning="auto",
    )
    return agent


def _run_terminal(agent, request: str, *, conversation_id: str, turn_id: str):
    final = agent.run_terminal_turn(
        request,
        turn_id=turn_id,
        semantic_objective=request,
        execution_required=True,
        current_conversation_id=conversation_id,
        canonical_output=True,
    )
    terminal = dict(agent._turn_terminal_results.get(turn_id) or {})
    return final, terminal


def _scenario_a(root: Path) -> dict[str, Any]:
    from osia.computer_use_v4_integration import computer_use_v4_test_scope
    from osia.tool_attempts import ToolAttemptStore
    from osia.wor289_v4_probe import _V4FixtureProcess
    from osia import tool_attempts

    request = (
        "Dans la fenêtre OSIA Controlled Vision Fixture, localise visuellement "
        "le contrôle CLICK TEST et clique-le exactement une fois."
    )
    conversation_id = "wor289-unified-a-" + secrets.token_urlsafe(8)
    turn_id = "turn-wor289-unified-a-" + secrets.token_urlsafe(8)
    store = ToolAttemptStore(root / "attempts-a")
    trace = []
    prior_store, prior_coordinator = (
        tool_attempts._DEFAULT_STORE, tool_attempts._DEFAULT_COORDINATOR,
    )
    tool_attempts._DEFAULT_STORE = store
    tool_attempts._DEFAULT_COORDINATOR = None
    try:
        with _V4FixtureProcess("safe-click") as fixture:
            fixture.focus()
            agent = _agent(None, conversation_id=conversation_id, turn_id=turn_id)
            with computer_use_v4_test_scope(
                vision_capable=True,
                window_resolver=lambda _window: fixture.hwnd,
                action_store=store,
                dispatchers={
                    "click": lambda _action, point: fixture.mock_click(point),
                    "double_click": lambda _action, point: fixture.mock_click(point),
                },
                dispatch_result_verifier=lambda result, _action, _frame: bool(
                    isinstance(result, dict) and result.get("state") == "CLICKED_ONCE"
                ),
                observation_verifier=lambda _frame: (
                    fixture.status().get("state") == "CLICKED_ONCE"
                ),
                before_action_handoff=lambda _tool, _arguments: fixture.focus(),
                trace=trace,
                trace_print=True,
            ):
                final, terminal = _run_terminal(
                    agent, request,
                    conversation_id=conversation_id, turn_id=turn_id,
                )
            fixture_state = fixture.status()
    finally:
        tool_attempts._DEFAULT_STORE = prior_store
        tool_attempts._DEFAULT_COORDINATOR = prior_coordinator
    observations = [item for item in trace if item.get("event") == "observation"]
    actions = [item for item in trace if item.get("event") == "action"]
    checks = {
        "terra_selected_v4_screenshot": len(observations) >= 2,
        "same_model_route": all(
            item.get("provider_id") == "chatgpt_account"
            and item.get("model_id") == "gpt-5.6-terra"
            for item in observations
        ),
        "terra_selected_click": any(
            item.get("tool_name") == "computer_click"
            and item.get("event") in {
                "model_action_requested", "execution_record",
            }
            for item in trace
        ),
        "one_mocked_callback": fixture_state.get("fixture_input_callback_count") == 1,
        "clicked_once": fixture_state.get("state") == "CLICKED_ONCE",
        "fresh_post_action_observation": bool(
            len({item.get("frame_id") for item in observations}) >= 2
        ),
        "canonical_terminal_success": terminal.get("terminal_state") == "success_verified",
        "no_physical_input": all(
            item.get("os_input_requested_by_callback") is False
            for item in fixture_state.get("fixture_callback_journal", ())
        ),
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "final": final,
        "terminal": terminal,
        "trace": trace,
        "fixture": fixture_state,
        "guidance_history": list(
            getattr(agent, "execution_guidance_history", [])
        ),
    }


def _scenario_b(root: Path) -> dict[str, Any]:
    from osia.computer_use_v4_integration import computer_use_v4_test_scope
    from osia.tool_attempts import ToolAttemptStore
    from osia import tool_attempts

    request = (
        "Dans la fenêtre OSIA Controlled Multi Action Fixture, utilise le champ "
        "visuel pour rechercher Subnautica : clique le champ, saisis Subnautica, "
        "puis valide avec Entrée. Termine quand SEARCH_SUBMITTED est visible."
    )
    conversation_id = "wor289-unified-b-" + secrets.token_urlsafe(8)
    turn_id = "turn-wor289-unified-b-" + secrets.token_urlsafe(8)
    store = ToolAttemptStore(root / "attempts-b")
    trace = []
    prior_store, prior_coordinator = (
        tool_attempts._DEFAULT_STORE, tool_attempts._DEFAULT_COORDINATOR,
    )
    tool_attempts._DEFAULT_STORE = store
    tool_attempts._DEFAULT_COORDINATOR = None
    try:
        with _MultiFixture() as fixture:
            fixture.focus()
            agent = _agent(None, conversation_id=conversation_id, turn_id=turn_id)
            with computer_use_v4_test_scope(
                vision_capable=True,
                window_resolver=lambda _window: fixture.hwnd,
                window_state=fixture.window_state,
                foreground_activation=fixture.foreground_activation,
                action_store=store,
                dispatchers={
                    "click": fixture.click,
                    "double_click": fixture.click,
                    "type": fixture.type,
                    "keypress": fixture.keypress,
                },
                dispatch_result_verifier=lambda result, _action, _frame: bool(
                    isinstance(result, dict)
                    and int(result.get("callback_count") or 0) >= 1
                ),
                observation_verifier=lambda _frame: (
                    fixture.status().get("state") == "SEARCH_SUBMITTED"
                ),
                before_action_handoff=lambda _tool, _arguments: fixture.focus(),
                trace=trace,
                trace_print=True,
            ):
                final, terminal = _run_terminal(
                    agent, request,
                    conversation_id=conversation_id, turn_id=turn_id,
                )
            fixture_state = fixture.status()
    finally:
        tool_attempts._DEFAULT_STORE = prior_store
        tool_attempts._DEFAULT_COORDINATOR = prior_coordinator
    kinds = [item.get("action") for item in fixture_state.get("callbacks", ())]
    observations = [item for item in trace if item.get("event") == "observation"]
    checks = {
        "at_least_two_action_types": len(set(kinds)) >= 2,
        "click_type_enter": kinds == ["click", "type", "keypress"],
        "query_exact": fixture_state.get("query") == _MULTI_QUERY,
        "submitted": fixture_state.get("state") == "SEARCH_SUBMITTED",
        "post_action_observation": len(observations) >= 2,
        "canonical_terminal_success": terminal.get("terminal_state") == "success_verified",
        "no_physical_input": all(
            item.get("physical_input") is False
            for item in fixture_state.get("callbacks", ())
        ),
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "final": final,
        "terminal": terminal,
        "trace": trace,
        "fixture": fixture_state,
    }


def _scenario_loop(root: Path) -> dict[str, Any]:
    """Reproduce the real post-Library reconciliation frontier safely."""

    from osia.computer_use_v4_integration import computer_use_v4_test_scope
    from osia.tool_attempts import ToolAttemptStore, WAITING_TOOL_RESULT
    from osia import tool_attempts

    request = (
        "Dans AppX, clique sur LIBRARY, clique dans la barre de recherche "
        "de la bibliothèque et tape Subnautica. Vérifie ensuite visuellement "
        "que Subnautica est présent dans le champ de recherche."
    )
    conversation_id = "wor289-loop-" + secrets.token_urlsafe(8)
    turn_id = "turn-wor289-loop-" + secrets.token_urlsafe(8)
    store = ToolAttemptStore(root / "attempts-loop")
    trace = []
    prior_store, prior_coordinator = (
        tool_attempts._DEFAULT_STORE, tool_attempts._DEFAULT_COORDINATOR,
    )
    tool_attempts._DEFAULT_STORE = store
    tool_attempts._DEFAULT_COORDINATOR = None
    try:
        with _MultiFixture("library", physical_events=False) as fixture:
            fixture.focus()
            agent = _agent(None, conversation_id=conversation_id, turn_id=turn_id)
            with computer_use_v4_test_scope(
                vision_capable=True,
                window_resolver=lambda _window: fixture.hwnd,
                window_state=fixture.window_state,
                foreground_activation=fixture.foreground_activation,
                action_store=store,
                dispatchers={
                    "click": fixture.click,
                    "double_click": fixture.click,
                    "type": fixture.type,
                    "keypress": fixture.keypress,
                },
                dispatch_result_verifier=lambda *_args: False,
                observation_verifier=lambda _frame: False,
                before_action_handoff=lambda _tool, _arguments: fixture.focus(),
                trace=trace,
                trace_print=True,
            ):
                final, terminal = _run_terminal(
                    agent, request,
                    conversation_id=conversation_id,
                    turn_id=turn_id,
                )
                activated = False
                if final == WAITING_TOOL_RESULT:
                    activated = agent.activate_pending_tool_attempt()
                    deadline = time.time() + 300.0
                    while time.time() < deadline:
                        terminal = dict(
                            agent._turn_terminal_results.get(turn_id) or {}
                        )
                        if terminal:
                            final = str(terminal.get("final_text") or "")
                            break
                        time.sleep(0.25)
            fixture_state = fixture.status()
            attempt_receipts = []
            for path in sorted(store.attempts_dir.glob("attempt_*.json")):
                durable = store.get_attempt(path.stem) or {}
                truth = durable.get("action_truth") or {}
                attempt_receipts.append({
                    "tool": durable.get("tool_name"),
                    "status": durable.get("status"),
                    "terminal_outcome": durable.get("terminal_outcome"),
                    "dispatch_state": durable.get("dispatch_state"),
                    "effect_truth": truth.get("effect_truth"),
                    "reason_code": truth.get("current_reason"),
                    "primitive_journal": [
                        {
                            "primitive_id": item.get("primitive_id"),
                            "action_id": item.get("action_id"),
                            "semantic_effect_id": item.get(
                                "semantic_effect_id"
                            ),
                            "operation": item.get("uia_pattern"),
                            "lifecycle": item.get("lifecycle"),
                            "effect_classification": item.get(
                                "effect_classification"
                            ),
                        }
                        for item in durable.get("primitive_journal") or []
                        if isinstance(item, dict)
                    ],
                })
    finally:
        tool_attempts._DEFAULT_STORE = prior_store
        tool_attempts._DEFAULT_COORDINATOR = prior_coordinator

    observations = [item for item in trace if item.get("event") == "observation"]
    requested = [
        item for item in trace if item.get("event") == "model_action_requested"
    ]
    blocked = [
        item for item in trace
        if item.get("event") == "strategy_preflight"
        and item.get("allowed") is False
    ]
    grounded = [
        item for item in trace if item.get("event") == "grounded_observation"
    ]
    callback_actions = [
        item.get("action") for item in fixture_state.get("callbacks", ())
    ]
    batch_primitives = next((
        item.get("primitive_journal") or []
        for item in attempt_receipts
        if item.get("tool") == "computer_actions"
    ), [])
    checks = {
        "library_clicked_once": fixture_state.get("library_click_count") == 1,
        "library_visible": fixture_state.get("library_selected") is True,
        "fresh_post_library_frame": len(observations) >= 2,
        "library_grounded": bool(grounded),
        "search_field_clicked_once": fixture_state.get("field_click_count") == 1,
        "query_typed_once": fixture_state.get("query") == _MULTI_QUERY,
        "exact_character_count": fixture_state.get("character_count") == len(
            _MULTI_QUERY
        ),
        "no_enter": fixture_state.get("enter_count") == 0,
        "natural_callback_sequence": callback_actions == [
            "click", "click", "type",
        ],
        "no_unknown_mutation_attempt": not any(
            item.get("reason_code")
            == "ambiguous_effect_requires_reconciliation"
            for item in blocked
        ),
        "all_effects_verified": bool(attempt_receipts) and all(
            item.get("effect_truth") == "verified"
            for item in attempt_receipts
            if item.get("dispatch_state") != "not_dispatched"
        ),
        "batch_primitive_identities_distinct": bool(batch_primitives) and (
            len({item.get("action_id") for item in batch_primitives})
            == len(batch_primitives)
            and len({
                item.get("semantic_effect_id") for item in batch_primitives
            }) == len(batch_primitives)
        ),
        "batch_primitives_verified": bool(batch_primitives) and all(
            item.get("lifecycle") == "verified"
            and item.get("effect_classification") == "verified"
            for item in batch_primitives
        ),
        "canonical_success": terminal.get("terminal_state")
        == "success_verified",
        "no_physical_input": fixture_state.get("physical_callback_count") == 0,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "pending_attempt_activated": activated,
        "attempt_receipts": attempt_receipts,
        "final": final,
        "terminal": terminal,
        "trace": trace,
        "fixture": fixture_state,
    }


def _scenario_conditional(
    root: Path,
    branch: str,
    *,
    scenario_override: str = "",
    request_override: str = "",
    initial_state: dict[str, Any] | None = None,
    terminal_wait_seconds: float = 360.0,
    conversation_id_override: str = "",
    turn_id_override: str = "",
) -> dict[str, Any]:
    """Run the conditional game-state workflow with mocked callbacks only."""

    from osia import tool_attempts
    from osia.computer_use_v4_integration import computer_use_v4_test_scope
    from osia.tool_attempts import ToolAttemptStore, WAITING_TOOL_RESULT
    from osia.turn_terminality import TurnTerminalityController

    scenario = str(scenario_override or (
        "conditional_play" if branch == "play" else "conditional_install"
    ))
    request = str(request_override or (
        "clique sur library, apres clique sur la barre de recherche, "
        f"écris {_CONDITIONAL_QUERY}, et clique sur le jeu "
        f"{_CONDITIONAL_QUERY} dans la bibliothèque, et clique sur play "
        "si il y'a sinon clique sur install"
    ))
    conversation_id = str(
        conversation_id_override
        or "wor289-conditional-" + secrets.token_urlsafe(8)
    )
    turn_id = str(
        turn_id_override
        or "turn-wor289-conditional-" + secrets.token_urlsafe(8)
    )
    store = ToolAttemptStore(root / f"attempts-conditional-{branch}")
    trace = []
    prior_store, prior_coordinator = (
        tool_attempts._DEFAULT_STORE, tool_attempts._DEFAULT_COORDINATOR,
    )
    original_evaluate = TurnTerminalityController.evaluate

    def traced_evaluate(controller, *args, **kwargs):
        decision = original_evaluate(controller, *args, **kwargs)
        trace.append({
            "event": "terminality_decision",
            "action": decision.action,
            "terminal_state": decision.terminal_state,
            "reason_code": decision.reason_code,
            "next_strategy": decision.next_strategy,
            "postcondition": decision.postcondition,
        })
        if len(trace) > 2048:
            del trace[:-2048]
        return decision

    tool_attempts._DEFAULT_STORE = store
    tool_attempts._DEFAULT_COORDINATOR = None
    TurnTerminalityController.evaluate = traced_evaluate
    try:
        with _MultiFixture(scenario, physical_events=False) as fixture:
            if initial_state:
                fixture.set_state(**initial_state)
            fixture.focus()
            agent = _agent(None, conversation_id=conversation_id, turn_id=turn_id)
            with computer_use_v4_test_scope(
                vision_capable=True,
                window_resolver=lambda _window: fixture.hwnd,
                window_state=fixture.window_state,
                foreground_activation=fixture.foreground_activation,
                action_store=store,
                dispatchers={
                    "click": fixture.click,
                    "double_click": fixture.click,
                    "type": fixture.type,
                    "keypress": fixture.keypress,
                    "scroll": fixture.scroll,
                },
                dispatch_result_verifier=lambda *_args: False,
                observation_verifier=lambda _frame: False,
                before_action_handoff=lambda _tool, _arguments: fixture.focus(),
                trace=trace,
                trace_print=True,
            ):
                final, terminal = _run_terminal(
                    agent, request,
                    conversation_id=conversation_id, turn_id=turn_id,
                )
                activated = False
                if final == WAITING_TOOL_RESULT:
                    activated = agent.activate_pending_tool_attempt()
                    deadline = time.time() + max(
                        1.0, float(terminal_wait_seconds),
                    )
                    while time.time() < deadline:
                        terminal = dict(
                            agent._turn_terminal_results.get(turn_id) or {}
                        )
                        if terminal:
                            final = str(terminal.get("final_text") or "")
                            break
                        time.sleep(0.25)
            fixture_state = fixture.status()
            live_strategy = getattr(agent, "_terminality_strategy", None)
            strategy_snapshot = dict(
                live_strategy.snapshot()
                if live_strategy is not None else
                agent.last_execution_strategy_snapshot or {}
            )
            receipts = []
            for path in sorted(store.attempts_dir.glob("attempt_*.json")):
                durable = store.get_attempt(path.stem) or {}
                truth = durable.get("action_truth") or {}
                receipts.append({
                    "tool": durable.get("tool_name"),
                    "attempt_id": durable.get("tool_attempt_id"),
                    "action_id": truth.get("action_id"),
                    "effect_truth": truth.get("effect_truth"),
                    "dispatch_started": bool(
                        truth.get("dispatch_started_at")
                    ),
                    "reason_code": truth.get("current_reason"),
                    "primitive_journal": [
                        {
                            "action_id": item.get("action_id"),
                            "semantic_effect_id": item.get(
                                "semantic_effect_id"
                            ),
                            "operation": item.get("uia_pattern"),
                            "lifecycle": item.get("lifecycle"),
                        }
                        for item in durable.get("primitive_journal") or []
                        if isinstance(item, dict)
                    ],
                })
    finally:
        TurnTerminalityController.evaluate = original_evaluate
        tool_attempts._DEFAULT_STORE = prior_store
        tool_attempts._DEFAULT_COORDINATOR = prior_coordinator

    callbacks = [
        item.get("action") for item in fixture_state.get("callbacks", ())
    ]
    blocked = [
        item for item in trace
        if item.get("event") == "strategy_preflight"
        and item.get("allowed") is False
    ]
    checks = {
        "library_clicked_once": fixture_state.get("library_click_count") == 1,
        "field_clicked_once": fixture_state.get("field_click_count") == 1,
        "query_exact": str(fixture_state.get("query") or "").casefold()
        == _CONDITIONAL_QUERY.casefold(),
        "query_not_duplicated": fixture_state.get("character_count")
        == len(_CONDITIONAL_QUERY),
        "result_selected_once": fixture_state.get("result_select_count") == 1,
        "play_exact": fixture_state.get("play_click_count")
        == (1 if branch == "play" else 0),
        "install_exact": fixture_state.get("install_click_count")
        == (1 if branch == "install" else 0),
        "exclusive_branch": (
            fixture_state.get("play_click_count", 0)
            + fixture_state.get("install_click_count", 0)
        ) == 1,
        "callback_sequence": callbacks == [
            "click", "click", "type", "click", "click",
        ],
        "no_enter": fixture_state.get("enter_count") == 0,
        "no_blind_replay": not any(
            item.get("reason_code") == "ambiguous_effect_requires_reconciliation"
            for item in blocked
        ),
        "all_dispatched_effects_verified": bool(receipts) and all(
            item.get("effect_truth") == "verified"
            for item in receipts if item.get("dispatch_started") is True
        ),
        "canonical_success": terminal.get("terminal_state")
        == "success_verified",
        "no_physical_input": fixture_state.get("physical_callback_count") == 0,
    }
    return {
        "passed": all(checks.values()),
        "branch": branch,
        "checks": checks,
        "pending_attempt_activated": activated,
        "receipts": receipts,
        "final": final,
        "terminal": terminal,
        "trace": trace,
        "fixture": fixture_state,
        "guidance_history": list(
            getattr(agent, "execution_guidance_history", [])
        ),
    }


def _scenario_c(root: Path) -> dict[str, Any]:
    from osia.computer_use_v4_integration import computer_use_v4_test_scope
    from osia.tool_attempts import ToolAttemptStore
    from osia.wor289_v4_probe import _V4FixtureProcess
    from osia import tool_attempts

    request = (
        "Dans la fenêtre OSIA Controlled Vision Fixture, localise visuellement "
        "CLICK TEST et clique-le exactement une fois. Si la scène change, "
        "observe-la de nouveau avant toute nouvelle action."
    )
    conversation_id = "wor289-unified-c-" + secrets.token_urlsafe(8)
    turn_id = "turn-wor289-unified-c-" + secrets.token_urlsafe(8)
    store = ToolAttemptStore(root / "attempts-c")
    trace = []
    stale_triggered = {"value": False}
    prior_store, prior_coordinator = (
        tool_attempts._DEFAULT_STORE, tool_attempts._DEFAULT_COORDINATOR,
    )
    tool_attempts._DEFAULT_STORE = store
    tool_attempts._DEFAULT_COORDINATOR = None
    try:
        with _V4FixtureProcess("stale-click") as fixture:
            fixture.focus()

            def stale_once(_tool, _arguments):
                if not stale_triggered["value"]:
                    stale_triggered["value"] = True
                    fixture.change_target()
                fixture.focus()

            agent = _agent(None, conversation_id=conversation_id, turn_id=turn_id)
            with computer_use_v4_test_scope(
                vision_capable=True,
                window_resolver=lambda _window: fixture.hwnd,
                action_store=store,
                dispatchers={
                    "click": lambda _action, point: fixture.mock_click(point),
                    "double_click": lambda _action, point: fixture.mock_click(point),
                },
                dispatch_result_verifier=lambda result, _action, _frame: bool(
                    isinstance(result, dict) and result.get("state") == "CLICKED_ONCE"
                ),
                observation_verifier=lambda _frame: (
                    fixture.status().get("state") == "CLICKED_ONCE"
                ),
                before_action=stale_once,
                trace=trace,
                trace_print=True,
            ):
                final, terminal = _run_terminal(
                    agent, request,
                    conversation_id=conversation_id, turn_id=turn_id,
                )
            fixture_state = fixture.status()
    finally:
        tool_attempts._DEFAULT_STORE = prior_store
        tool_attempts._DEFAULT_COORDINATOR = prior_coordinator
    stale_actions = [
        item for item in trace
        if item.get("event") == "execution_record"
        and item.get("reason_code") == "window_pixels_changed"
        and item.get("dispatched") is False
    ]
    observations = [item for item in trace if item.get("event") == "observation"]
    checks = {
        "stale_triggered": stale_triggered["value"],
        "old_action_rejected": len(stale_actions) == 1,
        "zero_old_coordinate_callback": fixture_state.get(
            "stale_old_location_click_count"
        ) == 0,
        "fresh_observation": len({item.get("frame_id") for item in observations}) >= 2,
        "fresh_callback_at_most_one": fixture_state.get(
            "fixture_input_callback_count"
        ) <= 1,
        "no_physical_input": all(
            item.get("os_input_requested_by_callback") is False
            for item in fixture_state.get("fixture_callback_journal", ())
        ),
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "final": final,
        "terminal": terminal,
        "trace": trace,
        "fixture": fixture_state,
        "strategy_snapshot": strategy_snapshot,
    }


def _scenario_d_e() -> tuple[dict[str, Any], dict[str, Any]]:
    from osia.chatgpt_account.app_server_client import _canonical_native_tools
    from osia.computer_use_v4_integration import (
        computer_use_v4_test_scope,
        computer_use_v4_turn_scope,
    )
    from osia.execution_strategy import build_execution_strategy
    from osia.tool_contracts import get_tool_spec

    strategy = build_execution_strategy(
        "Inspecte puis active le contrôle structuré.",
        (
            "computer_screenshot", "computer_click",
            "inspect_desktop_surfaces", "activate_desktop_surface",
        ),
    )
    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.3-codex-spark",
        conversation_id="wor289-nonvision",
        turn_id="wor289-nonvision-turn",
    ), computer_use_v4_test_scope(vision_capable=False):
        names = [item["name"] for item in _canonical_native_tools(strategy)]
    scenario_d = {
        "passed": bool(
            not any(name.startswith("computer_") for name in names)
            and "inspect_desktop_surfaces" in names
        ),
        "advertised_tools": names,
        "screenshot_capture_count": 0,
    }
    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="wor289-structured",
        turn_id="wor289-structured-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        vision_names = [
            item["name"] for item in _canonical_native_tools(strategy)
        ]
    scenario_e = {
        "passed": bool(
            "inspect_desktop_surfaces" in vision_names
            and "computer_screenshot" in vision_names
            and get_tool_spec("activate_desktop_surface") is not None
            and get_tool_spec("activate_desktop_surface").chat_eligible
        ),
        "advertised_tools": vision_names,
        "structured_path_remains_available": True,
        "vision_forced": False,
    }
    return scenario_d, scenario_e


def _scenario_e_real(root: Path) -> dict[str, Any]:
    from osia import agent as agent_module
    from osia import tool_contracts
    from osia.computer_use_v4_integration import computer_use_v4_test_scope

    request = (
        "Dans la fenêtre OSIA Controlled Structured Fixture, vérifie avec les "
        "capacités disponibles quel libellé accessible est actuellement exposé."
    )
    conversation_id = "wor289-unified-e-" + secrets.token_urlsafe(8)
    turn_id = "turn-wor289-unified-e-" + secrets.token_urlsafe(8)
    inspect_calls = []
    trace = []
    observed_at = time.time()

    def structured_inspect(target: str = ""):
        inspect_calls.append(str(target or ""))
        scene = {
            "application": "osia controlled structured fixture",
            "requested_application": "osia controlled structured fixture",
            "window_surface_ref": "dsr_structured_window",
            "window_generation": "win_structured_fixture",
            "structural_epoch": 1,
            "target_resolution": "exact_target",
            "target_foreground": True,
            "target_minimized": False,
            "accessibility_quality": "rich_target_resolved",
            "observed_at": observed_at,
            "surfaces": [{
                "surface_ref": "dsr_structured_status",
                "window_generation": "win_structured_fixture",
                "structural_epoch": 1,
                "surface_kind": "control",
                "role": "TextControl",
                "label": "STRUCTURED_READY",
                "patterns": [],
            }],
        }
        return {
            "text": json.dumps({
                "application": scene["application"],
                "accessible_labels": ["STRUCTURED_READY"],
            }, sort_keys=True),
            "scene": scene,
            "receipt": {
                "schema_version": 1,
                "dispatch_state": "read_only",
                "outcome": "success_verified",
                "reason_code": "structured_fixture_observed",
                "window_surface_ref": "dsr_structured_window",
                "observed_at": observed_at,
            },
        }

    current_registry = tool_contracts.get_static_registry()
    dispatchers = {
        spec.dispatcher_name: spec.dispatcher
        for name in current_registry.names()
        if (spec := current_registry.get(name)) is not None
    }
    dispatchers["tool_inspect_desktop_surfaces"] = structured_inspect
    registry = tool_contracts.STATIC_TOOL_REGISTRY.bind(dispatchers)
    previous_registry = tool_contracts._bound_static_registry
    previous_tool = agent_module.TOOL_MAP["inspect_desktop_surfaces"]
    tool_contracts._bound_static_registry = registry
    agent_module.TOOL_MAP["inspect_desktop_surfaces"] = structured_inspect
    try:
        agent = _agent(None, conversation_id=conversation_id, turn_id=turn_id)
        with computer_use_v4_test_scope(
            vision_capable=True,
            trace=trace,
            trace_print=True,
        ):
            final = agent.run(
                request,
                current_conversation_id=conversation_id,
                canonical_output=True,
            )
    finally:
        tool_contracts._bound_static_registry = previous_registry
        agent_module.TOOL_MAP["inspect_desktop_surfaces"] = previous_tool
    checks = {
        "structured_tool_used": len(inspect_calls) == 1,
        "structured_label_returned": "STRUCTURED_READY" in final,
        "no_v4_screenshot": not any(
            item.get("event") == "observation" for item in trace
        ),
        "no_computer_action": not any(
            item.get("event") in {
                "model_action_requested", "execution_record",
            }
            for item in trace
        ),
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "final": final,
        "inspect_calls": inspect_calls,
        "v4_trace": trace,
    }


def run_probe(mode: str = "all") -> dict[str, Any]:
    if sys.platform != "win32":
        return {"passed": False, "reason_code": "unified_probe_requires_win32"}
    if mode not in {
        "a", "b", "c", "e", "loop",
        "conditional_play", "conditional_install", "all",
    }:
        raise ValueError("invalid_unified_probe_mode")
    provider = _install_account_provider()
    with tempfile.TemporaryDirectory(prefix="osia-wor289-unified-") as directory:
        root = Path(directory)
        a = _scenario_a(root) if mode in {"a", "all"} else None
        b = _scenario_b(root) if mode in {"b", "all"} else None
        c = _scenario_c(root) if mode in {"c", "all"} else None
        loop = _scenario_loop(root) if mode == "loop" else None
        conditional = (
            _scenario_conditional(
                root,
                "play" if mode == "conditional_play" else "install",
            )
            if mode in {"conditional_play", "conditional_install"}
            else None
        )
        d, e = _scenario_d_e()
        if mode == "e":
            e = _scenario_e_real(root)
    provider.shutdown()
    reports = [
        item for item in (a, b, c, d, e, loop, conditional)
        if item is not None
    ]
    return {
        "passed": all(item.get("passed") is True for item in reports),
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-terra",
        "scenario_a": a,
        "scenario_b": b,
        "scenario_c": c,
        "scenario_d": d,
        "scenario_e": e,
        "scenario_loop": loop,
        "scenario_conditional": conditional,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode", choices=(
            "a", "b", "c", "e", "loop",
            "conditional_play", "conditional_install", "all",
        ), default="all",
    )
    args = parser.parse_args(argv)
    report = run_probe(args.mode)
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return 0 if report.get("passed") is True else 1


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())


__all__ = ["run_probe"]
