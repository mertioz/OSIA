"""Read-only historical snapshots; generated evidence stays in this new bench."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARCHIVES = ("wor295-prospective", "wor295-route-resumption", "wor295-reference-v2")


def snapshot():
    paths = set((ROOT / "osia").rglob("*.py"))
    paths.update((ROOT / "tests").rglob("*.py"))
    for name in ARCHIVES:
        paths.update(p for p in (ROOT / "benchmarks" / name).rglob("*")
                     if p.is_file() and "__pycache__" not in p.parts
                     and ".pytest_cache" not in p.parts)
    for name in ("AGENTS.md", "requirements.txt", "config/settings.json"):
        path = ROOT / name
        if path.is_file():
            paths.add(path)
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(paths)}


def verify(baseline):
    current = snapshot()
    return {"unchanged": current == baseline,
            "file_count": len(baseline),
            "changed_or_missing": sorted(k for k, v in baseline.items() if current.get(k) != v),
            "added": sorted(set(current) - set(baseline))}


def write_new(path, value):
    with Path(path).open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=True, indent=2, sort_keys=True)
        handle.write("\n")


def archive_development(*, before_selection=False):
    """Preserve development source states before repair or novelty selection."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location("_v3_development_archive", HERE / "fixtures.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    names = ("fixtures.py", "test_fixtures.py", "RUBRIC.md", "PROTOCOL.md", "source-review.json")
    result = {"stage": "source-blocked development, never blind calibration",
              "cases": module.evaluation_cases(), "controls": module.calibration_records(),
              "witness_manifest": module.witness_manifest(),
              "source_files": {name: (HERE / name).read_text(encoding="utf-8") for name in names},
              "byte_hashes": {name: hashlib.sha256((HERE / name).read_bytes()).hexdigest() for name in names}}
    name = "development-before-selection.json" if before_selection else "development-initial.json"
    write_new(HERE / name, result)
    return {"archived_controls": len(result["controls"]), "archived_sources": list(names)}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("baseline", "verify", "archive-development", "archive-selection"))
    args = parser.parse_args()
    path = HERE / "historical-baseline.json"
    if args.action == "archive-selection":
        print(json.dumps(archive_development(before_selection=True)))
    elif args.action == "archive-development":
        print(json.dumps(archive_development()))
    elif args.action == "baseline":
        result = snapshot()
        write_new(path, result)
        print(json.dumps({"historical_files_frozen": len(result)}))
    else:
        result = verify(json.loads(path.read_text(encoding="utf-8")))
        print(json.dumps(result))
        raise SystemExit(0 if result["unchanged"] else 1)
