"""Read-only WGC/foreground capability audit on an undisplayed Windows desktop.

Never switches the input desktop. No mouse, keyboard or foreground API is
invoked on the user's desktop. The child owns only its isolated test window.
"""
import ctypes
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def child():
    import win32gui
    from PyQt6.QtWidgets import QApplication, QWidget, QLabel, QVBoxLayout
    from osia.computer_use_v4 import ComputerUseV4, _default_window_state
    from osia.tool_attempts import ToolAttemptStore
    app = QApplication([])
    window = QWidget()
    window.setWindowTitle("OSIA isolated native probe")
    window.resize(750, 360)
    layout = QVBoxLayout(window)
    label = QLabel("Records — isolated capture proof")
    label.setStyleSheet("font-size: 28px; background: #15202b; color: white; padding: 40px")
    layout.addWidget(label)
    window.show()
    app.processEvents()
    hwnd = int(window.winId())
    report = {"hwnd": hwnd, "foreground_in_child": win32gui.GetForegroundWindow(),
              "window_state": _default_window_state(hwnd), "stage": "before_capture", "physical_input": 0}
    path = OUT / "isolated-child.json"
    path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    computer = ComputerUseV4("fixture", "selected-model", "isolated-capture",
                            action_store=ToolAttemptStore(OUT / "isolated-attempts"))
    try:
        frame = computer.screenshot(hwnd)
        report.update(frame=frame.safe_dict(), stage="captured")
        (OUT / "isolated-frame.png").write_bytes(frame.image_bytes)
    except Exception as exc:
        report.update(error=type(exc).__name__, reason=str(exc), stage="capture_failed")
    finally:
        computer.close()
        window.close()
        report["capture_lifecycle"] = computer.capture_lifecycle_snapshot()
        path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")


def parent():
    import secrets
    import win32gui, win32process, win32event, win32api, win32con
    name = "OSIAEvidence_" + secrets.token_hex(8)
    user = ctypes.windll.user32
    user.CreateDesktopW.argtypes = (ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p)
    user.CreateDesktopW.restype = ctypes.c_void_p
    user.CloseDesktop.argtypes = (ctypes.c_void_p,)
    desktop = user.CreateDesktopW(name, None, None, 0, 0x0001 | 0x0002 | 0x0004 | 0x0040 | 0x0080, None)
    if not desktop:
        raise ctypes.WinError()
    report = {"desktop": name, "input_desktop_switched": False,
              "foreground_before": win32gui.GetForegroundWindow(), "physical_input": 0}
    process = thread = None
    try:
        startup = win32process.STARTUPINFO()
        startup.lpDesktop = "winsta0\\" + name
        startup.dwFlags = win32con.STARTF_USESHOWWINDOW
        startup.wShowWindow = win32con.SW_HIDE
        process, thread, pid, _ = win32process.CreateProcess(None,
            subprocess.list2cmdline([sys.executable, str(Path(__file__).resolve()), "--child"]),
            None, None, False, win32con.CREATE_NO_WINDOW, None, str(ROOT), startup)
        report["child_pid"] = pid
        wait = win32event.WaitForSingleObject(process, 45000)
        if wait == win32con.WAIT_TIMEOUT:
            win32api.TerminateProcess(process, 1)  # This exact owned test child only.
            report["timeout"] = True
        else:
            report["exit_code"] = win32process.GetExitCodeProcess(process)
    finally:
        if thread:
            win32api.CloseHandle(thread)
        if process:
            win32api.CloseHandle(process)
        user.CloseDesktop(desktop)
        report["foreground_after"] = win32gui.GetForegroundWindow()
        report["foreground_unchanged"] = report["foreground_before"] == report["foreground_after"]
        (OUT / "isolated-native-probe.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report), flush=True)


if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("Windows-only capability audit")
    if "--child" in sys.argv:
        try:
            (OUT / "isolated-child-started.txt").write_text(sys.executable, encoding="utf-8")
            child()
        except BaseException:
            import traceback
            (OUT / "isolated-child-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            raise
    else:
        parent()
