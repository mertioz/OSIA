"""Read-only native WGC/Terra bootstrap proof; never a mutation acceptance.

The custom-painted window cannot accept focus and is shown without activation.
No foreground state is simulated, and no OS input/activation function is called.
"""
import json
import multiprocessing
from pathlib import Path
import secrets
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def window_child(channel, entity):
    from PyQt6.QtCore import Qt, QTimer, QRect
    from PyQt6.QtGui import QPainter, QColor, QFont, QPen
    from PyQt6.QtWidgets import QApplication, QWidget
    app = QApplication([])
    class Canvas(QWidget):
        def paintEvent(self, event):
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor("#15202b"))
            painter.setPen(QColor("#ffffff"))
            painter.setFont(QFont("Arial", 24))
            painter.drawText(30, 52, "Records")
            painter.setFont(QFont("Arial", 16))
            painter.drawText(30, 95, "Search this collection to find a record and open its details.")
            painter.setPen(QPen(QColor("#b9cbd8"), 2))
            painter.drawRoundedRect(QRect(30, 120, 660, 58), 6, 6)
            painter.drawText(50, 157, "Search records...")
            painter.setFont(QFont("Arial", 14))
            painter.drawText(30, 225, "No record is selected. Enter a name in the search field.")
            painter.drawText(30, 290, "Collection contains: " + entity)
    window = Canvas()
    window.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    window.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    window.setWindowTitle("OSIA read-only background bootstrap probe")
    window.resize(750, 360)
    def poll():
        if channel.poll() and channel.recv() == "close":
            app.quit()
    timer = QTimer()
    timer.timeout.connect(poll)
    timer.start(30)
    window.show()
    # Its own background position is not focus/activation or user input.
    import win32gui, win32con
    win32gui.SetWindowPos(int(window.winId()), win32con.HWND_BOTTOM, 0, 0, 0, 0,
                         win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE)
    channel.send(int(window.winId()))
    app.exec()


def main():
    out = Path(__file__).resolve().parent
    if sys.platform != "win32":
        raise SystemExit("Native WGC diagnostic requires Windows")
    import win32gui
    from osia.desktop_scene import _ensure_thread_physical_pixels
    from osia.computer_use_v4 import ComputerUseV4, ComputerAction
    from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2, observe_native_frame, acknowledged_frame_delivery
    from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2
    from osia.semantic_v2_model import SelectedModelV2
    from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
    from osia.goal_contract_v2_repair import propose_execution_contract_v2
    from osia.main import _resolve_desktop_chat_route_binding
    from osia.chatgpt_account.provider import get_account_provider
    from osia.tool_attempts import ToolAttemptStore
    route = _resolve_desktop_chat_route_binding()
    if route["provider_id"] != "chatgpt_account":
        raise SystemExit("Current production V2 transport is unavailable")
    token = "bootstrap-" + secrets.token_hex(8)
    binding = {"conversation_id": token, "request_id": token + "-request", "turn_id": token + "-turn",
               "run_id": token + "-run", **route}
    entity = "Record-" + secrets.token_hex(6)
    report = {"test_kind": "read_only_background_native_bootstrap", "binding": binding, "entity": entity,
              "physical_input": 0, "activation_calls": 0, "composed_mutation_acceptance": False,
              "foreground_before": win32gui.GetForegroundWindow(), "started_at": time.time()}
    context = multiprocessing.get_context("spawn")
    channel, child = context.Pipe()
    process = context.Process(target=window_child, args=(child, entity), daemon=True)
    process.start()
    child.close()
    provider = computer = None
    store = ToolAttemptStore(out / "background-probe-attempts")
    try:
        if not channel.poll(15):
            raise RuntimeError("window_start_timeout")
        hwnd = channel.recv()
        report["hwnd"] = hwnd
        if win32gui.GetForegroundWindow() == hwnd:
            raise RuntimeError("nonactivating_window_invariant_failed")
        _ensure_thread_physical_pixels()
        def forbid(*args, **kwargs):
            raise AssertionError("OS input and activation prohibited in this read-only diagnostic")
        computer = ComputerUseV4(route["provider_id"], route["model_id"], binding["turn_id"], action_store=store,
            foreground_activation=forbid, dispatchers={kind: forbid for kind in ("click", "type", "double_click", "scroll", "keypress")})
        first = computer.screenshot(hwnd)
        native = observe_native_frame(first)
        report.update(capture_method=first.capture_method, initial_frame=first.safe_dict(), native=native)
        (out / "background-first-frame.png").write_bytes(first.image_bytes)
        objective = f"In the current {native['application']} window, use search to find {entity} and open its details in Records."
        report["objective"] = objective
        provider = get_account_provider()
        provider.list_models(force=True)
        contract, provenance = propose_execution_contract_v2(provider, root_objective=objective, model=route["model_id"],
            execution_binding=binding, authoritative_context={"required_application": native["application"]}, shared_turn=True)
        report.update(contract=contract.to_dict(), generation=provenance["generation"])
        bridge = SemanticV2PermissionBridge(binding, contract, store, cancelled=lambda: False)
        caps = frozenset({"computer_click", "computer_type", "computer_scroll", "computer_screenshot", "computer_observation", "desktop_inspect"})
        authority = ProductionSemanticAuthorityV2(contract, capabilities=caps, action_store=store, cancelled=lambda: False, lifecycle=bridge)
        model = SelectedModelV2(provider, binding, production=True)
        loop = SemanticExecutionLoopV2(contract, computer_factory=lambda _: computer, authority=authority, selected_model=model,
            consumption_check=lambda reply, frame: bool(acknowledged_frame_delivery(binding, reply, frame)), capabilities=caps)
        frame = loop.observe(hwnd)
        reply = loop._ask(frame)
        report.update(model_calls=model.calls, exact_model_proposal=reply.payload, trace=loop.trace)
        if reply.payload.get("kind") == "method":
            action = ComputerAction.from_mapping({**reply.payload["action"], "frame_id": frame.frame_id, "effect_id": ""})
            try:
                report["first_method_authority"] = vars(authority.validate_method(loop.active_goal, reply.payload, action, frame))
            except Exception as exc:
                report["first_method_rejection"] = str(exc)
        report["bootstrap_model_reached"] = True
        report["attempt_count"] = len(list(store.attempts_dir.glob("attempt_*.json")))
        report["limitation"] = "Read-only: no dispatch or foreground preparation attempted; this is not an end-to-end acceptance or a holdout."
    except Exception as exc:
        report.update(error=type(exc).__name__, reason=str(exc))
    finally:
        if computer:
            computer.close()
            report["capture_lifecycle"] = computer.capture_lifecycle_snapshot()
        if provider:
            provider.release_ephemeral_conversation(binding["conversation_id"])
            from osia.image_inputs import release_media_owner
            release_media_owner(binding["conversation_id"])
            provider.shutdown()
        try:
            channel.send("close")
        except (OSError, EOFError):
            pass
        process.join(5)
        if process.is_alive():
            process.terminate()
            process.join(3)
        report["foreground_after"] = win32gui.GetForegroundWindow()
        report["foreground_unchanged"] = report["foreground_before"] == report["foreground_after"]
        (out / "background-terra-bootstrap.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({k: report.get(k) for k in ("bootstrap_model_reached", "first_method_authority", "first_method_rejection", "reason", "capture_method", "attempt_count", "foreground_unchanged")}), flush=True)


if __name__ == "__main__":
    main()
