"""Compile/import and compare this pass with its exact starting source."""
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
    initial = json.loads((OUT / "starting-state.json").read_text(encoding="utf-8"))
    sha = lambda data: hashlib.sha256(data).hexdigest()
    changed = [name for name, digest in initial["source_files"].items() if sha((ROOT/name).read_bytes()) != digest]
    allowed = {
        "osia/production_semantic_authority_v2.py", "osia/semantic_execution_loop_v2.py", "osia/semantic_v2_model.py",
        "osia/visual_entailment_v2.py", "osia/semantic_completion_v2.py", "osia/goal_contract_v2_repair.py",
        "tests/test_wor292_constraint_authority.py",
        "osia/wor292_semantic_loop_probe.py",
        "tests/test_wor295_semantic_completion.py", "tests/test_wor292_visual_continuation.py", "tests/test_wor293_production_authority.py"}
    assert set(changed) <= allowed, set(changed)-allowed
    added = ["osia/evidence_acquisition_v2.py", "tests/test_wor296_safe_reachability.py"]
    files = sorted(changed + added + [p.relative_to(ROOT).as_posix() for p in OUT.glob("*.py")])
    preserved_binding = []
    with zipfile.ZipFile(OUT / "source-before.zip") as archive:
        for name in changed:
            old = archive.read(name).decode("utf-8")
            new = (ROOT/name).read_text(encoding="utf-8")
            (OUT/(Path(name).stem+"-task.diff")).write_text("".join(difflib.unified_diff(
                old.splitlines(True), new.splitlines(True), fromfile=name+" task start", tofile=name+" delivery")), encoding="utf-8")
            if name == "osia/production_semantic_authority_v2.py":
                old_nodes = {n.name: ast.get_source_segment(old, n) for n in ast.parse(old).body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
                new_nodes = {n.name: ast.get_source_segment(new, n) for n in ast.parse(new).body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
                preserved_binding = [n for n in old_nodes if n not in {"ProductionSemanticAuthorityV2", "observe_native_frame"}]
                assert all(old_nodes[n] == new_nodes[n] for n in preserved_binding)
    subprocess.run([sys.executable, "-m", "py_compile", *files], cwd=ROOT, check=True)
    for name in files:
        if name.startswith("osia/"):
            importlib.import_module(name[:-3].replace("/", "."))
        else:
            module_name = "delivery_"+Path(name).stem
            spec = importlib.util.spec_from_file_location(module_name, ROOT/name)
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)
    diff = subprocess.check_output(["git", "diff", "--binary", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL)
    assert sha(diff) == initial["diff_sha256"], "tracked dirty diff changed"
    from osia.tool_attempts import ToolAttemptStore
    store = ToolAttemptStore()
    attempts = []
    for path in store.attempts_dir.glob("*.json"):
        value = json.loads(path.read_text(encoding="utf-8"))
        if float(value.get("created_at") or 0) >= initial["at"]:
            attempts.append({"ref": path.stem, "turn_id": value.get("turn_id"), "status": value.get("status")})
    report = {"changed_initial_files": changed, "unchanged_initial_count": len(initial["source_files"])-len(changed),
        "added_modules_and_tests": added, "compiled_and_imported": files, "py_compile_passed": True, "imports_passed": True,
        "application_binding_exactly_preserved": preserved_binding, "tracked_dirty_diff_preserved": True,
        "delivery_hashes": {name: sha((ROOT/name).read_bytes()) for name in files},
        "new_default_store_attempts_since_start": attempts, "physical_input": 0}
    (OUT/"delivery-verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "delivery_hashes"}, indent=2))


if __name__ == "__main__":
    main()
