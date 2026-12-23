"""No-network tests for the WOR-295 prospective experimental campaign.

All provider calls use fake OpenAI clients and fake key rotation; the tests
never read API keys and never touch the network. corpus.py is stubbed.
"""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import campaign  # noqa: E402
from osia.goal_contract_v2_repair import ContractGenerationError  # noqa: E402
from osia.reasoning import build_reasoning_kwargs  # noqa: E402
from osia.utils.key_chain import is_technical_error  # noqa: E402

FAKE_ROUTE = {
    "provider_id": "deepseek",
    "model_id": "deepseek-flash",
    "effective_reasoning": "max",
    "reasoning_kwargs": {
        "extra_body": {"thinking": {"type": "enabled"}, "reasoning_effort": "max"}
    },
    "endpoint_host": "api.deepseek.com",
    "credential_present": False,
    "source_route_context": {"stub": True},
}


def fake_cases(seed=295292):
    cases = []
    for index in range(64):
        cases.append(
            {
                "id": f"core-{index:02d}",
                "track": "core",
                "stratum": f"s{index % 4}",
                "objective": f"Core objective {index}",
                "context": {"required_application": f"App{index}"},
                "reference": f"REF-CORE-{index}",
            }
        )
    for index in range(24):
        cases.append(
            {
                "id": f"challenge-{index:02d}",
                "track": "challenge",
                "stratum": f"c{index % 3}",
                "objective": f"Challenge objective {index}",
                "context": {},
                "reference": f"REF-CHAL-{index}",
            }
        )
    return cases


@pytest.fixture
def stubbed(monkeypatch):
    monkeypatch.setattr(campaign, "make_cases", fake_cases)
    monkeypatch.setattr(
        campaign, "resolve_route", lambda settings=None: copy.deepcopy(FAKE_ROUTE)
    )
    monkeypatch.setattr(campaign, "credential_present", lambda provider: False)
    monkeypatch.setattr(
        campaign, "source_hashes", lambda root=None: {"stub.py": "0" * 64}
    )
    return monkeypatch


def prepare_directory(tmp_path, budget=1800, name="campaign"):
    output = tmp_path / name
    plan = campaign.prepare(output, wall_budget_seconds=budget)
    return output, plan


def minimal_plan():
    return {
        "route": {
            "provider_id": "deepseek",
            "model_id": "deepseek-flash",
            "effective_reasoning": "max",
        },
        "endpoint_host": "api.deepseek.com",
        "reasoning_kwargs": copy.deepcopy(FAKE_ROUTE["reasoning_kwargs"]),
        "policy": {
            "max_logical_calls_per_case": 4,
            "max_network_attempts_per_logical_call": 2,
            "per_logical_call_timeout_seconds": 180,
        },
        "policy_sha256": "p" * 64,
        "transport_deviations": ["stub deviation"],
        "compiler": {"entrypoint": "stub"},
        "cases": [],
        "case_order": [],
    }


def fake_response(content='{"ok": true}', model="deepseek-flash", finish="stop",
                  tool_calls=None, response_id="resp-1"):
    return SimpleNamespace(
        id=response_id,
        model=model,
        choices=[
            SimpleNamespace(
                finish_reason=finish,
                message=SimpleNamespace(content=content, tool_calls=tool_calls),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=11, completion_tokens=7, total_tokens=18),
    )


def install_transport(monkeypatch, handler):
    created = []

    def build_client(api_key, base_url, timeout):
        client = SimpleNamespace()
        completions = SimpleNamespace()

        def create(**kwargs):
            created.append({"api_key": api_key, "base_url": base_url, "kwargs": kwargs})
            outcome = handler(len(created) - 1)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        completions.create = create
        client.chat = SimpleNamespace(completions=completions)
        client.close = lambda: None
        return client

    monkeypatch.setattr(campaign, "build_client", build_client)
    return created


def install_rotation(monkeypatch, keys=("k1",), recorder=None):
    recorder = recorder if recorder is not None else {}

    def fake_rotation(provider, call_fn, *, label=None, log=None):
        recorder["provider"] = provider
        recorder["label"] = label
        if log is not None:
            recorder["log_called"] = True
            log("[key-chain stub] key1 (…abcd)")
        last = None
        for key in keys:
            try:
                return call_fn(key)
            except Exception as exc:
                last = exc
                if not is_technical_error(exc):
                    raise
        raise last

    monkeypatch.setattr(campaign, "with_key_rotation", fake_rotation)
    return recorder


def provider_kwargs():
    return {
        "model": "deepseek-flash",
        "reasoning_kwargs": copy.deepcopy(FAKE_ROUTE["reasoning_kwargs"]),
    }


def complete_once(provider, content="hello"):
    return provider.complete(
        conversation_id="conv-1",
        model="deepseek-flash",
        messages=[{"role": "user", "content": content}],
        output_schema={"type": "object", "properties": {"root_objective": {"type": "string"}}},
        planning_only=True,
        timeout=180,
    )


def success_proposer(seen):
    def fake_propose(provider, *, root_objective, model, execution_binding,
                     authoritative_context=None, shared_turn=False, cancelled=None):
        seen.append(
            {
                "objective": root_objective,
                "context": authoritative_context,
                "model": model,
                "shared_turn": shared_turn,
                "binding": execution_binding,
            }
        )
        proposal = {"root_objective": root_objective, "goals": []}
        generation = {
            "first_pass_valid": True,
            "repair_count": 0,
            "repaired": False,
            "valid": True,
            "attempts": [
                {"index": 1, "provider_turn_id": "t1", "proposal": proposal, "errors": []}
            ],
        }
        contract = SimpleNamespace(
            to_dict=lambda: {
                "root_objective": root_objective,
                "execution_binding": execution_binding,
            }
        )
        return contract, {"compiler": "stub", "generation": generation}

    return fake_propose


# ── prepare / plan ─────────────────────────────────────────────────────────


def test_prepare_refuses_existing_output_directory(tmp_path, stubbed):
    output = tmp_path / "campaign"
    output.mkdir()
    with pytest.raises(campaign.RunRefused):
        campaign.prepare(output)


def test_prepare_builds_immutable_composition_and_policy(tmp_path, stubbed):
    output, plan = prepare_directory(tmp_path)
    raw = (output / "plan.json").read_bytes()
    assert raw == campaign.canonical_json(plan)
    assert hashlib.sha256(raw).hexdigest() == (
        output / "plan.sha256"
    ).read_text(encoding="utf-8").strip()
    assert plan["case_count"] == 88
    assert plan["corpus"]["core_cases"] == 64
    assert plan["corpus"]["challenge_cases"] == 24
    assert plan["corpus"]["total_cases"] == 88
    assert plan["case_order"] == campaign.deterministic_order(fake_cases(), campaign.SEED)
    assert plan["policy"]["max_logical_calls_per_case"] == 4
    assert plan["policy"]["max_network_attempts_per_logical_call"] == 2
    assert plan["policy"]["fixed_endpoint"] is True
    assert plan["policy"]["endpoint_further_fallback"] is False
    assert plan["policy"]["favorable_stopping"] is False
    assert plan["policy"]["episode_level_retries"] is False
    assert plan["policy"]["missing_cases_recorded_as"] == "budget_not_run"
    assert plan["policy"]["shared_turn"] is False
    assert plan["policy"]["tools"] is False and plan["policy"]["functions"] is False
    assert plan["policy"]["token_cap"] is False
    assert plan["policy"]["sdk_max_retries"] == 0
    assert plan["experimental_only"] is True
    assert plan["production_transport_qualification"] is False
    assert plan["credential_present"] is False
    assert plan["endpoint_host"] == "api.deepseek.com"
    assert "endpoint_url" not in plan
    assert plan["policy_sha256"] == campaign.digest_value(plan["policy_document"])
    assert plan["transport_deviations"] == list(campaign.TRANSPORT_DEVIATIONS)


def test_prepare_is_deterministic_and_second_directory_matches(tmp_path, stubbed):
    first, plan_one = prepare_directory(tmp_path, name="one")
    second, plan_two = prepare_directory(tmp_path, name="two")
    assert plan_one["case_order"] == plan_two["case_order"]
    assert plan_one["cases"] == plan_two["cases"]
    assert plan_one["policy_sha256"] == plan_two["policy_sha256"]
    assert plan_one["created_at"] <= plan_two["created_at"]


def test_prepare_rejects_wrong_composition(tmp_path, stubbed):
    stubbed.setattr(campaign, "make_cases", lambda seed: fake_cases()[:80])
    with pytest.raises(campaign.RunRefused):
        campaign.prepare(tmp_path / "campaign")


def test_prepare_makes_no_live_client_call(tmp_path, stubbed):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("prepare must not build a provider client")

    stubbed.setattr(campaign, "build_client", forbidden)
    prepare_directory(tmp_path)


def test_validate_plan_rejects_digest_tampering(tmp_path, stubbed):
    output, _plan = prepare_directory(tmp_path)
    plan_path = output / "plan.json"
    plan_path.write_bytes(plan_path.read_bytes() + b" ")
    with pytest.raises(campaign.PlanIntegrityError):
        campaign.validate_plan(output)


def test_validate_plan_rejects_source_change(tmp_path, stubbed):
    output, _plan = prepare_directory(tmp_path)
    assert campaign.validate_plan(output)["case_count"] == 88
    stubbed.setattr(
        campaign, "source_hashes", lambda root=None: {"stub.py": "1" * 64}
    )
    with pytest.raises(campaign.PlanIntegrityError):
        campaign.validate_plan(output)


def test_validate_plan_rejects_route_and_reasoning_change(tmp_path, stubbed):
    output, _plan = prepare_directory(tmp_path)
    stubbed.setattr(
        campaign,
        "resolve_route",
        lambda settings=None: {**copy.deepcopy(FAKE_ROUTE), "model_id": "other-model"},
    )
    with pytest.raises(campaign.PlanIntegrityError):
        campaign.validate_plan(output)
    stubbed.setattr(
        campaign,
        "resolve_route",
        lambda settings=None: {**copy.deepcopy(FAKE_ROUTE), "reasoning_kwargs": {}},
    )
    with pytest.raises(campaign.PlanIntegrityError):
        campaign.validate_plan(output)


# ── run / manifest / episodes ──────────────────────────────────────────────


def test_run_persists_episodes_manifest_and_hides_references(tmp_path, stubbed):
    stubbed.setattr(campaign, "credential_present", lambda provider: True)
    seen = []
    stubbed.setattr(campaign, "propose_execution_contract_v2", success_proposer(seen))
    output, plan = prepare_directory(tmp_path, budget=None)
    manifest = campaign.run_campaign(output, live=True)
    assert manifest["status"] == "completed"
    assert manifest["counts"].get("completed") == 88
    assert len(seen) == 88
    assert all(call["shared_turn"] is False for call in seen)
    for call in seen:
        assert "REF-" not in json.dumps(call)
    episode_files = sorted((output / "episodes").glob("*.json"))
    assert len(episode_files) == 88
    for path in episode_files:
        text = path.read_text(encoding="utf-8")
        assert "REF-" not in text
        episode = json.loads(text)
        assert episode["outcome"] == "completed"
        assert episode["initial_proposal"] is not None
        assert episode["final_proposal"] is not None
        assert episode["policy_sha256"] == plan["policy_sha256"]
        assert episode["reference_excluded"] is True
    with pytest.raises(campaign.RunRefused):
        campaign.run_campaign(output, live=True)


def test_run_records_budget_not_run_for_missing_cases(tmp_path, stubbed):
    stubbed.setattr(campaign, "credential_present", lambda provider: True)
    calls = []

    def forbidden(*_args, **_kwargs):
        calls.append(1)
        raise AssertionError("budget exhausted before any request")

    stubbed.setattr(campaign, "propose_execution_contract_v2", forbidden)
    output, _plan = prepare_directory(tmp_path, budget=0)
    manifest = campaign.run_campaign(output, live=True)
    assert calls == []
    assert manifest["counts"] == {"budget_not_run": 88}
    assert manifest["episodes_recorded"] == 88
    assert manifest["missing_cases"] == []
    assert manifest["status"] == "completed"
    episode = json.loads(
        next((output / "episodes").glob("*.json")).read_text(encoding="utf-8")
    )
    assert episode["outcome"] == "budget_not_run"


def test_run_requires_live_and_credential(tmp_path, stubbed):
    output, _plan = prepare_directory(tmp_path)
    with pytest.raises(campaign.RunRefused):
        campaign.run_campaign(output, live=False)
    stubbed.setattr(campaign, "credential_present", lambda provider: False)
    with pytest.raises(campaign.RunRefused):
        campaign.run_campaign(output, live=True)


def test_run_refuses_route_change_despite_valid_digest(tmp_path, stubbed):
    stubbed.setattr(campaign, "credential_present", lambda provider: True)
    output, _plan = prepare_directory(tmp_path)
    stubbed.setattr(
        campaign,
        "resolve_route",
        lambda settings=None: {**copy.deepcopy(FAKE_ROUTE), "model_id": "different"},
    )
    with pytest.raises(campaign.PlanIntegrityError):
        campaign.run_campaign(output, live=True)


def test_run_refuses_manifest_or_episode_rerun(tmp_path, stubbed):
    stubbed.setattr(campaign, "credential_present", lambda provider: True)
    stubbed.setattr(campaign, "propose_execution_contract_v2", success_proposer([]))
    output, _plan = prepare_directory(tmp_path, budget=None)
    campaign.run_campaign(output, live=True)
    with pytest.raises(campaign.RunRefused):
        campaign.run_campaign(output, live=True)
    (output / "manifest.json").unlink()
    with pytest.raises(campaign.RunRefused):
        campaign.run_campaign(output, live=True)


def test_episode_file_is_exclusive_and_never_overwritten(tmp_path, stubbed, monkeypatch):
    episodes = tmp_path / "episodes"
    episodes.mkdir()
    target = episodes / campaign.episode_filename(3, "core-03")
    target.write_text("ORIGINAL", encoding="utf-8")
    monkeypatch.setattr(campaign, "propose_execution_contract_v2", success_proposer([]))
    with pytest.raises(campaign.RunRefused):
        campaign.run_case(
            fake_cases()[3],
            minimal_plan(),
            case_index=3,
            plan_sha="a" * 64,
            provider_factory=lambda case, binding: campaign.DeepSeekCampaignProvider(
                **provider_kwargs()
            ),
            gate=lambda: None,
            episodes_dir=episodes,
        )
    assert target.read_text(encoding="utf-8") == "ORIGINAL"


# ── provider adapter ───────────────────────────────────────────────────────


def test_with_key_rotation_is_the_existing_implementation():
    import osia.utils.key_chain as key_chain

    assert campaign.with_key_rotation is key_chain.with_key_rotation


def test_provider_request_is_text_only_json_object_with_reasoning(monkeypatch):
    created = install_transport(monkeypatch, lambda index: fake_response())
    recorder = install_rotation(monkeypatch, keys=("test-key-1",))
    provider = campaign.DeepSeekCampaignProvider(**provider_kwargs())
    result = complete_once(provider)
    assert result.status == "completed"
    assert result.text == '{"ok": true}'
    assert result.effective_model_id == "deepseek-flash"
    assert result.usage == {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
    assert result.model_rerouted is False
    kwargs = created[0]["kwargs"]
    for forbidden in ("tools", "functions", "max_tokens", "max_completion_tokens", "stream"):
        assert forbidden not in kwargs
    assert kwargs["response_format"] == {"type": "json_object"}
    assert kwargs["extra_body"] == {
        "thinking": {"type": "enabled"},
        "reasoning_effort": "max",
    }
    messages = kwargs["messages"]
    assert messages[0]["role"] == "system"
    assert "JSON SCHEMA" in messages[0]["content"]
    assert messages[1] == {"role": "user", "content": "hello"}
    assert created[0]["base_url"].startswith("https://api.deepseek.com")
    assert recorder.get("log_called") is True
    stored = json.dumps(provider.calls)
    assert "test-key-1" not in stored
    assert "abcd" not in stored
    assert provider.calls[0]["key_rotation_log_lines"] == 1
    assert provider.calls[0]["reasoning_parameter_names"] == [
        "extra_body.reasoning_effort",
        "extra_body.thinking.type",
    ]


def test_provider_rejects_model_reroute_before_any_network(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("no client may be built on a rerouted model")

    monkeypatch.setattr(campaign, "build_client", forbidden)
    provider = campaign.DeepSeekCampaignProvider(**provider_kwargs())
    with pytest.raises(campaign.CampaignTransportError) as excinfo:
        provider.complete(
            conversation_id="conv",
            model="deepseek-other",
            messages=[{"role": "user", "content": "x"}],
            output_schema={"type": "object"},
            timeout=180,
        )
    assert excinfo.value.code == "model_reroute_rejected"


def test_provider_rejects_non_text_messages(monkeypatch):
    monkeypatch.setattr(
        campaign,
        "build_client",
        lambda *args, **kwargs: pytest.fail("no network for non-text input"),
    )
    provider = campaign.DeepSeekCampaignProvider(**provider_kwargs())
    with pytest.raises(campaign.CampaignTransportError) as excinfo:
        provider.complete(
            conversation_id="conv",
            model="deepseek-flash",
            messages=[{"role": "user", "content": [{"type": "image_url"}]}],
            output_schema={"type": "object"},
            timeout=180,
        )
    assert excinfo.value.code == "non_text_message_rejected"


@pytest.mark.parametrize(
    "finish,tool_calls,content,expected",
    [
        ("stop", [SimpleNamespace(id="call-1")], "{}", "tool_calls"),
        ("length", None, "{}", "truncated"),
        ("content_filter", None, "{}", "content_refusal"),
        ("stop", None, "", "content_refusal"),
    ],
)
def test_provider_rejects_unsafe_outcomes(monkeypatch, finish, tool_calls, content, expected):
    install_transport(
        monkeypatch,
        lambda index: fake_response(
            content=content, finish=finish, tool_calls=tool_calls
        ),
    )
    install_rotation(monkeypatch, keys=("k",))
    provider = campaign.DeepSeekCampaignProvider(**provider_kwargs())
    with pytest.raises(campaign.ProviderOutcomeRejected) as excinfo:
        complete_once(provider)
    assert excinfo.value.category == expected
    attempt = provider.calls[0]["attempts"][0]
    assert attempt["rejected"] == expected
    assert "text" not in attempt.get("response", {})


def test_attempt_cap_denies_third_network_request_and_is_not_technical(monkeypatch):
    created = install_transport(
        monkeypatch,
        lambda index: ConnectionError("reset") if index < 2 else fake_response(),
    )
    install_rotation(monkeypatch, keys=("k1", "k2", "k3"))
    provider = campaign.DeepSeekCampaignProvider(**provider_kwargs())
    with pytest.raises(campaign.TransportAttemptCapDenied) as excinfo:
        complete_once(provider)
    assert len(created) == 2
    assert is_technical_error(excinfo.value) is False
    assert provider.calls[0]["attempts"][0]["error"]["class"] == "ConnectionError"


def test_logical_call_cap_is_enforced_per_case(monkeypatch):
    install_transport(monkeypatch, lambda index: fake_response())
    install_rotation(monkeypatch, keys=("k",))
    provider = campaign.DeepSeekCampaignProvider(**provider_kwargs())
    for _index in range(4):
        complete_once(provider)
    with pytest.raises(campaign.LogicalCallCapExceeded) as excinfo:
        complete_once(provider)
    assert is_technical_error(excinfo.value) is False
    assert len(provider.calls) == 5


def test_attempt_callback_can_deny_transport_attempts(monkeypatch):
    created = install_transport(monkeypatch, lambda index: fake_response())
    install_rotation(monkeypatch, keys=("k",))

    def deny_second_attempt(logical_index):
        raise campaign.TransportAttemptCapDenied("transport_attempt_cap_denied")

    provider = campaign.DeepSeekCampaignProvider(
        **provider_kwargs(), attempt_callback=deny_second_attempt
    )
    with pytest.raises(campaign.TransportAttemptCapDenied):
        complete_once(provider)
    assert created == []
    assert provider.calls[0]["attempts"] == []


# ── failure traces and reference safety ────────────────────────────────────


def test_failure_trace_records_generation_proposals_and_calltrace(tmp_path, monkeypatch):
    install_transport(monkeypatch, lambda index: fake_response())
    install_rotation(monkeypatch, keys=("k1",))

    def factory(case, binding):
        return campaign.DeepSeekCampaignProvider(**provider_kwargs())
    def fake_propose(provider, *, root_objective, model, execution_binding,
                     authoritative_context=None, shared_turn=False, cancelled=None):
        provider.complete(
            conversation_id="conv-1",
            model=model,
            messages=[{"role": "user", "content": "synthetic prompt"}],
            output_schema={
                "type": "object",
                "properties": {"root_objective": {"type": "string"}},
            },
            planning_only=True,
            timeout=180,
        )
        generation = {
            "attempts": [
                {
                    "index": 1,
                    "proposal": {"root_objective": root_objective},
                    "errors": ["invalid_model_json"],
                }
            ],
            "valid": False,
        }
        raise ContractGenerationError(("invalid_model_json",), generation)

    monkeypatch.setattr(campaign, "propose_execution_contract_v2", fake_propose)
    episode = campaign.run_case(
        fake_cases()[0],
        minimal_plan(),
        case_index=0,
        plan_sha="a" * 64,
        provider_factory=factory,
        gate=lambda: None,
        episodes_dir=tmp_path / "episodes",
    )
    assert episode["outcome"] == "protocol_error"
    assert episode["error"] == {
        "class": "ContractGenerationError",
        "category": "protocol_error",
        "status": None,
    }
    assert episode["errors"] == ["invalid_model_json"]
    assert episode["generation"]["attempts"][0]["errors"] == ["invalid_model_json"]
    assert episode["initial_proposal"] == {"root_objective": "Core objective 0"}
    assert episode["final_proposal"] == {"root_objective": "Core objective 0"}
    assert episode["logical_calls"] == 1
    assert episode["network_attempts"] == 1
    trace = episode["calltrace"][0]
    assert trace["kind"] == "proposal"
    assert trace["messages"][0]["role"] == "system"
    assert "JSON SCHEMA" in trace["messages"][0]["content"]
    assert trace["messages"][1]["content"] == "synthetic prompt"
    assert trace["response"]["text"] == '{"ok": true}'
    assert trace["response"]["usage"]["total_tokens"] == 18
    assert "REF-CORE-0" not in json.dumps(episode)


def test_semantic_and_protocol_contract_errors_are_not_conflated():
    assert (
        campaign.classify_contract_errors(("root_completion_obligation_uncovered",))
        == "semantic_refusal"
    )
    assert (
        campaign.classify_contract_errors(("completion_obligation_mismatch",))
        == "semantic_refusal"
    )
    assert campaign.classify_contract_errors(("invalid_model_json",)) == "protocol_error"
    assert (
        campaign.classify_contract_errors(
            ("invalid_closed_contract_shape", "completion_obligation_mismatch")
        )
        == "protocol_error"
    )
    assert (
        campaign.classify_contract_errors(("completion_review_provider_failure",))
        == "protocol_error"
    )


def test_unexpected_exception_is_sanitized_without_message(tmp_path, monkeypatch):
    def explode(*_args, **_kwargs):
        raise RuntimeError("sk-SECRET-LEAK raw provider body")

    monkeypatch.setattr(campaign, "propose_execution_contract_v2", explode)
    episode = campaign.run_case(
        fake_cases()[0],
        minimal_plan(),
        case_index=0,
        plan_sha="a" * 64,
        provider_factory=lambda case, binding: campaign.DeepSeekCampaignProvider(
            **provider_kwargs()
        ),
        gate=lambda: None,
        episodes_dir=tmp_path / "episodes",
    )
    text = json.dumps(episode)
    assert "sk-SECRET-LEAK" not in text
    assert "raw provider body" not in text
    assert episode["outcome"] == "transport_error"
    assert episode["error"]["class"] == "RuntimeError"


def test_embedded_reference_blocks_the_case_before_any_call(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(campaign, "propose_execution_contract_v2", lambda *a, **k: calls.append(1))
    case = {
        "id": "core-00",
        "track": "core",
        "stratum": "s0",
        "objective": "do the thing",
        "context": {"note": "REF-LEAK-1"},
        "reference": "REF-LEAK-1",
    }
    episode = campaign.run_case(
        case,
        minimal_plan(),
        case_index=0,
        plan_sha="a" * 64,
        provider_factory=lambda case, binding: campaign.DeepSeekCampaignProvider(
            **provider_kwargs()
        ),
        gate=lambda: None,
        episodes_dir=tmp_path / "episodes",
    )
    assert calls == []
    assert episode["outcome"] == "reference_leak"
    assert episode["error"]["category"] == "reference_leak"
    assert "REF-LEAK-1" not in json.dumps(episode)


def test_case_reference_is_excluded_from_model_context(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(campaign, "propose_execution_contract_v2", success_proposer(seen))
    episode = campaign.run_case(
        fake_cases()[0],
        minimal_plan(),
        case_index=0,
        plan_sha="a" * 64,
        provider_factory=lambda case, binding: campaign.DeepSeekCampaignProvider(
            **provider_kwargs()
        ),
        gate=lambda: None,
        episodes_dir=tmp_path / "episodes",
    )
    assert episode["outcome"] == "completed"
    sent = json.dumps(seen[0])
    assert "REF-CORE-0" not in sent
    assert "reference" not in seen[0]["context"]
    assert seen[0]["shared_turn"] is False


def test_deepseek_reasoning_mapping_with_explicit_settings():
    settings = {"reasoning": {"default": "max", "providers": {}, "models": {}}}
    assert build_reasoning_kwargs(
        "deepseek", "deepseek-flash", settings
    ) == FAKE_ROUTE["reasoning_kwargs"]


# ── safepreflight and import isolation ─────────────────────────────────────


def test_preflight_prints_only_safe_fields_without_network(monkeypatch, capsys):
    monkeypatch.setattr(
        campaign, "resolve_route", lambda settings=None: copy.deepcopy(FAKE_ROUTE)
    )
    monkeypatch.setattr(campaign, "credential_present", lambda provider: False)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("preflight must not build a client")

    monkeypatch.setattr(campaign, "build_client", forbidden)
    assert campaign.main(["preflight"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert set(payload) == {
        "route",
        "credential_present",
        "production_transport_available",
    }
    assert payload["credential_present"] is False
    assert payload["production_transport_available"] is False
    assert payload["route"]["provider_id"] == "deepseek"
    assert payload["route"]["model_id"] == "deepseek-flash"
    assert payload["route"]["effective_reasoning"] == "max"


def test_import_does_not_load_heavy_runtime():
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]); import campaign; "
        "print(','.join(m for m in ('osia.agent', 'osia.main', 'openai') "
        "if m in sys.modules))"
    )
    result = subprocess.run(
        [sys.executable, "-c", script, str(HERE)],
        capture_output=True,
        text=True,
        cwd=str(campaign.ROOT),
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""


@pytest.mark.parametrize("endpoint", [
    "http://api.deepseek.com", "https://api.deepseek.com:8443",
    "https://api.deepseek.com/other", "https://api.deepseek.com/?key=secret",
    "https://user:secret@api.deepseek.com", "https://other.example/v1",
])
def test_endpoint_restriction_rejects_unfrozen_destinations(endpoint):
    with pytest.raises(campaign.CampaignTransportError):
        campaign.validate_official_endpoint(endpoint)


@pytest.mark.parametrize("model", ["", "unexpected-model"])
def test_effective_model_missing_or_changed_is_rejected(monkeypatch, model):
    install_transport(monkeypatch, lambda index: fake_response(model=model))
    install_rotation(monkeypatch)
    provider = campaign.DeepSeekCampaignProvider(**provider_kwargs())
    with pytest.raises(campaign.ProviderOutcomeRejected):
        complete_once(provider)


def test_reasoning_cannot_smuggle_tools():
    with pytest.raises(campaign.CampaignTransportError):
        campaign.DeepSeekCampaignProvider(model="deepseek-flash", reasoning_kwargs={"tools": []})
    with pytest.raises(campaign.CampaignTransportError):
        campaign.DeepSeekCampaignProvider(model="deepseek-flash", reasoning_kwargs={"extra_body": {"tools": []}})


def test_systemic_http_failure_preserves_all_cases_and_stops_new_requests(tmp_path, stubbed):
    stubbed.setattr(campaign, "credential_present", lambda provider: True)
    class NoBalance(Exception):
        status_code = 402
    def unavailable(*args, **kwargs):
        raise NoBalance("secret body must never be logged")
    stubbed.setattr(campaign, "propose_execution_contract_v2", unavailable)
    output, plan = prepare_directory(tmp_path)
    manifest = campaign.run_campaign(output, live=True)
    assert manifest["infrastructure_stop"] is True
    assert manifest["episodes_recorded"] == 88
    assert manifest["counts"]["infrastructure_not_run"] >= 84
    assert len(manifest["episode_sha256"]) == 88
    assert all(manifest["integrity"].values())


@pytest.mark.parametrize("status", [401, 403])
def test_real_rotation_auth_failure_survives_cap_and_stops_campaign(tmp_path, stubbed, status):
    import osia.utils.key_chain as chain

    stubbed.setattr(campaign, "credential_present", lambda provider: True)
    stubbed.setattr(chain, "_resolve_keys", lambda provider: ["fake-one", "fake-two", "fake-three"])
    stubbed.setattr(chain, "_live_indices", lambda *args: ([0, 1, 2], []))
    stubbed.setattr(chain, "_park_key", lambda *args: None)
    stubbed.setattr(chain, "_clear_key", lambda *args: None)
    class AuthenticationFailure(Exception):
        status_code = status
    def network(self, key, call):
        raise AuthenticationFailure("never serialize this body")
    stubbed.setattr(campaign.DeepSeekCampaignProvider, "_network", network)
    def compile_one(provider, **kwargs):
        complete_once(provider)
        raise AssertionError("cannot reach success")
    stubbed.setattr(campaign, "propose_execution_contract_v2", compile_one)
    output, _ = prepare_directory(tmp_path)
    manifest = campaign.run_campaign(output, live=True)
    assert manifest["infrastructure_stop"] is True
    assert manifest["counts"]["infrastructure_not_run"] >= 84
    episodes = [json.loads(path.read_text(encoding="utf-8")) for path in (output / "episodes").glob("*.json")]
    capped = [episode for episode in episodes if "transport_attempt_cap_denied" in episode["errors"]]
    assert capped and all(episode["error"]["status"] == status for episode in capped)
    assert all(episode["network_attempts"] <= 2 for episode in episodes)
