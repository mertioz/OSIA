"""Compile/import the task delta and record initial dirty-source preservation."""
import ast
import hashlib
import importlib
import json
from pathlib import Path
import py_compile
import subprocess
import sys

root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root), str(root / "tests")]
out = Path(__file__).parent
initial = json.loads((out / "starting-state.json").read_text())
sha = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
current = {path.relative_to(root).as_posix(): sha(path)
           for folder in (root / "osia", root / "tests") for path in folder.rglob("*.py")}
changed = [name for name, value in initial["sha256"].items() if current.get(name) != value]
new = [name for name in current if name not in initial["sha256"]
       and (name.startswith("osia/") or name.startswith(("tests/test_wor293", "tests/test_wor294")))]
files = sorted(set(changed + new + ["tests/test_wor292_constraint_authority.py"]))
for name in files:
    py_compile.compile(str(root / name), doraise=True)
    importlib.import_module(name[:-3].replace("/", ".") if name.startswith("osia/") else Path(name).stem)
protected = ["osia/action_truth.py", "osia/action_policy.py", "osia/computer_use_v4.py",
             "osia/computer_use_v4_integration.py", "osia/tools/browser.py", "osia/tools/desktop_control.py",
             "osia/server/server.py", "osia/config.py", "osia/models.py", "osia/gui/main_popup.py",
             "osia/utils/key_chain.py", "osia/turn_terminality.py", "osia/chatgpt_account/provider.py",
             "osia/desktop_scene.py", "osia/desktop_surface.py", "osia/image_inputs.py",
             "osia/execution_guidance.py", "osia/vision_runtime.py"]
preserved = {name: current[name] == initial["sha256"][name] for name in protected}
assert all(preserved.values()), preserved
# Exact initial agent reconstruction proves all protected parser/strip/guard
# bodies and their pipeline order remained byte-identical in this task.
path = root / "osia/agent.py"
data = path.read_bytes()
start = data.index(b"        from osia.semantic_v2_chat import select_local_runtime, run_admitted_v2_turn")
end = data.index(b"        from osia import chat_routing as _chat_routing", start)
assert hashlib.sha256(data[:start] + data[end:]).hexdigest() == initial["sha256"]["osia/agent.py"]
payload = {"changed_initial_files": changed, "new_task_files": new,
           "compiled_and_imported": files, "protected_unchanged": preserved,
           "agent_except_six_line_cut_in_matches_initial_bytes": True,
           "source_sha256": {name: value for name, value in current.items() if name.startswith("osia/")},
           "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()}
assert payload["head"] == initial["head"]
(out / "verification.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
print(json.dumps({key: value for key, value in payload.items() if key != "source_sha256"}, indent=2))
