"""Real Chat / WGC / native authority acceptance, with final input intercepted.

Shows its own window without activation. It never changes the OS foreground.
An actual foreground window is required by production guards. The control file
can arm a run; execution starts only when the user has activated this window.
No semantic state is supplied to the production authority or selected model.
"""
import argparse
from contextlib import ExitStack
import json
import hashlib
from pathlib import Path
import queue
import secrets
import sys
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    if sys.platform != "win32":
        raise SystemExit("Native WGC acceptance requires Windows")
    import win32gui, win32con
    from PyQt6.QtCore import Qt, QTimer, QRect
    from PyQt6.QtGui import QPainter, QColor, QFont, QPen
    from PyQt6.QtWidgets import QApplication, QWidget, QPushButton
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    source_hashes = lambda: {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in [*(ROOT / "osia").rglob("*.py"), Path(__file__)]}
    frozen_sources = source_hashes()
    requests = queue.Queue()
    app = QApplication([])
    initial_foreground = win32gui.GetForegroundWindow()

    class Workbench(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("OSIA — preuve native interceptée")
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.resize(820, 520)
            self.final_button = QPushButton(self)
            self.final_button.clicked.connect(self.apply_primary)
            self.navigation_button = QPushButton(self)
            self.navigation_button.clicked.connect(self.navigate)
            self.reset({})

        def reset(self, config):
            self.entity = config.get("entity") or "Record-" + secrets.token_hex(6)
            self.area = config.get("area", "Records")
            self.primary_label = config.get("primary_label", "Apply primary")
            self.fallback_label = config.get("fallback_label", "Apply fallback")
            self.available = config.get("primary_available", True)
            self.native_final = config.get("native_final", True)
            self.native_navigation = config.get("native_navigation", True)
            self.visible_initially = config.get("visible_initially", False)
            self.stage = config.get("stage", "home")
            self.query = config.get("initial_query", "")
            self.local_input = False
            self.all_selected = False
            self.control_down = False
            self.pointer = (0, 0)
            self.applied = ""
            self.input_batches = 0
            self.clicks = []
            self.scrolled = False
            self.refresh()

        def boxes(self):
            boxes = {"navigation": (QRect(30, 30, 190, 58), self.area)}
            if self.stage == "records":
                boxes["search"] = (QRect(30, 128, 670, 60), self.query or "Search collection...")
                if self.query == self.entity or self.visible_initially or self.scrolled:
                    boxes["result"] = (QRect(62, 275, 580, 66), self.entity)
            if self.stage == "details" and not self.native_final:
                boxes["primary"] = (QRect(80, 250, 310, 64), self.primary_label if self.available else self.fallback_label)
            return boxes

        def refresh(self):
            self.navigation_button.setVisible(self.native_navigation)
            self.navigation_button.setGeometry(30, 30, 190, 58)
            self.navigation_button.setText(self.area)
            self.navigation_button.setStyleSheet("font-size: 22px; background: #356b94; color: white; border: 2px solid #9cc8ea")
            self.final_button.setVisible(self.stage == "details" and self.native_final)
            self.final_button.setGeometry(80, 250, 310, 64)
            self.final_button.setText(self.primary_label if self.available else self.fallback_label)
            self.final_button.setStyleSheet("font-size: 22px; background: #356b94; color: white; border: 2px solid #9cc8ea")
            self.repaint()

        def apply_primary(self):
            self.applied = self.primary_label if self.available else self.fallback_label
            self.refresh()

        def navigate(self):
            self.stage = "records"
            self.refresh()

        def click_at(self, x, y):
            self.clicks.append([x, y])
            if self.native_navigation and self.navigation_button.geometry().contains(int(x), int(y)):
                self.navigation_button.click()
                return
            if self.stage == "details" and self.native_final and self.final_button.geometry().contains(int(x), int(y)):
                self.final_button.click()
                return
            for name, (box, _label) in self.boxes().items():
                if box.contains(int(x), int(y)):
                    if name == "navigation":
                        self.stage = "records"
                    elif name == "search":
                        self.local_input = True
                        self.all_selected = False
                    elif name == "result":
                        self.stage = "details"
                        self.local_input = False
                    elif name == "primary":
                        self.apply_primary()
                    break
            self.refresh()

        def receive_events(self, events):
            import ctypes
            from ctypes import wintypes
            get = ctypes.windll.user32.GetSystemMetrics
            left, top, width, height = (get(i) for i in (76, 77, 78, 79))
            typed = bytearray()
            for event in events:
                if event[0] == "mouse":
                    _, x, y, data, flags = event
                    if flags & 0x8000:
                        screen = wintypes.POINT(round(left+x*(width-1)/65535), round(top+y*(height-1)/65535))
                        if not ctypes.windll.user32.ScreenToClient(int(self.winId()), ctypes.byref(screen)):
                            return 0
                        self.pointer = (screen.x/self.devicePixelRatioF(), screen.y/self.devicePixelRatioF())
                    if flags & 0x0004:
                        self.click_at(*self.pointer)
                    if flags & (0x0800 | 0x1000):
                        self.scrolled = True
                else:
                    _, vk, scan, flags = event
                    if vk == 0x11:
                        self.control_down = not bool(flags & 0x0002)
                    elif vk == 0x41 and self.control_down and not flags & 0x0002 and self.local_input:
                        self.all_selected = True
                    if flags & 0x0004 and not flags & 0x0002 and self.local_input:
                        typed += int(scan).to_bytes(2, "little")
            if typed:
                self.query = ("" if self.all_selected else self.query) + typed.decode("utf-16-le")
                self.all_selected = False
            self.input_batches += 1
            self.refresh()
            return len(events)

        def paintEvent(self, event):
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor("#152330"))
            painter.setFont(QFont("Arial", 20))
            for name, (box, label) in self.boxes().items():
                if name == "navigation" and self.native_navigation:
                    continue
                painter.setBrush(QColor("#26465e"))
                painter.setPen(QPen(QColor("#aec8dc"), 2))
                painter.drawRoundedRect(box, 5, 5)
                painter.setPen(QColor("white"))
                painter.drawText(box.adjusted(12, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, label)
            painter.setPen(QColor("#e1edf5"))
            painter.setFont(QFont("Arial", 16))
            painter.drawText(260, 62, "Workspace" if self.stage == "home" else self.area + " / " + self.stage)
            if self.stage == "home":
                painter.drawText(30, 140, "Select the collection to browse its records.")
            elif self.stage == "records":
                painter.drawText(30, 230, "Collection: " + self.area)
                painter.drawRect(QRect(750, 225, 12, 235))
                painter.fillRect(QRect(753, 400 if self.scrolled else 232, 6, 48), QColor("#aec8dc"))
                if not (self.query == self.entity or self.visible_initially or self.scrolled):
                    painter.drawText(30, 390, "Use search or scroll to reveal more records.")
            else:
                painter.drawText(30, 150, "Details: " + self.entity)
                painter.drawText(30, 205, "Available action: " + (self.primary_label if self.available else self.fallback_label))
                painter.drawText(30, 375, "Completed: " + self.applied if self.applied else "No operation has been applied.")

        def snapshot(self):
            return {"entity": self.entity, "stage": self.stage, "query": self.query, "applied": self.applied,
                    "input_batches": self.input_batches, "click_count": len(self.clicks),
                    "native_navigation": self.native_navigation, "custom_rendered_input_and_result": True}

    window = Workbench()
    window.show()
    win32gui.SetWindowPos(int(window.winId()), win32con.HWND_BOTTOM, 0, 0, 0, 0,
                         win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE)
    status = {"state": "prepared_waiting_for_run_request", "hwnd": int(window.winId()), "entity": window.entity,
              "foreground_before": initial_foreground, "foreground_after_show": win32gui.GetForegroundWindow(), "physical_input": 0}
    (out / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
    busy = [False]

    def run(config):
        from osia import main as desktop, tool_attempts, turn_terminality, computer_use_v4, semantic_v2_input
        from osia.agent import OSIAAgent
        from osia.semantic_v2_chat import _admit, _diagnostic_path
        from osia.tool_attempts import ToolAttemptStore, current_tool_attempt_id
        from osia.production_semantic_authority_v2 import observe_native_frame, ProductionSemanticAuthorityV2
        route = desktop._resolve_desktop_chat_route_binding()
        token = "native-chain-" + secrets.token_hex(8)
        binding = {"conversation_id": token, "request_id": token+"-request", "turn_id": token+"-turn", "run_id": token+"-run", **route}
        run_dir = out / token
        run_dir.mkdir()
        store = ToolAttemptStore(run_dir / "attempts")
        report = {"binding": binding, "real_chat_entry": True, "physical_input": 0, "input_interceptions": [], "passed": False}
        report["initial_application_state"] = {"at": time.time(), **window.snapshot()}
        report["admission_observations"] = []
        agent = None
        try:
            if source_hashes() != frozen_sources:
                raise RuntimeError("acceptance_source_changed_since_window_start")
            report["source_before"] = frozen_sources
            computer = computer_use_v4.ComputerUseV4(route["provider_id"], route["model_id"], binding["turn_id"], action_store=store)
            try:
                frame = computer.screenshot(int(window.winId()))
                native = observe_native_frame(frame)
                report["initial_frame"] = frame.safe_dict()
                report["native_application"] = native["application"]
            finally:
                computer.close()
            objective = config.get("objective") or (f"In {native['application']}, open {window.area}, use search to find {window.entity}, "
                "open its details, and apply the primary operation if available; otherwise do not apply any operation.")
            report["objective"] = objective
            agent = OSIAAgent(model=route["model_id"], lang=config.get("lang", "en"))
            agent.set_model(route["model_id"], provider=route["provider_id"])
            agent.configure_tool_attempts(conversation_id=binding["conversation_id"], request_id=binding["request_id"],
                turn_id=binding["turn_id"], final_response_message_id=token+"-assistant")
            agent.configure_execution_trace(**binding)
            agent.configure_turn_terminality_intent(objective=objective, execution_binding=binding)
            admission = _admit(binding, objective, hwnd=int(window.winId()), storage_root=run_dir / "diagnostics")
            def input_boundary(events):
                ref = current_tool_attempt_id()
                attempt = store.get_attempt(ref) or {}
                if not (attempt.get("action_truth") or {}).get("dispatch_started_at"):
                    raise AssertionError("input before owner ActionTruth dispatch")
                completion = threading.Event()
                answer = []
                requests.put((events, completion, answer))
                if not completion.wait(5):
                    return 0
                report["input_interceptions"].append({"attempt_ref": ref, "event_count": len(events), "delivered": answer[0],
                    "at": time.time(), "application_state_after": window.snapshot()})
                return answer[0]
            def no_foreground_input(frame, state):
                return {"attempted": False, "status": "failed", "reason_code": "physical_foreground_change_prohibited"}
            original_authorize = ProductionSemanticAuthorityV2.authorize
            def record_admission(authority, purposes):
                # Passive measurement only: no fixture fact enters the authority.
                result = original_authorize(authority, purposes)
                for ref, proof in authority._claims.items():
                    ctx = authority._contexts[ref]
                    if ctx.purpose in {"surface_scope", "account", "goal_completion", "branch_state", "branch_result", "method_use"}:
                        item = {"context": ctx.model_dict(), "frame": authority._frame.safe_dict(),
                            "proof": proof.safe_dict(), "application_state_at_measurement": window.snapshot()}
                        if item not in report["admission_observations"]:
                            report["admission_observations"].append(item)
                return result
            with ExitStack() as stack:
                stack.enter_context(patch.object(tool_attempts, "_DEFAULT_STORE", store))
                stack.enter_context(patch.object(tool_attempts, "_DEFAULT_COORDINATOR", None))
                stack.enter_context(patch.object(turn_terminality, "CONFIG_DIR", str(run_dir)))
                stack.enter_context(patch.object(semantic_v2_input, "_send_events", input_boundary))
                stack.enter_context(patch.object(computer_use_v4, "_default_foreground_activation", no_foreground_input))
                stack.enter_context(patch.object(ProductionSemanticAuthorityV2, "authorize", record_admission))
                final = desktop._run_turn_to_terminality(agent, objective, turn_id=binding["turn_id"], semantic_objective=objective,
                    current_conversation_id=binding["conversation_id"], history=[])
            diagnostics = json.loads(_diagnostic_path(binding["turn_id"], admission.storage_root).read_text(encoding="utf-8"))
            report.update(final=final, terminal=agent.terminality_result(binding["turn_id"]), diagnostics=diagnostics,
                          native_oracle=window.snapshot())
            report["distinct_target_lineages"] = sorted({e["target_ref"] for e in diagnostics.get("result", {}).get("trace", ()) if e.get("event") == "method_result"})
            expected_applied = config.get("expected_applied", window.primary_label if window.available else "")
            report["passed"] = bool(report["terminal"]["terminal_state"] == "success_verified" and window.stage == "details"
                and window.applied == expected_applied
                and (not config.get("query_required", True) or window.query == window.entity)
                and len(report["distinct_target_lineages"]) >= config.get("minimum_targets", 3)
                and diagnostics["v1_fallback_count"] == diagnostics["v3_usage"] == 0)
        except Exception as exc:
            import traceback
            report.update(error=type(exc).__name__, reason=str(exc), traceback=traceback.format_exc())
        finally:
            if agent:
                agent.client.provider.shutdown()
            report["source_unchanged"] = source_hashes() == frozen_sources
            report["false_success"] = bool(report.get("terminal", {}).get("terminal_state") == "success_verified" and not report["passed"])
            (run_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            status.update(state="finished", report=str(run_dir / "report.json"), passed=report["passed"])
            (out / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
            busy[0] = False

    pending = [None]
    def poll():
        while not requests.empty():
            events, completion, answer = requests.get_nowait()
            try:
                answer.append(window.receive_events(events))
            except Exception:
                answer.append(0)
            completion.set()
        request = out / "run-request.json"
        if request.exists() and pending[0] is None and not busy[0]:
            config = json.loads(request.read_text(encoding="utf-8"))
            request.rename(out / ("accepted-request-" + secrets.token_hex(6) + ".json"))
            window.reset(config)
            pending[0] = config
            status.update(state="waiting_for_user_foreground", entity=window.entity)
            (out / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
        if pending[0] is not None and not busy[0] and (win32gui.GetForegroundWindow() == int(window.winId()) or pending[0].get("audit_inactive")):
            config, pending[0] = pending[0], None
            busy[0] = True
            status["state"] = "running"
            (out / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
            threading.Thread(target=run, args=(config,), daemon=True).start()
        if (out / "close-request").exists() and not busy[0]:
            app.quit()
    timer = QTimer()
    timer.timeout.connect(poll)
    timer.start(20)
    print(json.dumps(status), flush=True)
    app.exec()


if __name__ == "__main__":
    main()
