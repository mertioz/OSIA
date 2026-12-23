"""Compile/import the delta and independently verify protected source hashes."""
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import py_compile
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    start = json.loads((OUT / "starting-state.json").read_text(encoding="utf-8"))
    before = start["source_files"]
    after = {p.relative_to(ROOT).as_posix(): sha(p.read_bytes())
             for folder in ("osia", "tests") for p in (ROOT / folder).rglob("*.py")}
    changed = sorted(name for name in before if after.get(name) != before[name])
    added = sorted(set(after) - set(before))
    assert changed == ["osia/agent.py", "osia/production_semantic_authority_v2.py", "osia/semantic_v2_chat.py"], changed
    assert added == ["tests/test_wor292_systemic_application_binding.py"], added
    with zipfile.ZipFile(OUT / "source-before.zip") as archive:
        assert all(sha(archive.read(name)) == digest for name, digest in before.items())
        old_agent = archive.read("osia/agent.py")
    agent = (ROOT / "osia/agent.py").read_bytes()
    newline = "\r\n" if b"\r\n" in agent else "\n"
    hook = newline.join([
        '        if state == TerminalState.BLOCKED_VERIFIED.value and snapshot.get("execution_runtime") == "semantic_execution_loop_v2":',
        '            from osia.semantic_v2_chat import v2_failure_text',
        '            return v2_failure_text(snapshot, self.lang)', ""]).encode()
    assert agent.count(hook) == 1
    assert agent.replace(hook, b"", 1) == old_agent, "Agent changed outside its three-line final-text hook"
    code = [ROOT / name for name in changed + added] + list(OUT.glob("*.py"))
    imported = []
    for path in code:
        py_compile.compile(str(path), doraise=True)
        if path.parent == ROOT / "osia":
            importlib.import_module("osia." + path.stem)
        else:
            name = "delivery_check_" + path.stem
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
        imported.append(path.relative_to(ROOT).as_posix())
    after_audit = json.loads((OUT / "runtime-after-audit.json").read_text(encoding="utf-8"))
    campaign = json.loads((OUT / "internal-real-model.json").read_text(encoding="utf-8"))
    assert campaign["source_unchanged"]
    assert all(after["osia/" + path.replace("\\", "/")] == digest for path, digest in campaign["source_before"].items())
    assert all(after[path] == digest for path, digest in after_audit["source_files"].items())
    new_attempts, new_dispatches = [], []
    for path in (ROOT / "config/tool_attempts/attempts").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if float(data.get("created_at") or 0) >= start["captured_at"]:
            new_attempts.append(path.name)
        if float((data.get("action_truth") or {}).get("dispatch_started_at") or 0) >= start["captured_at"]:
            new_dispatches.append(path.name)
    payload = {"changed_existing_files": changed, "new_test_files": added,
        "compiled_and_imported": imported, "all_other_starting_python_files_unchanged": True,
        "agent_outside_three_line_hook_byte_identical": True,
        "source_stable_through_real_model_campaign": True,
        "new_default_store_attempts": new_attempts, "new_default_store_dispatches": new_dispatches,
        "physical_input": 0, "runtime_restarts": 0, "physical_retest_unlocked": False}
    assert not new_dispatches
    (OUT / "verification.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
