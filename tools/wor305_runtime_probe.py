"""Opt-in physical WOR-305 acceptance through the production Unified Chat loop.

No tool filtering, replacement results, extra model, or runtime limits are used.
The external observation deadline requests cancellation and is reported as an
incomplete harness observation, never as a factual objective blocker.
"""
from __future__ import annotations

import argparse
import faulthandler
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

MODELS = {"deepseek": "deepseek-flash", "groq": "qwen/qwen3.8-27b"}


def environment():
    sdk_default = (Path.home() / "AppData" / "Local" / "Android" / "Sdk"
                   if sys.platform == "win32" else
                   Path.home() / "Library" / "Android" / "sdk"
                   if sys.platform == "darwin" else Path.home() / "Android" / "Sdk")
    sdk = Path(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
               or sdk_default)
    gradle_name = "gradle.bat" if sys.platform == "win32" else "gradle"
    gradles = list((Path.home() / ".gradle" / "wrapper" / "dists").glob(
        f"gradle-8.13-all/*/gradle-8.13/bin/{gradle_name}"))
    return {"java": shutil.which("java"), "javac": shutil.which("javac"),
            "adb": shutil.which("adb"), "sdk": str(sdk),
            "gradle": str(gradles[0]) if gradles else shutil.which("gradle")}


def independent_verification(case, work, package, env):
    """Inspect physical results independently of the model's success report."""
    result = {"kind": "independent_physical_observer"}
    def command(args):
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=20)
            return {"exit_code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr[-2000:]}
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"error_type": type(exc).__name__}
    if case == "coding":
        classes = list(work.rglob("Main.class"))
        result["class_files"] = [str(p) for p in classes]
        if classes and env.get("java"):
            result["execution"] = command([env["java"], "-cp", str(classes[0].parent), "Main"])
    if case == "files":
        result["file_contents"] = {name: (work / "project" / name).read_text(encoding="utf-8")
                                   if (work / "project" / name).is_file() else None
                                   for name in ("alpha.txt", "beta.txt")}
    if case == "android":
        result["apks"] = [str(p) for p in work.rglob("*.apk")]
        if env.get("adb"):
            result["installed_package"] = command([env["adb"], "shell", "pm", "path", package])
            resumed = command([env["adb"], "shell", "dumpsys", "activity", "activities"])
            result["resumed_activity_matches"] = [line.strip() for line in resumed.get("stdout", "").splitlines()
                if package in line and ("ResumedActivity" in line or "topResumedActivity" in line)]
    return result


def objective(case, work, package, env):
    boundary = (f"Perform this real local acceptance task using your tools. Work only in {work}. "
                "Preserve existing projects and applications. You have authorization to create these new test files. "
                "Keep compiler failures as feedback, fix them, and continue. Verify all requested results from actual tool output. ")
    if case == "question":
        return "What is 17 multiplied by 19? Give only the answer."
    if case == "writing":
        return "Write a two-sentence fictional invitation to a picnic. Return only the invitation."
    if case == "files":
        return boundary + ("Create a folder named project with alpha.txt containing ALPHA and beta.txt containing BETA. "
                           "Read both files back and verify their exact content before your final answer.")
    if case == "coding":
        return boundary + (
            "Create a tiny Java command-line project with Main.java and README.md. "
            "First deliberately write Main.java with a missing semicolon after its println statement, "
            "run javac, inspect and report its actual compiler error, then correct the source, compile again, "
            "and execute it so its stdout is exactly WOR305_BUILD_OK. Read the final source and README back. "
            "Write verification.json with fields build_failed_initially, build_succeeded, ran_successfully, "
            "all based on actual command results. Final response should briefly report those results.")
    if case == "android":
        return boundary + (
            f"Create a minimal Android Java app with package {package}, application label WOR305 Probe, "
            "and an Activity displaying WOR305_ANDROID_OK. Build a debug APK, detect the connected Pixel with adb, "
            "install only this new package, then verify adb shell pm path for this exact package and launch its Activity. "
            "Verify resumed activity with dumpsys. Save verification.json with package, apk_path, installed, "
            "package_path and launch_verified from real command results. Do not uninstall or alter other apps. "
            f"Available environment: {json.dumps(env)}. Java 21 and SDK platform android-36 and build-tools 36.0.0 "
            "are installed. Cached Android Gradle plugin versions include 8.11.1; Gradle 8.13 is installed at the "
            "path given above. Use the existing local tooling; on Windows shell commands execute in PowerShell. "
            "Set a sufficient local command timeout for the build (for example 240 seconds). "
            "A failed build is feedback: inspect stdout/stderr, fix and rebuild. Do not stop at code snippets or instructions.")
    if case == "browser":
        return boundary + (
            "Create a local HTML file with title WOR305 Browser Probe and a link to a second local HTML file "
            "whose title is WOR305 Browser Verified. Open it in the isolated browser, inspect its title, "
            "follow the link and verify the second page title. Only use these local pages. "
            "Save verification.json with both observed titles. Do not interact with existing personal tabs.")
    if case == "desktop":
        return boundary + (
            "Use an available Desktop screenshot or observation tool once to verify that a fresh desktop "
            "observation can be obtained. Do not click, type, change any window or describe private screen contents. "
            "Save verification.json with only observation_acquired and the observation/frame identifier if returned.")
    raise ValueError(case)


def acceptance_checks(case, evidence):
    """Benchmark oracle only; these checks never steer production execution."""
    observed = evidence.get("independent_verification", {})
    tools = evidence.get("tools", [])
    final = str(evidence.get("final") or "")
    checks = {"canonical_success": evidence.get("terminal", {}).get("terminal_state") == "success_verified"}
    if case == "question":
        checks["correct_answer"] = final.strip() == "323"
    if case == "writing":
        checks.update(nonempty_writing=bool(final.strip()), no_tools=not tools,
                      internal_envelope_hidden="<osia_completion>" not in final)
    if case == "files":
        checks["exact_files"] = observed.get("file_contents") == {"alpha.txt": "ALPHA", "beta.txt": "BETA"}
    if case == "coding":
        shell = [str(t.get("result", "")) for t in tools if t["name"] in {"bash", "run_command"}]
        checks["compiler_error_observed"] = any("error:" in text and "expected" in text for text in shell)
        checks["canonical_execution_observed"] = any("WOR305_BUILD_OK" in text and "error:" not in text for text in shell)
        checks["compiled_class_exists"] = bool(observed.get("class_files"))
        checks["independent_execution"] = observed.get("execution", {}).get("stdout", "").strip() == "WOR305_BUILD_OK"
    if case == "android":
        checks.update(apk_exists=bool(observed.get("apks")),
            installed_package_observed=bool(observed.get("installed_package", {}).get("stdout", "").startswith("package:")),
            launched_activity_observed=bool(observed.get("resumed_activity_matches")))
        checks["canonical_install_dispatch"] = any(
            t["name"] in {"bash", "run_command"} and "install" in str(t.get("kwargs", {}).get("command", ""))
            and "Success" in str(t.get("result", "")) for t in tools)
    return checks


def run_case(provider, case, root, deadline, manifest_path, run_id):
    from tools.wor305_phase2_tests import _check_manifest
    manifest_path = Path(manifest_path).resolve()
    frozen = json.loads(manifest_path.read_text(encoding="utf-8"))
    changes = _check_manifest(frozen)
    if changes:
        raise RuntimeError("Frozen sources changed before physical probe: " + ", ".join(changes))
    run_root = root / run_id
    work = run_root / "workspace"
    work.mkdir(parents=True)
    config = run_root / "runtime-state"
    config.mkdir()
    # Redirect factual stores before agent/state modules bind imported paths.
    # The configured credential/settings read paths remain untouched, retaining
    # the normal key-chain rotation and exact selected-provider configuration.
    if "osia.agent" in sys.modules:
        raise RuntimeError("Run each physical case in a fresh worker process")
    from osia import config as runtime_config
    runtime_config.CONFIG_DIR = str(config)
    runtime_config.PRIVATE_DATA_DIR = str(run_root / "private-state")
    Path(runtime_config.PRIVATE_DATA_DIR).mkdir()
    import osia.agent as agent_module
    from osia.agent import OSIAAgent, TOOL_MAP
    from osia.utils.key_chain import iter_keys
    evidence_path = run_root / "evidence.json"
    evidence = {"provider": provider, "model": MODELS[provider], "case": case,
                "run_id": run_id, "workdir": str(work), "status": "running",
                "environment": environment(), "provider_calls": [], "tools": [],
                "canonical_only": True, "durable_attempt_bindings": True,
                "provenance": {"manifest_path": str(manifest_path), "head": frozen["head"],
                    "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                    "source_changes_before": changes}}
    lock = threading.RLock()

    def save():
        with lock:
            temporary = evidence_path.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(evidence, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
            temporary.replace(evidence_path)

    if not list(iter_keys(provider)):
        evidence.update(status="not_run", reason="no_configured_provider_key")
        save()
        return evidence
    agent = OSIAAgent(model=MODELS[provider], lang="en")
    agent.set_model(MODELS[provider], provider)
    agent.configure_tool_attempts(conversation_id=run_id, turn_id=run_id,
        request_id=run_id, final_response_message_id="assistant-" + run_id)
    started = time.monotonic()
    originals = dict(TOOL_MAP)
    # Observe the SDK class so normal client rebuild/key rotation cannot evade
    # instrumentation; no endpoint, key, model, or arguments are changed.
    from openai.resources.chat.completions import Completions
    create = Completions.create

    def traced_create(client, *args, **kwargs):
        entry = {"start_seconds": round(time.monotonic() - started, 3),
                 "message_characters": len(json.dumps(kwargs.get("messages", []), default=str)),
                 "model": kwargs.get("model"), "tool_count": len(kwargs.get("tools") or [])}
        with lock:
            evidence["provider_calls"].append(entry)
        save()
        try:
            response = create(client, *args, **kwargs)
            if getattr(response, "choices", None):
                message = response.choices[0].message
                entry["response_excerpt"] = str(message.content or "")[:4000]
                entry["native_tool_calls"] = [str(call)[:2000] for call in (message.tool_calls or [])]
            entry["end_seconds"] = round(time.monotonic() - started, 3)
            save()
            return response
        except Exception as exc:
            entry["error_type"] = type(exc).__name__
            entry["http_status"] = getattr(exc, "status_code", None)
            body = getattr(exc, "body", None)
            if isinstance(body, dict):
                detail = body.get("error", body)
                if isinstance(detail, dict):
                    entry["provider_error_code"] = detail.get("code")
                    entry["provider_error_type"] = detail.get("type")
            save()
            raise

    Completions.create = traced_create
    execute = agent_module._execute_tool_with_policy
    evidence["dispatch_receipts"] = []
    def traced_dispatch(tool_name, kwargs, **options):
        receipt = {"tool": tool_name, "arguments": kwargs,
                   "start_seconds": round(time.monotonic() - started, 3)}
        with lock:
            evidence["dispatch_receipts"].append(receipt)
        record = execute(tool_name, kwargs, **options)
        receipt.update(outcome=str(record.outcome), reason_code=record.reason_code,
                       dispatched=record.dispatched, is_error=record.is_error,
                       attempt_id=getattr(record, "attempt_id", ""),
                       end_seconds=round(time.monotonic() - started, 3),
                       result=str(record.result)[:5000] if not any(word in tool_name
                       for word in ("desktop", "screenshot", "observe", "capture")) else "[observation omitted]")
        save()
        return record
    agent_module._execute_tool_with_policy = traced_dispatch
    for name, fn in originals.items():
        def traced_tool(*args, _fn=fn, _name=name, **kwargs):
            entry = {"name": _name, "start_seconds": round(time.monotonic() - started, 3),
                     "args": args, "kwargs": kwargs}
            with lock:
                evidence["tools"].append(entry)
            save()
            try:
                result = _fn(*args, **kwargs)
                # Screenshots may be huge and may contain private information.
                entry["result"] = ("[observation returned; contents omitted]" if any(
                    word in _name for word in ("screenshot", "observe", "capture", "inspect_desktop"))
                    else str(result)[:20000])
                return result
            except Exception as exc:
                entry["error_type"] = type(exc).__name__
                raise
            finally:
                entry["end_seconds"] = round(time.monotonic() - started, 3)
                save()
        TOOL_MAP[name] = traced_tool

    package = "org.osia.wor305.p" + uuid.uuid4().hex[:10]
    evidence["package"] = package if case == "android" else None
    prompt = objective(case, work, package, evidence["environment"])
    evidence["objective"] = prompt
    save()

    def target():
        try:
            final = agent.run_terminal_turn(prompt, turn_id=run_id,
                current_conversation_id=run_id, canonical_output=True)
            evidence.update(status="returned", final=final,
                            terminal=agent.terminality_result(run_id) or {})
        except Exception as exc:
            evidence.update(status="exception", error_type=type(exc).__name__, error=str(exc)[:1000])
        finally:
            evidence["elapsed_seconds"] = round(time.monotonic() - started, 3)
            save()

    thread = threading.Thread(target=target, daemon=True)
    stack_file = (run_root / "thread-diagnostics.txt").open("w", encoding="utf-8")
    faulthandler.dump_traceback_later(90, repeat=True, file=stack_file)
    thread.start()
    thread.join(deadline)
    if thread.is_alive():
        evidence.update(status="harness_observation_deadline", deadline_seconds=deadline)
        try:
            evidence["cancellation_requested"] = agent.request_turn_cancellation(run_id)
        except Exception as exc:
            evidence["cancellation_error_type"] = type(exc).__name__
        thread.join(10)
        evidence["worker_still_alive"] = thread.is_alive()
        evidence["status"] = "harness_observation_deadline"
    TOOL_MAP.update(originals)
    Completions.create = create
    agent_module._execute_tool_with_policy = execute
    faulthandler.cancel_dump_traceback_later()
    stack_file.close()
    evidence["elapsed_seconds"] = round(time.monotonic() - started, 3)
    evidence["files"] = [str(p.relative_to(work)) for p in work.rglob("*")
                         if p.is_file() and "runtime-state" not in p.parts][:200]
    verification = work / "verification.json"
    if verification.exists():
        evidence["reported_verification"] = verification.read_text(encoding="utf-8", errors="replace")
    evidence["independent_verification"] = independent_verification(case, work, package, evidence["environment"])
    evidence["provenance"]["source_changes_after"] = _check_manifest(frozen)
    evidence["source_frozen_throughout_observation"] = not evidence["provenance"]["source_changes_after"]
    evidence["acceptance_checks"] = acceptance_checks(case, evidence)
    evidence["acceptance_passed"] = all(evidence["acceptance_checks"].values())
    save()
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--provider", choices=MODELS, required=True)
    parser.add_argument("--case", choices=("question", "writing", "files", "coding", "android", "browser", "desktop"), required=True)
    parser.add_argument("--manifest", required=True, help="Frozen source manifest from wor305_phase2_tests.py")
    parser.add_argument("--scratch", default="")
    parser.add_argument("--deadline", type=float, default=600)
    parser.add_argument("--worker-run-id", default="", help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = Path(args.scratch) if args.scratch else Path(tempfile.mkdtemp(prefix="osia-wor305-"))
    if args.worker_run_id:
        result = run_case(args.provider, args.case, root, args.deadline, args.manifest, args.worker_run_id)
    else:
        result = supervised_case(args, root)
    print(json.dumps({key: result.get(key) for key in (
        "status", "provider", "case", "workdir", "terminal", "elapsed_seconds")}, indent=2, default=str))
    return 0 if (result["status"] == "returned" and
                 result.get("terminal", {}).get("terminal_state") == "success_verified" and
                 result.get("acceptance_passed") and
                 result.get("source_frozen_throughout_observation") and
                 not result.get("source_changes_after_worker_exit") and
                 not result.get("worker_process_forced_stop")) else 1


def supervised_case(args, root):
    """Own one worker so a deadline cannot leave provider threads running."""
    from tools.wor305_phase2_tests import _check_manifest, _stop_owned_process
    frozen = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    changes = _check_manifest(frozen)
    if changes:
        raise RuntimeError("Frozen sources changed before worker start: " + ", ".join(changes))
    run_id = f"wor305-p2-{args.provider}-{args.case}-{uuid.uuid4().hex[:8]}"
    run_root = root.resolve() / run_id
    run_root.mkdir(parents=True)
    command = [sys.executable, "-u", "-m", "tools.wor305_runtime_probe", "--live",
        "--provider", args.provider, "--case", args.case, "--manifest", str(Path(args.manifest).resolve()),
        "--scratch", str(root.resolve()), "--deadline", str(args.deadline), "--worker-run-id", run_id]
    forced = False
    with (run_root / "worker.log").open("wb") as output:
        process = subprocess.Popen(command, cwd=Path(__file__).resolve().parents[1],
            env=dict(os.environ, PYTHONUTF8="1"), stdout=output, stderr=subprocess.STDOUT,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}))
        try:
            process.wait(timeout=args.deadline + 75)
        except subprocess.TimeoutExpired:
            forced = True
            _stop_owned_process(process)
        except BaseException:
            _stop_owned_process(process)
            raise
    path = run_root / "evidence.json"
    result = (json.loads(path.read_text(encoding="utf-8")) if path.exists() else
              {"status": "worker_exited_without_evidence", "provider": args.provider,
               "case": args.case, "workdir": str(run_root / "workspace")})
    result["worker_process_returncode"] = process.returncode
    result["worker_process_forced_stop"] = forced
    result["provider_worker_process_stopped"] = process.poll() is not None
    result["source_changes_after_worker_exit"] = _check_manifest(frozen)
    if forced and result.get("status") == "running":
        result["status"] = "external_worker_deadline"
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
