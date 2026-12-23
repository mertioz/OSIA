"""Read-only runtime evidence recovery; writes only this benchmark directory."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")


def main():
    if (OUT / "starting-state.json").exists():
        raise SystemExit("Evidence already frozen; refusing overwrite")
    hashes = {}
    for directory in ("osia", "tests"):
        for path in sorted((ROOT / directory).rglob("*.py")):
            relative = path.relative_to(ROOT)
            hashes[relative.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
            destination = OUT / "source-before" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
    records = []
    for path in sorted((ROOT / "config/semantic_v2_diagnostics").glob("*.json")):
        diagnostic = json.loads(path.read_text(encoding="utf-8"))
        b = diagnostic["binding"]
        shutil.copy2(path, OUT / ("raw-" + path.name))
        convpath = Path.home() / ".osia/conversations" / (b["conversation_id"] + ".json")
        conv = json.loads(convpath.read_text(encoding="utf-8")) if convpath.exists() else {}
        messages = [m for m in conv.get("messages", []) if m.get("_turn_id") == b["turn_id"]]
        save(OUT / "turns" / (b["turn_id"] + "-messages.json"), messages)
        user = next((m for m in messages if m.get("role") == "user"), {})
        attempts = []
        for attempt_path in (ROOT / "config/tool_attempts/attempts").glob("*.json"):
            attempt = json.loads(attempt_path.read_text(encoding="utf-8"))
            if attempt.get("turn_id") == b["turn_id"]:
                attempts.append(attempt)
        terminals = []
        for terminal_path in (ROOT / "config/turn_terminality").glob("*.json"):
            raw = terminal_path.read_text(encoding="utf-8")
            if b["turn_id"] in raw:
                terminals.append(json.loads(raw))
        save(OUT / "turns" / (b["turn_id"] + "-attempts.json"), attempts)
        save(OUT / "turns" / (b["turn_id"] + "-terminality.json"), terminals)
        records.append({**b, "accepted_text": user.get("content", "UNKNOWN"),
                        "local_owner": {k: v for k, v in user.items() if k.startswith("_execution_owner")},
                        "runtime": diagnostic["execution_runtime"], "reason": diagnostic.get("reason"),
                        "terminal_timestamp": diagnostic["terminal"]["execution_trace"]["events"][-1]["timestamp"],
                        "attempt_count": len(attempts), "diagnostic": "raw-" + path.name,
                        "contract_proposal": "NOT_REACHED (ordered source); raw data unavailable",
                        "window_at_failure": "UNKNOWN (not persisted)",
                        "model_calls": "NOT_REACHED (ordered source)",
                        "v1_fallback_count": diagnostic["v1_fallback_count"], "v3_usage": diagnostic["v3_usage"]})
    records.sort(key=lambda item: item["terminal_timestamp"])
    save(OUT / "physical-turns.json", records)
    diff = subprocess.check_output(["git", "diff", "--binary", "HEAD"], cwd=ROOT)
    (OUT / "starting-diff.patch").write_bytes(diff)
    save(OUT / "starting-state.json", {"captured_at": time.time(), "source_files": hashes,
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "git_status": subprocess.check_output(["git", "status", "--porcelain=v1"], cwd=ROOT, text=True),
        "dirty_diff_sha256": hashlib.sha256(diff).hexdigest()})
    print(json.dumps(records, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
