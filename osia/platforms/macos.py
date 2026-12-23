"""macOS primitives using public Cocoa, Accessibility and CoreGraphics APIs.

Imports are lazy so importing the shared product never requires PyObjC on
Windows/Linux. Permission probes never prompt; only explicit onboarding actions
request TCC access. Coordinates are Quartz desktop points, also used by native
input; Retina capture pixels are mapped by the existing Computer Use geometry.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path


PRIVACY_PANES = {
    "accessibility": "Privacy_Accessibility",
    "screen_recording": "Privacy_ScreenCapture",
    "microphone": "Privacy_Microphone",
    "automation": "Privacy_Automation",
}


def permission_status() -> dict[str, str]:
    result = dict.fromkeys(("accessibility", "screen_recording", "microphone"), "unavailable")
    try:
        import ApplicationServices as AX
        result["accessibility"] = "granted" if AX.AXIsProcessTrusted() else "required"
    except (ImportError, AttributeError):
        pass
    try:
        import Quartz
        result["screen_recording"] = "granted" if Quartz.CGPreflightScreenCaptureAccess() else "required"
    except (ImportError, AttributeError):
        pass
    try:
        import AVFoundation as AV
        status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeAudio)
        result["microphone"] = {0: "not_determined", 1: "restricted", 2: "denied", 3: "granted"}.get(status, "unavailable")
    except (ImportError, AttributeError):
        pass
    return result


def request_permission(capability: str) -> None:
    if capability == "accessibility":
        import ApplicationServices as AX
        AX.AXIsProcessTrustedWithOptions({AX.kAXTrustedCheckOptionPrompt: True})
    elif capability == "screen_recording":
        import Quartz
        Quartz.CGRequestScreenCaptureAccess()
    elif capability == "microphone":
        import AVFoundation as AV
        AV.AVCaptureDevice.requestAccessForMediaType_completionHandler_(AV.AVMediaTypeAudio, lambda granted: None)
    else:
        raise ValueError("unknown_macos_permission")


def open_privacy_settings(capability: str) -> bool:
    pane = PRIVACY_PANES.get(capability)
    if pane is None:
        return False
    return subprocess.run(
        ["/usr/bin/open", "x-apple.systempreferences:com.apple.preference.security?" + pane],
        capture_output=True, timeout=5,
    ).returncode == 0


def accessibility_error() -> str | None:
    if permission_status()["accessibility"] != "granted":
        return "ERROR: macOS Accessibility access is required. Open OSIA's macOS permissions guide or System Settings > Privacy & Security > Accessibility, enable OSIA, then retry."
    return None


def _ax_value(element, name):
    import ApplicationServices as AX
    error, value = AX.AXUIElementCopyAttributeValue(element, name, None)
    return value if error == 0 else None


def windows() -> list[dict]:
    import Quartz as Q
    import psutil
    rows = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements, Q.kCGNullWindowID) or []
    result = []
    for row in rows:
        if int(row.get(Q.kCGWindowLayer, -1)) != 0:
            continue
        bounds = row.get(Q.kCGWindowBounds, {})
        x, y = int(bounds.get("X", 0)), int(bounds.get("Y", 0))
        width, height = int(bounds.get("Width", 0)), int(bounds.get("Height", 0))
        pid = int(row.get(Q.kCGWindowOwnerPID, 0))
        if not pid or width <= 0 or height <= 0:
            continue
        try:
            started = psutil.Process(pid).create_time()
        except psutil.Error:
            continue
        result.append({
            "hwnd": int(row[Q.kCGWindowNumber]), "pid": pid,
            "process_started_at": started,
            "window_class": str(row.get(Q.kCGWindowOwnerName, "")),
            "window_title": str(row.get(Q.kCGWindowName, "")),
            "window_bounds": (x, y, x + width, y + height),
            "client_bounds": (0, 0, width, height),
            "client_origin_screen": (x, y), "dpi_scale": 1.0,
            "capture_protection": "",
        })
    return result


def _focused_window():
    import AppKit
    import ApplicationServices as AX
    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None:
        return None, None
    pid = int(app.processIdentifier())
    element = AX.AXUIElementCreateApplication(pid)
    return pid, _ax_value(element, AX.kAXFocusedWindowAttribute)


def foreground_window():
    """Resolve the actual AX focused window, never infer from owner PID alone."""
    try:
        import ApplicationServices as AX
        pid, focused = _focused_window()
        if focused is None:
            return None
        title = str(_ax_value(focused, AX.kAXTitleAttribute) or "")
        position = _ax_value(focused, AX.kAXPositionAttribute)
        size = _ax_value(focused, AX.kAXSizeAttribute)
        if position is None or size is None:
            return None
        ok_p, point = AX.AXValueGetValue(position, AX.kAXValueCGPointType, None)
        ok_s, dimensions = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
        if not ok_p or not ok_s:
            return None
        rect = (round(point.x), round(point.y), round(point.x + dimensions.width), round(point.y + dimensions.height))
        matches = [row for row in windows() if row["pid"] == pid and row["window_bounds"] == rect and row["window_title"] == title]
        if len(matches) == 1:
            return matches[0]["hwnd"], title, pid
    except Exception:
        pass
    return None


def resolve_window(label: str = "") -> int:
    if not label.strip():
        current = foreground_window()
        return current[0] if current else 0
    requested = " ".join(label.casefold().split())
    matches = [row["hwnd"] for row in windows() if requested in {
        " ".join(row["window_title"].casefold().split()),
        " ".join(row["window_class"].casefold().split()),
    }]
    return matches[0] if len(matches) == 1 else 0


def window_state(window_id: int):
    try:
        current = foreground_window()
        for row in windows():
            if row["hwnd"] == int(window_id):
                return {**row, "foreground_hwnd": current[0] if current else 0}
    except Exception:
        pass
    return None


def capture_window(window_id: int, state):
    """Capture only the exact requested window; never substitute a screen crop."""
    from osia.computer_use_v4 import ComputerUseV4Error
    from PIL import Image
    if permission_status()["screen_recording"] != "granted":
        raise ComputerUseV4Error("CAPTURE_PROTECTED", "macos_screen_recording_required")
    before = window_state(window_id)
    identity = ("pid", "process_started_at", "window_bounds", "window_title")
    if before is None or any(before[key] != state[key] for key in identity):
        raise ComputerUseV4Error("CAPTURE_FAILED", "macos_window_identity_changed")
    with tempfile.TemporaryDirectory(prefix="osia-macos-capture-") as directory:
        path = Path(directory) / "window.png"
        completed = subprocess.run(
            ["/usr/sbin/screencapture", "-x", "-o", "-l", str(int(window_id)), str(path)],
            capture_output=True, timeout=10,
        )
        if completed.returncode or not path.is_file():
            raise ComputerUseV4Error("CAPTURE_FAILED", "macos_exact_capture_failed")
        with Image.open(path) as source:
            image = source.convert("RGB")
    after = window_state(window_id)
    if after is None or any(after[key] != before[key] for key in identity):
        raise ComputerUseV4Error("CAPTURE_FAILED", "macos_window_changed_during_capture")
    return image, "macos_screencapture_window", {"capture_screen_bounds": before["window_bounds"], "captured_at": time.time()}


def activate_window(frame, state):
    """Only report verified after AX focus proves this exact window and process."""
    import AppKit
    receipt = {"attempted": False, "status": "failed", "target_hwnd": str(frame.hwnd), "target_pid": frame.pid,
               "before_foreground_hwnd": str(state.get("foreground_hwnd", 0)), "verified_foreground_hwnd": "",
               "reason_code": "target_foreground_activation_failed", "completed_at": time.time()}
    if accessibility_error():
        receipt["reason_code"] = "macos_accessibility_required"
        return receipt
    current = window_state(frame.hwnd)
    if current is None or current["pid"] != frame.pid or current["process_started_at"] != frame.process_started_at:
        receipt["reason_code"] = "window_identity_changed"
        return receipt
    # Application activation alone does not prove which of its windows is focused.
    # Do not use private AXWindowNumber APIs or claim another window is the target.
    app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(frame.pid)
    if app is not None:
        receipt["attempted"] = True
        app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            foreground = foreground_window()
            if foreground and foreground[0] == frame.hwnd and foreground[2] == frame.pid:
                receipt.update(status="verified", reason_code="target_foreground_verified", verified_foreground_hwnd=str(frame.hwnd))
                break
            time.sleep(0.05)
    receipt["completed_at"] = time.time()
    return receipt


def type_unicode(text: str) -> None:
    """Post native Unicode events without overwriting the user's clipboard."""
    import Quartz as Q
    for offset in range(0, len(text), 20):
        chunk = text[offset:offset + 20]
        length = len(chunk.encode("utf-16-le")) // 2
        for down in (True, False):
            event = Q.CGEventCreateKeyboardEvent(None, 0, down)
            Q.CGEventKeyboardSetUnicodeString(event, length, chunk)
            Q.CGEventPost(Q.kCGHIDEventTap, event)


def keychain_read(account: str) -> bytes | None:
    import Security as S
    query = {S.kSecClass: S.kSecClassGenericPassword, S.kSecAttrService: "space.osia.desktop",
             S.kSecAttrAccount: account, S.kSecReturnData: True, S.kSecMatchLimit: S.kSecMatchLimitOne}
    status, value = S.SecItemCopyMatching(query, None)
    if status == S.errSecItemNotFound:
        return None
    if status != S.errSecSuccess:
        raise RuntimeError("macos_keychain_unavailable")
    return bytes(value)


def keychain_write(account: str, value: bytes) -> None:
    import Security as S
    query = {S.kSecClass: S.kSecClassGenericPassword, S.kSecAttrService: "space.osia.desktop", S.kSecAttrAccount: account}
    status = S.SecItemUpdate(query, {S.kSecValueData: value})
    if status == S.errSecItemNotFound:
        status, _ = S.SecItemAdd({**query, S.kSecValueData: value,
                                 S.kSecAttrAccessible: S.kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly}, None)
    if status != S.errSecSuccess or keychain_read(account) != value:
        raise RuntimeError("macos_keychain_write_failed")


def load_api_keys(legacy_path: Path) -> dict:
    """Migrate only after a successful Keychain write and verified readback."""
    stored = keychain_read("provider-api-keys")
    if stored is not None:
        value = json.loads(stored)
        if not isinstance(value, dict):
            raise RuntimeError("macos_keychain_invalid_payload")
        return value
    if not legacy_path.is_file():
        return {}
    value = json.loads(legacy_path.read_text("utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError("macos_legacy_credentials_invalid")
    keychain_write("provider-api-keys", json.dumps(value).encode("utf-8"))
    legacy_path.unlink()
    return value


def save_api_keys(value: dict, legacy_path: Path) -> None:
    keychain_write("provider-api-keys", json.dumps(value).encode("utf-8"))
    legacy_path.unlink(missing_ok=True)


def notify(title: str, body: str) -> bool:
    # Arguments are data passed to a fixed script, never interpolated AppleScript.
    script = 'on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run'
    try:
        return subprocess.run(["/usr/bin/osascript", "-e", script, title, body], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
