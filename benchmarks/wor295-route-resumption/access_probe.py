"""WOR-295 route resumption: one text-only availability probe for the frozen route.

Reserves its evidence file before any network activity, makes at most one logical
DeepSeek call (two network attempts through the existing key chain), and never
mutates settings, key fallbacks or the frozen campaign archive. The result is an
access/availability observation only -- never a semantic qualification. The 45s
timeout bounds each HTTP attempt, not the wall clock of the whole probe.

CLI:  python access_probe.py --output evidence.json --live
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parents[1]
CAMPAIGN_DIR = HERE.parent / "wor295-prospective"
CAMPAIGN_ONE = CAMPAIGN_DIR / "campaign-1"
if str(CAMPAIGN_DIR) not in sys.path:
    sys.path.insert(0, str(CAMPAIGN_DIR))

import campaign  # noqa: E402

KIND = "wor295-route-resumption-access-probe"
PROBE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
EXPECTED_ROUTE = {"provider_id": "deepseek", "model_id": "deepseek-flash", "effective_reasoning": "max"}
PROMPT = "Return one JSON object with ready equal to true. Availability check only."
OUTPUT_SCHEMA = {"type": "object", "properties": {"ready": {"type": "boolean", "const": True}},
                 "required": ["ready"], "additionalProperties": False}
TIMEOUT_SECONDS = 45.0
TIMEOUT_SEMANTICS = "per_network_attempt_http_phase_only"
WALL_HARD_BOUND = False
MAX_NETWORK_ATTEMPTS = 2
FINGERPRINT_KEYS = ("provider_id", "model_id", "effective_reasoning")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _route_matches(route) -> bool:
    return all(str(route.get(key) or "") == value for key, value in EXPECTED_ROUTE.items())


def _route_fingerprint(route) -> dict:
    """Hash the full route binding; the raw endpoint URL never enters evidence."""
    fingerprint = {key: route.get(key) for key in FINGERPRINT_KEYS}
    fingerprint["reasoning_kwargs_sha256"] = campaign.digest_value(route.get("reasoning_kwargs") or {})
    try:
        endpoint = campaign.endpoint_url_for(str(route.get("provider_id") or "")).encode("utf-8")
        fingerprint["endpoint_sha256"] = hashlib.sha256(endpoint).hexdigest()
    except Exception:
        fingerprint["endpoint_sha256"] = None
    return fingerprint


def _output_protected(output: Path) -> bool:
    """The whole wor295-prospective tree is frozen archive: never reserve inside it."""
    try:
        return output.resolve().is_relative_to(CAMPAIGN_DIR.resolve())
    except (OSError, ValueError):
        return False


def _archive_hashes() -> tuple[dict, dict]:
    """Hash every campaign-1 file plus every plan frozen source for exact before/after match."""
    plan, _digest = campaign._load_plan_file(CAMPAIGN_ONE)
    frozen = dict(plan.get("frozen_sources") or {})
    hashes = {f"campaign-1/{p.relative_to(CAMPAIGN_ONE).as_posix()}": campaign.sha256_file(p)
              for p in sorted(CAMPAIGN_ONE.rglob("*")) if p.is_file()}
    for relative in frozen:
        path = PROJECT_ROOT / relative
        hashes[relative] = campaign.sha256_file(path) if path.is_file() else None
    return hashes, frozen


def _frozen_mismatch(hashes: dict, frozen: dict) -> list:
    return sorted(relative for relative, digest in frozen.items() if hashes.get(relative) != digest)


def _expected_object(text) -> bool:
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return False
    return isinstance(value, dict) and set(value) == {"ready"} and value["ready"] is True


def _trace_integrity(trace, outcome) -> bool:
    """Metadata-only trace validation; no_credential is the one zero-attempt shape allowed."""
    if outcome == "no_credential":
        return len(trace) == 1 and not trace[0].get("attempts") and trace[0].get("response") is None
    for call in trace:
        if call.get("index") is None or not call.get("attempts"):
            return False
        response = call.get("response")
        if response is not None and not response.get("effective_model"):
            return False
        for attempt in call["attempts"]:
            error = attempt.get("error")
            if error is not None and set(error) != {"class", "category", "status"}:
                return False
    return True


def _safe_trace(calls) -> list:
    attempt_keys = ("index", "seconds", "http_status", "error", "rejected")
    response_keys = ("effective_model", "response_id", "finish_reason", "usage")
    return [{
        **{key: call.get(key) for key in (
            "index", "kind", "model", "timeout_seconds", "endpoint_host", "response_format",
            "reasoning_parameter_names", "messages", "output_schema", "key_rotation_log_lines")},
        "attempts": [{key: attempt.get(key) for key in attempt_keys}
                     for attempt in call.get("attempts") or ()],
        "response": ({key: call["response"].get(key) for key in response_keys}
                     if call.get("response") else None),
    } for call in calls or ()]


def _call(route):
    provider = campaign.DeepSeekCampaignProvider(
        model=route["model_id"], provider_id=route["provider_id"],
        reasoning_kwargs=route.get("reasoning_kwargs") or {},
        frozen_endpoint_host=route.get("endpoint_host") or campaign.OFFICIAL_HOST,
        max_network_attempts=MAX_NETWORK_ATTEMPTS, logical_call_cap=1,
        timeout_default=TIMEOUT_SECONDS,
        rotation_label="WOR-295 route-resumption access probe")
    try:
        result = provider.complete(
            conversation_id="wor295-route-resumption", model=route["model_id"],
            messages=[{"role": "user", "content": PROMPT}], output_schema=OUTPUT_SCHEMA,
            planning_only=True, timeout=TIMEOUT_SECONDS)
    except Exception as exc:
        error = campaign.sanitize_exception(exc)
        outcome = ("transport_attempt_cap_denied" if isinstance(exc, campaign.TransportAttemptCapDenied)
                   else "no_credential" if isinstance(exc, campaign.KeyChainEmpty)
                   else str(error.get("category") or "provider_error"))
        return provider, outcome, error, None
    finally:
        provider.close()
    return provider, "completed", None, result


def _same_file(handle, output: Path) -> bool:
    try:
        return os.path.samestat(os.fstat(handle.fileno()), os.stat(output))
    except OSError:
        return False


def _finalize(handle, output: Path, evidence: dict) -> dict:
    """Write only through the reservation handle; refuse if the pathname was swapped."""
    evidence["finished_at"] = _utc_now()
    payload = campaign.safe_json_dumps(evidence, indent=2, sort_keys=True)
    if not _same_file(handle, output):
        raise campaign.RunRefused("output_replaced")
    handle.seek(0)
    handle.truncate()
    handle.write(payload)
    handle.flush()
    if not _same_file(handle, output):
        raise campaign.RunRefused("output_replaced")
    return evidence


def probe(output: Path, *, live: bool) -> dict:
    """Reserve (exclusive x+ handle kept open), verify frozen sources, probe once, finalize."""
    if not live:
        raise campaign.RunRefused("live_flag_required")
    if not output.parent.is_dir():
        raise campaign.RunRefused("output_parent_missing")
    if _output_protected(output):
        raise campaign.RunRefused("output_inside_campaign_tree")
    try:
        handle = output.open("x+", encoding="utf-8")
    except FileExistsError:
        raise campaign.RunRefused("output_exists") from None

    evidence = {"kind": KIND, "probe_sha256": PROBE_SHA256, "live": True,
                "expected_route": EXPECTED_ROUTE, "prompt": PROMPT, "output_schema": OUTPUT_SCHEMA,
                "timeout_seconds": TIMEOUT_SECONDS, "timeout_semantics": TIMEOUT_SEMANTICS,
                "wall_hard_bound": WALL_HARD_BOUND,
                "max_network_attempts": MAX_NETWORK_ATTEMPTS,
                "semantic_qualification": False, "started_at": _utc_now()}
    try:
        handle.write('{"status": "reserved"}\n')
        handle.flush()
        before, frozen = _archive_hashes()
        mismatch = _frozen_mismatch(before, frozen)
        evidence.update(archive_before_sha256=before, archive_after_sha256=before,
                        archive_unchanged=True, frozen_sources_match=not mismatch,
                        frozen_sources_mismatch=mismatch, trace_integrity=True)
        if mismatch:
            evidence.update(outcome="frozen_sources_changed", reason="frozen_source_mismatch",
                            access_available=False, evidence_valid=False, logical_calls=0,
                            network_attempts=0)
            return _finalize(handle, output, evidence)
        try:
            route_before = campaign.resolve_route()
        except Exception as exc:
            evidence.update(outcome="route_unavailable", route_drift=False, access_available=False,
                            error=campaign.sanitize_exception(exc), logical_calls=0,
                            network_attempts=0, evidence_valid=True)
            return _finalize(handle, output, evidence)
        evidence["route_before"] = _route_fingerprint(route_before)
        evidence["credential_present"] = bool(route_before.get("credential_present"))
        if not _route_matches(route_before):
            evidence.update(outcome="route_drift", route_drift=True, access_available=False,
                            logical_calls=0, network_attempts=0, evidence_valid=True)
            return _finalize(handle, output, evidence)

        provider, outcome, error, result = _call(route_before)
        trace = _safe_trace(provider.calls)
        attempts = [attempt for call in trace for attempt in call["attempts"]]
        try:
            route_after = _route_fingerprint(campaign.resolve_route())
        except Exception as exc:
            route_after = {"resolution_error_class": type(exc).__name__}
        after, _frozen = _archive_hashes()
        last_error = attempts[-1]["error"] if attempts and attempts[-1].get("error") else None
        route_unchanged = route_after == evidence["route_before"]
        archive_unchanged = after == before
        trace_integrity = _trace_integrity(trace, outcome)
        expected_object = _expected_object(result.text) if result is not None else False
        access_available = bool(
            outcome == "completed" and result is not None
            and result.effective_model_id == EXPECTED_ROUTE["model_id"]
            and expected_object and route_unchanged)
        evidence.update(
            route_after=route_after, route_unchanged=route_unchanged,
            route_drift=not route_unchanged, call_trace=trace, logical_calls=len(trace),
            network_attempts=len(attempts), outcome=outcome, error=error,
            effective_model=result.effective_model_id if result is not None else None,
            expected_object=expected_object,
            last_attempt_error_status=(last_error or {}).get("status"),
            archive_after_sha256=after, archive_unchanged=archive_unchanged,
            trace_integrity=trace_integrity,
            evidence_valid=bool(trace_integrity and archive_unchanged
                                and evidence["frozen_sources_match"]),
            access_available=access_available)
        return _finalize(handle, output, evidence)
    except campaign.CampaignError:
        raise
    except Exception as exc:
        evidence.update(outcome="internal_error", error=campaign.sanitize_exception(exc),
                        access_available=False, evidence_valid=False)
        return _finalize(handle, output, evidence)
    finally:
        handle.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    try:
        evidence = probe(args.output, live=args.live)
    except campaign.CampaignError as exc:
        print(campaign.safe_json_dumps({"outcome": type(exc).__name__, "code": str(exc)},
                                       sort_keys=True), flush=True)
        return 2
    summary = {key: evidence.get(key) for key in (
        "outcome", "reason", "error", "route_drift", "route_unchanged", "logical_calls",
        "network_attempts", "effective_model", "expected_object", "access_available",
        "last_attempt_error_status", "archive_unchanged", "frozen_sources_match",
        "frozen_sources_mismatch", "trace_integrity", "evidence_valid", "timeout_semantics",
        "wall_hard_bound", "started_at", "finished_at", "probe_sha256")}
    print(campaign.safe_json_dumps(summary, sort_keys=True), flush=True)
    return 0 if (evidence.get("access_available") and evidence.get("evidence_valid")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
