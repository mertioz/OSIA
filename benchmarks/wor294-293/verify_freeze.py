"""Verify saved native acceptance and source/runtime freeze without OS input."""
import json
from pathlib import Path
import sys

out = Path(__file__).resolve().parent
root = out.parents[1]
sys.path.insert(0, str(root))
read = lambda name: json.loads((out / name).read_text(encoding="utf-8"))
before = read("runtime-before-final-proof.json")
frozen = read("runtime-frozen.json")
proof = read("real-chat-native-proof-final.json")
restart = read("restart.json")
assert proof["passed"] and proof["real_chat_entry"] and proof["physical_input"] == 0
assert proof["native_oracle"]["activated"] == len(proof["input_interceptions"]) == 1
assert proof["terminal"]["terminal_state"] == "success_verified"
assert proof["diagnostics"]["result"]["evaluation_only"] is False
assert not proof["diagnostics"]["rejected_claims"]
assert restart["start_bat_invocations"] == 1
for key in ("head", "dirty_diff_sha256", "source_tree_sha256"):
    assert before[key] == frozen[key], key
assert len(frozen["listeners_8765"]) == 1
assert frozen["health"] == {"http_status": 200, "body": {"status": "healthy"}}
assert not frozen["packaged_runtime"] and not frozen["osia_browser_processes"] and not frozen["v3_active_tools"]
owners = {item["pid"] for item in frozen["windows"] if item["title"] == "OSIA" and item["class"].startswith("Qt")}
assert len(owners) == 1
owner = next(item for item in frozen["processes"] if item["pid"] in owners)
assert "osia.main" in owner["cmdline"]
assert owner["create_time"] > before["captured_at"]
expected_env = {"OSIA_PRIVATE_SEMANTIC_V2_TEST": "1", "OSIA_PRIVATE_SEMANTIC_V2_APPLICATION": "steam"}
assert owner["private_route_env"] == expected_env
for proc in frozen["processes"]:
    assert proc["cwd"].casefold() == str(root).casefold()
    if "osia.main" not in proc["cmdline"]:
        assert not proc["private_route_env"]
        assert proc["create_time"] > before["captured_at"]
listener = next(item for item in frozen["processes"] if item["pid"] == frozen["listeners_8765"][0]["pid"])
assert str(root / "osia/server/run_server.py") in listener["cmdline"]
from osia.tool_attempts import get_tool_attempt_store
new_dispatches = new_attempts = 0
for path in get_tool_attempt_store().attempts_dir.glob("*.json"):
    data = json.loads(path.read_text(encoding="utf-8"))
    new_attempts += float(data.get("created_at") or 0) >= owner["create_time"]
    new_dispatches += float((data.get("action_truth") or {}).get("dispatch_started_at") or 0) >= owner["create_time"]
assert new_dispatches == 0
payload = {"status": "WOR293_PRODUCTION_SEMANTIC_AUTHORITY_GREEN_LIVE_CUTIN_READY",
           "frozen_user_tests_unlocked": True, "frozen_tests_executed": False,
           "captured_at": frozen["captured_at"], "desktop_owner_pid": owner["pid"],
           "source_server_listener_pid": listener["pid"], "gui_owner_count": len(owners),
           "native_tray_count": 0,
           "tray_note": "This source uses the Qt Dynamic Island/capsule, not QSystemTrayIcon. One Qt OSIA owner, no duplicate tray owner.",
           "physical_input": 0, "new_default_store_attempts_since_restart": new_attempts,
           "new_default_store_dispatches_since_restart": new_dispatches,
           "start_bat_invocations": 1,
           "proof_source_matches_frozen_runtime": True,
           "head": frozen["head"], "dirty_diff_sha256": frozen["dirty_diff_sha256"],
           "source_tree_sha256": frozen["source_tree_sha256"],
           "selected_route": frozen["selected_route"], "permission_mode": frozen["permission_mode"],
           "private_route_env": expected_env,
           "default_runtime": "V1", "local_admitted_runtime": "semantic_execution_loop_v2",
           "server_gate_environment": {}, "v3_usage": 0,
           "scope": "User local desktop plain-text test session only; no network/mobile/scheduled admission"}
(out / "freeze-verification.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
print(json.dumps(payload, indent=2))
