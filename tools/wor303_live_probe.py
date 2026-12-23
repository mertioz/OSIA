"""WOR-303 live validation through the real Unified Chat runtime.

Runs one multi-step local file objective and one follow-up conversational turn
per configured provider (Groq + DeepSeek V4.1 Flash).  Only safe, reversible
local tools are exercised; physical desktop/browser action tools are refused
by the harness.  Requires ``--live`` and configured provider keys.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
import threading
from pathlib import Path

from osia.agent import OSIAAgent, TOOL_MAP
from osia.utils.key_chain import iter_keys

CASES = (
    ("groq", "qwen/qwen3.8-27b"),
    ("deepseek", "deepseek-flash"),
)

_PHYSICAL_TOOL_RE = re.compile(
    r"desktop|computer_use|mouse|keyboard|press_keys|activate_|screenshot",
    re.IGNORECASE,
)
_TRACKED_TOOLS = ("create_directory", "write_file", "list_files", "read_file")


def _task(workdir: Path) -> str:
    return (
        f"Create the subfolder projet303 in {workdir}. "
        "Write two files named alpha.txt and beta.txt inside projet303."
    )


def _run_case(provider: str, model: str, scratch: Path) -> dict:
    if not list(iter_keys(provider)):
        return {
            "provider": provider, "model": model, "status": "NOT_RUN",
            "reason": "no_configured_key",
        }
    # Isolate this run's durable Chat state from the user's configuration.
    import osia.turn_terminality as _turn_terminality
    import osia.tool_attempts as _tool_attempts
    run_root = Path(scratch) / provider / "config"
    run_root.mkdir(parents=True, exist_ok=True)
    _turn_terminality.CONFIG_DIR = str(run_root)
    _tool_attempts.CONFIG_DIR = str(run_root)
    _tool_attempts._DEFAULT_STORE = None
    _tool_attempts._DEFAULT_COORDINATOR = None
    workdir = Path(scratch) / provider / "workspace"
    workdir.mkdir(parents=True, exist_ok=True)
    project = workdir / "projet303"
    agent = OSIAAgent(model=model, lang="fr")
    agent.set_model(model, provider)

    provider_calls = {"n": 0}
    create_call = agent.client.chat.completions.create

    def counting_create(**kwargs):
        provider_calls["n"] += 1
        return create_call(**kwargs)

    agent.client.chat.completions.create = counting_create

    tool_dispatches: list[str] = []
    originals = {}
    for name in list(TOOL_MAP):
        if _PHYSICAL_TOOL_RE.search(name):
            originals[name] = TOOL_MAP[name]
            TOOL_MAP[name] = (
                lambda *args, _name=name, **kwargs:
                f"ERROR: physical action {_name} is disabled in this harness"
            )
    for name in _TRACKED_TOOLS:
        function = TOOL_MAP.get(name)
        if function is None:
            continue
        originals[name] = function

        def wrapper(*args, _fn=function, _name=name, **kwargs):
            tool_dispatches.append(_name)
            return _fn(*args, **kwargs)

        TOOL_MAP[name] = wrapper

    result: dict = {"provider": provider, "model": model}
    segment_errors: list[str] = []
    original_run = agent.run

    def catching_run(*args, **kwargs):
        try:
            return original_run(*args, **kwargs)
        except Exception as exc:  # transport/provider surface
            segment_errors.append(f"{type(exc).__name__}: {str(exc)[:240]}")
            raise

    agent.run = catching_run
    try:
        final = agent.run_terminal_turn(
            _task(workdir),
            turn_id=f"wor303-live-{provider}",
            current_conversation_id=f"wor303-live-{provider}",
            canonical_output=True,
        )
        terminal = agent.terminality_result(f"wor303-live-{provider}") or {}
        files = {
            name: (project / name).exists()
            for name in ("alpha.txt", "beta.txt")
        }
        snapshot_path = (
            run_root / "turn_terminality"
            / (hashlib.sha256(
                f"wor303-live-{provider}".encode("utf-8")
            ).hexdigest() + ".json")
        )
        snapshot = {}
        if snapshot_path.exists():
            snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        result.update({
            "status": "completed",
            "provider_calls": provider_calls["n"],
            "tool_dispatches": len(tool_dispatches),
            "tool_names": sorted(set(tool_dispatches)),
            "terminal_state": terminal.get("terminal_state", ""),
            "reason_code": terminal.get("reason_code", ""),
            "final_nonempty": bool(str(final or "").strip()),
            "final_prefix": str(final or "")[:300],
            "files_present": files,
            "snapshot_terminal_state": snapshot.get("terminal_state", ""),
            "snapshot_remaining_work": snapshot.get("remaining_work", []),
            "snapshot_structural_wait_reason": snapshot.get(
                "structural_wait_reason", ""
            ),
            "snapshot_unknown_effects": sorted(
                (snapshot.get("unknown_effects") or {}).keys()
            ),
            "snapshot_proven_postconditions": snapshot.get(
                "proven_postconditions", {}
            ),
            "no_progress_terminal_observed": (
                "NO_PROGRESS" in str(terminal.get("reason_code", ""))
                or "provider_cannot_progress" in str(
                    terminal.get("reason_code", "")
                )
            ),
        })
        follow_base = provider_calls["n"]
        follow_error = ""
        try:
            follow = agent.run_terminal_turn(
                "explique en détails ce qui vient de se passer",
                turn_id=f"wor303-follow-{provider}",
                execution_required=False,
                current_conversation_id=f"wor303-live-{provider}",
                canonical_output=True,
            )
        except Exception as exc:  # transport/provider surface
            follow = ""
            follow_error = f"{type(exc).__name__}: {str(exc)[:240]}"
        follow_terminal = agent.terminality_result(
            f"wor303-follow-{provider}"
        ) or {}
        result["follow_up"] = {
            "provider_calls": provider_calls["n"] - follow_base,
            "terminal_state": follow_terminal.get("terminal_state", ""),
            "final_nonempty": bool(str(follow or "").strip()),
            "error": follow_error,
        }
        result["segment_errors"] = segment_errors
    except Exception as exc:  # pragma: no cover - live transport surface
        result.update({
            "status": "failed",
            "error_type": type(exc).__name__,
            "error": str(exc)[:300],
        })
    finally:
        TOOL_MAP.update(originals)
    return result


def _run_with_harness_timeout(provider, model, scratch, timeout):
    box = {}

    def target():
        box["result"] = _run_case(provider, model, scratch)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        return {
            "provider": provider, "model": model,
            "status": "harness_timeout", "timeout_seconds": timeout,
        }
    return box.get("result") or {
        "provider": provider, "model": model, "status": "failed",
        "error": "no_result",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--output", default="")
    parser.add_argument("--scratch", default="")
    parser.add_argument("--providers", default="")
    parser.add_argument("--timeout", type=float, default=420.0)
    args = parser.parse_args()

    wanted = {
        item.strip().lower()
        for item in str(args.providers or "").split(",")
        if item.strip()
    }
    results = []
    scratch_dir = (
        Path(args.scratch) if args.scratch else
        Path(tempfile.mkdtemp(prefix="osia-wor303-live-"))
    )
    scratch_dir.mkdir(parents=True, exist_ok=True)
    try:
        for provider, model in CASES:
            if wanted and provider not in wanted:
                continue
            outcome = _run_with_harness_timeout(
                provider, model, scratch_dir, args.timeout,
            )
            results.append(outcome)
            print(json.dumps(outcome, ensure_ascii=False), flush=True)
    finally:
        if not args.scratch:
            import shutil
            shutil.rmtree(scratch_dir, ignore_errors=True)

    output = Path(args.output) if args.output else (
        Path(tempfile.gettempdir()) / "wor303_live_evidence.json"
    )
    output.write_text(
        json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    print(f"evidence written to {output}", flush=True)
    return 0 if all(
        item.get("status") == "completed" for item in results
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
