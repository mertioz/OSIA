"""No-network acquisition tests; every artifact is inside pytest's temporary root."""
from __future__ import annotations

import copy
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("_wor295_reference_v2_acquire_tests", HERE / "acquire.py")
acquire = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = acquire
SPEC.loader.exec_module(acquire)
legacy = acquire.legacy


def write_json(path, value):
    path.write_bytes(acquire._canonical(value))


def reseal(output, name, value):
    write_json(output / (name + ".json"), value)
    (output / (name + ".sha256")).write_text(acquire._digest(value) + "\n", encoding="utf-8")


def write_bound_readiness(root, cases, records):
    fixture_sha = acquire._file_hash(root / "fixtures.py")
    rubric_sha = acquire._file_hash(root / "RUBRIC.md")
    packet = {"rubric_sha256": rubric_sha, "items": [
        {"item_id": record["id"], "reference": {"obligations": [], "target_resolution": "unique"}}
        for record in records]}
    packet_sha = acquire._digest(packet)
    reviews = [{"reviewer": name, "packet_sha256": packet_sha} for name in ("A", "B")]
    source = {"approved": True, "fixture_sha256": fixture_sha, "case_ids": [case["id"] for case in cases],
              "calibration_ids": [record["id"] for record in records], "blocking_findings": []}
    filenames = {"packet": "packet.json", "review_a": "review-a.json",
                 "review_b": "review-b.json", "source_review": "source-review.json"}
    for key, value in zip(("packet", "review_a", "review_b", "source_review"), (packet, *reviews, source)):
        write_json(root / filenames[key], value)
    certificate = {
        "ready_for_acquisition": True,
        "gates": {key: True for key in ("calibration_passed", "source_review_approved", "source_fixture_unchanged",
                                       "source_review_case_inventory", "source_review_control_inventory",
                                       "source_review_no_blocking_findings", "author_notes_excluded")},
        "calibration": {"passed": True, "controls": 36, "packet_sha256": packet_sha,
                        "reviewers": ["A", "B"], "mismatches": []},
        "fixture_sha256": fixture_sha, "rubric_sha256": rubric_sha,
        "adjudication_sha256": acquire._file_hash(root / "adjudication.py"),
        "evaluation_cases_sha256": acquire._digest(cases), "calibration_records_sha256": acquire._digest(records),
        "review_a_sha256": acquire._digest(reviews[0]), "review_b_sha256": acquire._digest(reviews[1]),
        "source_review_sha256": acquire._digest(source), "evidence_files": filenames,
    }
    write_json(root / "readiness.json", certificate)
    return certificate


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Network/credential transport must be explicitly mocked")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(legacy, "build_client", forbidden)
    monkeypatch.setattr(legacy, "with_key_rotation", forbidden)
    monkeypatch.setattr(legacy, "credential_present", forbidden)
    monkeypatch.setattr(legacy, "_corpus_module", forbidden)
    monkeypatch.setattr(legacy, "load_settings", forbidden)


@pytest.fixture
def env(tmp_path, monkeypatch):
    project = tmp_path / "project"
    root = project / "benchmarks/wor295-reference-v2"
    root.mkdir(parents=True)
    old = project / "benchmarks/wor295-prospective/campaign-1"
    old.mkdir(parents=True)
    resumed = project / "benchmarks/wor295-route-resumption"
    resumed.mkdir()
    (project / "osia").mkdir()
    sources = {}
    for index in range(215):
        relative = f"osia/source{index}.py"
        path = project / relative
        path.write_text(f"VALUE = {index}\n", encoding="utf-8")
        sources[relative] = acquire._file_hash(path)
    historical_plan = {"frozen_sources": sources}
    reseal(old, "plan", historical_plan)
    write_json(old / "old-report.json", {"old": True})
    (resumed / "REPORT.md").write_text("Historical report", encoding="utf-8")
    for name in ("PROTOCOL.md", "RUBRIC.md", "fixtures.py", "adjudication.py", "acquire.py", "test_acquire.py"):
        (root / name).write_text("# frozen test input\n", encoding="utf-8")
    write_json(root / "arbitrary-parent-preflight.json", {"preflight": True})
    cases = [{"id": f"case-{i:02d}", "track": "evaluation", "stratum": "test",
              "cluster_id": f"cluster-{i // 2}", "objective": f"Observe record {i}",
              "context": {"required_application": "Example"},
              "reference": {"private": f"SECRET-REF-{i}"}} for i in range(24)]
    records = [{"id": f"control-{i:02d}"} for i in range(36)]
    certificate = write_bound_readiness(root, cases, records)
    fixtures = SimpleNamespace(evaluation_cases=lambda: copy.deepcopy(cases),
                               calibration_records=lambda: copy.deepcopy(records),
                               public_case=lambda c: {k: copy.deepcopy(c[k]) for k in acquire.PUBLIC_FIELDS})
    monkeypatch.setattr(acquire, "_fixtures", lambda root: fixtures)
    route = {**acquire.EXPECTED_ROUTE, "reasoning_kwargs": copy.deepcopy(acquire.EXPECTED_KWARGS),
             "endpoint_host": "api.deepseek.com", "credential_present": True,
             "source_route_context": {"never_serialize": "SECRET-SETTINGS"}}
    monkeypatch.setattr(legacy, "resolve_route", lambda: copy.deepcopy(route))
    monkeypatch.setattr(legacy, "endpoint_url_for", lambda provider: "https://api.deepseek.com/v1")
    return SimpleNamespace(project=project, root=root, old=old, resumed=resumed, cases=cases,
                           route=route, fixtures=fixtures, records=records, certificate=certificate, output=root / "batch")


@pytest.fixture
def transport(monkeypatch):
    seen = {"plans": [], "cases": [], "wire": []}
    original_factory = legacy.make_provider_factory

    def factory(plan, gate):
        seen["plans"].append(copy.deepcopy(plan))
        inner = original_factory(plan, gate)

        def construct(case, binding):
            seen["cases"].append(copy.deepcopy(case))
            return inner(case, binding)

        return construct

    monkeypatch.setattr(legacy, "make_provider_factory", factory)
    monkeypatch.setattr(legacy, "with_key_rotation", lambda provider, fn, **kwargs: fn("fake-key"))

    def client(api_key, base_url, timeout):
        assert api_key == "fake-key"
        assert base_url == "https://api.deepseek.com/v1"
        assert timeout == 180

        def create(**kwargs):
            seen["wire"].append(copy.deepcopy(kwargs))
            objective = kwargs["messages"][-1]["content"].split("\nEXACT USER OBJECTIVE:\n", 1)[1].split("\nAUTHORITATIVE CONTEXT:\n", 1)[0]
            proposal = {"root_objective": objective, "goals": []}
            return SimpleNamespace(model="deepseek-flash", id="response-fake",
                                   choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(
                                       content=json.dumps(proposal), tool_calls=None, refusal=None, function_call=None))],
                                   usage=None)

        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)), close=lambda: None)

    monkeypatch.setattr(legacy, "build_client", client)

    def compiler(provider, *, root_objective, model, execution_binding, authoritative_context, shared_turn):
        assert shared_turn is False
        result = provider.complete(conversation_id="compiler-" + execution_binding["request_id"], model=model,
                                   messages=[{"role": "user", "content": "Test compiler\nEXACT USER OBJECTIVE:\n" + root_objective
                                              + "\nAUTHORITATIVE CONTEXT:\n" + json.dumps(authoritative_context)}],
                                   output_schema={"type": "object", "properties": {"root_objective": {"type": "string", "enum": [root_objective]}}},
                                   planning_only=True, timeout=180)
        proposal = json.loads(result.text)
        return SimpleNamespace(to_dict=lambda: {**proposal, "execution_binding": execution_binding}), {
            "generation": {"attempts": [{"proposal": proposal}], "valid": True}}

    monkeypatch.setattr(legacy, "propose_execution_contract_v2", compiler)
    return seen


def completed(env):
    acquire.prepare(env.output, root=env.root)
    manifest = acquire.run_campaign(env.output, root=env.root, live=True)
    assert manifest["status"] == "completed", manifest
    return acquire.load_campaign(env.output, root=env.root)


def test_isolated_import_does_not_use_campaign_or_corpus():
    assert legacy.__name__.startswith("_wor295_reference_v2_legacy_")
    assert sys.modules[legacy.__name__] is legacy
    assert legacy.CampaignResult.__module__ == legacy.__name__
    assert legacy is not sys.modules.get("campaign")


def test_prepare_freezes_every_source_and_evidence_without_calls(env):
    before = acquire.source_inventory(env.root)
    plan = acquire.prepare(env.output, root=env.root)
    assert plan["frozen_sources"] == before == acquire.source_inventory(env.root)
    assert len([p for p in before if p.startswith("osia/")]) == 215
    assert any(p.endswith("old-report.json") for p in before)
    assert any(p.endswith("arbitrary-parent-preflight.json") for p in before)
    assert any(p.endswith("RUBRIC.md") for p in before)
    assert plan["case_order"] == legacy.deterministic_order(env.cases, acquire.SEED)
    assert len(set(plan["case_order"])) == 24
    assert plan["route"]["reasoning_kwargs"] == acquire.EXPECTED_KWARGS
    assert "SECRET-SETTINGS" not in json.dumps(plan)
    assert set(env.output.iterdir()) == {env.output / "plan.json", env.output / "plan.sha256"}
    with pytest.raises(acquire.AcquisitionError):
        acquire.prepare(env.output, root=env.root)


@pytest.mark.parametrize("ready", [False, None, "true", 1])
def test_readiness_must_be_boolean_true(env, ready):
    write_json(env.root / "readiness.json", {"ready_for_acquisition": ready})
    with pytest.raises(acquire.AcquisitionError, match="readiness"):
        acquire.prepare(env.output, root=env.root)
    assert not env.output.exists()


@pytest.mark.parametrize("mutation", ["fixture_bytes", "rubric_bytes", "adjudication_bytes", "cases", "records",
                                      "review_digest", "review_packet", "reviewer", "packet_rubric",
                                      "source_approval", "source_fixture", "source_cases", "source_controls", "source_findings"])
def test_stale_readiness_refused_before_prepare(env, mutation):
    certificate = env.certificate
    if mutation.endswith("_bytes"):
        filename = {"fixture_bytes": "fixtures.py", "rubric_bytes": "RUBRIC.md",
                    "adjudication_bytes": "adjudication.py"}[mutation]
        (env.root / filename).write_text("# changed after certification\n", encoding="utf-8")
    elif mutation == "cases":
        env.cases[0]["objective"] += " with an extra requirement"
    elif mutation == "records":
        env.records[0]["changed"] = True
    else:
        key = "source_review" if mutation.startswith("source_") else "packet" if mutation == "packet_rubric" else "review_a"
        path = env.root / certificate["evidence_files"][key]
        value = acquire._read_json(path)
        if mutation == "review_digest":
            value["new_metadata"] = "changed without recertification"
        elif mutation == "review_packet":
            value["packet_sha256"] = "0" * 64
        elif mutation == "reviewer":
            value["reviewer"] = "B"
        elif mutation == "packet_rubric":
            value["rubric_sha256"] = "0" * 64
        elif mutation == "source_approval":
            value["approved"] = False
        elif mutation == "source_fixture":
            value["fixture_sha256"] = "0" * 64
        elif mutation == "source_cases":
            value["case_ids"].pop()
        elif mutation == "source_controls":
            value["calibration_ids"][0] = value["calibration_ids"][1]
        else:
            value["blocking_findings"] = [{"blocking": True}]
        write_json(path, value)
        if key == "packet":
            certificate["calibration"]["packet_sha256"] = acquire._digest(value)
        elif mutation != "review_digest":
            # Reseal the changed evidence to exercise metadata checks, not just hashes.
            certificate[key + "_sha256"] = acquire._digest(value)
        write_json(env.root / "readiness.json", certificate)
    with pytest.raises(acquire.AcquisitionError, match="^readiness_"):
        acquire.prepare(env.output, root=env.root)
    assert not env.output.exists()


@pytest.mark.parametrize("mutation", ["bare_boolean", "missing_gate", "nonboolean_gate", "failed_calibration",
                                      "wrong_controls", "mismatches", "reviewer_summary", "escape", "absolute", "nested"])
def test_readiness_certificate_metadata_refused(env, mutation):
    certificate = env.certificate
    if mutation == "bare_boolean":
        certificate = {"ready_for_acquisition": True}
    elif mutation == "missing_gate":
        certificate["gates"].pop("calibration_passed")
    elif mutation == "nonboolean_gate":
        certificate["gates"]["source_review_approved"] = 1
    elif mutation == "failed_calibration":
        certificate["calibration"]["passed"] = False
    elif mutation == "wrong_controls":
        certificate["calibration"]["controls"] = 35
    elif mutation == "mismatches":
        certificate["calibration"]["mismatches"] = ["unresolved mismatch"]
    elif mutation == "reviewer_summary":
        certificate["calibration"]["reviewers"] = ["old-A", "old-B"]
    else:
        certificate["evidence_files"]["packet"] = {
            "escape": "../packet.json", "absolute": str(env.old / "old-report.json"), "nested": "proof/packet.json"}[mutation]
    write_json(env.root / "readiness.json", certificate)
    with pytest.raises(acquire.AcquisitionError, match="^readiness_"):
        acquire.prepare(env.output, root=env.root)
    assert not env.output.exists()


def test_current_readiness_binds_proof_and_frozen_plan(env):
    plan = acquire.prepare(env.output, root=env.root)
    assert acquire._validate_plan(env.output, env.root, current_route=True) == (plan, acquire._digest(plan))
    for filename in env.certificate["evidence_files"].values():
        relative = (env.root / filename).relative_to(env.project).as_posix()
        assert plan["frozen_sources"][relative] == acquire._file_hash(env.root / filename)
    env.records[0]["changed"] = True
    with pytest.raises(acquire.AcquisitionError, match="readiness_fixture_data_changed"):
        acquire._validate_plan(env.output, env.root, current_route=False)


@pytest.mark.parametrize("mutation", ["empty", "duplicate", "empty_objective", "leaky_projection"])
def test_invalid_cases_refused_before_reservation(env, mutation):
    if mutation == "empty":
        env.cases.clear()
    elif mutation == "duplicate":
        env.cases[1]["id"] = env.cases[0]["id"]
    elif mutation == "empty_objective":
        env.cases[0]["objective"] = ""
    else:
        env.fixtures.public_case = lambda case: copy.deepcopy(case)
    with pytest.raises(acquire.AcquisitionError):
        acquire.prepare(env.output, root=env.root)
    assert not env.output.exists()


@pytest.mark.parametrize("field,value", [("model_id", "unknown"), ("provider_id", "unknown"),
                                         ("effective_reasoning", "high"), ("reasoning_kwargs", {})])
def test_unknown_route_and_fake_max_refused(env, field, value):
    env.route[field] = value
    with pytest.raises(acquire.AcquisitionError):
        acquire.prepare(env.output, root=env.root)
    assert not env.output.exists()


@pytest.mark.parametrize("where", ["historical", "outside", "root", "nested"])
def test_output_cannot_escape_or_target_history(env, where):
    output = {"historical": env.old / "new", "outside": env.project / "escape",
              "root": env.root, "nested": env.root / "nested/batch"}[where]
    with pytest.raises(acquire.AcquisitionError):
        acquire.prepare(output, root=env.root)


def test_symlink_and_reparse_targets_rejected(env, monkeypatch):
    link = env.root / "linked"
    try:
        link.symlink_to(env.old, target_is_directory=True)
    except OSError:
        original = Path.lstat

        def reparse(path, *args, **kwargs):
            info = original(path, *args, **kwargs)
            if path == env.root:
                return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
            return info

        monkeypatch.setattr(Path, "lstat", reparse)
        link = env.root
    with pytest.raises(acquire.AcquisitionError, match="linked_path"):
        acquire.prepare(link, root=env.root)


def test_hardlinked_plan_refused(env):
    acquire.prepare(env.output, root=env.root)
    os.link(env.output / "plan.json", env.output / "alias.json")
    with pytest.raises(acquire.AcquisitionError, match="hardlinked"):
        acquire.run_campaign(env.output, live=True, root=env.root)


def test_complete_offline_load_no_reference_transport_and_no_rerun(env, transport, monkeypatch):
    plan, episodes, manifest = completed(env)
    assert len(episodes) == manifest["episodes_recorded"] == 24
    assert manifest["counts"] == {"completed": 24}
    assert manifest["logical_calls"] == manifest["network_attempts"] == 24
    assert set(transport["plans"][0]) == {"route", "policy", "reasoning_kwargs", "endpoint_host", "policy_sha256"}
    assert all(set(case) == acquire.PUBLIC_FIELDS for case in transport["cases"])
    assert "SECRET-REF" not in json.dumps(transport)
    assert all(call["extra_body"] == acquire.EXPECTED_KWARGS["extra_body"] for call in transport["wire"])
    assert all(call["timeout"] == 180 for call in transport["wire"])
    assert plan["policy"]["workers"] == 4
    assert plan["policy"]["wall_budget_hard_guarantee"] is False
    assert plan["policy"]["wall_budget_seconds"] == 1800
    monkeypatch.setattr(legacy, "resolve_route", lambda: pytest.fail("offline loader must not resolve settings"))
    assert acquire.load_campaign(env.output, root=env.root)[2] == manifest
    monkeypatch.setattr(legacy, "resolve_route", lambda: copy.deepcopy(env.route))
    before = {p.name: acquire._file_hash(p) for p in env.output.iterdir() if p.is_file()}
    with pytest.raises(acquire.AcquisitionError):
        acquire.run_campaign(env.output, live=True, root=env.root)
    assert {p.name: acquire._file_hash(p) for p in env.output.iterdir() if p.is_file()} == before


def test_run_requires_live_flag(env):
    acquire.prepare(env.output, root=env.root)
    with pytest.raises(acquire.AcquisitionError, match="live_flag"):
        acquire.run_campaign(env.output, root=env.root)
    assert not (env.output / "manifest.json").exists()


def test_bare_child_output_is_relative_to_benchmark_not_working_directory(env):
    plan = acquire.prepare("batch", root=env.root)
    assert acquire._read_json(env.output / "plan.json") == plan


@pytest.mark.parametrize("mutation", ["digest", "order", "duplicate", "objective", "policy", "kwargs"])
def test_plan_tampering_refused_before_calls(env, mutation):
    plan = acquire.prepare(env.output, root=env.root)
    if mutation == "order":
        plan["case_order"].reverse()
    elif mutation == "duplicate":
        plan["case_order"][0] = plan["case_order"][1]
    elif mutation == "objective":
        plan["cases"][0]["objective"] = "altered"
    elif mutation == "policy":
        plan["policy"]["workers"] = 5
    elif mutation == "kwargs":
        plan["route"]["reasoning_kwargs"] = {}
    if mutation == "digest":
        (env.output / "plan.json").write_bytes(b"{}")
    else:
        reseal(env.output, "plan", plan)
    with pytest.raises(acquire.AcquisitionError):
        acquire.run_campaign(env.output, root=env.root, live=True)
    assert not (env.output / "manifest.json").exists()


@pytest.mark.parametrize("mutation", ["source", "old_report", "new_historical_file", "new_evidence", "route"])
def test_pre_run_drift_refused(env, mutation):
    acquire.prepare(env.output, root=env.root)
    if mutation == "source":
        (env.project / "osia/source0.py").write_text("changed", encoding="utf-8")
    elif mutation == "old_report":
        write_json(env.old / "old-report.json", {"changed": True})
    elif mutation == "new_historical_file":
        write_json(env.resumed / "extra.json", {})
    elif mutation == "new_evidence":
        write_json(env.root / "later-calibration.json", {})
    else:
        env.route["effective_reasoning"] = "high"
    with pytest.raises(acquire.AcquisitionError):
        acquire.run_campaign(env.output, live=True, root=env.root)


def test_per_request_route_drift_globally_stops_even_if_restored(env, transport, monkeypatch):
    acquire.prepare(env.output, root=env.root)
    count = 0
    original = legacy.resolve_route

    def route():
        nonlocal count
        count += 1
        value = original()
        if count == 4:
            value["effective_reasoning"] = "high"
        return value

    monkeypatch.setattr(legacy, "resolve_route", route)
    result = acquire.run_campaign(env.output, live=True, root=env.root)
    assert result["status"] == "invalidated"
    assert result["route_drift"] is True
    assert len(list((env.output / "episodes").glob("*.json"))) == 24
    assert len(transport["wire"]) < 24
    with pytest.raises(acquire.AcquisitionError):
        acquire.load_campaign(env.output, root=env.root)


def test_post_run_source_drift_invalidates_without_overwriting_history(env, transport, monkeypatch):
    acquire.prepare(env.output, root=env.root)
    original = legacy.propose_execution_contract_v2

    def compiler(*args, **kwargs):
        (env.root / "PROTOCOL.md").write_text("changed by simulated parent", encoding="utf-8")
        return original(*args, **kwargs)

    monkeypatch.setattr(legacy, "propose_execution_contract_v2", compiler)
    manifest = acquire.run_campaign(env.output, live=True, root=env.root)
    assert manifest["status"] == "invalidated"
    assert len(manifest["episode_sha256"]) == 24
    assert manifest["error"]["class"] == "AcquisitionError"


@pytest.mark.parametrize("status", [401, 402, 403])
def test_global_stop_after_bounded_rotation_and_sanitized_errors(env, transport, monkeypatch, status):
    class HttpError(Exception):
        status_code = status

    attempts = []

    def network(self, key, call):
        attempts.append(key)
        raise HttpError("SECRET-PROVIDER-ERROR fake-key")

    def rotation(provider, fn, **kwargs):
        for index in range(10):
            try:
                return fn(f"fake-key-{index}")
            except HttpError:
                if status == 402:
                    raise

    monkeypatch.setattr(legacy.DeepSeekCampaignProvider, "_network", network)
    monkeypatch.setattr(legacy, "with_key_rotation", rotation)
    _, episodes, manifest = completed(env)
    assert manifest["infrastructure_stop"] is True
    assert any(ep["outcome"] == "infrastructure_not_run" for ep in episodes)
    assert 1 <= len(attempts) <= 8
    assert all(len(call["attempts"]) <= 2 for ep in episodes for call in ep["calltrace"])
    assert "SECRET-PROVIDER-ERROR" not in json.dumps(episodes)
    assert "fake-key" not in json.dumps(episodes)


def test_four_logical_call_limit_enforced_before_fifth_call(env, transport, monkeypatch):
    original = legacy.propose_execution_contract_v2

    def too_many(*args, **kwargs):
        for _ in range(5):
            original(*args, **kwargs)

    monkeypatch.setattr(legacy, "propose_execution_contract_v2", too_many)
    _, episodes, manifest = completed(env)
    assert manifest["logical_calls"] == 96
    assert all(ep["logical_calls"] == 4 for ep in episodes)
    assert all(ep["error"]["category"] == "logical_call_cap_exceeded" for ep in episodes)


def test_rejected_wrong_root_candidates_remain_in_denominator(env, transport, monkeypatch):
    original = legacy.propose_execution_contract_v2

    def rejected(*args, **kwargs):
        original(*args, **kwargs)
        raise legacy.ContractGenerationError(("changed_root_objective",), {
            "attempts": [{"proposal": {"root_objective": "model changed the request", "goals": []}}]})

    monkeypatch.setattr(legacy, "propose_execution_contract_v2", rejected)
    _, episodes, manifest = completed(env)
    assert manifest["counts"] == {"protocol_error": 24}
    assert all(ep["contract"] is None for ep in episodes)
    assert all(ep["initial_proposal"]["root_objective"] == "model changed the request" for ep in episodes)


def test_budget_produces_complete_not_run_episodes(env, transport, monkeypatch):
    acquire.prepare(env.output, root=env.root)
    ticks = iter([0])
    monkeypatch.setattr(acquire.time, "monotonic", lambda: next(ticks, 1801))
    manifest = acquire.run_campaign(env.output, live=True, root=env.root)
    assert manifest["counts"] == {"budget_not_run": 24}
    assert manifest["network_attempts"] == 0
    assert acquire.load_campaign(env.output, root=env.root)[2] == manifest


@pytest.mark.parametrize("mutation", ["manifest", "missing_episode", "renamed_episode", "extra_episode", "episode_hash",
                                      "objective", "context", "route", "duplicate_binding", "inventory", "wire_objective", "wire_context"])
def test_offline_verifier_rejects_artifact_tampering(env, transport, mutation):
    plan, episodes, manifest = completed(env)
    episode_dir = env.output / "episodes"
    files = sorted(episode_dir.iterdir())
    if mutation == "manifest":
        manifest["counts"] = {}
        write_json(env.output / "manifest.json", manifest)
    elif mutation == "missing_episode":
        files[0].unlink()
    elif mutation == "renamed_episode":
        files[0].rename(episode_dir / "unexpected.json")
    elif mutation == "extra_episode":
        write_json(episode_dir / "extra.json", episodes[0])
    elif mutation == "inventory":
        name = next(iter(manifest["episode_sha256"]))
        manifest["episode_sha256"]["wrong.json"] = manifest["episode_sha256"].pop(name)
        reseal(env.output, "manifest", manifest)
    else:
        episode = acquire._read_json(files[0])
        if mutation in {"episode_hash", "objective"}:
            episode["contract"]["root_objective"] = "tampered"
        elif mutation == "context":
            episode["context_sha256"] = "0" * 64
        elif mutation == "route":
            episode["route"]["model_id"] = "other"
        elif mutation == "wire_objective":
            episode["calltrace"][0]["messages"][1]["content"] = "changed objective"
        elif mutation == "wire_context":
            episode["calltrace"][0]["messages"][1]["content"] = episode["calltrace"][0]["messages"][1]["content"].replace("Example", "Other app")
        else:
            episode["binding"] = acquire._read_json(files[1])["binding"]
        write_json(files[0], episode)
        if mutation != "episode_hash":
            manifest["episode_sha256"][files[0].name] = acquire._file_hash(files[0])
            reseal(env.output, "manifest", manifest)
    with pytest.raises(acquire.AcquisitionError):
        acquire.load_campaign(env.output, root=env.root)


@pytest.mark.parametrize("path,value,code", [
    (("calltrace",), [42], "call_shape_invalid"),
    (("binding",), [], "binding_shape_invalid"),
    (("calltrace", 0, "attempts"), None, "call_attempts_shape_invalid"),
    (("calltrace", 0, "attempts"), {}, "call_attempts_shape_invalid"),
    (("calltrace", 0, "attempts"), [42], "call_attempts_shape_invalid"),
    (("calltrace", 0, "attempts", 0, "error"), 42, "attempt_metadata_shape_invalid"),
    (("calltrace", 0, "attempts", 0, "response"), [], "attempt_metadata_shape_invalid"),
    (("calltrace", 0, "response"), [], "call_response_shape_invalid"),
    (("calltrace", 0, "messages"), None, "call_messages_shape_invalid"),
    (("calltrace", 0, "messages", 0), 42, "call_messages_shape_invalid"),
    (("calltrace", 0, "messages", 1), 42, "call_messages_shape_invalid"),
    (("calltrace", 0, "messages", 1, "content"), [], "call_messages_shape_invalid"),
    (("calltrace", 0, "output_schema"), 42, "call_schema_shape_invalid"),
    (("calltrace", 0, "output_schema", "properties"), [], "call_schema_shape_invalid"),
    (("calltrace", 0, "output_schema", "properties", "root_objective"), None, "call_schema_shape_invalid"),
    (("calltrace", 0, "kind"), [], "call_kind_shape_invalid"),
    (("outcome",), [], "episode_metadata_mismatch"),
    (("errors",), None, "episode_error_shape_invalid"),
    (("error",), [], "episode_error_shape_invalid"),
])
def test_malformed_nested_episode_refused_with_fixed_code(env, transport, path, value, code):
    _, _, manifest = completed(env)
    episode_path = sorted((env.output / "episodes").iterdir())[0]
    episode = acquire._read_json(episode_path)
    target = episode
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    write_json(episode_path, episode)
    manifest["episode_sha256"][episode_path.name] = acquire._file_hash(episode_path)
    reseal(env.output, "manifest", manifest)
    with pytest.raises(acquire.AcquisitionError, match="^" + code + "$"):
        acquire.load_campaign(env.output, root=env.root)


@pytest.mark.parametrize("candidate", [42, [], {"goals": "unknown shape"}])
def test_malformed_raw_candidates_remain_unvalidated_data(env, transport, candidate):
    _, _, manifest = completed(env)
    episode_path = sorted((env.output / "episodes").iterdir())[0]
    episode = acquire._read_json(episode_path)
    episode.update(outcome="protocol_error", contract=None, initial_proposal=candidate, final_proposal=candidate)
    write_json(episode_path, episode)
    manifest["episode_sha256"][episode_path.name] = acquire._file_hash(episode_path)
    manifest["counts"] = {"completed": 23, "protocol_error": 1}
    reseal(env.output, "manifest", manifest)
    _, episodes, _ = acquire.load_campaign(env.output, root=env.root)
    assert episodes[0]["initial_proposal"] == episodes[0]["final_proposal"] == candidate


@pytest.mark.parametrize("replace", [False, True])
def test_manifest_reserved_descriptor_detects_mutation_and_never_reopens(env, transport, monkeypatch, replace):
    acquire.prepare(env.output, root=env.root)
    original = legacy.make_provider_factory

    def factory(plan, gate):
        path = env.output / "manifest.json"
        if replace:
            try:
                path.rename(env.output / "reserved-original.json")
            except PermissionError:
                pytest.skip("OS prevents replacing an open manifest")
        path.write_text("foreign content", encoding="utf-8")
        return original(plan, gate)

    monkeypatch.setattr(legacy, "make_provider_factory", factory)
    with pytest.raises(acquire.AcquisitionError, match="identity|reserved_manifest"):
        acquire.run_campaign(env.output, live=True, root=env.root)
    assert (env.output / "manifest.json").read_text(encoding="utf-8") == "foreign content"
    assert not (env.output / "manifest.sha256").exists()
