"""Read-only source/runtime provenance; no capture, focus, click, or key input."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import psutil

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
out = Path(sys.argv[1])
sha = lambda data: hashlib.sha256(data).hexdigest()
sources = {path.relative_to(root).as_posix(): sha(path.read_bytes())
           for path in sorted((root / "osia").rglob("*.py"))}
diff = subprocess.check_output(["git", "diff", "--binary", "HEAD"], cwd=root)
processes, browsers, packaged = [], [], []
for proc in psutil.process_iter(["pid", "ppid", "name", "exe", "cmdline", "create_time"]):
    try:
        info = proc.info
        command = info["cmdline"] or []
        joined = " ".join(command).lower()
        if info["name"].lower() == "osia.exe":
            packaged.append(info)
        if ("osia.main" in command or any(str(root / "osia/server/run_server.py").lower() == item.lower() for item in command)
            or any(str(root / "windows/run_service.py").lower() == item.lower() for item in command)):
            info["cwd"] = proc.cwd()
            info["private_route_env"] = {key: value for key, value in proc.environ().items()
                                         if key.startswith("OSIA_PRIVATE_SEMANTIC_V2")}
            processes.append(info)
        if (info["name"].lower() in {"chrome.exe", "brave.exe", "firefox.exe", "msedge.exe"}
            and "osia" in joined):
            browsers.append(info)
    except (psutil.AccessDenied, psutil.NoSuchProcess):
        continue
windows = []
if sys.platform == "win32":
    import win32gui
    import win32process
    pids = {item["pid"] for item in processes}
    def collect(hwnd, _):
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid in pids:
            windows.append({"hwnd": hwnd, "pid": pid, "class": win32gui.GetClassName(hwnd),
                            "title": win32gui.GetWindowText(hwnd), "visible": bool(win32gui.IsWindowVisible(hwnd))})
    win32gui.EnumWindows(collect, None)
listeners = [{"pid": item.pid, "address": list(item.laddr)} for item in psutil.net_connections("tcp")
             if item.status == psutil.CONN_LISTEN and item.laddr.port == 8765]
try:
    with urllib.request.urlopen("http://127.0.0.1:8765/health", timeout=5) as response:
        health = {"http_status": response.status, "body": json.loads(response.read())}
except Exception as exc:
    health = {"error": type(exc).__name__}
from osia.main import _resolve_desktop_chat_route_binding
from osia.agent import _active_chat_tool_names
from osia.action_policy import get_default_permission_policy
payload = {"captured_at": time.time(), "source_root": str(root),
           "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
           "dirty_diff_sha256": sha(diff), "source_tree_sha256": sha(json.dumps(sources, sort_keys=True).encode()),
           "source_files": sources, "processes": processes, "windows": windows, "listeners_8765": listeners,
           "health": health, "packaged_runtime": packaged, "osia_browser_processes": browsers,
           "selected_route": _resolve_desktop_chat_route_binding(),
           "permission_mode": get_default_permission_policy().store.load_state().permission_mode.value,
           "v3_active_tools": sorted({"request_visual_observation", "desktop_click"} & set(_active_chat_tool_names())),
           "physical_input": 0}
out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
print(json.dumps({key: value for key, value in payload.items() if key != "source_files"}, indent=2))
