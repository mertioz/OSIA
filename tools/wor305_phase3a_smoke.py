"""One small opt-in canonical provider smoke; no Java, Android or UI work."""
from pathlib import Path
import hashlib
import json
import sys
import tempfile


def main():
    from tools.wor305_phase2_tests import _check_manifest
    manifest = Path(sys.argv[1]).resolve()
    output = Path(sys.argv[2]).resolve()
    frozen = json.loads(manifest.read_text(encoding="utf-8"))
    assert not _check_manifest(frozen), "Sources differ from frozen manifest"
    root = Path(tempfile.mkdtemp(prefix="osia-phase3a-smoke-"))
    from osia import config
    config.CONFIG_DIR = str(root / "runtime")
    config.PRIVATE_DATA_DIR = str(root / "private")
    Path(config.CONFIG_DIR).mkdir()
    Path(config.PRIVATE_DATA_DIR).mkdir()
    from osia import agent as runtime
    from osia.utils.key_chain import iter_keys
    data = {"manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
            "provider": "deepseek", "model": "deepseek-flash", "workspace": str(root),
            "dispatches": [], "status": "running"}
    def save():
        output.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    if not list(iter_keys("deepseek")):
        data["status"] = "provider_unavailable"
        save()
        return
    agent = runtime.OSIAAgent(model="deepseek-flash", lang="en")
    agent.set_model("deepseek-flash", "deepseek")
    execute = runtime._execute_tool_with_policy
    def observed(tool, arguments, **options):
        row = {"tool": tool, "arguments": arguments}
        data["dispatches"].append(row)
        save()
        record = execute(tool, arguments, **options)
        row.update(dispatched=record.dispatched, attempt_id=record.tool_attempt_id,
                   outcome=record.outcome.value, result=str(record.result)[:500])
        save()
        return record
    runtime._execute_tool_with_policy = observed
    target = root / "smoke.txt"
    prompt = (f"Perform this small acceptance check only in {root}. Declare the required outcome first if needed. "
              f"Use write_file to create {target} with content A. Then issue read_file for that exact path twice "
              "as two separate tool requests. Then use write_file to replace it with B. Then use read_file "
              "once more for the same path. Every requested read must be a real tool call. "
              "Do not use shell, browser, desktop, Java or Android. Finish after this sequence with the observed results.")
    save()
    try:
        data["final"] = agent.run_terminal_turn(prompt, turn_id="phase3a-smoke", current_conversation_id="phase3a-smoke")
        rows = [r for r in data["dispatches"] if r["tool"] in {"read_file", "write_file"}]
        expected = ["write_file", "read_file", "read_file", "write_file", "read_file"]
        data["status"] = "passed" if ([r["tool"] for r in rows] == expected
            and all(r.get("dispatched") for r in rows)
            and len({r.get("attempt_id") for r in rows}) == 5
            and target.read_text(encoding="utf-8") == "B") else "incomplete"
    except Exception as exc:
        data.update(status="failed", error_type=type(exc).__name__)
    data["source_changes_after"] = _check_manifest(frozen)
    save()
    print(json.dumps({"status": data["status"], "dispatches": len(data["dispatches"])}))


if __name__ == "__main__":
    main()
