"""Controlled production-composed proof for Computer Use V4.

The window capture and model call are real.  The final input callback is an
in-process fixture message, so this probe never moves the physical mouse or
types on the user's computer.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import multiprocessing
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time
from types import SimpleNamespace
from typing import Any, Mapping

from osia.computer_use_v4 import (
    ComputerAction,
    ComputerFrame,
    ComputerUseV4,
    computer_action_schema,
)


_FIXTURE_TITLE = "OSIA Controlled Vision Fixture"
_USER_INTENT = (
    "In the controlled window, visually locate the amber control labeled "
    "CLICK TEST and activate it exactly once. Finish only when the new frame "
    "visibly shows CLICKED_ONCE or an equivalent clicked state."
)


def _fixture_child(
    channel,
    scenario: str,
    physical_events: bool = True,
    action_attempts_dir: str = "",
    stale_transition_kind: str = "target_structure",
) -> None:
    fixture = None
    try:
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(
                ctypes.c_void_p(-4),
            )
        except Exception:
            pass
        # This is only a controlled Canvas fixture.  No WOR-266 perception,
        # proposal, lease, verdict, reconciliation, or actuation path is used.
        from osia.wor266_live_probe import LiveWindowsVisionFixture

        fixture = LiveWindowsVisionFixture(scenario=scenario)
        stale_transition_kind = str(stale_transition_kind or "target_structure")
        if stale_transition_kind not in {"target_structure", "window_geometry"}:
            raise ValueError("invalid_stale_transition_kind")
        if not physical_events:
            fixture.canvas.unbind("<Button-1>")

        def client_point_to_canvas(point) -> tuple[int, int]:
            client_rect = wintypes.RECT()
            if not ctypes.windll.user32.GetClientRect(
                int(fixture.hwnd), ctypes.byref(client_rect),
            ):
                raise RuntimeError("fixture_client_rect_unavailable")
            client_width = max(1, int(client_rect.right - client_rect.left))
            client_height = max(1, int(client_rect.bottom - client_rect.top))
            canvas_width = max(1, int(fixture.canvas.winfo_width()))
            canvas_height = max(1, int(fixture.canvas.winfo_height()))
            return (
                int(round(int(point.x) * canvas_width / client_width)),
                int(round(int(point.y) * canvas_height / client_height)),
            )

        def diagnostic_geometry() -> dict[str, Any]:
            user32 = ctypes.windll.user32
            previous = user32.SetThreadDpiAwarenessContext(
                ctypes.c_void_p(-4),
            )
            try:
                window_rect = wintypes.RECT()
                client_rect = wintypes.RECT()
                if not user32.GetWindowRect(
                    int(fixture.hwnd), ctypes.byref(window_rect),
                ) or not user32.GetClientRect(
                    int(fixture.hwnd), ctypes.byref(client_rect),
                ):
                    raise RuntimeError("fixture_diagnostic_rect_unavailable")
                origin = wintypes.POINT(0, 0)
                if not user32.ClientToScreen(
                    int(fixture.hwnd), ctypes.byref(origin),
                ):
                    raise RuntimeError("fixture_diagnostic_origin_unavailable")
                client_width = max(
                    1, int(client_rect.right - client_rect.left),
                )
                client_height = max(
                    1, int(client_rect.bottom - client_rect.top),
                )
                canvas_width = max(1, int(fixture.canvas.winfo_width()))
                canvas_height = max(1, int(fixture.canvas.winfo_height()))
                left, top, right, bottom = fixture._target_box
                target_client = (
                    left * client_width / canvas_width,
                    top * client_height / canvas_height,
                    right * client_width / canvas_width,
                    bottom * client_height / canvas_height,
                )
                return {
                    "hwnd": int(fixture.hwnd),
                    "target_canvas_bbox": [left, top, right, bottom],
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
                    "dpi": int(user32.GetDpiForWindow(int(fixture.hwnd))),
                }
            finally:
                if previous:
                    user32.SetThreadDpiAwarenessContext(previous)

        channel.send({
            "ok": True,
            "hwnd": int(fixture.hwnd),
            "creation": fixture.creation_diagnostics(),
        })
        running = True
        stale_gate_observed = False
        while running:
            fixture.pump(0.02)
            if (
                scenario == "stale-click"
                and not stale_gate_observed
                and _prepared_stale_click_attempt(action_attempts_dir)
            ):
                if stale_transition_kind == "window_geometry":
                    fixture.move_horizontally_for_geometry_stale_gate()
                else:
                    fixture.change_target_for_stale_gate()
                stale_gate_observed = True
            while channel.poll():
                request = channel.recv()
                command = str(
                    request.get("command") if isinstance(request, dict) else ""
                )
                if command == "status":
                    channel.send({"ok": True, **fixture.status()})
                elif command == "change_target":
                    fixture.change_target_for_stale_gate()
                    channel.send({"ok": True})
                elif command == "focus":
                    fixture.root.deiconify()
                    fixture.root.lift()
                    fixture.root.focus_force()
                    fixture.pump(0.2)
                    channel.send({"ok": True})
                elif command == "mock_click":
                    point = wintypes.POINT(
                        int(request.get("x") or 0), int(request.get("y") or 0),
                    )
                    if not ctypes.windll.user32.ScreenToClient(
                        int(fixture.hwnd), ctypes.byref(point),
                    ):
                        raise RuntimeError("fixture_screen_to_client_failed")
                    canvas_x, canvas_y = client_point_to_canvas(point)
                    fixture._on_canvas_click(SimpleNamespace(
                        x=canvas_x, y=canvas_y,
                    ))
                    fixture.pump(0.15)
                    channel.send({"ok": True, **fixture.status()})
                elif command == "diagnostic_geometry":
                    channel.send({"ok": True, **diagnostic_geometry()})
                elif command == "close":
                    channel.send({"ok": True})
                    running = False
                    break
                else:
                    channel.send({"ok": False, "error": "invalid_command"})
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


class _V4FixtureProcess:
    def __init__(
        self,
        scenario: str,
        *,
        physical_events: bool = True,
        action_attempts_dir: Path | None = None,
        stale_transition_kind: str = "target_structure",
    ) -> None:
        if sys.platform != "win32":
            raise RuntimeError("v4_live_probe_requires_win32")
        context = multiprocessing.get_context("spawn")
        self._channel, child = context.Pipe(duplex=True)
        self._process = context.Process(
            target=_fixture_child,
            args=(
                child,
                scenario,
                bool(physical_events),
                str(action_attempts_dir or ""),
                str(stale_transition_kind or "target_structure"),
            ),
            name="osia-wor289-v4-fixture",
            daemon=True,
        )
        self._closed = False
        self._process.start()
        child.close()
        if not self._channel.poll(15.0):
            self.close()
            raise RuntimeError("v4_fixture_start_timeout")
        ready = self._channel.recv()
        if not isinstance(ready, dict) or ready.get("ok") is not True:
            self.close()
            raise RuntimeError(str(
                ready.get("error") if isinstance(ready, dict)
                else "v4_fixture_start_failed"
            ))
        self.hwnd = int(ready.get("hwnd") or 0)
        self.creation = dict(ready.get("creation") or {})
        if self.hwnd <= 0:
            self.close()
            raise RuntimeError("v4_fixture_hwnd_missing")

    def _request(self, command: str, **values) -> dict:
        if self._closed or not self._process.is_alive():
            raise RuntimeError("v4_fixture_unavailable")
        self._channel.send({"command": command, **values})
        if not self._channel.poll(8.0):
            raise RuntimeError("v4_fixture_command_timeout")
        response = self._channel.recv()
        if not isinstance(response, dict) or response.get("ok") is not True:
            raise RuntimeError(str(
                response.get("error") if isinstance(response, dict)
                else "v4_fixture_command_failed"
            ))
        return response

    def status(self) -> dict:
        return self._request("status")

    def change_target(self) -> None:
        self._request("change_target")

    def focus(self) -> None:
        from osia.tools import desktop_control

        self._request("focus")
        status, _detail = desktop_control.focus_app_window(
            (
                self.hwnd,
                _FIXTURE_TITLE,
                int(self.creation.get("fixture_pid") or 0),
            ),
            timeout=3.0,
        )
        foreground = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        if status != "ready" and foreground != self.hwnd:
            raise RuntimeError("controlled_fixture_focus_unconfirmed")

    def mock_click(self, point: tuple[int, int]) -> dict:
        return self._request("mock_click", x=int(point[0]), y=int(point[1]))

    def diagnostic_geometry(self) -> dict:
        return self._request("diagnostic_geometry")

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
        self._process.join(timeout=3.0)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(timeout=2.0)
        try:
            self._channel.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback):
        self.close()


def _prepared_stale_click_attempt(attempts_dir: str) -> bool:
    """Observe one accepted, undispatched visual mutation for the stale fixture."""

    directory = Path(str(attempts_dir or ""))
    if not directory.is_dir():
        return False
    for path in directory.glob("attempt_*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        if (
            str(record.get("tool_name") or "")
            not in {"computer_click", "computer_actions"}
            or str(record.get("status") or "") not in {"accepted", "running"}
        ):
            continue
        truth = record.get("action_truth")
        truth = truth if isinstance(truth, dict) else {}
        if (
            not truth.get("dispatch_started_at")
            and not truth.get("owner_dispatch_claimed_at")
        ):
            return True
    return False


def _extract_json_object(raw: object) -> dict[str, Any]:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            raise
        value = json.loads(text[start:end + 1])
    if not isinstance(value, dict):
        raise ValueError("model_decision_not_object")
    return value


class _SameActiveModel:
    """One persistent OSIA provider client consuming successive V4 frames."""

    def __init__(self, provider: str, model: str, *, turn_id: str) -> None:
        from osia.agent import OSIAAgent
        from osia.image_inputs import image_input_decision

        capability = image_input_decision(provider, model, ("image/png",))
        if not capability.usable:
            raise RuntimeError("active_model_image_input_unavailable")
        self.provider = str(provider or "").lower()
        self.model = str(model or "")
        self.turn_id = str(turn_id or "")
        self.conversation_id = "wor289-v4-" + secrets.token_urlsafe(12)
        self.agent = OSIAAgent(model=self.model, lang="en")
        self.agent._chatgpt_conversation_id = self.conversation_id
        self.agent._tool_attempt_metadata = {
            "conversation_id": self.conversation_id,
            "request_id": "wor289-request-initial",
            "turn_id": self.turn_id,
            "run_id": "wor289-run-" + secrets.token_urlsafe(8),
        }
        self.agent.set_model(self.model, provider=self.provider)
        self.client = self.agent.client
        setter = getattr(self.client, "set_conversation_id", None)
        if callable(setter):
            setter(self.conversation_id)
        setter = getattr(self.client, "set_tool_attempt_turn_id", None)
        if callable(setter):
            setter(self.turn_id)
        self.calls = 0
        self.receipts: list[dict[str, Any]] = []

    @staticmethod
    def _prompt(frame: ComputerFrame) -> str:
        return (
            "You are the same active OSIA model controlling one exact native "
            "window through Computer Use V4. Analyze only the attached current "
            "frame. Coordinates x/y must be physical pixel coordinates in the "
            "attached image coordinate system, whose origin is its top-left. "
            "Use the exact frame_id below. Return schema JSON only. If the user "
            "intent is already visibly complete, status=complete and actions=[]; "
            "do not click again. Otherwise return status=action and 1-3 actions. "
            "Set observe_after=true whenever a following action would depend on "
            "seeing a navigation, uncertain, sensitive, or major scene change. "
            "Unused nullable coordinates and crop fields must be null; unused "
            "strings must be empty. For an ordinary click, use kind=click and "
            "put the visible target center in x/y. Never invent execution success.\n"
            f"User intent: {_USER_INTENT}\n"
            f"frame_id: {frame.frame_id}\n"
            f"image_width: {frame.image_width}\n"
            f"image_height: {frame.image_height}"
        )

    def decide(self, frame: ComputerFrame) -> tuple[dict[str, Any], dict[str, Any]]:
        from osia.image_inputs import (
            adapt_messages_for_provider,
            content_with_images,
            ensure_image_input_supported,
        )

        if frame.provider != self.provider or frame.model != self.model:
            raise RuntimeError("same_model_frame_binding_mismatch")
        if time.time() > frame.expires_at:
            raise RuntimeError("same_model_frame_expired_before_delivery")
        request_id = "wor289-request-" + secrets.token_urlsafe(10)
        self.agent._tool_attempt_metadata["request_id"] = request_id
        setter = getattr(self.client, "set_tool_attempt_request_id", None)
        if callable(setter):
            setter(request_id)
        content = content_with_images(
            self._prompt(frame),
            (frame.to_image_artifact(),),
            owner_id=self.conversation_id,
        )
        ensure_image_input_supported(
            self.provider,
            self.model,
            content,
            owner_id=self.conversation_id,
        )
        self.agent.messages.append({"role": "user", "content": content})
        wire_messages = self.agent._wire_messages()
        # _wire_messages already adapts, but keep this guard compatible with a
        # future context builder that leaves opaque references on the wire.
        if any(
            isinstance(part, dict) and part.get("type") == "image_ref"
            for message in wire_messages
            if isinstance(message, dict) and isinstance(message.get("content"), list)
            for part in message["content"]
        ):
            wire_messages = adapt_messages_for_provider(
                wire_messages,
                self.provider,
                owner_id=self.conversation_id,
                turn_id=self.turn_id,
            )
        image_parts = [
            part
            for message in wire_messages
            if isinstance(message, dict) and isinstance(message.get("content"), list)
            for part in message["content"]
            if isinstance(part, dict) and part.get("type") == "image_url"
        ]
        latest_user = next(
            (
                message for message in reversed(wire_messages)
                if isinstance(message, dict)
                and message.get("role") == "user"
                and isinstance(message.get("content"), list)
            ),
            {},
        )
        current_image_parts = [
            part for part in latest_user.get("content", ())
            if isinstance(part, dict) and part.get("type") == "image_url"
        ]
        if len(current_image_parts) != 1:
            raise RuntimeError("active_model_adapter_dropped_image")

        provider_before, model_before = self.agent.provider, self.agent.model
        create_kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": wire_messages,
        }
        if self.provider == "chatgpt_account":
            create_kwargs.update({
                "output_schema": computer_action_schema(),
                "planning_only": True,
                "timeout": 180.0,
            })
        elif self.provider in {"openai", "xai", "groq"}:
            create_kwargs["response_format"] = {"type": "json_object"}
        reasoning = self.agent._reasoning_request()
        create_kwargs.update(reasoning.get("kwargs") or {})
        response = self.client.chat.completions.create(**create_kwargs)
        raw = str(response.choices[0].message.content or "").strip()
        self.agent.messages.append({"role": "assistant", "content": raw})
        decision = _extract_json_object(raw)
        status = str(decision.get("status") or "")
        raw_actions = decision.get("actions")
        if status not in {"action", "complete"} or not isinstance(raw_actions, list):
            raise ValueError("invalid_computer_decision")
        if status == "complete" and raw_actions:
            raise ValueError("complete_decision_contains_actions")
        if status == "action" and not 1 <= len(raw_actions) <= 3:
            raise ValueError("action_decision_has_invalid_batch")
        metadata = (
            self.client.consume_invocation_metadata()
            if hasattr(self.client, "consume_invocation_metadata") else {}
        )
        same_route = bool(
            provider_before == self.agent.provider == self.provider
            and model_before == self.agent.model == self.model
            and metadata.get("model_rerouted") is not True
            and str(metadata.get("effective_model_id") or self.model) == self.model
        )
        if not same_route:
            raise RuntimeError("active_model_route_changed")
        self.calls += 1
        receipt = {
            "call_index": self.calls,
            "provider_id": self.provider,
            "model_id": self.model,
            "frame_id": frame.frame_id,
            "image_input_sent": True,
            "image_part_count": len(current_image_parts),
            "wire_history_image_part_count": len(image_parts),
            "same_model_route": same_route,
            "native_thread_id_present": bool(metadata.get("native_thread_id")),
            "native_turn_id_present": bool(metadata.get("native_turn_id")),
            "native_status": str(metadata.get("native_status") or ""),
            "decision_status": status,
            "action_count": len(raw_actions),
        }
        self.receipts.append(receipt)
        return decision, receipt


def _mutation_actions(decision: Mapping[str, Any]) -> list[ComputerAction]:
    actions = []
    for raw in decision.get("actions") or ():
        if not isinstance(raw, Mapping):
            raise ValueError("model_action_not_mapping")
        if str(raw.get("kind") or "") == "zoom":
            raise ValueError("probe_did_not_request_zoom")
        actions.append(ComputerAction.from_mapping(raw))
    return actions


def _actiontruth_projection(store, attempt_ids: list[str]) -> list[dict[str, Any]]:
    projection = []
    for attempt_id in attempt_ids:
        record = store.get_attempt(attempt_id) or {}
        truth = record.get("action_truth") or {}
        projection.append({
            "attempt_id": attempt_id,
            "action_id": str(truth.get("action_id") or ""),
            "semantic_effect_id": str(truth.get("semantic_effect_id") or ""),
            "current_state": str(truth.get("current_state") or ""),
            "effect_truth": str(truth.get("effect_truth") or ""),
            "dispatch_started": bool(truth.get("dispatch_started_at")),
            "dispatch_state": str(record.get("dispatch_state") or ""),
            "terminal_outcome": str(record.get("terminal_outcome") or ""),
        })
    return projection


def _new_loop(provider: str, model: str, turn_id: str, fixture, root: Path):
    from osia.tool_attempts import ToolAttemptStore

    store = ToolAttemptStore(root)
    permission_calls = []

    def controlled_permission(action: ComputerAction, frame: ComputerFrame):
        allowed = bool(
            action.kind in {"click", "double_click", "type", "keypress", "scroll"}
            and frame.hwnd == fixture.hwnd
            and frame.turn_id == turn_id
        )
        permission_calls.append({
            "kind": action.kind,
            "frame_id": frame.frame_id,
            "allowed": allowed,
            "authority": "controlled_probe_mock_effect_only",
        })
        return allowed, "controlled_probe_mock_effect_only"

    loop = ComputerUseV4(
        provider,
        model,
        turn_id,
        action_store=store,
        permission_check=controlled_permission,
        dispatchers={
            "click": lambda _action, point: fixture.mock_click(point),
            "double_click": lambda _action, point: fixture.mock_click(point),
        },
    )
    return loop, store, permission_calls


def _run_success(provider: str, model: str, root: Path) -> dict[str, Any]:
    turn_id = "wor289-turn-success-" + secrets.token_urlsafe(8)
    with _V4FixtureProcess("safe-click") as fixture:
        loop, store, permission_calls = _new_loop(
            provider, model, turn_id, fixture, root / "success",
        )
        controller = _SameActiveModel(provider, model, turn_id=turn_id)
        frame_a = loop.screenshot(fixture.hwnd)
        decision_a, model_a = controller.decide(frame_a)
        actions = _mutation_actions(decision_a)
        fixture.focus()
        action_result = loop.execute_batch(actions)
        frame_b = loop.screenshot(fixture.hwnd)
        decision_b, model_b = controller.decide(frame_b)
        status = fixture.status()
        attempt_ids = [
            str(item.get("attempt_id") or "")
            for item in action_result.get("results", ())
            if item.get("attempt_id")
        ]
        loop.close()
        lifecycle = loop.capture_lifecycle_snapshot()
        checks = {
            "screenshot_a_real_exact_window": bool(
                frame_a.capture_method and frame_a.image_width > 0
            ),
            "model_consumed_a": model_a["image_input_sent"] is True,
            "model_chose_one_click": bool(
                len(actions) == 1 and actions[0].kind == "click"
            ),
            "model_bound_exact_frame_a": bool(
                actions and actions[0].frame_id == frame_a.frame_id
            ),
            "coordinate_transform_produced_screen_point": bool(
                action_result.get("results")
                and len(action_result["results"][0].get("screen_point") or ()) == 2
            ),
            "one_mocked_callback": int(
                status.get("fixture_input_callback_count") or 0
            ) == 1,
            "one_effect_dispatch": int(
                status.get("fixture_effect_dispatch_count") or 0
            ) == 1,
            "fixture_clicked_once": status.get("state") == "CLICKED_ONCE",
            "post_action_frame_is_new": frame_b.frame_id != frame_a.frame_id,
            "same_model_consumed_b": bool(
                model_b["image_input_sent"]
                and model_a["provider_id"] == model_b["provider_id"]
                and model_a["model_id"] == model_b["model_id"]
                and model_a["same_model_route"]
                and model_b["same_model_route"]
            ),
            "loop_completed_naturally": decision_b.get("status") == "complete",
            "no_second_action": not decision_b.get("actions"),
            "actiontruth_dispatch_once": bool(
                len(attempt_ids) == 1
                and _actiontruth_projection(store, attempt_ids)[0][
                    "dispatch_started"
                ]
            ),
            "permission_checked": bool(
                len(permission_calls) == 1 and permission_calls[0]["allowed"]
            ),
            "no_physical_input": all(
                item.get("os_input_requested_by_callback") is False
                for item in status.get("fixture_callback_journal", ())
            ),
            "one_native_wgc_session": int(
                lifecycle.get("capture_start_count") or 0
            ) == 1,
            "one_native_wgc_stop": int(
                lifecycle.get("capture_stop_count") or 0
            ) == 1,
        }
        return {
            "passed": all(checks.values()),
            "gate": "wor289_v4_production_composed_success",
            "provider_id": provider,
            "model_id": model,
            "checks": checks,
            "frames": [frame_a.safe_dict(), frame_b.safe_dict()],
            "model_receipts": [model_a, model_b],
            "decision_sequence": [
                str(decision_a.get("status") or ""),
                str(decision_b.get("status") or ""),
            ],
            "action_result": action_result,
            "actiontruth": _actiontruth_projection(store, attempt_ids),
            "permission_receipts": permission_calls,
            "fixture": status,
            "capture_lifecycle": lifecycle,
        }


def _run_stale(provider: str, model: str, root: Path) -> dict[str, Any]:
    turn_id = "wor289-turn-stale-" + secrets.token_urlsafe(8)
    with _V4FixtureProcess("stale-click") as fixture:
        loop, store, permission_calls = _new_loop(
            provider, model, turn_id, fixture, root / "stale",
        )
        controller = _SameActiveModel(provider, model, turn_id=turn_id)
        frame_a = loop.screenshot(fixture.hwnd)
        decision_a, model_a = controller.decide(frame_a)
        stale_actions = _mutation_actions(decision_a)
        fixture.change_target()
        fixture.focus()
        stale_result = loop.execute_batch(stale_actions)
        after_stale = fixture.status()
        frame_b = loop.screenshot(fixture.hwnd)
        decision_b, model_b = controller.decide(frame_b)
        fresh_actions = _mutation_actions(decision_b)
        fresh_result = None
        if decision_b.get("status") == "action":
            fixture.focus()
            fresh_result = loop.execute_batch(fresh_actions)
        final_status = fixture.status()
        fresh_attempt_ids = [
            str(item.get("attempt_id") or "")
            for item in (fresh_result or {}).get("results", ())
            if item.get("attempt_id")
        ]
        loop.close()
        lifecycle = loop.capture_lifecycle_snapshot()
        checks = {
            "model_consumed_a": model_a["image_input_sent"] is True,
            "model_chose_old_click": bool(
                len(stale_actions) == 1 and stale_actions[0].kind == "click"
            ),
            "scene_changed_before_execution": int(
                after_stale.get("stale_transition_count") or 0
            ) >= 1,
            "old_action_rejected_stale": stale_result.get("status") == "STALE_FRAME",
            "zero_old_callback": int(
                after_stale.get("fixture_input_callback_count") or 0
            ) == 0,
            "zero_old_effect": int(
                after_stale.get("fixture_effect_dispatch_count") or 0
            ) == 0,
            "no_actiontruth_for_rejected_old_action": not stale_result.get(
                "results", [{}]
            )[0].get("attempt_id"),
            "screenshot_b_is_new": frame_b.frame_id != frame_a.frame_id,
            "same_model_consumed_b": bool(
                model_b["image_input_sent"]
                and model_a["model_id"] == model_b["model_id"]
                and model_a["provider_id"] == model_b["provider_id"]
                and model_a["same_model_route"]
                and model_b["same_model_route"]
            ),
            "fresh_callback_at_most_one": int(
                final_status.get("fixture_input_callback_count") or 0
            ) <= 1,
            "fresh_effect_at_most_one": int(
                final_status.get("fixture_effect_dispatch_count") or 0
            ) <= 1,
            "no_physical_input": all(
                item.get("os_input_requested_by_callback") is False
                for item in final_status.get("fixture_callback_journal", ())
            ),
            "one_native_wgc_session": int(
                lifecycle.get("capture_start_count") or 0
            ) == 1,
            "one_native_wgc_stop": int(
                lifecycle.get("capture_stop_count") or 0
            ) == 1,
        }
        return {
            "passed": all(checks.values()),
            "gate": "wor289_v4_simple_stale_reobserve",
            "provider_id": provider,
            "model_id": model,
            "checks": checks,
            "frames": [frame_a.safe_dict(), frame_b.safe_dict()],
            "model_receipts": [model_a, model_b],
            "stale_result": stale_result,
            "fresh_result": fresh_result,
            "actiontruth": _actiontruth_projection(store, fresh_attempt_ids),
            "permission_receipts": permission_calls,
            "fixture_after_stale": after_stale,
            "fixture_final": final_status,
            "capture_lifecycle": lifecycle,
        }


def run_probe(mode: str = "all") -> dict[str, Any]:
    if sys.platform != "win32":
        return {
            "passed": False,
            "reason_code": "v4_live_probe_requires_win32",
        }
    if mode not in {"success", "stale", "all"}:
        raise ValueError("invalid_v4_probe_mode")
    from osia.config import load_settings
    from osia.image_inputs import image_input_decision

    settings = load_settings()
    provider = str(settings.get("selected_model_provider") or "").lower()
    model = str(settings.get("selected_model") or "")
    account_provider = None
    if provider == "chatgpt_account":
        # A standalone probe may run beside the desktop process, which keeps
        # the isolated SQLite log open and can make a redundant VACUUM report
        # busy.  Raw-image residuals must still be proven zero.  Only then use
        # the production provider with startup compaction disabled for this
        # short-lived, separately partitioned probe client.
        from osia.chatgpt_account import provider as provider_module
        from osia.chatgpt_account.app_server_client import AppServerClient

        client = AppServerClient(
            runtime_partition="wor289-v4-probe",
            compact_logs_on_startup=False,
        )
        if client.operational_image_log_residual_count() != 0:
            return {
                "passed": False,
                "reason_code": "private_image_log_cleanup_unproven",
                "provider_id": provider,
                "model_id": model,
            }
        account_provider = provider_module.ChatGPTAccountProvider(client=client)
        try:
            account_provider.list_models(force=True)
        except Exception as exc:
            return {
                "passed": False,
                "reason_code": "account_model_catalogue_unavailable",
                "failure_class": type(exc).__name__,
                "provider_id": provider,
                "model_id": model,
            }
        with provider_module._PROVIDER_LOCK:
            provider_module._PROVIDER = account_provider
    capability = image_input_decision(provider, model, ("image/png",))
    if not capability.usable:
        if account_provider is not None:
            account_provider.shutdown()
        return {
            "passed": False,
            "reason_code": "active_model_image_input_unavailable",
            "provider_id": provider,
            "model_id": model,
        }
    try:
        with tempfile.TemporaryDirectory(prefix="osia-wor289-v4-") as directory:
            root = Path(directory)
            success = _run_success(provider, model, root) if mode != "stale" else None
            stale = _run_stale(provider, model, root) if mode != "success" else None
    finally:
        if account_provider is not None:
            account_provider.shutdown()
    reports = [item for item in (success, stale) if item is not None]
    return {
        "passed": all(item.get("passed") is True for item in reports),
        "gate": "wor289_v4_isolated_computer_loop",
        "provider_id": provider,
        "model_id": model,
        "success": success,
        "stale": stale,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode", choices=("success", "stale", "all"), default="all",
    )
    args = parser.parse_args(argv)
    report = run_probe(args.mode)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report.get("passed") is True else 1


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())


__all__ = ["run_probe"]
