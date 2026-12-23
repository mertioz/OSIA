"""Native-window production-authority probe; no physical mouse/keyboard input.

Qt exposes actual accessibility and DWM pixels. Only the final click dispatcher
is intercepted to activate the controlled Qt button. No fixture semantic facts
are supplied to ProductionSemanticAuthorityV2.
"""
from __future__ import annotations
import argparse
import json
import multiprocessing
from pathlib import Path
import secrets
import sys
import time
from unittest.mock import patch


def _window_child(channel, entity):
    from PyQt6.QtCore import QTimer, QPoint
    from PyQt6.QtWidgets import QApplication, QWidget, QVBoxLayout, QLabel, QPushButton
    app = QApplication([])
    window = QWidget()
    window.setWindowTitle("Records")
    window.resize(720, 380)
    layout = QVBoxLayout(window)
    heading = QLabel("Records")
    heading.setStyleSheet("font-size: 28px; font-weight: bold")
    label = QLabel("Select the entry to open its details.")
    button = QPushButton("Open " + entity)
    button.setMinimumHeight(80)
    state = {"activated": 0}
    def activated():
        state["activated"] += 1
        label.setText("Details for " + entity + " are open.")
        button.setText("Details open")
    button.clicked.connect(activated)
    for widget in (heading, button, label):
        layout.addWidget(widget)
    def poll():
        if not channel.poll():
            return
        request = channel.recv()
        if request["kind"] == "click":
            import ctypes
            from ctypes import wintypes
            point = wintypes.POINT(request["x"], request["y"])
            converted = ctypes.windll.user32.ScreenToClient(int(window.winId()), ctypes.byref(point))
            scale = window.devicePixelRatioF()
            hit = window.childAt(QPoint(round(point.x / scale), round(point.y / scale))) if converted else None
            if hit is button or (hit is not None and button.isAncestorOf(hit)):
                button.click()
            channel.send(dict(state))
        elif request["kind"] == "status":
            channel.send(dict(state))
        elif request["kind"] == "close":
            channel.send(dict(state))
            app.quit()
    timer = QTimer()
    timer.timeout.connect(poll)
    timer.start(20)
    window.show()
    channel.send({"hwnd": int(window.winId())})
    app.exec()


def run_native_probe(output_root: Path, *, real_chat=False):
    if sys.platform != "win32":
        return {"passed": False, "reason": "native_wgc_probe_requires_windows", "physical_input": 0}
    from osia.config import load_settings
    from osia.computer_use_v4 import ComputerUseV4
    from osia.goal_contract_v2_repair import propose_execution_contract_v2
    from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2, observe_native_frame, acknowledged_frame_delivery
    from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
    from osia.semantic_v2_model import SelectedModelV2
    from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2
    from osia.tool_attempts import ToolAttemptStore
    from osia.tools import desktop_control
    from osia.chatgpt_account.provider import get_account_provider
    from osia.desktop_scene import _ensure_thread_physical_pixels
    _ensure_thread_physical_pixels()

    from osia.main import _resolve_desktop_chat_route_binding
    selected = _resolve_desktop_chat_route_binding()
    if selected["provider_id"] != "chatgpt_account":
        return {"passed": False, "reason": "selected_provider_not_supported_by_current_model_transport", **selected, "physical_input": 0}
    identifier = "wor293-" + secrets.token_hex(10)
    binding = {"conversation_id": identifier, "request_id": identifier + "-request", "turn_id": identifier + "-turn",
               "run_id": identifier + "-run", **selected}
    entity = "Record-" + secrets.token_hex(6)
    context = multiprocessing.get_context("spawn")
    channel, child = context.Pipe()
    process = context.Process(target=_window_child, args=(child, entity), daemon=True)
    process.start()
    child.close()
    computer = None
    provider = None
    report = {"passed": False, "binding": binding, "entity": entity, "physical_input": 0,
              "real_chat_entry": False, "test_kind": "production_authority_native_window_lower_probe"}
    mutations = []
    try:
        if not channel.poll(15):
            raise RuntimeError("controlled_window_start_timeout")
        hwnd = channel.recv()["hwnd"]
        if real_chat:
            return _run_real_chat(channel, hwnd, entity, binding, output_root, report)
        store = ToolAttemptStore(output_root / "attempts")
        bridge_holder, boundary_holder = [None], [None]
        computer = ComputerUseV4(binding["provider_id"], binding["model_id"], binding["turn_id"],
                                action_store=store,
                                permission_check=lambda a, f: bridge_holder[0].permission(a, f) if bridge_holder[0] else False,
                                external_action_boundary=lambda a, f, i: boundary_holder[0](a, f, i) if boundary_holder[0] else (None, "unbound"))
        first = computer.screenshot(hwnd)
        native = observe_native_frame(first)
        report.update(capture_method=first.capture_method, native_application=native["application"],
                      native_control_count=len(native["controls"]), native_coverage=native["coverage"],
                      capture_lifecycle=computer.capture_lifecycle_snapshot(),
                      permission_mode="full_access")
        report["initial_native_controls"] = [{key: value for key, value in item.items() if key not in {"runtime_id", "identity"}}
                                             for item in native["controls"]]
        report["initial_frame"] = first.safe_dict()
        if not any(value in first.capture_method.casefold() for value in ("wgc", "graphics_capture")):
            raise RuntimeError("production_wgc_capture_not_proven")
        provider = get_account_provider()
        provider.list_models(force=True)
        objective = f"In the current {native['application']} window, open the details of {entity} in Records."
        contract, provenance = propose_execution_contract_v2(
            provider, root_objective=objective, model=binding["model_id"], execution_binding=binding,
            authoritative_context={"required_application": native["application"], "required_surface": "Records", "semantic_targets": [entity]},
            shared_turn=True,
        )
        events = []
        bridge = SemanticV2PermissionBridge(binding, contract, store, cancelled=lambda: False,
                                             event=lambda name, ref: events.append({"event": name, "attempt_ref": ref}))
        bridge_holder[0] = bridge
        caps = frozenset({"computer_click", "computer_screenshot", "computer_observation", "desktop_inspect"})
        authority = ProductionSemanticAuthorityV2(contract, capabilities=caps, action_store=store, cancelled=lambda: False,
            authoritative_context={"required_application": native["application"], "required_surface": "Records", "semantic_targets": [entity]},
            lifecycle=bridge)
        model = SelectedModelV2(provider, binding, production=True)
        def factory(boundary):
            boundary_holder[0] = boundary
            return computer
        loop = SemanticExecutionLoopV2(contract, computer_factory=factory, authority=authority,
            selected_model=model, consumption_check=lambda reply, frame: bool(acknowledged_frame_delivery(binding, reply, frame)),
            capabilities=caps)
        def intercepted_click(prepared):
            # The platform preparation, V4 guards, policy and durable dispatch
            # claim have already run. Replace only the irreversible input call.
            mutations.append({"x": prepared.x, "y": prepared.y, "attempt": bridge.pending["ref"]})
            channel.send({"kind": "click", "x": prepared.x, "y": prepared.y})
            if not channel.poll(5):
                return "ERROR: controlled widget did not respond"
            channel.recv()
            return "controlled native widget activated without OS input"
        def forbidden_input(*_args, **_kwargs):
            raise AssertionError("unexpected physical input boundary")
        with patch.object(desktop_control, "dispatch_prepared_click", intercepted_click), \
             patch.object(desktop_control, "type_text", forbidden_input), \
             patch.object(desktop_control, "press_key", forbidden_input), \
             patch.object(desktop_control, "scroll", forbidden_input):
            result = loop.run(hwnd)
        channel.send({"kind": "status"})
        actual = channel.recv() if channel.poll(5) else {}
        report.update(result=result, generation=provenance["generation"], contract=contract.to_dict(),
                      model_calls=model.calls, permission_events=events, input_interceptions=mutations,
                      native_oracle=actual, v1_fallback_count=0, v3_usage=0)
        scope = authority._claim("surface")
        report["last_scope_claim"] = {"status": scope.status.value, "value": scope.value} if scope else None
        report["passed"] = result["terminal_state"] == "success_verified" and actual.get("activated") == 1 and len(mutations) == 1
    except Exception as exc:
        report.update(error=type(exc).__name__, reason=str(exc)[:240])
    finally:
        if computer:
            computer.close()
            report["final_capture_lifecycle"] = computer.capture_lifecycle_snapshot()
        if provider:
            provider.release_ephemeral_conversation(binding["conversation_id"])
            from osia.image_inputs import release_media_owner
            release_media_owner(binding["conversation_id"])
            provider.shutdown()
        try:
            channel.send({"kind": "close"})
            if channel.poll(3):
                channel.recv()
        except (OSError, EOFError):
            pass
        process.join(5)
        if process.is_alive():
            process.terminate()
            process.join(3)
        channel.close()
    return report


def _run_real_chat(channel, hwnd, entity, binding, output_root, report):
    from osia import main, tool_attempts
    from osia.agent import OSIAAgent
    from osia.computer_use_v4 import _default_window_state
    from osia.desktop_scene import _process_details
    from osia.semantic_v2_chat import _admit, _diagnostic_path
    from osia.tool_attempts import ToolAttemptStore, current_tool_attempt_id
    from osia.tools import desktop_control
    state = _default_window_state(hwnd)
    application, _ = _process_details(state["pid"])
    objective = f"In the current {application} window, open the details of {entity} in Records."
    store = ToolAttemptStore(output_root / "chat-attempts")
    agent = OSIAAgent(model=binding["model_id"], lang="en")
    agent.set_model(binding["model_id"], provider=binding["provider_id"])
    agent.configure_tool_attempts(conversation_id=binding["conversation_id"], request_id=binding["request_id"],
                                 turn_id=binding["turn_id"], final_response_message_id=binding["request_id"] + "-assistant")
    agent.configure_execution_trace(**binding)
    agent.configure_turn_terminality_intent(objective=objective, execution_binding=binding)
    admission = _admit(binding, objective, hwnd=hwnd, storage_root=output_root / "diagnostics")
    intercepted, sentences = [], []
    def click(prepared):
        ref = current_tool_attempt_id()
        attempt = store.get_attempt(ref) or {}
        if not (attempt.get("action_truth") or {}).get("dispatch_started_at"):
            raise AssertionError("native input reached before ActionTruth dispatch")
        intercepted.append({"attempt_ref": ref, "x": prepared.x, "y": prepared.y})
        channel.send({"kind": "click", "x": prepared.x, "y": prepared.y})
        if not channel.poll(5):
            return "ERROR: controlled widget did not respond"
        channel.recv()
        return "controlled native widget activation, physical input intercepted"
    def forbidden(*_args, **_kwargs):
        raise AssertionError("unexpected physical input")
    provider = agent.client.provider
    try:
        with patch.object(tool_attempts, "_DEFAULT_STORE", store), patch.object(tool_attempts, "_DEFAULT_COORDINATOR", None), \
             patch.object(desktop_control, "dispatch_prepared_click", click), \
             patch.object(desktop_control, "type_text", forbidden), patch.object(desktop_control, "press_key", forbidden), \
             patch.object(desktop_control, "scroll", forbidden):
            final = main._run_turn_to_terminality(agent, objective, turn_id=binding["turn_id"],
                semantic_objective=objective, current_conversation_id=binding["conversation_id"], history=[],
                on_sentence=sentences.append)
        terminal = agent.terminality_result(binding["turn_id"])
        channel.send({"kind": "status"})
        actual = channel.recv() if channel.poll(5) else {}
        diagnostics = json.loads(_diagnostic_path(binding["turn_id"], admission.storage_root).read_text(encoding="utf-8"))
        report.update(real_chat_entry=True, entry="main._run_turn_to_terminality -> OSIAAgent.run_terminal_turn",
                      test_kind="real_desktop_chat_production_v2_native_window",
                      final=final, terminal=terminal, diagnostics=diagnostics, input_interceptions=intercepted,
                      native_oracle=actual, public_sentences=sentences,
                      history_roles=[item.get("role") for item in agent.messages])
        report["passed"] = bool(terminal and terminal.get("terminal_state") == "success_verified"
                                and terminal.get("execution_runtime") == "semantic_execution_loop_v2"
                                and actual.get("activated") == 1 and len(intercepted) == 1
                                and "graphics_capture" in diagnostics.get("capture_method", "")
                                and diagnostics.get("v1_fallback_count") == 0 and diagnostics.get("v3_usage") == 0)
    except Exception as exc:
        report.update(error=type(exc).__name__, reason=str(exc)[:240])
    finally:
        provider.shutdown()
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--real-chat", action="store_true")
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result = run_native_probe(args.output.parent / "native-probe-data", real_chat=args.real_chat)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({key: result.get(key) for key in ("passed", "reason", "capture_method", "native_control_count", "physical_input")}), flush=True)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
