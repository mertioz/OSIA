"""Bounded mocked tests for the WOR-295 route-resumption access probe (no live calls)."""
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "wor295-prospective"))

import access_probe  # noqa: E402
import campaign  # noqa: E402
from osia.reasoning import build_reasoning_kwargs  # noqa: E402

REASONING_KWARGS = build_reasoning_kwargs(
    "deepseek", "deepseek-flash", {"reasoning": {"models": {"deepseek-flash": "max"}}})
GREEN_ROUTE = {
    "provider_id": "deepseek",
    "model_id": "deepseek-flash",
    "effective_reasoning": "max",
    "endpoint_host": "api.deepseek.com",
    "reasoning_kwargs": REASONING_KWARGS,
    "credential_present": True,
}
FROZEN = {"osia/config.py": "b" * 64}
ARCHIVE = {"campaign-1/plan.json": "a" * 64, **FROZEN}


@pytest.fixture(autouse=True)
def stable_archive(monkeypatch):
    """Mocked archive map; tests never depend on live campaign-1/osia sources matching."""
    monkeypatch.setattr(access_probe, "_archive_hashes", lambda: (dict(ARCHIVE), dict(FROZEN)))
    return dict(ARCHIVE), dict(FROZEN)


class _Completions:
    def __init__(self, *, response=None, error=None):
        self.response, self.error, self.requests = response, error, []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


class _Client:
    def __init__(self, completions):
        self.chat = SimpleNamespace(completions=completions)
        self.closed = False

    def close(self):
        self.closed = True


def _response(text='{"ready": true}', model="deepseek-flash"):
    return SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(content=text, tool_calls=None, refusal=None, function_call=None),
            finish_reason="stop")],
        model=model, id="resp-probe-1",
        usage=SimpleNamespace(prompt_tokens=5, completion_tokens=3, total_tokens=8))


def _patch_offline(monkeypatch, route, *, response=None, error=None):
    completions = _Completions(response=response, error=error)
    monkeypatch.setattr(campaign, "resolve_route", lambda: dict(route))
    monkeypatch.setattr(campaign, "endpoint_url_for", lambda provider: "https://api.deepseek.com/v1")
    monkeypatch.setattr(campaign, "with_key_rotation",
                        lambda provider, call_fn, **kwargs: call_fn("test-key"))
    monkeypatch.setattr(campaign, "build_client", lambda **kwargs: _Client(completions))
    return completions


class _PaymentError(Exception):
    status_code = 402


def _must_not_run(*args, **kwargs):
    raise AssertionError("must not run")


def _assert_utc(evidence):
    started = datetime.fromisoformat(evidence["started_at"])
    finished = datetime.fromisoformat(evidence["finished_at"])
    assert started.utcoffset() == timedelta(0) and finished.utcoffset() == timedelta(0)
    assert finished >= started


def test_success_finalizes_sanitized_evidence(tmp_path, monkeypatch):
    out = tmp_path / "evidence.json"
    completions = _patch_offline(monkeypatch, GREEN_ROUTE, response=_response())
    assert access_probe.main(["--output", str(out), "--live"]) == 0
    evidence = json.loads(out.read_text(encoding="utf-8"))
    assert evidence["outcome"] == "completed"
    assert evidence["access_available"] is True
    assert evidence["evidence_valid"] is True and evidence["trace_integrity"] is True
    assert evidence["effective_model"] == "deepseek-flash"
    assert evidence["expected_object"] is True
    assert evidence["route_unchanged"] is True and evidence["route_drift"] is False
    assert evidence["logical_calls"] == 1 and evidence["network_attempts"] == 1
    assert evidence["archive_unchanged"] is True and evidence["frozen_sources_match"] is True
    assert evidence["timeout_semantics"] == "per_network_attempt_http_phase_only"
    assert evidence["wall_hard_bound"] is False
    assert evidence["probe_sha256"] == hashlib.sha256(
        Path(access_probe.__file__).read_bytes()).hexdigest()
    _assert_utc(evidence)
    assert len(completions.requests) == 1
    request = completions.requests[0]
    assert request["model"] == "deepseek-flash" and request["timeout"] == 45.0
    assert request["response_format"] == {"type": "json_object"}
    assert request["extra_body"] == {"reasoning_effort": "max", "thinking": {"type": "enabled"}}
    assert set(request) == {"model", "messages", "response_format", "timeout", "extra_body"}
    trace = evidence["call_trace"][0]
    assert trace["messages"][-1]["content"] == access_probe.PROMPT
    assert trace["attempts"][0]["error"] is None
    assert "test-key" not in out.read_text(encoding="utf-8")


def test_cli_success_requires_access_and_evidence_valid(tmp_path, monkeypatch):
    out = tmp_path / "evidence.json"
    count = {"calls": 0}

    def archive():
        count["calls"] += 1
        hashes = dict(ARCHIVE)
        if count["calls"] > 1:
            hashes["campaign-1/plan.json"] = "d" * 64
        return hashes, dict(FROZEN)

    monkeypatch.setattr(access_probe, "_archive_hashes", archive)
    _patch_offline(monkeypatch, GREEN_ROUTE, response=_response())
    assert access_probe.main(["--output", str(out), "--live"]) == 1
    evidence = json.loads(out.read_text(encoding="utf-8"))
    assert evidence["access_available"] is True and evidence["evidence_valid"] is False
    assert evidence["archive_unchanged"] is False


def test_402_is_valid_evidence_without_retry(tmp_path, monkeypatch):
    out = tmp_path / "evidence.json"
    completions = _patch_offline(monkeypatch, GREEN_ROUTE,
                                 error=_PaymentError("payment required: secret-ish body"))
    assert access_probe.main(["--output", str(out), "--live"]) == 1
    evidence = json.loads(out.read_text(encoding="utf-8"))
    assert evidence["outcome"] == "billing_restriction"
    assert evidence["error"] == {"class": "_PaymentError", "category": "billing_restriction",
                                 "status": 402}
    assert evidence["last_attempt_error_status"] == 402
    assert evidence["network_attempts"] == 1 and len(completions.requests) == 1
    assert evidence["access_available"] is False
    assert evidence["evidence_valid"] is True and evidence["trace_integrity"] is True
    assert "secret-ish body" not in out.read_text(encoding="utf-8")


def test_completed_wrong_object_is_not_access(tmp_path, monkeypatch):
    out = tmp_path / "evidence.json"
    _patch_offline(monkeypatch, GREEN_ROUTE, response=_response('{"ready": false}'))
    assert access_probe.main(["--output", str(out), "--live"]) == 1
    evidence = json.loads(out.read_text(encoding="utf-8"))
    assert evidence["outcome"] == "completed" and evidence["expected_object"] is False
    assert evidence["access_available"] is False and evidence["evidence_valid"] is True


def test_completed_wrong_model_is_not_access(tmp_path, monkeypatch):
    out = tmp_path / "evidence.json"
    _patch_offline(monkeypatch, GREEN_ROUTE, response=_response(model="llama3"))
    assert access_probe.main(["--output", str(out), "--live"]) == 1
    evidence = json.loads(out.read_text(encoding="utf-8"))
    assert evidence["outcome"] == "non_technical"
    assert evidence["error"]["class"] == "ProviderOutcomeRejected"
    assert evidence["call_trace"][0]["response"]["effective_model"] == "llama3"
    assert evidence["access_available"] is False and evidence["evidence_valid"] is True


def test_route_drift_before_request_reports_without_call(tmp_path, monkeypatch):
    out = tmp_path / "evidence.json"
    routes = [dict(GREEN_ROUTE, model_id="llama3")]
    _patch_offline(monkeypatch, GREEN_ROUTE)
    monkeypatch.setattr(campaign, "resolve_route", lambda: routes.pop(0))
    monkeypatch.setattr(campaign, "DeepSeekCampaignProvider", _must_not_run)
    assert access_probe.main(["--output", str(out), "--live"]) == 1
    evidence = json.loads(out.read_text(encoding="utf-8"))
    assert evidence["outcome"] == "route_drift" and evidence["route_drift"] is True
    assert evidence["route_before"]["model_id"] == "llama3"
    assert evidence["logical_calls"] == 0 and evidence["network_attempts"] == 0
    assert evidence["access_available"] is False and evidence["evidence_valid"] is True
    assert "call_trace" not in evidence


def test_route_drift_after_request_is_rejected(tmp_path, monkeypatch):
    out = tmp_path / "evidence.json"
    completions = _patch_offline(monkeypatch, GREEN_ROUTE, response=_response())
    routes = [dict(GREEN_ROUTE), dict(GREEN_ROUTE, model_id="llama3")]
    monkeypatch.setattr(campaign, "resolve_route", lambda: routes.pop(0))
    assert access_probe.main(["--output", str(out), "--live"]) == 1
    evidence = json.loads(out.read_text(encoding="utf-8"))
    assert evidence["outcome"] == "completed"
    assert evidence["route_drift"] is True and evidence["route_unchanged"] is False
    assert evidence["access_available"] is False and evidence["evidence_valid"] is True
    assert len(completions.requests) == 1


def test_frozen_mismatch_refuses_before_any_request(tmp_path, monkeypatch):
    out = tmp_path / "evidence.json"
    drifted = {**ARCHIVE, "osia/config.py": "c" * 64}
    monkeypatch.setattr(access_probe, "_archive_hashes", lambda: (dict(drifted), dict(FROZEN)))
    monkeypatch.setattr(campaign, "resolve_route", _must_not_run)
    monkeypatch.setattr(campaign, "build_client", _must_not_run)
    assert access_probe.main(["--output", str(out), "--live"]) == 1
    evidence = json.loads(out.read_text(encoding="utf-8"))
    assert evidence["outcome"] == "frozen_sources_changed"
    assert evidence["reason"] == "frozen_source_mismatch"
    assert evidence["frozen_sources_mismatch"] == ["osia/config.py"]
    assert evidence["frozen_sources_match"] is False
    assert evidence["logical_calls"] == 0 and evidence["network_attempts"] == 0
    assert evidence["access_available"] is False and evidence["evidence_valid"] is False


def test_existing_output_refused_and_parent_required(tmp_path):
    out = tmp_path / "evidence.json"
    out.write_text("original", encoding="utf-8")
    with pytest.raises(campaign.RunRefused) as excinfo:
        access_probe.probe(out, live=True)
    assert str(excinfo.value) == "output_exists"
    assert out.read_text(encoding="utf-8") == "original"
    assert access_probe.main(["--output", str(out), "--live"]) == 2
    with pytest.raises(campaign.RunRefused) as excinfo:
        access_probe.probe(tmp_path / "missing" / "evidence.json", live=True)
    assert str(excinfo.value) == "output_parent_missing"


def test_output_inside_campaign_tree_refused(tmp_path, monkeypatch):
    target = access_probe.CAMPAIGN_ONE / "probe-evidence-should-never-exist.json"
    monkeypatch.setattr(access_probe, "_archive_hashes", _must_not_run)
    with pytest.raises(campaign.RunRefused) as excinfo:
        access_probe.probe(target, live=True)
    assert str(excinfo.value) == "output_inside_campaign_tree"
    assert not target.exists()


def test_without_live_refuses_before_any_side_effect(tmp_path, monkeypatch):
    out = tmp_path / "evidence.json"
    monkeypatch.setattr(access_probe, "_archive_hashes", _must_not_run)
    with pytest.raises(campaign.RunRefused) as excinfo:
        access_probe.probe(out, live=False)
    assert str(excinfo.value) == "live_flag_required"
    assert not out.exists()
    assert access_probe.main(["--output", str(out)]) == 2
    assert not out.exists()


def test_finalize_refuses_replaced_pathname_through_same_handle(tmp_path):
    reserved = tmp_path / "reserved.json"
    target = tmp_path / "target.bin"
    target.write_bytes(b"ORIGINAL")
    handle = reserved.open("x+", encoding="utf-8")
    try:
        with pytest.raises(campaign.RunRefused) as excinfo:
            access_probe._finalize(handle, target, {"kind": "test"})
        assert str(excinfo.value) == "output_replaced"
    finally:
        handle.close()
    assert target.read_bytes() == b"ORIGINAL"


def test_hardlink_replacement_never_overwrites_target(tmp_path, monkeypatch):
    target = tmp_path / "archive.bin"
    target.write_bytes(b"ORIGINAL-ARCHIVE")
    out = tmp_path / "evidence.json"
    state = {}

    def resolve():
        if "mode" not in state:
            try:
                os.unlink(out)
                os.link(target, out)
                state["mode"] = "replaced"
            except OSError:
                state["mode"] = "blocked"
        return dict(GREEN_ROUTE)

    _patch_offline(monkeypatch, GREEN_ROUTE, response=_response())
    monkeypatch.setattr(campaign, "resolve_route", resolve)
    code = access_probe.main(["--output", str(out), "--live"])
    assert target.read_bytes() == b"ORIGINAL-ARCHIVE"
    assert code == (2 if state["mode"] == "replaced" else 0)


def test_real_key_chain_402_stops_without_rotation(tmp_path, monkeypatch):
    import osia.utils.key_chain as chain

    monkeypatch.setattr(chain, "_resolve_keys", lambda provider: ["fake-key-1", "fake-key-2"])
    monkeypatch.setattr(chain, "_live_indices", lambda *args: ([0, 1], []))
    monkeypatch.setattr(chain, "_park_key", lambda *args: None)
    monkeypatch.setattr(chain, "_clear_key", lambda *args: None)
    seen = []

    def network(self, key, call):
        seen.append(key)
        raise _PaymentError("payment required")

    monkeypatch.setattr(campaign.DeepSeekCampaignProvider, "_network", network)
    monkeypatch.setattr(campaign, "resolve_route", lambda: dict(GREEN_ROUTE))
    monkeypatch.setattr(campaign, "endpoint_url_for", lambda provider: "https://api.deepseek.com/v1")
    out = tmp_path / "evidence.json"
    assert access_probe.main(["--output", str(out), "--live"]) == 1
    evidence = json.loads(out.read_text(encoding="utf-8"))
    assert seen == ["fake-key-1"]
    assert evidence["outcome"] == "billing_restriction"
    assert evidence["last_attempt_error_status"] == 402
    assert evidence["network_attempts"] == 1
    assert evidence["access_available"] is False and evidence["evidence_valid"] is True


def test_real_key_chain_empty_is_no_credential_evidence(tmp_path, monkeypatch):
    import osia.utils.key_chain as chain

    monkeypatch.setattr(chain, "_resolve_keys", lambda provider: [])
    monkeypatch.setattr(campaign, "resolve_route", lambda: dict(GREEN_ROUTE))
    monkeypatch.setattr(campaign, "endpoint_url_for", lambda provider: "https://api.deepseek.com/v1")
    monkeypatch.setattr(campaign, "build_client", _must_not_run)
    out = tmp_path / "evidence.json"
    assert access_probe.main(["--output", str(out), "--live"]) == 1
    evidence = json.loads(out.read_text(encoding="utf-8"))
    assert evidence["outcome"] == "no_credential"
    assert evidence["error"]["class"] == "KeyChainEmpty"
    assert evidence["logical_calls"] == 1 and evidence["network_attempts"] == 0
    assert evidence["trace_integrity"] is True and evidence["evidence_valid"] is True
    assert evidence["access_available"] is False
