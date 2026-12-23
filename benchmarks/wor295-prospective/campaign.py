"""WOR-295 prospective campaign: experimental text-only DeepSeek transport.

This benchmark deliberately does NOT qualify the production Semantic V2
transport (which requires ``chatgpt_account``). It runs the unchanged
``propose_execution_contract_v2`` compiler (full proposal review, at most one
repair) against an experimental OpenAI-compatible, text-only DeepSeek adapter:

* ``output_schema`` is appended to the messages as a literal JSON Schema and
  DeepSeek JSON-object mode is requested instead of native strict json_schema;
* reasoning is applied by the adapter from ``build_reasoning_kwargs`` rather
  than through the shared-turn effort argument;
* no images, tools, functions, token caps or SDK retries are used;
* the only endpoint allowed is the official HTTPS ``api.deepseek.com`` host,
  with no userinfo/query/fragment and no per-request endpoint fallback.

Records never contain keys, headers, full settings, raw exception messages or
model reasoning traces. All exceptions are stored as class/category/status.

CLI:
    python campaign.py prepare --output DIR [--wall-budget-seconds N]
    python campaign.py run --output DIR --live
    python campaign.py preflight
"""
from __future__ import annotations

import argparse
import concurrent.futures
import copy
import hashlib
import importlib
import json
import random
import re
import secrets
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
CAMPAIGN_DIR = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from osia.config import load_settings  # noqa: E402
from osia.goal_contract_v2 import GoalContractV2ValidationError  # noqa: E402
from osia.goal_contract_v2_repair import (  # noqa: E402
    ContractGenerationError,
    propose_execution_contract_v2,
)
from osia.models import endpoint_for_provider, provider_for_model_cached  # noqa: E402
from osia.reasoning import (  # noqa: E402
    build_reasoning_kwargs,
    build_reasoning_request,
    resolve_reasoning_option_id,
)
from osia.utils.key_chain import (  # noqa: E402
    KeyChainEmpty,
    error_status,
    has_key,
    provider_failure_category,
    with_key_rotation,
)

KIND = "wor295-prospective-experimental-campaign"
EPISODE_KIND = "wor295-prospective-experimental-episode"
MANIFEST_KIND = "wor295-prospective-experimental-campaign-manifest"
SEED = 295292
CORE_CASES = 64
CHALLENGE_CASES = 24
TOTAL_CASES = 88
OFFICIAL_HOST = "api.deepseek.com"
SUPPORTED_PROVIDER = "deepseek"
DEFAULT_MODEL_FALLBACK = "llama3"
MAX_LOGICAL_CALLS_PER_CASE = 4
MAX_NETWORK_ATTEMPTS_PER_LOGICAL_CALL = 2
PER_LOGICAL_TIMEOUT_SECONDS = 180
DEFAULT_WALL_BUDGET_SECONDS = 1800
WORKERS = 4
PLAN_NAME = "plan.json"
PLAN_DIGEST_NAME = "plan.sha256"
MANIFEST_NAME = "manifest.json"
EPISODES_DIRNAME = "episodes"
FROZEN_GLOBS = ("osia/**/*.py", "benchmarks/wor295-prospective/**/*.py", "benchmarks/wor295-prospective/PROTOCOL.md")
HIDDEN_CASE_KEYS = frozenset({"reference"})
COMPILER_DESCRIPTION = {
    "entrypoint": "osia.goal_contract_v2_repair.propose_execution_contract_v2",
    "full_proposal_review": True,
    "repair_attempts_max": 1,
    "shared_turn": False,
}
TRANSPORT_DEVIATIONS = (
    "experimental DeepSeek OpenAI-compatible transport instead of the production chatgpt_account V2 transport",
    "output_schema supplied as a literal JSON Schema appended to the messages; DeepSeek JSON-object mode instead of native strict json_schema",
    "reasoning supplied by the adapter from build_reasoning_kwargs instead of the shared-turn effort argument",
    "text-only request: production V2 image/native evidence is not available",
)
PROTOCOL_ERROR_MARKERS = (
    "invalid_model_json",
    "invalid_closed_contract_shape",
    "provider_failure",
    "invalid_completion_review",
    "invalid_semantic_target_review",
    "invalid_account_scope_review",
    "route_mismatch",
    "turn_cancelled",
    "changed_root_objective",
)
_SAFE_ID = re.compile(r"[^A-Za-z0-9._-]+")


class CampaignError(RuntimeError):
    """Base class for sanitized campaign failures (never carries raw provider text)."""


class RouteUnavailable(CampaignError):
    pass


class PlanIntegrityError(CampaignError):
    pass


class RunRefused(CampaignError):
    pass


class CampaignTransportError(CampaignError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = str(code)


class TransportAttemptCapDenied(CampaignError):
    """Raised through the per-logical-call attempt callback, outside key rotation."""


class LogicalCallCapExceeded(CampaignError):
    pass


class CampaignBudgetExceeded(CampaignError):
    pass


class CampaignInfrastructureUnavailable(CampaignError):
    pass


class ReferenceLeakError(CampaignError):
    pass


class ProviderOutcomeRejected(CampaignError):
    def __init__(self, category: str, observation: dict | None = None):
        super().__init__(category)
        self.category = str(category)
        self.observation = copy.deepcopy(observation or {})


@dataclass(frozen=True)
class CampaignResult:
    text: str
    status: str
    turn_id: str
    effective_model_id: str
    usage: dict
    model_rerouted: bool = False


def canonical_json(value) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def digest_value(value) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def _json_default(value):
    return {"unsupported_type": type(value).__name__}


def safe_json_dumps(value, **kwargs) -> str:
    return json.dumps(value, ensure_ascii=False, default=_json_default, **kwargs)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_hashes(root: Path | None = None) -> dict:
    """Freeze every ``osia`` python file plus this benchmark's python files."""
    base = Path(root) if root is not None else ROOT
    patterns = FROZEN_GLOBS
    result = {}
    for pattern in patterns:
        for path in sorted(base.glob(pattern)):
            if path.is_file():
                result[path.relative_to(base).as_posix()] = sha256_file(path)
    return result


def validate_official_endpoint(url: str) -> str:
    parsed = urlparse(str(url or ""))
    if (
        parsed.scheme != "https"
        or parsed.hostname != OFFICIAL_HOST
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.port not in (None, 443)
        or parsed.path.rstrip("/") not in ("", "/v1")
    ):
        raise CampaignTransportError("non_official_endpoint_rejected")
    return parsed.hostname


def endpoint_url_for(provider: str) -> str:
    """The existing primary endpoint, never the configured fallback endpoint."""
    url = endpoint_for_provider(provider)
    validate_official_endpoint(url)
    return url


def credential_present(provider: str) -> bool:
    return bool(has_key(provider))


def resolve_route(settings: dict | None = None) -> dict:
    """Mirror the Desktop chat route binding without importing osia.main/agent."""
    settings = dict(settings) if settings is not None else load_settings()
    model_id = str(settings.get("selected_model") or "").strip()
    provider_id = str(settings.get("selected_model_provider") or "").strip().lower()
    if not provider_id and model_id:
        provider_id = str(provider_for_model_cached(model_id) or "").strip().lower()
    if not provider_id or not model_id:
        raise RouteUnavailable("route_incomplete")
    effective_reasoning = str(
        resolve_reasoning_option_id(provider_id, model_id, settings)
    ).strip().lower()
    reasoning_kwargs = build_reasoning_kwargs(provider_id, model_id, settings)
    diagnostic = build_reasoning_request(provider_id, model_id, settings)["diagnostic"]
    if str(diagnostic.get("effective_reasoning") or "") != effective_reasoning:
        raise RouteUnavailable("reasoning_resolution_mismatch")
    endpoint_host = validate_official_endpoint(endpoint_url_for(provider_id))
    return {
        "provider_id": provider_id,
        "model_id": model_id,
        "effective_reasoning": effective_reasoning,
        "reasoning_kwargs": reasoning_kwargs,
        "endpoint_host": endpoint_host,
        "credential_present": credential_present(provider_id),
        "source_route_context": {
            "selected_model": model_id,
            "selected_model_provider": provider_id,
            "default_model_fallback_used": not str(
                settings.get("selected_model") or ""
            ).strip(),
            "reasoning_selection_source": str(
                diagnostic.get("selection_source") or ""
            ),
            "reasoning_requested": str(diagnostic.get("requested_reasoning") or ""),
            "reasoning_effective": str(diagnostic.get("effective_reasoning") or ""),
            "reasoning_mapping_state": str(diagnostic.get("mapping_state") or ""),
            "reasoning_parameter_name": diagnostic.get("provider_parameter_name"),
            "reasoning_parameter_value": diagnostic.get("provider_parameter_value"),
            "reasoning_provider_default": str(
                diagnostic.get("provider_default") or ""
            ),
            "reasoning_evidence": str(diagnostic.get("evidence") or ""),
        },
    }


def _corpus_module():
    directory = str(CAMPAIGN_DIR)
    if directory not in sys.path:
        sys.path.insert(0, directory)
    return importlib.import_module("corpus")


def make_cases(seed: int = SEED) -> list:
    return [dict(case) for case in _corpus_module().make_cases(seed=seed)]


def project_case(case: dict) -> tuple[str, dict]:
    """Project a corpus case for the model; the hidden reference never leaves."""
    objective = case.get("objective")
    if not isinstance(objective, str) or not objective.strip():
        raise ReferenceLeakError("case_objective_missing")
    payload = case.get("context")
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise ReferenceLeakError("case_context_not_an_object")
    if set(payload) - {"required_application"}:
        raise ReferenceLeakError("context_outside_frozen_application_only_projection")
    context = copy.deepcopy(payload)
    reference = str(case.get("reference") or "")
    exposed = json.dumps(
        {"objective": objective, "context": context}, ensure_ascii=False, sort_keys=True
    )
    if reference and reference in exposed:
        raise ReferenceLeakError("case_reference_in_model_input")
    return objective, context


def deterministic_order(cases: list, seed: int = SEED) -> list:
    ids = [str(case.get("id") or "") for case in cases]
    order = list(ids)
    random.Random(seed).shuffle(order)
    return order


def policy_document(route: dict, endpoint_host: str, wall_budget_seconds) -> dict:
    return {
        "max_logical_calls_per_case": MAX_LOGICAL_CALLS_PER_CASE,
        "max_network_attempts_per_logical_call": MAX_NETWORK_ATTEMPTS_PER_LOGICAL_CALL,
        "per_logical_call_timeout_seconds": PER_LOGICAL_TIMEOUT_SECONDS,
        "wall_budget_seconds": wall_budget_seconds,
        "wall_budget_checked_at": "logical_call_boundaries",
        "wall_budget_hard_guarantee": False,
        "workers": WORKERS,
        "fixed_endpoint": True,
        "endpoint_further_fallback": False,
        "favorable_stopping": False,
        "systemic_failure_stop": "HTTP 401/402/403 after bounded key rotation; remaining episodes infrastructure_not_run",
        "episode_level_retries": False,
        "missing_cases_recorded_as": "budget_not_run",
        "experimental_only": True,
        "production_transport_qualification": False,
        "production_transport_available": False,
        "shared_turn": False,
        "transport": "openai_compatible_text_only",
        "json_mode": "json_object_with_literal_schema_message",
        "tools": False,
        "functions": False,
        "token_cap": False,
        "sdk_max_retries": 0,
        "route": dict(route),
        "endpoint_host": endpoint_host,
        "transport_deviations": list(TRANSPORT_DEVIATIONS),
        "offline_analyses": ["prefix_ablation"],
    }


def _validate_case_composition(cases: list) -> dict:
    if len(cases) != TOTAL_CASES:
        raise RunRefused("corpus_case_count_mismatch")
    ids = [str(case.get("id") or "") for case in cases]
    if any(not case_id for case_id in ids) or len(set(ids)) != len(ids):
        raise RunRefused("corpus_case_ids_invalid")
    for case in cases:
        for field in ("track", "stratum", "objective"):
            if not isinstance(case.get(field), str) or not str(case.get(field)).strip():
                raise RunRefused("corpus_case_field_missing")
    tracks = Counter(str(case.get("track")) for case in cases)
    if tracks.get("core") != CORE_CASES or tracks.get("challenge") != CHALLENGE_CASES:
        raise RunRefused("corpus_track_composition_mismatch")
    strata = Counter(str(case.get("stratum")) for case in cases)
    return {
        "module": "corpus.make_cases",
        "seed": SEED,
        "core_cases": CORE_CASES,
        "challenge_cases": CHALLENGE_CASES,
        "total_cases": TOTAL_CASES,
        "tracks": dict(sorted(tracks.items())),
        "strata": dict(sorted(strata.items())),
    }


def prepare(
    output: Path,
    *,
    wall_budget_seconds: int | None = DEFAULT_WALL_BUDGET_SECONDS,
    seed: int = SEED,
) -> dict:
    """Build the immutable plan. Never performs a network call."""
    output = Path(output)
    if output.exists():
        raise RunRefused("prepare_refuses_existing_output_directory")
    parent = output.parent
    if not parent.exists() or not parent.is_dir():
        raise RunRefused("output_parent_directory_missing")
    if wall_budget_seconds is not None:
        wall_budget_seconds = int(wall_budget_seconds)
        if wall_budget_seconds < 0:
            wall_budget_seconds = None
    route = resolve_route()
    if route.get("provider_id") != SUPPORTED_PROVIDER:
        raise RouteUnavailable("experimental_adapter_requires_deepseek_route")
    endpoint_host = validate_official_endpoint(endpoint_url_for(route["provider_id"]))
    cases = make_cases(seed)
    corpus_summary = _validate_case_composition(cases)
    order = deterministic_order(cases, seed)
    sources = source_hashes()
    route_record = {
        "provider_id": route["provider_id"],
        "model_id": route["model_id"],
        "effective_reasoning": route["effective_reasoning"],
    }
    document = policy_document(route_record, endpoint_host, wall_budget_seconds)
    plan = {
        "kind": KIND,
        "schema_version": 1,
        "created_at": time.time(),
        "seed": seed,
        "corpus": corpus_summary,
        "cases": cases,
        "case_count": len(cases),
        "case_order": order,
        "frozen_globs": list(FROZEN_GLOBS),
        "frozen_sources": sources,
        "route": route_record,
        "endpoint_host": endpoint_host,
        "endpoint_sha256": hashlib.sha256(endpoint_url_for(route["provider_id"]).encode()).hexdigest(),
        "corpus_metadata": _corpus_module().corpus_metadata(),
        "endpoint_policy": {
            "scheme": "https",
            "official_host": OFFICIAL_HOST,
            "userinfo": False,
            "query": False,
            "fragment": False,
            "per_request_fallback": False,
        },
        "reasoning_kwargs": route["reasoning_kwargs"],
        "credential_present": bool(route["credential_present"]),
        "source_route_context": route["source_route_context"],
        "compiler": dict(COMPILER_DESCRIPTION),
        "transport_deviations": list(TRANSPORT_DEVIATIONS),
        "policy": document,
        "policy_document": document,
        "policy_sha256": digest_value(document),
        "experimental_only": True,
        "production_transport_qualification": False,
        "production_transport_available": False,
        "offline_analyses": ["prefix_ablation"],
    }
    plan_bytes = canonical_json(plan)
    plan_digest = hashlib.sha256(plan_bytes).hexdigest()
    output.mkdir(parents=False, exist_ok=False)
    (output / PLAN_NAME).write_bytes(plan_bytes)
    (output / PLAN_DIGEST_NAME).write_text(plan_digest + "\n", encoding="utf-8")
    return plan


def _load_plan_file(output: Path) -> tuple[dict, str]:
    directory = Path(output)
    plan_path = directory / PLAN_NAME
    digest_path = directory / PLAN_DIGEST_NAME
    if not plan_path.is_file() or not digest_path.is_file():
        raise PlanIntegrityError("plan_files_missing")
    raw = plan_path.read_bytes()
    recorded = digest_path.read_text(encoding="utf-8").strip().lower()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != recorded:
        raise PlanIntegrityError("plan_digest_mismatch")
    try:
        plan = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise PlanIntegrityError("plan_unreadable") from None
    if not isinstance(plan, dict) or canonical_json(plan) != raw:
        raise PlanIntegrityError("plan_not_canonical")
    if plan.get("kind") != KIND:
        raise PlanIntegrityError("plan_kind_mismatch")
    return plan, actual


def plan_digest(output: Path) -> str:
    return hashlib.sha256((Path(output) / PLAN_NAME).read_bytes()).hexdigest()


def validate_plan(output: Path) -> dict:
    """Validate digest, frozen sources and the current route/endpoint/reasoning."""
    plan, _digest = _load_plan_file(output)
    if plan.get("experimental_only") is not True:
        raise PlanIntegrityError("experimental_flag_missing")
    if plan.get("production_transport_qualification") is not False:
        raise PlanIntegrityError("production_qualification_flag_invalid")
    if digest_value(plan.get("policy_document")) != plan.get("policy_sha256"):
        raise PlanIntegrityError("policy_digest_mismatch")
    if source_hashes() != plan.get("frozen_sources"):
        raise PlanIntegrityError("frozen_source_changed")
    try:
        current = resolve_route()
    except Exception:
        raise PlanIntegrityError("current_route_unavailable") from None
    recorded_route = plan.get("route") or {}
    for key in ("provider_id", "model_id", "effective_reasoning"):
        if current.get(key) != recorded_route.get(key):
            raise PlanIntegrityError("route_changed")
    if current.get("endpoint_host") != plan.get("endpoint_host"):
        raise PlanIntegrityError("endpoint_changed")
    if hashlib.sha256(endpoint_url_for(current["provider_id"]).encode()).hexdigest() != plan["endpoint_sha256"]:
        raise PlanIntegrityError("endpoint_path_changed")
    if current.get("reasoning_kwargs") != plan.get("reasoning_kwargs"):
        raise PlanIntegrityError("reasoning_changed")
    return plan


def preflight() -> dict:
    """Offline report: route, credential boolean, production transport false."""
    try:
        route = resolve_route()
        route_view = {
            "provider_id": route["provider_id"],
            "model_id": route["model_id"],
            "effective_reasoning": route["effective_reasoning"],
        }
    except Exception as exc:
        route_view = {
            "provider_id": "",
            "model_id": "",
            "effective_reasoning": "",
            "resolution_error_class": type(exc).__name__,
        }
    try:
        credential = bool(credential_present(str(route_view.get("provider_id") or "")))
    except Exception:
        credential = False
    return {
        "route": route_view,
        "credential_present": credential,
        "production_transport_available": False,
    }


def sanitize_exception(exc: BaseException) -> dict:
    """Store only class/category/status; never the exception message."""
    category = None
    try:
        category = provider_failure_category(exc)
    except Exception:
        category = None
    status = None
    try:
        raw_status = error_status(exc)
        if raw_status is not None:
            status = int(raw_status)
    except Exception:
        status = None
    return {
        "class": type(exc).__name__,
        "category": str(category or "unclassified"),
        "status": status,
    }


def classify_contract_errors(codes) -> str:
    """Schema/review/transport-shaped failures are explicit, not semantic refusals."""
    lowered = [str(code) for code in (codes or ())]
    if any(marker in code for code in lowered for marker in PROTOCOL_ERROR_MARKERS):
        return "protocol_error"
    return "semantic_refusal"


def _parameter_names(value, prefix="") -> list:
    names = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_prefix = str(key) if not prefix else f"{prefix}.{key}"
            names.extend(_parameter_names(child, child_prefix))
    elif prefix:
        names.append(prefix)
    return sorted(set(names))


def build_client(api_key: str, base_url: str, timeout):
    """Build the OpenAI-compatible SDK client; retries are disabled at the SDK."""
    import httpx
    from openai import OpenAI

    return OpenAI(
        api_key=api_key,
        base_url=base_url,
        max_retries=0,
        timeout=timeout,
        http_client=httpx.Client(timeout=timeout, follow_redirects=False),
    )


class _RotationLog:
    """Discards key-rotation lines entirely; keeps a counter only."""

    def __init__(self):
        self.lines = 0

    def __call__(self, _message):
        self.lines += 1


class DeepSeekCampaignProvider:
    """Experimental text-only adapter for the unchanged V2 contract compiler."""

    def __init__(
        self,
        *,
        model: str,
        provider_id: str = SUPPORTED_PROVIDER,
        reasoning_kwargs: dict | None = None,
        frozen_endpoint_host: str = OFFICIAL_HOST,
        max_network_attempts: int = MAX_NETWORK_ATTEMPTS_PER_LOGICAL_CALL,
        logical_call_cap: int = MAX_LOGICAL_CALLS_PER_CASE,
        timeout_default: float = PER_LOGICAL_TIMEOUT_SECONDS,
        request_gate=None,
        attempt_callback=None,
        rotation_label: str = "WOR-295 prospective experimental DeepSeek adapter",
    ):
        self.model = str(model)
        self.provider_id = str(provider_id)
        self.reasoning_kwargs = copy.deepcopy(reasoning_kwargs or {})
        if set(self.reasoning_kwargs) - {"extra_body"}:
            raise CampaignTransportError("unexpected_reasoning_parameters")
        extra = self.reasoning_kwargs.get("extra_body", {})
        if not isinstance(extra, dict) or set(extra) - {"thinking", "reasoning_effort"}:
            raise CampaignTransportError("unexpected_reasoning_parameters")
        self.frozen_endpoint_host = str(frozen_endpoint_host)
        self.max_network_attempts = int(max_network_attempts)
        self.logical_call_cap = int(logical_call_cap)
        self.timeout_default = float(timeout_default)
        self.request_gate = request_gate
        self.attempt_callback = attempt_callback
        self.rotation_label = str(rotation_label)
        self.rotation_log = _RotationLog()
        self.calls: list[dict] = []
        self._attempts: dict[int, int] = {}

    def release_ephemeral_conversation(self, conversation_id: str) -> None:
        return None

    def close(self) -> None:
        return None

    def _take_attempt(self, logical_index: int) -> int:
        if self.attempt_callback is not None:
            return int(self.attempt_callback(logical_index))
        self._attempts[logical_index] = self._attempts.get(logical_index, 0) + 1
        if self._attempts[logical_index] > self.max_network_attempts:
            raise TransportAttemptCapDenied("transport_attempt_cap_denied")
        return self._attempts[logical_index]

    def _wire_messages(self, messages) -> list:
        wire = []
        for message in messages or ():
            if (
                not isinstance(message, dict)
                or set(message) - {"role", "content"}
                or not isinstance(message.get("role"), str)
                or not isinstance(message.get("content"), str)
            ):
                raise CampaignTransportError("non_text_message_rejected")
            wire.append(
                {"role": message["role"], "content": message["content"]}
            )
        if not wire:
            raise CampaignTransportError("messages_required")
        return wire

    @staticmethod
    def _call_kind(output_schema: dict) -> str:
        properties = output_schema.get("properties") or {}
        if "root_objective" in properties:
            return "proposal"
        if "objective_covered" in properties:
            return "review"
        return "other"

    def _network(self, key: str, call: dict):
        url = endpoint_url_for(self.provider_id)
        host = validate_official_endpoint(url)
        if host != self.frozen_endpoint_host:
            raise CampaignTransportError("frozen_endpoint_host_changed")
        client = build_client(
            api_key=key, base_url=url, timeout=call["timeout_seconds"]
        )
        try:
            return client.chat.completions.create(
                model=call["model"],
                messages=call["messages"],
                response_format={"type": "json_object"},
                timeout=call["timeout_seconds"],
                **self.reasoning_kwargs,
            )
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()

    @staticmethod
    def _parse(response) -> dict:
        choices = getattr(response, "choices", None)
        if not choices:
            raise ProviderOutcomeRejected("content_refusal", {"reason": "missing_choice"})
        choice = choices[0]
        message = getattr(choice, "message", None)
        finish = getattr(choice, "finish_reason", None)
        usage = getattr(response, "usage", None)
        observation = {
            "effective_model": str(getattr(response, "model", "") or ""),
            "response_id": str(getattr(response, "id", "") or ""),
            "finish_reason": finish,
            "usage": {
                key: getattr(usage, key, None)
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            },
        }
        if getattr(message, "tool_calls", None):
            raise ProviderOutcomeRejected("tool_calls", observation)
        if finish == "length":
            raise ProviderOutcomeRejected("truncated", observation)
        if finish != "stop" or getattr(message, "refusal", None) or getattr(message, "function_call", None):
            raise ProviderOutcomeRejected("content_refusal", observation)
        content = getattr(message, "content", None)
        if not isinstance(content, str) or not content.strip():
            raise ProviderOutcomeRejected("content_refusal", observation)
        observation["text"] = content
        return observation

    def complete(
        self,
        *,
        conversation_id: str,
        model: str,
        messages,
        output_schema,
        planning_only: bool = True,
        timeout=None,
        **kwargs,
    ) -> CampaignResult:
        if kwargs:
            raise CampaignTransportError(
                "unexpected_complete_arguments:" + ",".join(sorted(kwargs))
            )
        if planning_only is not True:
            raise CampaignTransportError("planning_only_required")
        if str(model) != self.model:
            raise CampaignTransportError("model_reroute_rejected")
        if not isinstance(output_schema, dict):
            raise CampaignTransportError("output_schema_required")
        wire = self._wire_messages(messages)
        schema_message = {
            "role": "system",
            "content": (
                "Return exactly one JSON object that conforms to this closed "
                "JSON Schema. Use only the listed keys and enum values, with no "
                "markdown or commentary. JSON SCHEMA:\n"
                + json.dumps(output_schema, ensure_ascii=False, sort_keys=True)
            ),
        }
        wire = [schema_message, *wire]
        timeout_seconds = (
            self.timeout_default if timeout is None else float(timeout)
        )
        if self.request_gate is not None:
            self.request_gate()
        call = {
            "index": len(self.calls),
            "kind": self._call_kind(output_schema),
            "conversation_id": str(conversation_id),
            "model": self.model,
            "planning_only": bool(planning_only),
            "timeout_seconds": timeout_seconds,
            "endpoint_host": self.frozen_endpoint_host,
            "messages": copy.deepcopy(wire),
            "output_schema": copy.deepcopy(output_schema),
            "response_format": {"type": "json_object"},
            "reasoning_parameter_names": _parameter_names(self.reasoning_kwargs),
            "attempts": [],
            "started_at": time.time(),
            "key_rotation_log_lines": 0,
        }
        self.calls.append(call)
        if len(self.calls) > self.logical_call_cap:
            raise LogicalCallCapExceeded("logical_call_cap_exceeded")
        log_start = self.rotation_log.lines

        def attempt(key):
            if self.request_gate is not None:
                self.request_gate()
            self._take_attempt(call["index"])
            record = {
                "index": len(call["attempts"]) + 1,
                "started_at": time.time(),
            }
            call["attempts"].append(record)
            try:
                response = self._network(key, call)
            except Exception as exc:
                record["error"] = sanitize_exception(exc)
                record["finished_at"] = time.time()
                record["seconds"] = record["finished_at"] - record["started_at"]
                raise
            record["finished_at"] = time.time()
            record["seconds"] = record["finished_at"] - record["started_at"]
            record["http_status"] = None
            return response

        response = with_key_rotation(
            self.provider_id, attempt, label=self.rotation_label, log=self.rotation_log
        )
        call["finished_at"] = time.time()
        call["seconds"] = call["finished_at"] - call["started_at"]
        call["key_rotation_log_lines"] = self.rotation_log.lines - log_start
        try:
            parsed = self._parse(response)
        except ProviderOutcomeRejected as exc:
            if call["attempts"]:
                call["attempts"][-1]["response"] = exc.observation
                call["attempts"][-1]["rejected"] = exc.category
            raise
        call["response"] = parsed
        if parsed["effective_model"] != self.model or not parsed["response_id"]:
            raise ProviderOutcomeRejected("effective_model_mismatch", parsed)
        return CampaignResult(
            text=parsed["text"],
            status="completed",
            turn_id=str(parsed.get("response_id") or ""),
            effective_model_id=str(parsed.get("effective_model") or ""),
            usage=dict(parsed.get("usage") or {}),
        )


def make_provider_factory(plan: dict, gate):
    policy = plan.get("policy") or {}

    def factory(_case, _binding):
        return DeepSeekCampaignProvider(
            model=plan["route"]["model_id"],
            provider_id=plan["route"]["provider_id"],
            reasoning_kwargs=plan.get("reasoning_kwargs") or {},
            frozen_endpoint_host=plan.get("endpoint_host") or OFFICIAL_HOST,
            max_network_attempts=int(
                policy.get(
                    "max_network_attempts_per_logical_call",
                    MAX_NETWORK_ATTEMPTS_PER_LOGICAL_CALL,
                )
            ),
            logical_call_cap=int(
                policy.get("max_logical_calls_per_case", MAX_LOGICAL_CALLS_PER_CASE)
            ),
            timeout_default=float(
                policy.get("per_logical_call_timeout_seconds", PER_LOGICAL_TIMEOUT_SECONDS)
            ),
            request_gate=gate,
        )

    return factory


def fresh_binding(route: dict, case_id: str) -> dict:
    return {
        "provider_id": route["provider_id"],
        "model_id": route["model_id"],
        "conversation_id": f"wor295-{case_id}-{secrets.token_hex(8)}",
        "turn_id": f"wor295-turn-{secrets.token_hex(12)}",
        "request_id": f"wor295-request-{secrets.token_hex(12)}",
    }


def episode_filename(index: int, case_id: str) -> str:
    safe = _SAFE_ID.sub("_", str(case_id))[:80] or "case"
    return f"{int(index):03d}-{safe}.json"


def _write_episode_exclusive(directory: Path, filename: str, episode: dict) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    text = safe_json_dumps(episode, indent=2, sort_keys=True)
    try:
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(text)
    except FileExistsError:
        raise RunRefused("episode_file_already_exists") from None
    return path


def _generation_view(generation) -> dict | None:
    if not isinstance(generation, dict):
        return None
    return copy.deepcopy(generation)


def _proposal_pair(generation) -> tuple:
    attempts = (generation or {}).get("attempts") or []
    if not isinstance(attempts, list) or not attempts:
        return None, None
    first = attempts[0].get("proposal") if isinstance(attempts[0], dict) else None
    last = attempts[-1].get("proposal") if isinstance(attempts[-1], dict) else None
    return first, last


def run_case(
    case: dict,
    plan: dict,
    *,
    case_index: int,
    plan_sha: str,
    provider_factory,
    gate,
    episodes_dir: Path,
) -> dict:
    route = plan.get("route") or {}
    policy = plan.get("policy") or {}
    episode = {
        "kind": EPISODE_KIND,
        "schema_version": 1,
        "case_id": str(case.get("id") or ""),
        "track": str(case.get("track") or ""),
        "stratum": str(case.get("stratum") or ""),
        "case_index": int(case_index),
        "plan_sha256": str(plan_sha),
        "policy_sha256": str(plan.get("policy_sha256") or ""),
        "route": copy.deepcopy(route),
        "endpoint_host": str(plan.get("endpoint_host") or ""),
        "binding": None,
        "objective_sha256": None,
        "context_sha256": None,
        "outcome": None,
        "error": None,
        "errors": [],
        "generation": None,
        "initial_proposal": None,
        "final_proposal": None,
        "contract": None,
        "provenance": None,
        "calltrace": [],
        "logical_calls": 0,
        "network_attempts": 0,
        "timings": {"started_at": time.time(), "finished_at": None, "seconds": None},
        "transport_deviations": list(plan.get("transport_deviations") or TRANSPORT_DEVIATIONS),
        "compiler": copy.deepcopy(plan.get("compiler") or COMPILER_DESCRIPTION),
        "reference_excluded": True,
        "production_transport_qualification": False,
    }
    provider = None
    generation = None
    try:
        gate()
        objective, context = project_case(case)
        episode["objective_sha256"] = hashlib.sha256(objective.encode("utf-8")).hexdigest()
        episode["context_sha256"] = digest_value(context)
        binding = fresh_binding(route, str(case.get("id") or ""))
        episode["binding"] = copy.deepcopy(binding)
        provider = provider_factory(case, binding)
        contract, provenance = propose_execution_contract_v2(
            provider,
            root_objective=objective,
            model=route["model_id"],
            execution_binding=binding,
            authoritative_context=context,
            shared_turn=False,
        )
        generation = (provenance or {}).get("generation")
        episode.update(
            outcome="completed",
            contract=contract.to_dict() if hasattr(contract, "to_dict") else None,
            provenance=copy.deepcopy(provenance),
        )
    except CampaignBudgetExceeded:
        started = bool(provider is not None and getattr(provider, "calls", None))
        episode["outcome"] = "budget_exhausted" if started else "budget_not_run"
        episode["error"] = {
            "class": "CampaignBudgetExceeded",
            "category": "wall_budget_checked_between_requests",
            "status": None,
        }
    except CampaignInfrastructureUnavailable:
        episode["outcome"] = "infrastructure_interrupted" if provider is not None and getattr(provider, "calls", None) else "infrastructure_not_run"
        episode["errors"] = ["systemic_provider_failure"]
    except ReferenceLeakError as exc:
        episode.update(
            outcome="reference_leak",
            error={"class": type(exc).__name__, "category": "reference_leak", "status": None},
        )
    except ContractGenerationError as exc:
        generation = getattr(exc, "generation", None)
        codes = [str(code) for code in (getattr(exc, "errors", ()) or ())]
        category = classify_contract_errors(codes)
        episode.update(
            outcome="protocol_error" if category == "protocol_error" else "semantic_rejected",
            errors=codes,
            error={"class": type(exc).__name__, "category": category, "status": None},
        )
    except GoalContractV2ValidationError as exc:
        codes = [str(code) for code in (getattr(exc, "errors", ()) or ())]
        episode.update(
            outcome="protocol_error",
            errors=codes,
            error={"class": type(exc).__name__, "category": "protocol_error", "status": None},
        )
    except ProviderOutcomeRejected as exc:
        episode.update(
            outcome="provider_outcome_rejected",
            errors=[exc.category],
            error={"class": type(exc).__name__, "category": exc.category, "status": None},
        )
    except CampaignTransportError as exc:
        episode.update(
            outcome="transport_error",
            errors=[exc.code],
            error={"class": type(exc).__name__, "category": exc.code, "status": None},
        )
    except TransportAttemptCapDenied as exc:
        call_records = getattr(provider, "calls", [])
        attempts = call_records[-1].get("attempts", []) if call_records else []
        last_status = (attempts[-1].get("error") or {}).get("status") if attempts else None
        episode.update(
            outcome="transport_error",
            errors=["transport_attempt_cap_denied"],
            error={
                "class": type(exc).__name__,
                "category": "transport_attempt_cap_denied",
                "status": last_status,
            },
        )
    except LogicalCallCapExceeded as exc:
        episode.update(
            outcome="transport_error",
            errors=["logical_call_cap_exceeded"],
            error={
                "class": type(exc).__name__,
                "category": "logical_call_cap_exceeded",
                "status": None,
            },
        )
    except KeyChainEmpty as exc:
        episode.update(
            outcome="transport_error",
            errors=["credential_unavailable"],
            error={
                "class": type(exc).__name__,
                "category": "credential_unavailable",
                "status": None,
            },
        )
    except Exception as exc:
        episode.update(
            outcome="transport_error",
            error=sanitize_exception(exc),
        )
    finally:
        episode["timings"]["finished_at"] = time.time()
        episode["timings"]["seconds"] = (
            episode["timings"]["finished_at"] - episode["timings"]["started_at"]
        )
        calls = list(getattr(provider, "calls", []) or [])
        episode["calltrace"] = copy.deepcopy(calls)
        episode["logical_calls"] = len(calls)
        episode["network_attempts"] = sum(
            len(call.get("attempts") or []) for call in calls
        )
        if generation is None and episode.get("provenance"):
            generation = episode["provenance"].get("generation")
        episode["generation"] = _generation_view(generation)
        initial, final = _proposal_pair(generation)
        if initial is None:
            proposals = []
            for call in calls:
                if call.get("kind") == "proposal" and call.get("response", {}).get("text"):
                    try:
                        proposals.append(json.loads(call["response"]["text"]))
                    except (TypeError, ValueError):
                        pass
            if proposals:
                initial, final = proposals[0], proposals[-1]
        episode["initial_proposal"] = initial
        episode["final_proposal"] = final
        if provider is not None:
            try:
                close = getattr(provider, "close", None)
                if callable(close):
                    close()
            except Exception:
                pass
        _write_episode_exclusive(
            Path(episodes_dir),
            episode_filename(case_index, episode["case_id"]),
            episode,
        )
    return episode


def _episode_summary(episode: dict) -> dict:
    error = episode.get("error") or {}
    return {
        "case_id": episode.get("case_id"),
        "outcome": episode.get("outcome"),
        "error_class": error.get("class"),
        "error_category": error.get("category"),
        "errors": list(episode.get("errors") or []),
        "seconds": episode.get("timings", {}).get("seconds"),
        "logical_calls": episode.get("logical_calls", 0),
        "network_attempts": episode.get("network_attempts", 0),
    }


def _write_manifest_exclusive(path: Path, manifest: dict) -> None:
    try:
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(safe_json_dumps(manifest, indent=2, sort_keys=True))
    except FileExistsError:
        raise RunRefused("run_manifest_already_exists") from None


def _update_manifest(path: Path, manifest: dict) -> None:
    path.write_text(
        safe_json_dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )


def run_campaign(output: Path, *, live: bool, provider_factory=None) -> dict:
    if not live:
        raise RunRefused("live_flag_required")
    output = Path(output)
    if not output.is_dir():
        raise RunRefused("output_directory_missing")
    plan = validate_plan(output)
    manifest_path = output / MANIFEST_NAME
    episodes_dir = output / EPISODES_DIRNAME
    if manifest_path.exists() or episodes_dir.exists():
        raise RunRefused("run_already_exists_refusing_rerun")
    provider_id = str(plan["route"]["provider_id"])
    if not credential_present(provider_id):
        raise RunRefused("credential_missing")
    plan_sha = plan_digest(output)
    cases = list(plan.get("cases") or [])
    by_id = {str(case.get("id")): case for case in cases}
    order = [str(case_id) for case_id in (plan.get("case_order") or [])]
    ordered_cases = [by_id[case_id] for case_id in order if case_id in by_id]
    if len(ordered_cases) != len(cases):
        raise PlanIntegrityError("case_order_mismatch")
    index_by_id = {case_id: index for index, case_id in enumerate(order)}
    episodes_dir.mkdir(parents=False, exist_ok=False)
    started = time.monotonic()
    budget = (plan.get("policy") or {}).get("wall_budget_seconds")
    infrastructure_stop = threading.Event()

    def gate():
        if infrastructure_stop.is_set():
            raise CampaignInfrastructureUnavailable("systemic_provider_failure")
        if budget is not None and time.monotonic() - started >= float(budget):
            raise CampaignBudgetExceeded("wall_budget_checked_between_requests")

    if provider_factory is None:
        provider_factory = make_provider_factory(plan, gate)
    lock = threading.Lock()
    manifest = {
        "kind": MANIFEST_KIND,
        "schema_version": 1,
        "plan_sha256": plan_sha,
        "policy_sha256": plan.get("policy_sha256"),
        "route": copy.deepcopy(plan.get("route")),
        "endpoint_host": plan.get("endpoint_host"),
        "reasoning_kwargs": copy.deepcopy(plan.get("reasoning_kwargs")),
        "started_at": time.time(),
        "finished_at": None,
        "status": "running",
        "phase": "begin",
        "workers": min(WORKERS, max(1, len(ordered_cases))),
        "wall_budget_seconds": budget,
        "wall_budget_hard_guarantee": False,
        "episodes_planned": len(ordered_cases),
        "episodes": [],
        "counts": {},
        "missing_recorded_as": "budget_not_run",
        "transport_deviations": list(plan.get("transport_deviations") or TRANSPORT_DEVIATIONS),
        "experimental_only": True,
        "production_transport_qualification": False,
    }
    _write_manifest_exclusive(manifest_path, manifest)

    def execute(case):
        try:
            episode = run_case(
                case,
                plan,
                case_index=index_by_id[str(case.get("id"))],
                plan_sha=plan_sha,
                provider_factory=provider_factory,
                gate=gate,
                episodes_dir=episodes_dir,
            )
            if (episode.get("error") or {}).get("status") in (401, 402, 403):
                infrastructure_stop.set()
            return episode
        except Exception as exc:
            return {
                "case_id": str(case.get("id")),
                "outcome": "internal_error",
                "error": sanitize_exception(exc),
                "errors": [],
                "timings": {"seconds": None},
                "calltrace": [],
                "logical_calls": 0,
                "network_attempts": 0,
            }

    try:
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(WORKERS, max(1, len(ordered_cases)))
        ) as pool:
            futures = {pool.submit(execute, case): case for case in ordered_cases}
            for future in concurrent.futures.as_completed(futures):
                episode = future.result()
                summary = _episode_summary(episode)
                with lock:
                    manifest["episodes"].append(summary)
                    manifest["counts"] = dict(
                        sorted(Counter(
                            item["outcome"] for item in manifest["episodes"]
                        ).items())
                    )
                    _update_manifest(manifest_path, manifest)
    except BaseException as exc:
        manifest.update(
            status="aborted",
            phase="aborted",
            finished_at=time.time(),
            aborted_error=sanitize_exception(exc),
        )
        _update_manifest(manifest_path, manifest)
        raise

    missing = []
    recorded = {path.name for path in episodes_dir.glob("*.json")}
    recorded_ids = {str(item.get("case_id")) for item in manifest["episodes"]}
    for index, case in enumerate(ordered_cases):
        if episode_filename(index, str(case.get("id"))) in recorded:
            continue
        if str(case.get("id")) in recorded_ids:
            continue
        episode = {
            "kind": EPISODE_KIND,
            "schema_version": 1,
            "case_id": str(case.get("id")),
            "track": str(case.get("track")),
            "stratum": str(case.get("stratum")),
            "case_index": index,
            "plan_sha256": plan_sha,
            "policy_sha256": plan.get("policy_sha256"),
            "route": copy.deepcopy(plan.get("route")),
            "endpoint_host": plan.get("endpoint_host"),
            "outcome": "budget_not_run",
            "error": {
                "class": "MissingEpisode",
                "category": "budget_not_run",
                "status": None,
            },
            "errors": ["budget_not_run"],
            "generation": None,
            "initial_proposal": None,
            "final_proposal": None,
            "contract": None,
            "provenance": None,
            "calltrace": [],
            "logical_calls": 0,
            "network_attempts": 0,
            "timings": {"started_at": None, "finished_at": None, "seconds": None},
            "transport_deviations": list(
                plan.get("transport_deviations") or TRANSPORT_DEVIATIONS
            ),
            "compiler": copy.deepcopy(plan.get("compiler") or COMPILER_DESCRIPTION),
            "reference_excluded": True,
            "production_transport_qualification": False,
        }
        _write_episode_exclusive(
            episodes_dir, episode_filename(index, str(case.get("id"))), episode
        )
        missing.append(str(case.get("id")))
        manifest["episodes"].append(_episode_summary(episode))

    integrity = {}
    try:
        integrity["plan_unchanged"] = plan_digest(output) == plan_sha
    except Exception:
        integrity["plan_unchanged"] = False
    try:
        integrity["source_unchanged"] = source_hashes() == plan.get("frozen_sources")
    except Exception:
        integrity["source_unchanged"] = False
    try:
        current = resolve_route()
        integrity["route_unchanged"] = (
            current.get("provider_id") == plan["route"].get("provider_id")
            and current.get("model_id") == plan["route"].get("model_id")
            and current.get("effective_reasoning")
            == plan["route"].get("effective_reasoning")
        )
        integrity["endpoint_unchanged"] = (
            current.get("endpoint_host") == plan.get("endpoint_host")
        )
        integrity["reasoning_unchanged"] = (
            current.get("reasoning_kwargs") == plan.get("reasoning_kwargs")
        )
        integrity["endpoint_path_unchanged"] = hashlib.sha256(endpoint_url_for(current["provider_id"]).encode()).hexdigest() == plan["endpoint_sha256"]
    except Exception:
        integrity.setdefault("route_unchanged", False)
        integrity.setdefault("endpoint_unchanged", False)
        integrity.setdefault("reasoning_unchanged", False)
    integrity["episode_files_complete"] = len(list(episodes_dir.glob("*.json"))) == len(cases)
    integrity["no_internal_or_reference_errors"] = not any(item["outcome"] in {"internal_error", "reference_leak"} for item in manifest["episodes"])
    manifest.update(
        phase="final",
        finished_at=time.time(),
        status="completed" if all(integrity.values()) else "invalidated",
        counts=dict(sorted(Counter(
            item["outcome"] for item in manifest["episodes"]
        ).items())),
        episodes_recorded=len(list(episodes_dir.glob("*.json"))),
        missing_cases=missing,
        integrity=integrity,
        infrastructure_stop=infrastructure_stop.is_set(),
        episode_sha256={path.name: sha256_file(path) for path in sorted(episodes_dir.glob("*.json"))},
    )
    _update_manifest(manifest_path, manifest)
    return manifest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    prepare_parser = subparsers.add_parser("prepare", help="build the immutable plan")
    prepare_parser.add_argument("--output", type=Path, required=True)
    prepare_parser.add_argument(
        "--wall-budget-seconds", type=int, default=DEFAULT_WALL_BUDGET_SECONDS
    )

    run_parser = subparsers.add_parser("run", help="run the frozen campaign")
    run_parser.add_argument("--output", type=Path, required=True)
    run_parser.add_argument("--live", action="store_true")

    subparsers.add_parser("preflight", help="offline route/credential report")

    args = parser.parse_args(argv)
    if args.command == "preflight":
        print(safe_json_dumps(preflight(), indent=2, sort_keys=True), flush=True)
        return 0
    if args.command == "prepare":
        plan = prepare(
            args.output, wall_budget_seconds=args.wall_budget_seconds
        )
        print(
            safe_json_dumps(
                {
                    "output": str(args.output),
                    "case_count": plan["case_count"],
                    "corpus": plan["corpus"],
                    "route": plan["route"],
                    "endpoint_host": plan["endpoint_host"],
                    "credential_present": plan["credential_present"],
                    "wall_budget_seconds": plan["policy"]["wall_budget_seconds"],
                },
                indent=2,
                sort_keys=True,
            ),
            flush=True,
        )
        return 0
    if not args.live:
        raise SystemExit("run requires --live (this executes real DeepSeek requests)")
    manifest = run_campaign(args.output, live=args.live)
    print(
        safe_json_dumps(
            {
                "status": manifest["status"],
                "counts": manifest["counts"],
                "episodes_planned": manifest["episodes_planned"],
                "episodes_recorded": manifest.get("episodes_recorded"),
            },
            indent=2,
            sort_keys=True,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
