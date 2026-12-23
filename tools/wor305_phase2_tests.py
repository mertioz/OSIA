"""Reproducible WOR-305 test evidence; no live workflow harness is invoked.

Freeze after implementation stabilizes, then use the SAME manifest for broad,
per-file and collection runs. Timeouts remain failures/incomplete observations.
Each worker redirects configuration and HOME before importing production code.
The broad mode intentionally shares one store across the entire tests/ process;
per-file mode is a diagnostic supplement, never a replacement broad pass claim.
"""
from __future__ import annotations

import argparse
import concurrent.futures
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def _isolate():
    """Called before pytest/production imports, also in spawned Python children."""
    location = os.environ.get("WOR305_TEST_STATE")
    if not location:
        return
    root = Path(location)
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    for name in ("HOME", "USERPROFILE"):
        os.environ[name] = str(home)
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        location = root / name.lower()
        location.mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(location)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from osia import config
    config.CONFIG_DIR = str(root / "config")
    config.PRIVATE_DATA_DIR = str(home / ".osia")
    Path(config.CONFIG_DIR).mkdir(parents=True, exist_ok=True)
    Path(config.PRIVATE_DATA_DIR).mkdir(parents=True, exist_ok=True)
    for name, filename in (("API_KEYS_FILE", "api_keys.json"),
                           ("SETTINGS_FILE", "settings.json"),
                           ("MOBILE_TOKEN_FILE", "mobile_token.txt"),
                           ("OAUTH_TOKENS_FILE", "oauth_tokens.json")):
        setattr(config, name, str(Path(config.CONFIG_DIR) / filename))


def _worker(arguments):
    _isolate()
    import faulthandler
    faulthandler.enable()
    # Stack dumps diagnose a blocked test without becoming a product limit.
    faulthandler.dump_traceback_later(45, repeat=True)
    import pytest
    return pytest.main(arguments)


def _source_manifest():
    candidates = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT).decode("utf-8").split("\0")
    sources = {}
    roots = {"osia", "tests", "tools", "scripts", "benchmarks", "packaging"}
    for name in sorted(set(candidates)):
        path = ROOT / name
        if not name or not path.is_file():
            continue
        if Path(name).parts[0] not in roots and name not in {
                "requirements.txt", "AGENTS.md", "pytest.ini", "pyproject.toml", "setup.cfg"}:
            continue
        if path.suffix not in {".py", ".json", ".toml", ".ini", ".cfg", ".txt", ".md"}:
            continue
        sources[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"created_at": datetime.now(timezone.utc).isoformat(),
            "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "dirty_status": subprocess.check_output(["git", "status", "--short"], cwd=ROOT, text=True),
            "scope": "tracked/untracked source, tests, tooling, benchmark definitions; excludes generated evidence/docs",
            "files": sources}


def _check_manifest(frozen):
    current = _source_manifest()["files"]
    return [name for name in sorted(set(current) | set(frozen["files"]))
            if current.get(name) != frozen["files"].get(name)]


def _stop_owned_process(process):
    """Kill only the exact child tree launched by this observer."""
    import psutil
    try:
        owner = psutil.Process(process.pid)
        descendants = owner.children(recursive=True)
    except psutil.Error:
        descendants = []
    for child in reversed(descendants):
        try:
            child.kill()
        except psutil.Error:
            pass
    if process.poll() is None:
        process.kill()
    process.wait(timeout=15)


def _junit(path):
    counts = {key: 0 for key in ("passed", "failed", "errors", "skipped", "xfailed")}
    issues = []
    if not path.exists():
        return counts, issues
    try:
        tree = ET.parse(path)
    except ET.ParseError:
        return counts, [{"kind": "incomplete_junit"}]
    for case in tree.iter("testcase"):
        failure, error, skipped = case.find("failure"), case.find("error"), case.find("skipped")
        if failure is not None or error is not None:
            kind = "failed" if failure is not None else "errors"
            counts[kind] += 1
            issues.append({"class": case.get("classname"), "name": case.get("name"), "kind": kind})
        elif skipped is not None:
            counts["xfailed" if "xfail" in skipped.get("type", "").lower() else "skipped"] += 1
        else:
            counts["passed"] += 1
    return counts, issues


def _run(label, targets, args, out, *, import_mode=None, collect=False):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", label)
    unit = out / safe
    unit.mkdir()
    state = unit / "state"
    state.mkdir()
    if args.state_seed:
        # Replay only explicitly supplied persisted execution state. Never
        # copy credentials/settings or write back into the supplied snapshot.
        seed = Path(args.state_seed).resolve()
        for store in ("tool_attempts", "turn_terminality", "durable_transport", "provider_continuations"):
            source = seed / store
            if source.is_dir():
                shutil.copytree(source, state / "config" / store)
    bootstrap = unit / "bootstrap"
    bootstrap.mkdir()
    (bootstrap / "sitecustomize.py").write_text(
        "from tools.wor305_phase2_tests import _isolate\n_isolate()\n", encoding="utf-8")
    env = dict(os.environ, WOR305_TEST_STATE=str(state), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env["PYTHONPATH"] = os.pathsep.join([str(bootstrap), str(ROOT), env.get("PYTHONPATH", "")])
    command = [sys.executable, str(Path(__file__).resolve()), "--worker",
               "-q", "--disable-warnings", "--tb=short", "-p", "no:cacheprovider",
               "--rootdir=" + str(ROOT),
               "--junitxml=" + str(unit / "pytest.xml")]
    if collect:
        command.append("--collect-only")
    if import_mode:
        command.append("--import-mode=" + import_mode)
    command.extend("--deselect=" + node for node in args.deselect)
    command.extend(targets)
    start = time.monotonic()
    timeout = False
    with (unit / "pytest.log").open("wb") as log:
        process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}))
        try:
            process.wait(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            timeout = True
            _stop_owned_process(process)
        except BaseException:
            _stop_owned_process(process)
            raise
    counts, issues = _junit(unit / "pytest.xml")
    text = (unit / "pytest.log").read_text(encoding="utf-8", errors="replace")
    collection_errors = [line.strip() for line in text.splitlines()
                         if "import file mismatch" in line or "ModuleNotFoundError:" in line
                         or "ImportError:" in line or line.startswith("ERROR ")]
    status = ("timeout" if timeout else "passed" if process.returncode == 0
              else "no_tests" if process.returncode == 5 else "collection_error"
              if process.returncode == 2 and collection_errors else "failed")
    result = {"label": label, "targets": targets, "status": status,
              "returncode": process.returncode, "elapsed_seconds": round(time.monotonic() - start, 3),
              "counts_complete": not timeout, "counts": counts, "failing_cases": issues,
              "collection_diagnostics": collection_errors, "log": str(unit / "pytest.log"),
              "state_root": str(state), "import_mode": import_mode or "prepend"}
    (unit / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"{label}: {status} {counts}", flush=True)
    return result


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        return _worker(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "broad", "per-file", "collection"))
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--output", default="")
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--files", nargs="*", default=[])
    parser.add_argument("--rerun-report", default="", help="Rerun timed-out/failed files from this runner or phase1 report")
    parser.add_argument("--state-seed", default="", help="Copy an explicit sanitized execution-store snapshot into each worker; never credentials/settings")
    parser.add_argument("--deselect", action="append", default=[])
    args = parser.parse_args()
    manifest_path = Path(args.manifest).resolve()
    if args.mode == "freeze":
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        with manifest_path.open("x", encoding="utf-8") as target:
            json.dump(_source_manifest(), target, indent=2)
        print(manifest_path)
        return 0
    frozen = json.loads(manifest_path.read_text(encoding="utf-8"))
    changes = _check_manifest(frozen)
    if changes:
        print(json.dumps({"error": "frozen_source_changed", "files": changes}, indent=2))
        return 2
    out = Path(args.output).resolve() if args.output else Path(tempfile.mkdtemp(prefix="osia-wor305-phase2-tests-"))
    out.mkdir(parents=True, exist_ok=True)
    if (out / "summary.json").exists():
        parser.error("Output already contains a run; choose a new directory")
    tasks = []
    if args.mode == "collection":
        tasks = [("root-prepend", ["."], None, True), ("root-importlib", ["."], "importlib", True),
                 ("tests-prepend", ["tests"], None, True)]
    elif args.mode == "broad":
        tasks = [("broad-tests", args.files or ["tests"], None, False)]
    else:
        files = args.files or [str(p.relative_to(ROOT)).replace("\\", "/") for p in sorted((ROOT / "tests").glob("test_*.py"))]
        if args.rerun_report:
            prior = json.loads(Path(args.rerun_report).read_text(encoding="utf-8"))
            files = [item.get("file") or item["targets"][0] for item in prior.get("files", prior.get("runs", []))
                     if item["status"] not in {"passed", "no_tests"}]
        tasks = [(path, [path], None, False) for path in files]
    results = []
    def save(complete=False):
        statuses = {}
        for item in results:
            statuses[item["status"]] = statuses.get(item["status"], 0) + 1
        payload = {"mode": args.mode, "manifest": str(manifest_path), "complete": complete,
            "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            "expected_runs": len(tasks), "finished_runs": len(results), "status_counts": statuses,
            "external_deadline_seconds": args.timeout, "deselected": args.deselect,
            "store_isolation": "one fresh redirected store per subprocess; broad mode shares it for all tests",
            "state_seed": args.state_seed or None,
            "limitations": ["Per-file success does not replace broad shared-state success",
                "No live configuration or private store is intentionally read or mutated",
                "Timeout counts are incomplete and never count as passes"], "runs": results}
        if complete:
            payload["source_changes_during_run"] = _check_manifest(frozen)
        temporary = out / "summary.json.tmp"
        temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        temporary.replace(out / "summary.json")
    save()
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = [pool.submit(_run, label, targets, args, out, import_mode=mode, collect=collect)
                   for label, targets, mode, collect in tasks]
        for future in concurrent.futures.as_completed(futures):
            results.append(future.result())
            save()
    save(complete=True)
    return 0 if all(item["status"] == "passed" for item in results) and not _check_manifest(frozen) else 1


if __name__ == "__main__":
    raise SystemExit(main())
