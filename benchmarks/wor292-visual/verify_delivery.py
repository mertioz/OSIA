"""Read-only source audit plus compilation/imports; no input or provider calls."""
import ast
import difflib
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent


def main():
    sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
    start = json.loads((OUT / "starting-state.json").read_text(encoding="utf-8"))
    sha = lambda data: hashlib.sha256(data).hexdigest()
    changed = [name for name, digest in start["source_files"].items()
               if not (ROOT / name).exists() or sha((ROOT / name).read_bytes()) != digest]
    expected = {"osia/production_semantic_authority_v2.py", "osia/semantic_execution_loop_v2.py",
                "osia/semantic_v2_model.py", "osia/semantic_v2_chat.py", "osia/grounded_v4_claims.py",
                "tests/test_wor293_production_authority.py"}
    assert set(changed) == expected, changed
    added = ["osia/visual_target_continuity_v2.py", "osia/semantic_v2_input.py",
             "tests/test_wor292_visual_continuation.py", "tests/test_wor292_visual_protocol.py"]
    scripts = [p.relative_to(ROOT).as_posix() for p in OUT.glob("*.py")]
    files = sorted(changed + added + scripts)
    with zipfile.ZipFile(OUT / "source-before.zip") as archive:
        before = archive.read("osia/production_semantic_authority_v2.py").decode("utf-8")
        after = (ROOT / "osia/production_semantic_authority_v2.py").read_text(encoding="utf-8")
        old_nodes = {n.name: ast.get_source_segment(before, n) for n in ast.parse(before).body
                     if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        new_nodes = {n.name: ast.get_source_segment(after, n) for n in ast.parse(after).body
                     if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        binding = [n for n in old_nodes if n != "ProductionSemanticAuthorityV2"]
        assert all(old_nodes[n] == new_nodes[n] for n in binding)
        for name in changed:
            old = archive.read(name).decode("utf-8")
            new = (ROOT / name).read_text(encoding="utf-8")
            diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                            fromfile=name + " at task start", tofile=name + " delivery"))
            (OUT / (Path(name).stem + "-task.diff")).write_text(diff, encoding="utf-8")
    compile_run = subprocess.run([sys.executable, "-m", "py_compile", *files], cwd=ROOT,
                                 capture_output=True, text=True, check=True)
    imports = []
    for name in files:
        if name.startswith("osia/"):
            importlib.import_module(name[:-3].replace("/", "."))
        else:
            module_name = "delivery_" + Path(name).stem
            spec = importlib.util.spec_from_file_location(module_name, ROOT / name)
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)
        imports.append(name)
    from osia.tool_attempts import ToolAttemptStore
    store = ToolAttemptStore()
    new_attempts = []
    for path in store.attempts_dir.glob("*.json"):
        item = json.loads(path.read_text(encoding="utf-8"))
        if float(item.get("created_at") or 0) >= start["at"]:
            new_attempts.append({"ref": path.stem, "dispatch_state": item.get("dispatch_state")})
    report = {"head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "starting_source_files": len(start["source_files"]), "changed_initial_files": changed,
              "unchanged_initial_files": len(start["source_files"]) - len(changed), "added_code_files": added,
              "evidence_scripts": scripts, "application_binding_functions_exactly_preserved": binding,
              "py_compile_passed": compile_run.returncode == 0, "imported_files": imports,
              "delivery_file_hashes": {n: sha((ROOT / n).read_bytes()) for n in files},
              "default_store_new_attempts_since_task_start": new_attempts,
              "physical_input": 0, "runtime_restart": False}
    (OUT / "delivery-verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "delivery_file_hashes"}, indent=2))


if __name__ == "__main__":
    main()
