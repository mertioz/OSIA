"""Private V3 adapter tests. Provider transport/settings are mocked; no live calls."""
from __future__ import annotations

import copy
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import uuid

import pytest

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("_v3_acquire_test_" + uuid.uuid4().hex, HERE / "acquire.py")
acquire = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = acquire
_previous = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    _spec.loader.exec_module(acquire)
finally:
    sys.dont_write_bytecode = _previous
a = acquire.bookkeeping
factory = a.load_private(HERE / "test_adjudication.py")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("network forbidden in V3 adapter tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)


@pytest.fixture
def env(tmp_path, monkeypatch):
    env = factory.evidence_env(a, tmp_path, monkeypatch)
    monkeypatch.setattr(acquire, "HERE", env.root)
    engine = acquire._engine(env.root)
    monkeypatch.setattr(acquire, "_engine", lambda root: engine)
    env.engine, env.legacy = engine, engine.legacy
    env.output = env.root / "reserved24"
    route = {**engine.EXPECTED_ROUTE, "reasoning_kwargs": copy.deepcopy(engine.EXPECTED_KWARGS),
             "endpoint_host": "api.deepseek.com", "credential_present": True}
    monkeypatch.setattr(engine.legacy, "resolve_route", lambda: copy.deepcopy(route))
    monkeypatch.setattr(engine.legacy, "endpoint_url_for", lambda provider: "https://api.deepseek.com/v1")

    def forbidden(*args, **kwargs):
        pytest.fail("unmocked provider/settings call")

    for name in ("build_client", "with_key_rotation", "credential_present", "_corpus_module", "load_settings"):
        monkeypatch.setattr(engine.legacy, name, forbidden)
    # Reproduce V2's original-215 inventory in the isolated test tree only.
    project = env.root.parents[1]
    (project / "osia").mkdir()
    sources = {}
    for i in range(215):
        relative = f"osia/test_source_{i}.py"
        (project / relative).write_text(f"VALUE = {i}\n", encoding="utf-8")
        sources[relative] = a.file_hash(project / relative)
    old = project / "benchmarks" / "wor295-prospective" / "campaign-1"
    old.mkdir(parents=True)
    content = engine._canonical({"frozen_sources": sources})
    (old / "plan.json").write_bytes(content)
    (old / "plan.sha256").write_text(a.file_hash(old / "plan.json"), encoding="utf-8")
    for name in ("wor295-route-resumption", "wor295-reference-v2"):
        archive = env.root.parent / name
        archive.mkdir()
        factory.save(archive / "untouched.json", {"historical": name})
    return env


@pytest.fixture
def transport(env, monkeypatch):
    seen = []
    legacy = env.legacy
    monkeypatch.setattr(legacy, "with_key_rotation", lambda provider, fn, **kwargs: fn("fake-key"))

    def client(api_key, base_url, timeout):
        assert api_key == "fake-key" and timeout == 180

        def create(**kwargs):
            seen.append(copy.deepcopy(kwargs))
            objective = kwargs["messages"][-1]["content"].split("\nEXACT USER OBJECTIVE:\n", 1)[1].split("\nAUTHORITATIVE CONTEXT:\n", 1)[0]
            return SimpleNamespace(model="deepseek-flash", id="fake-response", usage=None,
                choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(
                    content=json.dumps({"root_objective": objective, "goals": []}),
                    tool_calls=None, refusal=None, function_call=None))])

        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)), close=lambda: None)

    def compiler(provider, *, root_objective, model, execution_binding, authoritative_context, shared_turn):
        assert shared_turn is False
        result = provider.complete(conversation_id="test-" + execution_binding["request_id"], model=model,
            messages=[{"role": "user", "content": "Test compiler\nEXACT USER OBJECTIVE:\n" + root_objective
                       + "\nAUTHORITATIVE CONTEXT:\n" + json.dumps(authoritative_context)}],
            output_schema={"type": "object", "properties": {"root_objective": {"type": "string", "enum": [root_objective]}}},
            planning_only=True, timeout=180)
        proposal = json.loads(result.text)
        return SimpleNamespace(to_dict=lambda: {**proposal, "execution_binding": execution_binding}), {
            "generation": {"attempts": [{"proposal": proposal}], "valid": True}}

    monkeypatch.setattr(legacy, "build_client", client)
    monkeypatch.setattr(legacy, "propose_execution_contract_v2", compiler)
    return seen


def test_private_engine_does_not_mutate_v2_module_globals(env):
    original = a.load_private(a.V2 / "acquire.py")
    assert original.KIND == "wor295-reference-v2-acquisition" and original.SEED == 295302
    assert env.engine.KIND == acquire.KIND and env.engine.SEED == 295303
    assert env.engine.legacy is not original.legacy
    assert env.engine._readiness is acquire._readiness
    assert original._readiness is not acquire._readiness


def test_source_inventory_preserves_215_and_v2_archives_excludes_caches(env):
    archive = env.root.parent / "wor295-reference-v2"
    (archive / "orphan.pyc").write_bytes(b"ignored cache")
    sources = acquire.source_inventory(env.root)
    assert len([p for p in sources if p.startswith("osia/")]) == 215
    assert "benchmarks/wor295-reference-v2/untouched.json" in sources
    assert not any(p.endswith(".pyc") for p in sources)
    plan = acquire.prepare("reserved24", root=env.root)
    assert plan["frozen_sources"] == sources
    factory.save(archive / "late.json", {"changed": True})
    with pytest.raises(acquire.AcquisitionError, match="source_inventory_changed"):
        acquire.run_campaign("reserved24", root=env.root, live=True)
    assert not (env.output / "manifest.json").exists()


@pytest.mark.parametrize("mutation", ["boolean", "missing_assessments", "packet", "consensus", "source", "rubric", "fixture"])
def test_unqualified_refusal_before_directory_or_provider_even_after_reseal(env, monkeypatch, mutation):
    monkeypatch.setattr(env.engine, "_route", lambda: pytest.fail("route accessed before qualification"))
    if mutation == "boolean":
        factory.save(env.root / "readiness.json", {"ready_for_acquisition": True, "gates": {"all": True}})
    elif mutation in {"rubric", "fixture"}:
        name = "RUBRIC.md" if mutation == "rubric" else "fixtures.py"
        (env.root / name).write_text("post-freeze changed input", encoding="utf-8")
    elif mutation == "source":
        env.source["case_ids"].pop()
        factory.save(env.root / "source-review.json", env.source)
    elif mutation == "packet":
        env.packet["items"].pop()
        factory.save(env.root / "calibration-packet.json", env.packet)
        env.frozen["packet_sha256"] = a.digest(env.packet)
        env.frozen["files"]["calibration-packet.json"] = a.file_hash(env.root / "calibration-packet.json")
        factory.save(env.root / "freeze.json", env.frozen)
        for review in env.reviews:
            review["packet_sha256"] = a.digest(env.packet)
    elif mutation == "consensus":
        row = env.reviews[1]["assessments"][15]
        row["obligations"][0]["status"] = "supported"
        row["extra_semantics"]["status"] = "contradiction"
        row["witnesses"] = [factory.witness("extra_semantics")]
    else:
        env.reviews[0].pop("assessments")
        env.reviews[0]["passed"] = True
    if mutation != "boolean":
        for name, review in zip(("calibration-a.json", "calibration-b.json"), env.reviews):
            factory.save(env.root / name, review)
        factory.bind_audits(a, env.root, env.packet, env.reviews, env.frozen)
        forged = a.build_readiness(env.root)
        forged["ready_for_acquisition"] = True
        forged["gates"] = {key: True for key in forged["gates"]}
        if "calibration" in forged:
            forged["calibration"]["passed"] = True
        factory.save(env.root / "readiness.json", forged)
    with pytest.raises(acquire.AcquisitionError, match="readiness"):
        acquire.prepare("reserved24", root=env.root)
    assert not env.output.exists()


@pytest.mark.parametrize("replace_active", [False, True], ids=["old40_packet", "old40_pool"])
def test_old_forty_control_evidence_refuses_acquisition_even_resealed(env, monkeypatch, replace_active):
    factory.reseal_old_pool(a, env, replace_active=replace_active)
    monkeypatch.setattr(env.engine, "_route", lambda: pytest.fail("route accessed for excluded controls"))
    monkeypatch.setattr(env.legacy, "make_provider_factory", lambda *args: pytest.fail("provider created for excluded controls"))
    with pytest.raises(acquire.AcquisitionError, match="^readiness_not_qualified$"):
        acquire.prepare("reserved24", root=env.root)
    assert not env.output.exists()


def test_stored_readiness_must_exactly_equal_recomputation(env):
    assert acquire._readiness(env.root) == env.readiness
    env.readiness["invented_extra_boolean"] = True
    factory.save(env.root / "readiness.json", env.readiness)
    with pytest.raises(acquire.AcquisitionError, match="snapshot_mismatch"):
        acquire._readiness(env.root)


@pytest.mark.parametrize("mutation", ["malformed", "list", "missing", "oserror"])
def test_unreadable_readiness_snapshot_refuses_typed_before_directory_or_provider(env, monkeypatch, mutation):
    path = env.root / "readiness.json"
    if mutation == "malformed":
        path.write_text('{"sensitive-test-content":', encoding="utf-8")
    elif mutation == "list":
        factory.save(path, [])
    elif mutation == "missing":
        path.rename(env.root / "readiness.saved")
    else:
        original_read = a.read_json

        def read_json(candidate):
            if Path(candidate) == path:
                raise OSError("sensitive-test-content")
            return original_read(candidate)

        monkeypatch.setattr(a, "read_json", read_json)
    assert a.build_readiness(env.root)["ready_for_acquisition"] is True
    monkeypatch.setattr(env.engine, "_route", lambda: pytest.fail("route accessed before snapshot validation"))
    monkeypatch.setattr(env.legacy, "make_provider_factory", lambda *args: pytest.fail("provider created before snapshot validation"))
    with pytest.raises(acquire.AcquisitionError, match="^readiness_unreadable$"):
        acquire.prepare("reserved24", root=env.root)
    assert not env.output.exists()


def test_review_byte_drift_invalidates_snapshot_even_if_json_unchanged(env):
    path = env.root / "calibration-a.json"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(acquire.AcquisitionError, match="snapshot_mismatch"):
        acquire._readiness(env.root)


@pytest.mark.parametrize("output", ["batch", "../reserved24", "judgments/reserved24"])
def test_only_reserved24_immediate_child_is_allowed(env, output):
    with pytest.raises(acquire.AcquisitionError):
        acquire.prepare(output, root=env.root)
    assert not env.output.exists()


def test_wrong_root_refused_without_creating_output(tmp_path):
    with pytest.raises(acquire.AcquisitionError, match="v3_root"):
        acquire.prepare("reserved24", root=tmp_path)
    assert not (tmp_path / "reserved24").exists()


def test_reserved_payload_exactness_and_inherited_policy_offline(env, transport, monkeypatch):
    before = acquire.source_inventory(env.root)
    plan = acquire.prepare("reserved24", root=env.root)
    original = a.load_private(a.V2 / "fixtures.py")
    assert plan["cases"] == env.cases != original.evaluation_cases()
    assert [original.public_case(case) for case in plan["cases"]] == [
        original.public_case(case) for case in original.evaluation_cases()]
    assert plan["policy"]["workers"] == 4
    assert plan["policy"]["max_logical_calls_per_case"] == 4
    assert plan["policy"]["max_network_attempts_per_logical_call"] == 2
    assert plan["policy"]["per_logical_call_timeout_seconds"] == 180
    assert plan["policy"]["wall_budget_seconds"] == 1800
    assert plan["policy"]["wall_budget_checked_at"] == "between_requests"
    assert plan["policy"]["sdk_max_retries"] == 0
    manifest = acquire.run_campaign("reserved24", root=env.root, live=True)
    assert manifest["status"] == "completed", manifest
    assert manifest["episodes_recorded"] == 24
    assert len(transport) == manifest["logical_calls"] == manifest["network_attempts"] == 24
    expected = {(case["objective"], json.dumps(case["context"])) for case in env.cases}
    actual = set()
    for call in transport:
        body = call["messages"][-1]["content"]
        objective, rest = body.split("\nEXACT USER OBJECTIVE:\n", 1)[1].split("\nAUTHORITATIVE CONTEXT:\n", 1)
        context, _ = json.JSONDecoder().raw_decode(rest)
        actual.add((objective, json.dumps(context)))
        assert call["extra_body"] == env.engine.EXPECTED_KWARGS["extra_body"]
        assert call["timeout"] == 180
    assert actual == expected
    assert "Synthetic source-only ledger repair" not in json.dumps(transport)
    assert acquire.source_inventory(env.root) == before
    monkeypatch.setattr(env.legacy, "resolve_route", lambda: pytest.fail("offline read accessed route"))
    loaded = acquire.load_campaign("reserved24", root=env.root)
    assert loaded[0] == plan and loaded[2] == manifest and len(loaded[1]) == 24
    a.write_new("judgments/analysis.json", {"test": True}, root=env.root, post_acquisition=True)
    assert acquire.load_campaign("reserved24", root=env.root)[2] == manifest


def test_pre_run_readiness_recomputed_and_manifest_exclusive(env, monkeypatch):
    acquire.prepare("reserved24", root=env.root)
    env.reviews[0].pop("assessments")
    factory.save(env.root / "calibration-a.json", env.reviews[0])
    monkeypatch.setattr(env.legacy, "make_provider_factory", lambda *args: pytest.fail("provider created unqualified"))
    with pytest.raises(acquire.AcquisitionError, match="readiness"):
        acquire.run_campaign("reserved24", root=env.root, live=True)
    assert not (env.output / "manifest.json").exists()


@pytest.mark.parametrize("field", ["id", "track", "stratum", "objective", "context"])
def test_acquisition_cases_reject_changed_public_fields(env, field):
    env.cases[0][field] = {"required_application": "Changed app"} if field == "context" else "changed"
    with pytest.raises(acquire.AcquisitionError, match="reserved24_changed"):
        env.engine._cases(env.root)
    assert not env.output.exists()


def test_postfreeze_ledger_drift_refuses_before_provider_or_manifest(env, monkeypatch):
    acquire.prepare("reserved24", root=env.root)
    env.cases[0]["reference"]["obligations"][0]["text"] += " Changed after freeze."
    monkeypatch.setattr(env.legacy, "make_provider_factory", lambda *args: pytest.fail("provider created after ledger drift"))
    with pytest.raises(acquire.AcquisitionError, match="readiness_not_qualified"):
        acquire.run_campaign("reserved24", root=env.root, live=True)
    assert not (env.output / "manifest.json").exists()


def test_no_live_opt_in_and_no_overwrite(env):
    acquire.prepare("reserved24", root=env.root)
    with pytest.raises(acquire.AcquisitionError, match="live_flag"):
        acquire.run_campaign("reserved24", root=env.root)
    with pytest.raises(acquire.AcquisitionError, match="already_exists"):
        acquire.prepare("reserved24", root=env.root)
    assert not (env.output / "manifest.json").exists()


def test_hardlinks_and_reparse_points_rejected(env, monkeypatch):
    acquire.prepare("reserved24", root=env.root)
    os.link(env.output / "plan.json", env.output / "alias.json")
    with pytest.raises(acquire.AcquisitionError, match="hardlinked"):
        acquire.run_campaign("reserved24", root=env.root, live=True)
    original = Path.lstat

    def reparse(path, *args, **kwargs):
        info = original(path, *args, **kwargs)
        if path == env.root:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
        return info

    monkeypatch.setattr(Path, "lstat", reparse)
    with pytest.raises((ValueError, acquire.AcquisitionError), match="linked"):
        acquire._readiness(env.root)
