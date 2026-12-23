"""WOR-302 live validation through the real Unified Chat runtime.

Reproduces and validates the provider tool-call lifecycle on the canonical
``run_terminal_turn`` path (streaming + sentence sink, exactly as the server
drives it).  Only safe, reversible local tools are exercised; physical
desktop/browser action tools are refused by the harness.

Requires ``--live`` and a configured provider key.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from osia.agent import OSIAAgent, TOOL_MAP
from osia.utils.key_chain import iter_keys

CASES = (
    ("deepseek", "deepseek-flash"),
    ("groq", "openai/gpt-oss-120b"),
)

_PHYSICAL_TOOL_RE = None
_TRACKED_TOOLS = (
    "bash", "create_directory", "write_file", "list_files", "read_file",
)


def _task() -> str:
    return (
        "Crée un dossier WOR302_TEST sur mon Bureau, crée dedans deux petits "
        "fichiers texte alpha.txt et beta.txt avec un contenu précis "
        "(alpha.txt contient bonjour-302, beta.txt contient victoire-302), "
        "puis vérifie-les."
    )


class _RecordingStream:
    """Wrap the provider stream and record chunk-level metadata."""

    def __init__(self, stream, chunks_log: list):
        self._stream = stream
        self._log = chunks_log

    def __iter__(self):
        try:
            for chunk in self._stream:
                record = {"t": time.monotonic()}
                try:
                    choice = chunk.choices[0]
                    delta = choice.delta
                    content = getattr(delta, "content", None) or ""
                    reasoning = getattr(delta, "reasoning_content", None)
                    if reasoning is None:
                        extra = getattr(delta, "model_extra", None) or {}
                        reasoning = extra.get("reasoning_content")
                    tool_calls = getattr(delta, "tool_calls", None) or []
                    record.update({
                        "content_len": len(content),
                        "content": content,
                        "finish_reason": getattr(choice, "finish_reason", None),
                        "reasoning_len": len(reasoning or ""),
                        "tool_calls_len": len(tool_calls),
                    })
                except (IndexError, AttributeError):
                    record["error"] = "unreadable_chunk"
                self._log.append(record)
                yield chunk
        except Exception as exc:
            self._log.append({
                "t": time.monotonic(),
                "stream_error": f"{type(exc).__name__}: {str(exc)[:400]}",
            })
            raise

    def close(self):
        close = getattr(self._stream, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass


def _run_case(provider: str, model: str, scratch: Path, task: str,
              sink: dict | None = None) -> dict:
    if not list(iter_keys(provider)):
        return {
            "provider": provider, "model": model, "status": "NOT_RUN",
            "reason": "no_configured_key",
        }

    import osia.agent as agent_module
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

    agent = OSIAAgent(model=model, lang="fr")
    agent.set_model(model, provider)

    conversation_id = f"wor302-live-{provider}"
    turn_id = f"wor302-live-{provider}-{int(time.time())}"

    evidence: dict = {
        "provider": provider,
        "model": model,
        "turn_id": turn_id,
        "conversation_id": conversation_id,
        "request_kwargs": [],
        "stream_chunks": [],
        "extract_calls": [],
        "sentences": [],
        "tool_dispatches": [],
        "tool_results": [],
    }
    if sink is not None:
        sink["evidence"] = evidence
    stream_log: list = evidence["stream_chunks"]

    original_create = agent.client.chat.completions.create

    def recording_create(**kwargs):
        request_record = {
            "t": time.monotonic(),
            "keys": sorted(kwargs.keys()),
            "stream": bool(kwargs.get("stream")),
            "has_tools_param": "tools" in kwargs,
            "tool_choice": kwargs.get("tool_choice"),
            "model": kwargs.get("model"),
            "thinking": kwargs.get("thinking"),
            "reasoning_effort": kwargs.get("reasoning_effort"),
            "message_count": len(kwargs.get("messages") or []),
        }
        evidence["request_kwargs"].append(request_record)
        try:
            result = original_create(**kwargs)
        except Exception as exc:
            request_record["create_error"] = (
                f"{type(exc).__name__}: {str(exc)[:400]}"
            )
            raise
        if not kwargs.get("stream"):
            try:
                msg = result.choices[0].message
                request_record["native_tool_calls"] = len(
                    getattr(msg, "tool_calls", None) or []
                )
                request_record["content_len"] = len(
                    getattr(msg, "content", None) or ""
                )
            except Exception:
                pass
            return result
        return _RecordingStream(result, stream_log)

    agent.client.chat.completions.create = recording_create

    original_extract = agent_module._extract_tool_calls

    def recording_extract(text, message=None, provider=None):
        calls = original_extract(text, message=message, provider=provider)
        evidence["extract_calls"].append({
            "t": time.monotonic(),
            "content_len": len(text or ""),
            "has_dsml_marker": "DSML" in (text or "")
            or "\uff5c" in (text or ""),
            "has_tool_call_tag": "<tool_call>" in (text or ""),
            "calls": calls,
        })
        return calls

    agent_module._extract_tool_calls = recording_extract

    originals = {}
    physical = __import__("re").compile(
        r"desktop|computer_use|mouse|keyboard|press_keys|activate_|screenshot",
        __import__("re").IGNORECASE,
    )
    for name in list(TOOL_MAP):
        if physical.search(name):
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
            started = time.monotonic()
            try:
                result = _fn(*args, **kwargs)
            except Exception as exc:
                evidence["tool_dispatches"].append({
                    "t": started, "tool": _name,
                    "error": f"{type(exc).__name__}: {exc}"[:200],
                })
                raise
            evidence["tool_dispatches"].append({
                "t": started,
                "tool": _name,
                "args": {
                    str(k)[:40]: (str(v)[:120] if not isinstance(v, (int, float, bool)) else v)
                    for k, v in kwargs.items()
                },
                "result_prefix": str(result)[:200],
            })
            evidence["tool_results"].append(str(result)[:400])
            return result

        TOOL_MAP[name] = wrapper

    def on_sentence(sentence):
        evidence["sentences"].append({
            "t": time.monotonic(), "text": str(sentence),
        })

    result: dict = {"provider": provider, "model": model}
    try:
        started = time.monotonic()
        final = agent.run_terminal_turn(
            task,
            turn_id=turn_id,
            current_conversation_id=conversation_id,
            on_sentence=on_sentence,
            canonical_output=True,
        )
        evidence["duration_seconds"] = round(time.monotonic() - started, 3)
        terminal = agent.terminality_result(turn_id) or {}
        evidence.update({
            "status": "completed",
            "final_text": str(final or ""),
            "final_contains_dsml": "DSML" in str(final or "")
            or "\uff5c" in str(final or ""),
            "terminal_state": terminal.get("terminal_state", ""),
            "terminal_reason": terminal.get("reason_code", ""),
        })
    except Exception as exc:  # pragma: no cover - live transport surface
        evidence.update({
            "status": "failed",
            "error_type": type(exc).__name__,
            "error": str(exc)[:400],
        })
    finally:
        TOOL_MAP.update(originals)
        agent_module._extract_tool_calls = original_extract
    return evidence


def main() -> int:
    import sys

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--output", default="")
    parser.add_argument("--scratch", default="")
    parser.add_argument("--providers", default="")
    parser.add_argument("--task", default="")
    parser.add_argument("--timeout", type=float, default=420.0)
    args = parser.parse_args()

    wanted = {
        item.strip().lower()
        for item in str(args.providers or "").split(",")
        if item.strip()
    }
    import tempfile

    scratch_dir = (
        Path(args.scratch) if args.scratch else
        Path(tempfile.mkdtemp(prefix="osia-wor302-live-"))
    )
    scratch_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for provider, model in CASES:
        if wanted and provider not in wanted:
            continue
        sink: dict = {}
        outcome_box: dict = {}

        def target(_p=provider, _m=model, _s=sink, _o=outcome_box):
            _o["outcome"] = _run_case(
                _p, _m, scratch_dir, args.task or _task(), sink=_s,
            )

        import threading

        worker = threading.Thread(target=target, daemon=True)
        worker.start()
        worker.join(args.timeout)
        if worker.is_alive():
            outcome = {
                "provider": provider,
                "model": model,
                "status": "harness_timeout",
                "timeout_seconds": args.timeout,
                "final_contains_dsml": None,
            }
            if isinstance(sink.get("evidence"), dict):
                sink["evidence"].update({
                    "harness_timeout": True,
                    "timeout_seconds": args.timeout,
                })
                results.append(sink["evidence"])
        else:
            outcome = outcome_box.get("outcome") or {
                "provider": provider, "model": model, "status": "failed",
                "error": "no_result",
            }
            results.append(outcome)
        output = Path(args.output) if args.output else (
            Path(tempfile.gettempdir()) / "wor302_live_evidence.json"
        )
        output.write_text(
            json.dumps(results, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(json.dumps({
            "provider": provider,
            "model": model,
            "status": outcome.get("status"),
            "terminal_state": outcome.get("terminal_state"),
            "tool_dispatches": len(outcome.get("tool_dispatches") or []),
            "final_contains_dsml": outcome.get("final_contains_dsml"),
            "final_prefix": str(outcome.get("final_text") or "")[:200],
        }, ensure_ascii=False), flush=True)

    output = Path(args.output) if args.output else (
        Path(tempfile.gettempdir()) / "wor302_live_evidence.json"
    )
    output.write_text(
        json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    print(f"evidence written to {output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
