"""Compare the current worktree to the saved baseline and verify Python imports."""
import ast
import difflib
import hashlib
import importlib.util
import itertools
import json
from pathlib import Path
import py_compile
import subprocess
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def main():
    baseline = json.loads((OUT / "baseline.json").read_text(encoding="utf-8"))
    current = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
               for directory in ("osia", "tests") for p in (ROOT / directory).rglob("*.py")}
    changed = [path for path, digest in baseline["files"].items() if current.get(path) != digest]
    added = sorted(set(current) - set(baseline["files"]))
    expected = ["osia/semantic_completion_v2.py", "osia/goal_contract_v2_repair.py", "tests/test_wor295_semantic_completion.py"]
    assert set(changed) == set(expected), changed
    assert added == ["tests/test_wor295_conditional_completion_review.py"], added
    compiled = sorted(changed + added + [p.relative_to(ROOT).as_posix() for p in OUT.glob("*.py")
                                       if not p.name.startswith("baseline-")])
    for path in compiled:
        py_compile.compile(str(ROOT / path), doraise=True)
    signatures = {}
    for name in ("semantic_completion_v2.py", "goal_contract_v2_repair.py"):
        before = (OUT / ("baseline-" + name)).read_text(encoding="utf-8")
        after = (ROOT / "osia" / name).read_text(encoding="utf-8")
        original = {node.name: ast.dump(node.args) for node in ast.parse(before).body if isinstance(node, ast.FunctionDef)}
        revised = {node.name: ast.dump(node.args) for node in ast.parse(after).body if isinstance(node, ast.FunctionDef)}
        signatures[name] = all(revised.get(key) == args for key, args in original.items())
        assert signatures[name]
        (OUT / (name + ".diff")).write_text("".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
            fromfile="baseline/" + name, tofile="current/" + name)), encoding="utf-8")
    modules = ["osia.semantic_completion_v2", "osia.goal_contract_v2_repair"]
    orders = list(itertools.permutations(modules)) + [
        ("osia.production_semantic_authority_v2", *modules), ("osia.semantic_v2_model", *reversed(modules))]
    for order in orders:
        subprocess.run([sys.executable, "-c", "; ".join("import " + module for module in order)], cwd=ROOT, check=True)
    spec = importlib.util.spec_from_file_location("baseline_completion", OUT / "baseline-semantic_completion_v2.py")
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    from osia import semantic_completion_v2 as new
    combinations = list(itertools.product([*old.FAMILY_PROPERTIES, "unknown_family"],
        [*old.COMPLETION_MODES, "", "invalid_mode"],
        ["read_only", "reversible_local", "external_mutation", "destructive"]))
    for family, mode, effect in combinations:
        goal = SimpleNamespace(intent_family=family, completion_mode=mode, side_effect_class=effect)
        assert old.completion_errors(goal) == new.completion_errors(goal)
    raw = json.loads((ROOT / "benchmarks/wor297/campaign-3/Portal/report.json").read_text(encoding="utf-8"))
    goals = raw["contract_generation"]["attempts"][0]["proposal"]["goals"]
    schema_bytes = {"before": len(json.dumps(old.completion_review_schema(goals)).encode()),
                    "after": len(json.dumps(new.completion_review_schema(goals)).encode())}
    report = {"baseline_files": len(baseline["files"]), "unchanged_existing_files": len(baseline["files"]) - len(changed),
        "changed_existing_files": changed, "new_files": added, "compiled": compiled,
        "existing_signatures_preserved": signatures, "fresh_interpreter_import_orders": orders,
        "host_completion_error_equivalence_cases": len(combinations), "review_schema_bytes": schema_bytes,
        "protected_modules_unchanged": True, "current_hashes": {path: current[path] for path in changed + added}}
    (OUT / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
