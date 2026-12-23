"""Offline preparation/verification and explicitly opted-in reference-V2 acquisition.

Only immediate child directories of this benchmark may receive artifacts. Hashes
are integrity evidence, not signatures against an adversary rewriting all files.
The HTTP timeout applies per phase/attempt; the wall budget is not a hard deadline.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys
import threading
import time
from collections import Counter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HISTORICAL = ("wor295-prospective", "wor295-route-resumption")
EXCLUDED = {"__pycache__", ".pytest_cache"}
EXPECTED_ROUTE = {"provider_id": "deepseek", "model_id": "deepseek-flash",
                  "effective_reasoning": "max"}
EXPECTED_KWARGS = {"extra_body": {"thinking": {"type": "enabled"}, "reasoning_effort": "max"}}
PUBLIC_FIELDS = {"id", "track", "stratum", "objective", "context"}
KIND = "wor295-reference-v2-acquisition"
CASE_COUNT = 24
SEED = 295302


class AcquisitionError(RuntimeError):
    """Only fixed, non-sensitive failure codes are raised by this wrapper."""


def _load_module(path: Path, purpose: str):
    name = "_wor295_reference_v2_" + purpose + "_" + hashlib.sha256(str(path).encode()).hexdigest()[:16]
    source_digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if name in sys.modules:
        if sys.modules[name].__acquisition_source_digest__ != source_digest:
            raise AcquisitionError("loaded_module_source_changed")
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise AcquisitionError("module_unavailable")
    module = importlib.util.module_from_spec(spec)
    module.__acquisition_source_digest__ = source_digest
    sys.modules[name] = module  # dataclasses require registration before execution.
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    finally:
        sys.dont_write_bytecode = previous
    return module


legacy = _load_module(ROOT / "benchmarks/wor295-prospective/campaign.py", "legacy")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _check_path(path: Path, *, missing=False):
    """Reject links, Windows junctions/reparse points and non-regular artifacts."""
    path = Path(os.path.abspath(path))
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            if missing and part == path:
                return path
            raise AcquisitionError("path_missing") from None
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise AcquisitionError("linked_path_rejected")
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise AcquisitionError("special_path_rejected")
        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise AcquisitionError("hardlinked_file_rejected")
    return path


def _output_path(output, root):
    root = _check_path(Path(root))
    output = Path(output)
    if not output.is_absolute() and output.parent == Path("."):
        output = root / output
    output = _check_path(output, missing=True)
    if output.parent != root or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", output.name):
        raise AcquisitionError("output_must_be_new_local_child")
    return output


def _identity(path):
    info = _check_path(path).stat()
    return info.st_dev, info.st_ino


def _file_hash(path):
    path = _check_path(path)
    if not path.is_file():
        raise AcquisitionError("file_required")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_json(path):
    try:
        value = json.loads(_check_path(path).read_bytes())
    except (ValueError, OSError):
        raise AcquisitionError("json_unreadable") from None
    if not isinstance(value, dict):
        raise AcquisitionError("json_object_required")
    return value


def _exclusive(path, content):
    _check_path(path, missing=True)
    with path.open("xb") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())


def _readiness(root):
    """Check current certificate bindings, not semantic truth or signatures."""
    certificate = _read_json(root / "readiness.json")
    if certificate.get("ready_for_acquisition") is not True:
        raise AcquisitionError("readiness_not_approved")
    gate_names = {"calibration_passed", "source_review_approved", "source_fixture_unchanged",
                  "source_review_case_inventory", "source_review_control_inventory",
                  "source_review_no_blocking_findings", "author_notes_excluded"}
    gates = certificate.get("gates")
    calibration = certificate.get("calibration")
    if (not isinstance(gates, dict) or set(gates) != gate_names
            or any(value is not True for value in gates.values())
            or not isinstance(calibration, dict) or calibration.get("passed") is not True
            or type(calibration.get("controls")) is not int or calibration["controls"] != 36):
        raise AcquisitionError("readiness_gates_invalid")
    for field, filename in (("fixture_sha256", "fixtures.py"), ("rubric_sha256", "RUBRIC.md"),
                            ("adjudication_sha256", "adjudication.py")):
        if certificate.get(field) != _file_hash(root / filename):
            raise AcquisitionError("readiness_source_binding_changed")
    cases = _cases(root)
    records = _fixtures(root).calibration_records()
    if (not isinstance(records, list) or len(records) != 36
            or any(not isinstance(record, dict) or not isinstance(record.get("id"), str)
                   or not record["id"].strip() for record in records)
            or len({record["id"] for record in records}) != 36):
        raise AcquisitionError("readiness_control_inventory_invalid")
    if (certificate.get("evaluation_cases_sha256") != _digest(cases)
            or certificate.get("calibration_records_sha256") != _digest(records)):
        raise AcquisitionError("readiness_fixture_data_changed")
    filenames = certificate.get("evidence_files")
    evidence_keys = {"packet", "review_a", "review_b", "source_review"}
    if (not isinstance(filenames, dict) or set(filenames) != evidence_keys
            or any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.json", name)
                   for name in filenames.values()) or len(set(filenames.values())) != 4):
        raise AcquisitionError("readiness_evidence_filename_invalid")
    evidence = {key: _read_json(root / name) for key, name in filenames.items()}
    packet = evidence["packet"]
    packet_sha = _digest(packet)
    if calibration.get("packet_sha256") != packet_sha or any(
            certificate.get(key + "_sha256") != _digest(evidence[key])
            for key in ("review_a", "review_b", "source_review")):
        raise AcquisitionError("readiness_evidence_digest_mismatch")
    if packet.get("rubric_sha256") != certificate["rubric_sha256"]:
        raise AcquisitionError("readiness_packet_rubric_changed")
    items = packet.get("items")
    if (not isinstance(items, list) or not items
            or any(not isinstance(item, dict) or not isinstance(item.get("reference"), dict)
                   or set(item["reference"]) != {"obligations", "target_resolution"} for item in items)):
        raise AcquisitionError("readiness_packet_reference_invalid")
    reviewers = []
    for key in ("review_a", "review_b"):
        review = evidence[key]
        if (review.get("packet_sha256") != packet_sha or not isinstance(review.get("reviewer"), str)
                or not review["reviewer"].strip()):
            raise AcquisitionError("readiness_review_binding_invalid")
        reviewers.append(review["reviewer"])
    if (reviewers[0].strip() == reviewers[1].strip()
            or ("reviewers" in calibration and calibration["reviewers"] != reviewers)
            or ("mismatches" in calibration and calibration["mismatches"] != [])):
        raise AcquisitionError("readiness_calibration_metadata_invalid")
    source = evidence["source_review"]
    if (source.get("approved") is not True or source.get("fixture_sha256") != certificate["fixture_sha256"]
            or source.get("blocking_findings") != []):
        raise AcquisitionError("readiness_source_review_invalid")
    for field, expected in (("case_ids", [case["id"] for case in cases]),
                            ("calibration_ids", [record["id"] for record in records])):
        actual = source.get(field)
        if (not isinstance(actual, list) or any(not isinstance(value, str) for value in actual)
                or sorted(actual) != sorted(expected)):
            raise AcquisitionError("readiness_source_review_inventory_mismatch")


def source_inventory(root=HERE):
    """Freeze the original 215 sources and *all* historical artifacts, read-only.

    Parent-owned evidence is intentionally filename-agnostic: every top-level
    JSON existing at prepare time is frozen. Outputs must be child directories.
    """
    root = _check_path(Path(root))
    project = root.parents[1]
    old_dir = project / "benchmarks/wor295-prospective/campaign-1"
    old = _read_json(old_dir / "plan.json")
    recorded = _check_path(old_dir / "plan.sha256").read_text(encoding="utf-8").strip()
    if recorded != _file_hash(old_dir / "plan.json"):
        raise AcquisitionError("historical_plan_digest_mismatch")
    historical_sources = old.get("frozen_sources")
    if not isinstance(historical_sources, dict) or len(historical_sources) != 215:
        raise AcquisitionError("historical_source_count_mismatch")
    paths = set()
    for relative, expected in historical_sources.items():
        path = Path(os.path.abspath(project / relative))
        if not path.is_relative_to(project) or _file_hash(path) != expected:
            raise AcquisitionError("historical_source_changed")
        paths.add(path)
    for name in HISTORICAL:
        directory = _check_path(project / "benchmarks" / name)
        for parent, directories, files in os.walk(directory, followlinks=False):
            directories[:] = sorted(item for item in directories if item not in EXCLUDED)
            for item in directories:
                _check_path(Path(parent) / item)
            for item in files:
                paths.add(_check_path(Path(parent) / item))
    for name in ("PROTOCOL.md", "RUBRIC.md", "readiness.json", "fixtures.py", "acquire.py"):
        paths.add(_check_path(root / name))
    for pattern in ("*.py", "*.json"):
        paths.update(_check_path(path) for path in root.glob(pattern))
    return {path.relative_to(project).as_posix(): _file_hash(path) for path in sorted(paths)}


def _fixtures(root):
    return _load_module(_check_path(root / "fixtures.py"), "fixtures")


def _cases(root):
    fixtures = _fixtures(root)
    cases = copy.deepcopy(fixtures.evaluation_cases())
    if not isinstance(cases, list) or len(cases) != CASE_COUNT:
        raise AcquisitionError("case_count_mismatch")
    ids = set()
    for case in cases:
        if not isinstance(case, dict) or set(case) != PUBLIC_FIELDS | {"cluster_id", "reference"}:
            raise AcquisitionError("case_fields_invalid")
        for key in ("id", "track", "stratum", "cluster_id", "objective"):
            if not isinstance(case[key], str) or not case[key].strip():
                raise AcquisitionError("case_field_empty")
        if case["id"] in ids or not case["reference"]:
            raise AcquisitionError("duplicate_case_or_missing_reference")
        ids.add(case["id"])
        public = {key: copy.deepcopy(case[key]) for key in PUBLIC_FIELDS}
        if fixtures.public_case(case) != public:
            raise AcquisitionError("public_projection_not_allowlisted")
        # The legacy projection also enforces application-only authoritative context.
        legacy.project_case(case)
    return cases


def _route():
    try:
        current = legacy.resolve_route()
        if any(current.get(key) != value for key, value in EXPECTED_ROUTE.items()):
            raise AcquisitionError("selected_route_not_supported")
        if current.get("reasoning_kwargs") != EXPECTED_KWARGS:
            raise AcquisitionError("effective_max_kwargs_required")
        if current.get("endpoint_host") != legacy.OFFICIAL_HOST:
            raise AcquisitionError("endpoint_not_supported")
        endpoint_hash = hashlib.sha256(legacy.endpoint_url_for("deepseek").encode()).hexdigest()
    except AcquisitionError:
        raise
    except Exception:
        raise AcquisitionError("route_unavailable") from None
    # No settings, keys or unbounded diagnostic values are serialized.
    return {**EXPECTED_ROUTE, "reasoning_kwargs": copy.deepcopy(current["reasoning_kwargs"]),
            "endpoint_host": current["endpoint_host"], "endpoint_sha256": endpoint_hash,
            "credential_present": bool(current.get("credential_present"))}


def _policy():
    return {"max_logical_calls_per_case": 4, "max_network_attempts_per_logical_call": 2,
            "per_logical_call_timeout_seconds": 180, "workers": 4,
            "wall_budget_seconds": 1800, "wall_budget_checked_at": "between_requests",
            "timeout_semantics": "per_network_attempt_http_phase_only",
            "wall_budget_hard_guarantee": False, "episode_level_retries": False,
            "systemic_failure_stop": [401, 402, 403], "sdk_max_retries": 0,
            "experimental_only": True, "production_transport_qualification": False}


def prepare(output, *, root=HERE):
    """Prepare only; readiness is certified externally by the parent protocol."""
    root = Path(root)
    output = _output_path(output, root)
    if output.exists():
        raise AcquisitionError("output_already_exists")
    _readiness(root)
    sources = source_inventory(root)
    cases = _cases(root)
    route = _route()
    plan = {"kind": KIND, "schema_version": 1, "seed": SEED, "cases": cases,
            "case_count": CASE_COUNT, "case_order": legacy.deterministic_order(cases, SEED),
            "route": route, "policy": _policy(), "frozen_sources": sources}
    if source_inventory(root) != sources:
        raise AcquisitionError("source_changed_during_prepare")
    root_identity = _identity(root)
    output.mkdir(exist_ok=False)
    if _identity(root) != root_identity:
        raise AcquisitionError("root_identity_changed")
    _exclusive(output / "plan.json", _canonical(plan))
    _exclusive(output / "plan.sha256", (_digest(plan) + "\n").encode())
    return plan


def _validate_plan(output, root, *, current_route):
    plan = _read_json(output / "plan.json")
    digest = _file_hash(output / "plan.json")
    if _check_path(output / "plan.sha256").read_text(encoding="utf-8").strip() != digest or _digest(plan) != digest:
        raise AcquisitionError("plan_digest_mismatch")
    if (plan.get("kind") != KIND or plan.get("schema_version") != 1
            or plan.get("policy") != _policy() or plan.get("seed") != SEED
            or plan.get("case_count") != CASE_COUNT):
        raise AcquisitionError("plan_policy_invalid")
    _readiness(root)
    if source_inventory(root) != plan.get("frozen_sources"):
        raise AcquisitionError("source_inventory_changed")
    cases = _cases(root)
    if plan.get("cases") != cases or plan.get("case_order") != legacy.deterministic_order(cases, SEED):
        raise AcquisitionError("cases_or_order_changed")
    route = plan.get("route") or {}
    if (any(route.get(key) != value for key, value in EXPECTED_ROUTE.items())
            or route.get("reasoning_kwargs") != EXPECTED_KWARGS
            or route.get("endpoint_host") != legacy.OFFICIAL_HOST
            or not re.fullmatch(r"[a-f0-9]{64}", str(route.get("endpoint_sha256", "")))):
        raise AcquisitionError("frozen_route_invalid")
    if current_route and _route() != route:
        raise AcquisitionError("route_changed")
    return plan, digest


def _transport_plan(plan):
    return {"route": dict(EXPECTED_ROUTE), "reasoning_kwargs": copy.deepcopy(plan["route"]["reasoning_kwargs"]),
            "endpoint_host": plan["route"]["endpoint_host"], "policy": copy.deepcopy(plan["policy"]),
            "policy_sha256": _digest(plan["policy"])}


class _GuardedProvider:
    """Composition, not mutation, of the unchanged legacy adapter."""

    def __init__(self, provider, gate, stop):
        self._provider, self._gate, self._stop = provider, gate, stop

    def __getattr__(self, name):
        return getattr(self._provider, name)

    def complete(self, **kwargs):
        self._gate()
        if len(self._provider.calls) >= 4:
            raise legacy.LogicalCallCapExceeded("logical_call_cap_exceeded")
        if kwargs.get("timeout", 180) != 180:
            raise legacy.CampaignTransportError("unexpected_timeout")
        try:
            return self._provider.complete(**kwargs)
        except Exception as exc:
            calls = self._provider.calls
            attempts = calls[-1].get("attempts", []) if calls else []
            status = (attempts[-1].get("error") or {}).get("status") if attempts else None
            if legacy.error_status(exc) in (401, 402, 403) or status in (401, 402, 403):
                self._stop.set()
            raise


def _episode_inventory(output, plan, plan_sha):
    directory = _check_path(output / "episodes")
    cases = {case["id"]: case for case in plan["cases"]}
    names = [legacy.episode_filename(i, cid) for i, cid in enumerate(plan["case_order"])]
    if {path.name for path in directory.iterdir()} != set(names):
        raise AcquisitionError("episode_inventory_mismatch")
    episodes, hashes, identities, conversations = [], {}, set(), set()
    for index, (cid, name) in enumerate(zip(plan["case_order"], names)):
        path = directory / name
        episode = _read_json(path)
        case = cases[cid]
        expected = {"case_id": cid, "case_index": index, "track": case["track"], "stratum": case["stratum"],
                    "plan_sha256": plan_sha, "policy_sha256": _digest(plan["policy"]),
                    "route": EXPECTED_ROUTE, "endpoint_host": plan["route"]["endpoint_host"],
                    "reference_excluded": True, "production_transport_qualification": False}
        if (any(episode.get(key) != value for key, value in expected.items())
                or not isinstance(episode.get("outcome"), str) or not episode["outcome"]):
            raise AcquisitionError("episode_metadata_mismatch")
        errors = episode.get("errors")
        if (not isinstance(errors, list) or any(not isinstance(error, str) for error in errors)
                or (episode.get("error") is not None and not isinstance(episode["error"], dict))):
            raise AcquisitionError("episode_error_shape_invalid")
        calls = episode.get("calltrace")
        if not isinstance(calls, list) or len(calls) > 4:
            raise AcquisitionError("episode_call_cap_invalid")
        for call in calls:
            if not isinstance(call, dict):
                raise AcquisitionError("call_shape_invalid")
            call_attempts = call.get("attempts")
            if not isinstance(call_attempts, list) or any(not isinstance(attempt, dict) for attempt in call_attempts):
                raise AcquisitionError("call_attempts_shape_invalid")
            for attempt in call_attempts:
                if any(attempt.get(key) is not None and not isinstance(attempt[key], dict) for key in ("error", "response")):
                    raise AcquisitionError("attempt_metadata_shape_invalid")
            if call.get("response") is not None and not isinstance(call["response"], dict):
                raise AcquisitionError("call_response_shape_invalid")
        attempts = sum(len(call["attempts"]) for call in calls)
        if episode.get("logical_calls") != len(calls) or episode.get("network_attempts") != attempts:
            raise AcquisitionError("episode_counts_mismatch")
        binding = episode.get("binding")
        if binding is not None:
            if not isinstance(binding, dict):
                raise AcquisitionError("binding_shape_invalid")
            if (binding.get("model_id") != EXPECTED_ROUTE["model_id"]
                    or binding.get("provider_id") != EXPECTED_ROUTE["provider_id"]):
                raise AcquisitionError("binding_route_mismatch")
            for key in ("conversation_id", "turn_id", "request_id"):
                value = binding.get(key)
                if not isinstance(value, str) or not value or (key, value) in identities:
                    raise AcquisitionError("binding_not_fresh")
                identities.add((key, value))
            if (episode.get("objective_sha256") != hashlib.sha256(case["objective"].encode()).hexdigest()
                    or episode.get("context_sha256") != _digest(case["context"])):
                raise AcquisitionError("episode_input_mismatch")
        elif calls or episode["outcome"] not in {"budget_not_run", "infrastructure_not_run", "transport_error"}:
            raise AcquisitionError("missing_binding")
        # Rejected raw proposals are data, including malformed/wrong-root outputs.
        # Only an admitted contract must satisfy the root/binding invariant.
        contract = episode.get("contract")
        if episode["outcome"] == "completed" and not isinstance(contract, dict):
            raise AcquisitionError("completed_contract_missing")
        if contract is not None and (not isinstance(contract, dict)
                or contract.get("root_objective") != case["objective"]
                or contract.get("execution_binding") != binding):
            raise AcquisitionError("root_objective_or_contract_binding_changed")
        conversation = None
        for call_index, call in enumerate(calls):
            if (call.get("index") != call_index or call.get("model") != EXPECTED_ROUTE["model_id"]
                    or call.get("endpoint_host") != plan["route"]["endpoint_host"]
                    or call.get("timeout_seconds") != 180 or len(call.get("attempts", [])) > 2):
                raise AcquisitionError("call_route_or_policy_mismatch")
            current_conversation = call.get("conversation_id")
            if not isinstance(current_conversation, str) or not current_conversation:
                raise AcquisitionError("call_conversation_missing")
            if conversation is None:
                conversation = current_conversation
                if conversation in conversations:
                    raise AcquisitionError("call_conversation_not_fresh")
                conversations.add(conversation)
            elif current_conversation != conversation:
                raise AcquisitionError("call_conversation_changed")
            if not isinstance(call.get("kind"), str):
                raise AcquisitionError("call_kind_shape_invalid")
            context_header = {"proposal": "AUTHORITATIVE CONTEXT", "review": "AUTHORITATIVE EXECUTION CONTEXT"}.get(call["kind"])
            messages = call.get("messages")
            if not isinstance(messages, list) or any(
                    not isinstance(message, dict) or not isinstance(message.get("role"), str)
                    or not isinstance(message.get("content"), str) for message in messages):
                raise AcquisitionError("call_messages_shape_invalid")
            expected_prompt = ("\nEXACT USER OBJECTIVE:\n" + case["objective"] + "\n" + str(context_header)
                               + ":\n" + json.dumps(case["context"]))
            if (context_header is None or len(messages) != 2 or messages[1].get("role") != "user"
                    or expected_prompt not in str(messages[1].get("content", ""))):
                raise AcquisitionError("wire_objective_or_context_changed")
            schema = call.get("output_schema")
            if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
                raise AcquisitionError("call_schema_shape_invalid")
            root_schema = schema["properties"].get("root_objective", {})
            if not isinstance(root_schema, dict):
                raise AcquisitionError("call_schema_shape_invalid")
            if call["kind"] == "proposal" and root_schema.get("enum") != [case["objective"]]:
                raise AcquisitionError("proposal_objective_schema_changed")
            response = call.get("response")
            rejected_model = (episode["outcome"] == "provider_outcome_rejected"
                              and "effective_model_mismatch" in episode.get("errors", []))
            if response and response.get("effective_model") != EXPECTED_ROUTE["model_id"] and not rejected_model:
                raise AcquisitionError("effective_model_mismatch")
        hashes[name] = _file_hash(path)
        episodes.append(episode)
    return episodes, hashes


def run_campaign(output, *, live=False, root=HERE):
    """Run once. Unit tests replace the legacy factory; CLI has no injection path."""
    if live is not True:
        raise AcquisitionError("live_flag_required")
    root = Path(root)
    output = _output_path(output, root)
    plan, plan_sha = _validate_plan(output, root, current_route=True)
    if not plan["route"]["credential_present"]:
        raise AcquisitionError("credential_missing")
    if {p.name for p in output.iterdir()} != {"plan.json", "plan.sha256"}:
        raise AcquisitionError("run_already_reserved_or_unknown_files")
    output_identity, root_identity = _identity(output), _identity(root)
    manifest_path = output / "manifest.json"
    # Keep this exclusive descriptor for the whole run; never reopen by pathname.
    with manifest_path.open("x+b") as handle:
        descriptor_identity = (os.fstat(handle.fileno()).st_dev, os.fstat(handle.fileno()).st_ino)
        running = _canonical({"kind": KIND + "-manifest", "status": "running", "plan_sha256": plan_sha})
        handle.write(running)
        handle.flush()
        os.fsync(handle.fileno())
        episodes_dir = output / "episodes"
        episodes_dir.mkdir(exist_ok=False)
        episodes_identity = _identity(episodes_dir)
        stop = threading.Event()
        drift = threading.Event()
        started = time.monotonic()

        def check_identity():
            if (_identity(root) != root_identity or _identity(output) != output_identity
                    or _identity(episodes_dir) != episodes_identity
                    or _identity(manifest_path) != descriptor_identity):
                raise AcquisitionError("artifact_identity_changed")

        def gate():
            check_identity()
            if stop.is_set():
                raise legacy.CampaignInfrastructureUnavailable("systemic_provider_failure")
            try:
                if _route() != plan["route"]:
                    raise AcquisitionError("route_changed")
            except Exception:
                drift.set()
                stop.set()
                raise legacy.CampaignInfrastructureUnavailable("route_changed") from None
            if time.monotonic() - started >= 1800:
                raise legacy.CampaignBudgetExceeded("wall_budget_checked_between_requests")

        manifest = {"kind": KIND + "-manifest", "schema_version": 1, "plan_sha256": plan_sha,
                    "route": copy.deepcopy(plan["route"]), "policy_sha256": _digest(plan["policy"]),
                    "started_at": time.time(), "status": "running", "frozen_before": True,
                    "episodes_planned": CASE_COUNT}
        try:
            transport = _transport_plan(plan)
            factory = legacy.make_provider_factory(copy.deepcopy(transport), gate)

            def guarded_factory(case, binding):
                gate()
                provider = factory(copy.deepcopy(case), copy.deepcopy(binding))
                return _GuardedProvider(provider, gate, stop)

            by_id = {case["id"]: case for case in plan["cases"]}

            def execute(index, cid):
                # Neither the factory nor run_case ever sees the hidden plan/case.
                public = {key: copy.deepcopy(by_id[cid][key]) for key in PUBLIC_FIELDS}
                return legacy.run_case(public, copy.deepcopy(transport), case_index=index,
                                       plan_sha=plan_sha, provider_factory=guarded_factory,
                                       gate=gate, episodes_dir=episodes_dir)

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                futures = [pool.submit(execute, index, cid) for index, cid in enumerate(plan["case_order"])]
                for future in concurrent.futures.as_completed(futures):
                    future.result()
            check_identity()
            manifest["episode_sha256"] = {path.name: _file_hash(path) for path in sorted(episodes_dir.iterdir())}
            manifest["episodes_recorded"] = len(manifest["episode_sha256"])
            recorded = [_read_json(episodes_dir / name) for name in manifest["episode_sha256"]]
            manifest.update(counts=dict(sorted(Counter(ep["outcome"] for ep in recorded).items())),
                            logical_calls=sum(ep["logical_calls"] for ep in recorded),
                            network_attempts=sum(ep["network_attempts"] for ep in recorded))
            episodes, hashes = _episode_inventory(output, plan, plan_sha)
            if hashes != manifest["episode_sha256"] or len(episodes) != CASE_COUNT:
                raise AcquisitionError("episodes_changed_during_finalization")
            final_plan, final_sha = _validate_plan(output, root, current_route=True)
            if final_plan != plan or final_sha != plan_sha or drift.is_set():
                raise AcquisitionError("freeze_changed_during_run")
            manifest.update(status="completed", frozen_after=True)
        except BaseException as exc:
            stop.set()
            manifest.update(status="invalidated", frozen_after=False, error=legacy.sanitize_exception(exc))
            if not isinstance(exc, Exception):
                raise
        finally:
            check_identity()
            handle.seek(0)
            if handle.read() != running:
                raise AcquisitionError("reserved_manifest_changed")
            manifest.update(finished_at=time.time(), infrastructure_stop=stop.is_set(), route_drift=drift.is_set())
            content = _canonical(manifest)
            handle.seek(0)
            handle.write(content)
            handle.truncate()
            handle.flush()
            os.fsync(handle.fileno())
            check_identity()
            if _file_hash(manifest_path) != hashlib.sha256(content).hexdigest():
                raise AcquisitionError("manifest_changed_after_write")
            _exclusive(output / "manifest.sha256", (hashlib.sha256(content).hexdigest() + "\n").encode())
    return manifest


def load_campaign(output, *, root=HERE):
    """Offline verification, independent of current credentials/settings; no calls.

    Returns (plan, ordered episodes, manifest). A crash/invalidated acquisition
    is intentionally not a loadable completed campaign and cannot be rerun.
    """
    root = Path(root)
    output = _output_path(output, root)
    before = _identity(output)
    plan, plan_sha = _validate_plan(output, root, current_route=False)
    manifest = _read_json(output / "manifest.json")
    digest = _file_hash(output / "manifest.json")
    if (_check_path(output / "manifest.sha256").read_text(encoding="utf-8").strip() != digest
            or digest != _digest(manifest)):
        raise AcquisitionError("manifest_digest_mismatch")
    if (manifest.get("kind") != KIND + "-manifest" or manifest.get("status") != "completed"
            or manifest.get("frozen_before") is not True or manifest.get("frozen_after") is not True
            or manifest.get("route_drift") is not False or manifest.get("plan_sha256") != plan_sha
            or manifest.get("route") != plan["route"] or manifest.get("policy_sha256") != _digest(plan["policy"])):
        raise AcquisitionError("manifest_invalid")
    episodes, hashes = _episode_inventory(output, plan, plan_sha)
    if (hashes != manifest.get("episode_sha256") or manifest.get("episodes_planned") != CASE_COUNT
            or manifest.get("episodes_recorded") != CASE_COUNT
            or manifest.get("counts") != dict(Counter(ep["outcome"] for ep in episodes))
            or manifest.get("logical_calls") != sum(ep["logical_calls"] for ep in episodes)
            or manifest.get("network_attempts") != sum(ep["network_attempts"] for ep in episodes)):
        raise AcquisitionError("manifest_inventory_mismatch")
    if (_identity(output) != before or _file_hash(output / "manifest.json") != digest
            or _validate_plan(output, root, current_route=False) != (plan, plan_sha)):
        raise AcquisitionError("campaign_changed_during_load")
    return plan, episodes, manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "run"):
        command = commands.add_parser(name)
        command.add_argument("--output", required=True, type=Path)
        if name == "run":
            command.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    sys.dont_write_bytecode = True
    try:
        if args.command == "prepare":
            prepare(args.output)
            result = {"status": "prepared", "case_count": CASE_COUNT}
        else:
            manifest = run_campaign(args.output, live=args.live)
            result = {key: manifest.get(key) for key in ("status", "episodes_recorded", "counts")}
        print(json.dumps(result, sort_keys=True))
        return 0 if result["status"] in {"prepared", "completed"} else 1
    except Exception as exc:
        print(json.dumps({"status": "refused", "error": legacy.sanitize_exception(exc)}, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
