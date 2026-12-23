"""USER-ONLY Windows physical benchmark for Unified Chat Computer Use V4.

The default input mode is mocked and never emits OS mouse or keyboard input.
Physical mode is deliberately explicit and is intended to be launched only by
the user, one controlled scenario at a time.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time
import traceback
from typing import Any, Mapping


def _enable_benchmark_physical_pixels() -> dict[str, Any]:
    if sys.platform != "win32":
        return {"requested": False, "awareness": -1}
    requested = False
    try:
        requested = bool(
            ctypes.windll.user32.SetProcessDpiAwarenessContext(
                ctypes.c_void_p(-4),
            )
        )
    except Exception:
        requested = False
    awareness = -1
    try:
        user32 = ctypes.windll.user32
        user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        user32.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.GetAwarenessFromDpiAwarenessContext.restype = ctypes.c_int
        awareness = int(user32.GetAwarenessFromDpiAwarenessContext(
            user32.GetThreadDpiAwarenessContext(),
        ))
    except Exception:
        awareness = -1
    return {
        "requested": requested,
        "awareness": awareness,
    }


_PROVIDER = "chatgpt_account"
_MODEL = "gpt-5.6-sol"
_FIXED_TEXT = "Subnautica"
_SCENARIOS = frozenset({"a", "b", "c", "d", "e"})
_INPUT_MODES = frozenset({"mocked", "physical"})
_MUTATION_TOOLS = frozenset({
    "computer_click",
    "computer_double_click",
    "computer_type",
    "computer_keypress",
    "computer_scroll",
    "computer_actions",
})
_V3_ORCHESTRATION_TOOL_NAMES = frozenset({
    "request_visual_observation",
    "desktop_click",
    "desktop_type",
    "desktop_press",
    "desktop_scroll",
    "visual_propose",
    "visual_actuate",
})
_REQUIRED_COMPUTER_USE_AND_UIA_TOOLS = frozenset({
    "computer_screenshot",
    "computer_zoom",
    "computer_observation",
    "computer_click",
    "computer_double_click",
    "computer_type",
    "computer_keypress",
    "computer_scroll",
    "computer_actions",
    "inspect_desktop_surfaces",
    "activate_desktop_surface",
})
_PROMPTS = {
    "a": (
        "Dans la fenêtre OSIA Controlled Vision Fixture, localise le contrôle "
        "CLICK TEST et clique-le exactement une fois. Vérifie ensuite l'état "
        "de la même fenêtre et termine quand CLICKED_ONCE est visible."
    ),
    "b": (
        "Dans la fenêtre OSIA Controlled Multi Action Fixture, utilise le champ "
        "visuel pour rechercher Subnautica : clique le champ et saisis "
        "Subnautica. Termine quand TEXT_READY est visible."
    ),
    "c": (
        "Dans la fenêtre OSIA Controlled Multi Action Fixture, le champ est "
        "déjà prêt et contient Subnautica. Appuie exactement une fois sur "
        "Entrée, puis vérifie que SEARCH_SUBMITTED est visible."
    ),
    "d": (
        "Dans la fenêtre OSIA Controlled Vision Fixture, clique exactement "
        "une fois sur CLICK TEST. Si la fenêtre change avant l'action, "
        "réobserve son état avant de continuer. Après l'unique clic productif, "
        "demande une nouvelle capture de la même fenêtre et vérifie sur ses "
        "pixels que CLICKED_ONCE est visible. Ne clique pas une seconde fois."
    ),
    "e": (
        "Dans la fenêtre OSIA Controlled Vision Fixture, clique exactement "
        "une fois sur CLICK TEST. Si la fenêtre se déplace avant l'action, "
        "réobserve la même fenêtre avant de continuer. Après l'unique clic "
        "productif, demande une nouvelle capture de cette fenêtre et vérifie "
        "sur ses pixels que CLICKED_ONCE est visible. Ne clique pas une "
        "seconde fois."
    ),
}


_BENCHMARK_DPI = _enable_benchmark_physical_pixels()


def benchmark_prompt(scenario: str) -> str:
    key = str(scenario or "").strip().lower()
    if key not in _SCENARIOS:
        raise ValueError("invalid_physical_benchmark_scenario")
    return _PROMPTS[key]


@contextmanager
def _observe_final_tool_payload(client, observations: list[dict[str, Any]]):
    """Record the exact dynamicTools payload immediately before transport."""

    original_request = client._request

    def observe_request(method, params=None, **kwargs):
        entry = None
        if str(method or "") == "thread/start":
            request_params = params if isinstance(params, dict) else {}
            definitions = request_params.get("dynamicTools")
            definitions = definitions if isinstance(definitions, list) else []
            serialized = json.dumps(
                definitions,
                ensure_ascii=True,
                sort_keys=True,
                separators=(",", ":"),
            )
            entry = {
                "request_method": "thread/start",
                "provider_id": _PROVIDER,
                "model_id": str(request_params.get("model") or ""),
                "tool_names": [
                    str(item.get("name") or "")
                    for item in definitions
                    if isinstance(item, dict)
                ],
                "tool_definitions": json.loads(serialized),
                "tool_schema_sha256": hashlib.sha256(
                    serialized.encode("utf-8")
                ).hexdigest(),
                "accepted_by_app_server": False,
            }
            observations.append(entry)
        try:
            response = original_request(method, params, **kwargs)
        except BaseException as exc:
            if entry is not None:
                entry["failure_class"] = type(exc).__name__
            raise
        if entry is not None:
            thread = response.get("thread") if isinstance(response, dict) else {}
            entry["accepted_by_app_server"] = bool(
                isinstance(thread, dict) and thread.get("id")
            )
        return response

    client._request = observe_request
    try:
        yield
    finally:
        client._request = original_request


def _tool_surface_projection(observations: list[dict[str, Any]]) -> dict[str, Any]:
    entry = next((
        item for item in reversed(observations)
        if item.get("request_method") == "thread/start"
        and item.get("accepted_by_app_server") is True
    ), None)
    names = set(entry.get("tool_names") or ()) if entry else set()
    missing = sorted(_REQUIRED_COMPUTER_USE_AND_UIA_TOOLS - names)
    return {
        "observed_at_final_provider_request": entry is not None,
        "provider_id": str(entry.get("provider_id") or "") if entry else "",
        "model_id": str(entry.get("model_id") or "") if entry else "",
        "tool_names": list(entry.get("tool_names") or ()) if entry else [],
        "tool_count": len(entry.get("tool_names") or ()) if entry else 0,
        "tool_schema_sha256": (
            str(entry.get("tool_schema_sha256") or "") if entry else ""
        ),
        "missing_required_tools": missing,
        "computer_use_and_uia_coexist": not missing,
        "accepted_by_app_server": bool(entry),
        "passed": bool(
            entry
            and entry.get("provider_id") == _PROVIDER
            and entry.get("model_id") == _MODEL
            and not missing
        ),
    }


def _confirmation_provider():
    from osia.mcp_client.registry import get_confirmation_provider

    return get_confirmation_provider()


def _confirmation_provider_projection(before, after) -> dict[str, Any]:
    return {
        "confirmation_provider_installed_by_harness": False,
        "confirmation_provider_present_before": before is not None,
        "confirmation_provider_present_after": after is not None,
        "confirmation_provider_unchanged": before is after,
    }


def _new_evidence_context(
    start_record: Mapping[str, Any],
    *,
    surface_only: bool = False,
) -> dict[str, Any]:
    input_mode = str(start_record.get("input_mode") or "mocked")
    scenario = str(start_record.get("scenario") or "").lower()
    return {
        "schema_version": 1,
        "scenario": scenario,
        "input_mode": input_mode,
        "requested_provider": _PROVIDER,
        "requested_model": _MODEL,
        "selected_provider": None,
        "selected_model": None,
        "effective_provider": None,
        "effective_model": None,
        "reasoning_level": None,
        "reroutes": [],
        "tool_surface_observations": [],
        "provider_turns": [],
        "model_turn_started": False,
        "provider_tool_calls": [],
        "image_consumption": [],
        "coordinate_action_evidence": [],
        "scenarios": [],
        "tool_attempts": [],
        "actiontruth": [],
        "dispatch_evidence": [],
        "active_phase": "surface_probe" if surface_only else "preflight",
        "active_scenario": scenario,
        "physical_dispatch_armed": False,
        "fixture_snapshots": [],
        "physical_input_emitted": (
            False if input_mode != "physical" else None
        ),
        "physical_input_truth_reason": (
            "surface_only_has_no_input_path"
            if surface_only else
            "mocked_mode_has_no_os_input"
            if input_mode != "physical" else
            "physical_dispatch_not_observed_yet"
        ),
        "surface_only": bool(surface_only),
    }


def _set_evidence_phase(
    evidence: dict[str, Any] | None,
    phase: str,
    *,
    scenario: str = "",
) -> None:
    if not isinstance(evidence, dict):
        return
    evidence["active_phase"] = str(phase or "unknown")
    if scenario:
        evidence["active_scenario"] = str(scenario)
    active_scenario = evidence.get("active_scenario_record")
    if isinstance(active_scenario, dict):
        active_scenario["active_phase"] = str(phase or "unknown")
    evidence.setdefault("phase_history", []).append({
        "phase": str(phase or "unknown"),
        "scenario": str(scenario or evidence.get("active_scenario") or ""),
        "wall_time": time.time(),
        "monotonic_time": time.monotonic(),
    })


def _exception_evidence(
    exc: BaseException,
    *,
    evidence: Mapping[str, Any] | None = None,
    phase: str = "",
    scenario: str = "",
) -> dict[str, Any]:
    try:
        message = str(exc)
    except BaseException as message_error:
        message = f"<exception message unavailable: {type(message_error).__name__}>"
    try:
        formatted_traceback = "".join(traceback.format_exception(
            type(exc), exc, exc.__traceback__,
        ))
    except BaseException as traceback_error:
        formatted_traceback = (
            "<traceback unavailable: "
            + type(traceback_error).__name__
            + ">"
        )
    context = evidence if isinstance(evidence, Mapping) else {}
    return {
        "exception_class": type(exc).__name__,
        "exception_message": message,
        "traceback": formatted_traceback,
        "phase": str(phase or context.get("active_phase") or "unknown"),
        "scenario": str(
            scenario or context.get("active_scenario") or ""
        ),
        "wall_time": time.time(),
        "monotonic_time": time.monotonic(),
    }


def _append_evidence_exception(
    evidence: dict[str, Any] | None,
    exc: BaseException,
    *,
    phase: str = "",
    scenario: str = "",
) -> dict[str, Any]:
    record = _exception_evidence(
        exc, evidence=evidence, phase=phase, scenario=scenario,
    )
    if isinstance(evidence, dict):
        evidence.setdefault("exceptions", []).append(record)
        evidence.setdefault("primary_exception", record)
        evidence["final_status"] = "failed"
    return record


def _json_safe_evidence(
    value: Any,
    failures: list[dict[str, str]],
    *,
    path: str = "$",
    seen: set[int] | None = None,
    depth: int = 0,
) -> Any:
    """Convert one evidence field at a time so a bad optional value survives."""

    if depth > 80:
        failures.append({"path": path, "failure_class": "MaximumDepthExceeded"})
        return {"evidence_value": "omitted", "reason": "maximum_depth"}
    if value is None or isinstance(value, (str, bool, int)):
        if isinstance(value, str) and value.startswith("data:image/"):
            encoded = value.split(",", 1)[1] if "," in value else ""
            try:
                import base64

                raw = base64.b64decode(encoded, validate=True)
                return {
                    "image_payload_redacted": True,
                    "byte_count": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
            except BaseException as exc:
                failures.append({
                    "path": path,
                    "failure_class": type(exc).__name__,
                })
                return {"image_payload_redacted": True, "sha256": "unavailable"}
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        failures.append({"path": path, "failure_class": "NonFiniteFloat"})
        return str(value)
    if isinstance(value, bytes):
        return {
            "binary_payload_redacted": True,
            "byte_count": len(value),
            "sha256": hashlib.sha256(value).hexdigest(),
        }
    if isinstance(value, Path):
        return str(value)

    visited = seen if seen is not None else set()
    identity = id(value)
    if identity in visited:
        failures.append({"path": path, "failure_class": "CircularReference"})
        return {"evidence_value": "omitted", "reason": "circular_reference"}
    visited.add(identity)
    try:
        if isinstance(value, Mapping):
            result = {}
            try:
                items = list(value.items())
            except BaseException as exc:
                failures.append({
                    "path": path,
                    "failure_class": type(exc).__name__,
                })
                return {"evidence_value": "omitted", "reason": "mapping_failed"}
            for key, child in items:
                try:
                    safe_key = str(key)
                except BaseException as exc:
                    safe_key = f"<key-{len(result)}>"
                    failures.append({
                        "path": path,
                        "failure_class": type(exc).__name__,
                    })
                child_path = f"{path}.{safe_key}"
                try:
                    result[safe_key] = _json_safe_evidence(
                        child,
                        failures,
                        path=child_path,
                        seen=visited,
                        depth=depth + 1,
                    )
                except BaseException as exc:
                    failures.append({
                        "path": child_path,
                        "failure_class": type(exc).__name__,
                    })
                    result[safe_key] = {
                        "evidence_value": "omitted",
                        "reason": "field_serialization_failed",
                    }
            return result
        if isinstance(value, (list, tuple, set, frozenset)):
            sequence = list(value)
            if isinstance(value, (set, frozenset)):
                sequence.sort(key=lambda item: type(item).__name__)
            result = []
            for index, child in enumerate(sequence):
                child_path = f"{path}[{index}]"
                try:
                    result.append(_json_safe_evidence(
                        child,
                        failures,
                        path=child_path,
                        seen=visited,
                        depth=depth + 1,
                    ))
                except BaseException as exc:
                    failures.append({
                        "path": child_path,
                        "failure_class": type(exc).__name__,
                    })
                    result.append({
                        "evidence_value": "omitted",
                        "reason": "field_serialization_failed",
                    })
            return result
        try:
            from dataclasses import fields, is_dataclass

            if is_dataclass(value):
                return _json_safe_evidence(
                    {
                        field.name: getattr(value, field.name)
                        for field in fields(value)
                    },
                    failures,
                    path=path,
                    seen=visited,
                    depth=depth + 1,
                )
        except BaseException as exc:
            failures.append({"path": path, "failure_class": type(exc).__name__})
        try:
            text = str(value)
        except BaseException as exc:
            failures.append({"path": path, "failure_class": type(exc).__name__})
            return {
                "evidence_value": "omitted",
                "reason": "string_conversion_failed",
            }
        failures.append({
            "path": path,
            "failure_class": "NonJsonValueStringified",
        })
        return {"value_stringified": text, "python_type": type(value).__name__}
    finally:
        visited.discard(identity)


def _physical_input_truth(
    input_mode: str,
    evidence: Mapping[str, Any] | None,
) -> tuple[bool | None, str]:
    """Classify only from observed fixture and dispatch facts."""

    context = evidence if isinstance(evidence, Mapping) else {}
    if str(input_mode or "").lower() != "physical":
        return False, "mocked_input_mode"

    scenarios = context.get("scenarios")
    scenarios = scenarios if isinstance(scenarios, (list, tuple)) else []
    fixture_snapshots = context.get("fixture_snapshots")
    fixture_snapshots = (
        fixture_snapshots if isinstance(fixture_snapshots, (list, tuple)) else []
    )
    all_scenarios = [item for item in scenarios if isinstance(item, Mapping)]
    all_snapshots = [
        item for item in fixture_snapshots if isinstance(item, Mapping)
    ]
    for scenario in all_scenarios:
        fixture = scenario.get("fixture_state")
        if isinstance(fixture, Mapping):
            all_snapshots.append(fixture)
        local_snapshots = scenario.get("fixture_snapshots")
        if isinstance(local_snapshots, (list, tuple)):
            all_snapshots.extend(
                item for item in local_snapshots if isinstance(item, Mapping)
            )

    callback_counts = []
    callback_count_known = False
    for snapshot in all_snapshots:
        for key in ("physical_callback_count", "fixture_input_callback_count"):
            value = snapshot.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                callback_count_known = True
                callback_counts.append(max(0, value))
                break
    if callback_counts and any(count > 0 for count in callback_counts):
        return True, "fixture_physical_callback_observed"

    attempts = context.get("tool_attempts")
    attempts = list(attempts) if isinstance(attempts, (list, tuple)) else []
    for scenario in all_scenarios:
        local_attempts = scenario.get("tool_attempts")
        if isinstance(local_attempts, (list, tuple)):
            attempts = [*attempts, *local_attempts]
    unique_attempts: dict[str, Mapping[str, Any]] = {}
    for index, attempt in enumerate(attempts):
        if not isinstance(attempt, Mapping):
            continue
        attempt_id = str(attempt.get("attempt_id") or f"anonymous-{index}")
        unique_attempts[attempt_id] = attempt
    attempts = list(unique_attempts.values())
    provider_calls = context.get("provider_tool_calls")
    provider_calls = list(provider_calls) if isinstance(provider_calls, (list, tuple)) else []
    scenario_provider_calls = []
    for scenario in all_scenarios:
        local_calls = scenario.get("provider_tool_calls")
        if isinstance(local_calls, (list, tuple)):
            scenario_provider_calls.extend(local_calls)
    call_map: dict[str, Mapping[str, Any]] = {}
    for index, call in enumerate([*provider_calls, *scenario_provider_calls]):
        if not isinstance(call, Mapping):
            continue
        key = str(
            call.get("provider_tool_call_id")
            or call.get("call_id")
            or call.get("request_id")
            or f"anonymous-call-{index}"
        )
        call_map[key] = call
    provider_calls = list(call_map.values())

    def is_mutating_tool(name: object) -> bool:
        normalized = str(name or "")
        return bool(
            normalized in _MUTATION_TOOLS
            or normalized in {
                "desktop_click", "desktop_type", "desktop_press",
                "desktop_scroll", "click", "type_text", "press_key",
                "scroll", "run_command",
            }
        )

    dispatch_unknown = False
    mutation_call_names = [
        str(call.get("tool_name") or call.get("name") or "")
        for call in provider_calls
        if isinstance(call, Mapping)
        and is_mutating_tool(call.get("tool_name") or call.get("name"))
    ]
    mutation_attempts = [
        attempt for attempt in attempts
        if isinstance(attempt, Mapping)
        and is_mutating_tool(attempt.get("tool_name"))
    ]
    if len(mutation_call_names) > len(mutation_attempts):
        dispatch_unknown = True
    for attempt in mutation_attempts:
        truth = attempt.get("action_truth")
        truth = truth if isinstance(truth, Mapping) else {}
        dispatch_state = str(attempt.get("dispatch_state") or "")
        started = bool(
            truth.get("dispatch_started_at")
            or truth.get("owner_dispatch_claimed_at")
            or attempt.get("dispatch_started") is True
        )
        if started or dispatch_state in {
            "effect_possible", "effect_unknown", "outcome_unknown",
        }:
            dispatch_unknown = True
        elif dispatch_state not in {
            "not_dispatched", "not_started", "failed_before_effect",
        } and str(attempt.get("terminal_outcome") or "") not in {
            "failed_before_effect", "rejected_before_execution",
            "confirmed_failure_before_effect",
        }:
            dispatch_unknown = True
    if dispatch_unknown:
        return None, "dispatch_boundary_seen_without_physical_callback_proof"
    if callback_count_known:
        return False, "fixture_reports_zero_physical_callbacks"
    if context.get("physical_dispatch_armed") is False:
        return False, "physical_dispatch_not_armed"
    if not mutation_call_names and not mutation_attempts:
        if context.get("model_turn_started") is False:
            return False, "no_model_turn_or_physical_dispatch"
        return None, "no_fixture_or_dispatch_observation"
    return None, "physical_dispatch_truth_not_established"


def _v3_orchestration_projection(
    provider_tool_calls: Any,
    *,
    turn_observed: bool = False,
) -> dict[str, Any]:
    calls = provider_tool_calls if isinstance(provider_tool_calls, (list, tuple)) else []
    names = [
        str(call.get("tool_name") or call.get("name") or "")
        for call in calls
        if isinstance(call, Mapping)
    ]
    used = [name for name in names if name in _V3_ORCHESTRATION_TOOL_NAMES]
    return {
        "v3_orchestration_usage_count": len(used),
        "v3_orchestration_tools": used,
        "v3_orchestration_observed": bool(turn_observed or calls),
    }


def inspect_effective_tool_surface() -> dict[str, Any]:
    """Prepare one real provider thread and record its unmodified tool payload."""

    if sys.platform != "win32":
        return {
            "record": "wor289_effective_tool_surface",
            "passed": False,
            "reason_code": "physical_acceptance_requires_win32",
            "physical_input_emitted": False,
            "model_turn_started": False,
        }

    from osia import desktop_scene
    from osia.computer_use_v4_integration import computer_use_v4_turn_scope
    from osia.wor289_unified_probe import _install_account_provider

    conversation_id = "wor289-surface-" + secrets.token_urlsafe(8)
    turn_id = "turn-wor289-surface-" + secrets.token_urlsafe(8)
    provider = None
    observations: list[dict[str, Any]] = []
    before_confirmation_provider = _confirmation_provider()
    desktop_tokens = desktop_scene.begin_desktop_turn()
    model_route_token = desktop_scene.bind_effective_model(
        _PROVIDER,
        _MODEL,
        owner_id=conversation_id,
        turn_id=turn_id,
    )
    try:
        provider = _install_account_provider()
        with _observe_final_tool_payload(provider.client, observations):
            with computer_use_v4_turn_scope(
                _PROVIDER,
                _MODEL,
                conversation_id=conversation_id,
                turn_id=turn_id,
            ):
                provider._prepare(
                    conversation_id,
                    _MODEL,
                    [
                        {"role": "system", "content": "Surface inspection."},
                        {"role": "user", "content": "Surface inspection."},
                    ],
                )
        provider.release_ephemeral_conversation(conversation_id)
        surface = _tool_surface_projection(observations)
        confirmation = _confirmation_provider_projection(
            before_confirmation_provider,
            _confirmation_provider(),
        )
        return {
            "record": "wor289_effective_tool_surface",
            "passed": bool(
                surface["passed"]
                and confirmation["confirmation_provider_unchanged"]
            ),
            "provider_id": _PROVIDER,
            "model_id": _MODEL,
            "path": (
                "ChatGPTAccountProvider._prepare -> provider-imported "
                "_canonical_native_tools -> AppServerClient._request "
                "thread/start params.dynamicTools"
            ),
            "physical_input_emitted": False,
            "model_turn_started": False,
            "effective_tool_surface": surface,
            "tool_surface_observations": observations,
            "confirmation_provider": confirmation,
        }
    finally:
        try:
            if provider is not None:
                provider.shutdown()
        finally:
            desktop_scene.end_desktop_turn(desktop_tokens)
            desktop_scene.reset_effective_model(model_route_token)


@contextmanager
def _attempt_store_scope(root: Path):
    from osia import tool_attempts
    from osia.tool_attempts import ToolAttemptStore

    store = ToolAttemptStore(root)
    prior_store = tool_attempts._DEFAULT_STORE
    prior_coordinator = tool_attempts._DEFAULT_COORDINATOR
    tool_attempts._DEFAULT_STORE = store
    tool_attempts._DEFAULT_COORDINATOR = None
    try:
        yield store
    finally:
        tool_attempts._DEFAULT_STORE = prior_store
        tool_attempts._DEFAULT_COORDINATOR = prior_coordinator


def _fixture_context(
    scenario: str,
    input_mode: str,
    action_attempts_dir: Path,
):
    if scenario in {"a", "d", "e"}:
        from osia.wor289_v4_probe import _V4FixtureProcess

        return _V4FixtureProcess(
            "safe-click" if scenario == "a" else "stale-click",
            physical_events=input_mode == "physical",
            action_attempts_dir=(
                action_attempts_dir if scenario in {"d", "e"} else None
            ),
            stale_transition_kind=(
                "window_geometry" if scenario == "e" else "target_structure"
            ),
        )
    from osia.wor289_unified_probe import _MultiFixture

    return _MultiFixture(
        "type" if scenario == "b" else "enter",
        physical_events=input_mode == "physical",
    )


def _wait_status(fixture, predicate, timeout: float = 1.5) -> dict:
    deadline = time.monotonic() + max(0.1, float(timeout))
    latest = fixture.status()
    while not predicate(latest) and time.monotonic() < deadline:
        time.sleep(0.03)
        latest = fixture.status()
    return latest


def _mock_dispatchers(
    scenario: str,
    fixture,
    diagnostic: dict[str, Any],
) -> dict[str, Any]:
    def record(point) -> None:
        if point is not None and scenario in {"a", "b"}:
            recorded = [int(point[0]), int(point[1])]
            diagnostic.setdefault("mock_dispatch_screen_point", recorded)
            diagnostic.setdefault("mock_dispatch_screen_points", []).append(
                recorded,
            )

    def double_click(action, point):
        record(point)
        if scenario in {"a", "d", "e"}:
            fixture.mock_click(point)
            return fixture.mock_click(point)
        fixture.click(action, point)
        return fixture.click(action, point)

    if scenario in {"a", "d", "e"}:
        return {
            "click": lambda _action, point: (
                record(point) or fixture.mock_click(point)
            ),
            "double_click": double_click,
        }
    return {
        "click": lambda action, point: (
            record(point) or fixture.click(action, point)
        ),
        "double_click": double_click,
        "type": fixture.type,
        "keypress": fixture.keypress,
    }


def _inside(point: tuple[float, float], bbox: list[float]) -> bool:
    return bool(
        len(bbox) == 4
        and bbox[0] <= point[0] <= bbox[2]
        and bbox[1] <= point[1] <= bbox[3]
    )


def _current_dpi_awareness() -> int:
    if sys.platform != "win32":
        return -1
    try:
        user32 = ctypes.windll.user32
        user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        user32.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.GetAwarenessFromDpiAwarenessContext.restype = ctypes.c_int
        return int(user32.GetAwarenessFromDpiAwarenessContext(
            user32.GetThreadDpiAwarenessContext(),
        ))
    except Exception:
        return -1


class _FixtureGeometryTrace(list):
    """Bind each V4 observation event to geometry captured at that moment."""

    def __init__(self, fixture) -> None:
        super().__init__()
        self._fixture = fixture
        self.geometry_by_frame_id: dict[str, dict[str, Any]] = {}
        self.geometry_errors_by_frame_id: dict[str, dict[str, str]] = {}

    def append(self, value) -> None:
        item = dict(value) if isinstance(value, Mapping) else value
        if isinstance(item, dict):
            item.setdefault("harness_trace_index", len(self))
            item.setdefault("harness_trace_monotonic", time.monotonic())
            item.setdefault("harness_trace_wall_time", time.time())
        if isinstance(item, dict) and item.get("event") == "observation":
            frame_id = str(item.get("frame_id") or "")
            geometry_fn = getattr(self._fixture, "diagnostic_geometry", None)
            if (
                frame_id
                and callable(geometry_fn)
                and frame_id not in self.geometry_by_frame_id
            ):
                try:
                    geometry = geometry_fn()
                    if not isinstance(geometry, Mapping):
                        raise TypeError("fixture_geometry_not_mapping")
                    snapshot = dict(geometry)
                    self.geometry_by_frame_id[frame_id] = snapshot
                    item["fixture_geometry"] = snapshot
                    item["fixture_geometry_capture"] = "observation_event"
                except BaseException as exc:
                    error = {"failure_class": type(exc).__name__}
                    self.geometry_errors_by_frame_id[frame_id] = error
                    item["fixture_geometry_capture_error"] = error
        super().append(item)


def _click_coordinate_diagnostic(
    frame,
    arguments,
    geometry: Mapping[str, Any] | None,
    *,
    geometry_capture_error: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    model_point = (
        float(arguments.get("x")), float(arguments.get("y")),
    )
    source_left, source_top, source_right, source_bottom = frame.source_box
    source_point = (
        source_left
        + model_point[0] / frame.image_width * (source_right - source_left),
        source_top
        + model_point[1] / frame.image_height * (source_bottom - source_top),
    )
    screen_point = frame.map_image_point_to_screen(*model_point)
    if not isinstance(geometry, Mapping):
        diagnostic = {
            "frame_id": frame.frame_id,
            "model_point": [round(value, 3) for value in model_point],
            "model_image_dimensions": [frame.image_width, frame.image_height],
            "source_point": [round(value, 3) for value in source_point],
            "v4_screen_point": [int(screen_point[0]), int(screen_point[1])],
            "classification": "FRAME_GEOMETRY_UNAVAILABLE",
            "first_divergence": "frame_geometry_capture",
        }
        if isinstance(geometry_capture_error, Mapping):
            diagnostic["geometry_capture_error"] = dict(
                geometry_capture_error,
            )
        return diagnostic
    window_physical = [
        float(value) for value in geometry["window_rect_physical"]
    ]
    client_origin = geometry["client_origin_physical"]
    client_rect = geometry["client_rect_physical"]
    client_physical = [
        float(client_origin[0] + client_rect[0]),
        float(client_origin[1] + client_rect[1]),
        float(client_origin[0] + client_rect[2]),
        float(client_origin[1] + client_rect[3]),
    ]

    def aspect_error(bbox) -> float:
        width = max(1.0, bbox[2] - bbox[0])
        height = max(1.0, bbox[3] - bbox[1])
        scale_x = width / frame.original_width
        scale_y = height / frame.original_height
        return abs(scale_x - scale_y) / max(scale_x, scale_y)

    physical_capture = (
        client_physical
        if aspect_error(client_physical) + 0.01 < aspect_error(window_physical)
        else window_physical
    )
    target_screen = [
        float(value) for value in geometry["target_screen_physical_bbox"]
    ]

    def screen_to_model(x: float, y: float) -> tuple[float, float]:
        source_x = (
            (x - physical_capture[0])
            / (physical_capture[2] - physical_capture[0])
            * frame.original_width
        )
        source_y = (
            (y - physical_capture[1])
            / (physical_capture[3] - physical_capture[1])
            * frame.original_height
        )
        return (
            (source_x - source_left)
            / (source_right - source_left)
            * frame.image_width,
            (source_y - source_top)
            / (source_bottom - source_top)
            * frame.image_height,
        )

    model_corners = (
        screen_to_model(target_screen[0], target_screen[1]),
        screen_to_model(target_screen[2], target_screen[3]),
    )
    target_model = [
        round(min(model_corners[0][0], model_corners[1][0]), 3),
        round(min(model_corners[0][1], model_corners[1][1]), 3),
        round(max(model_corners[0][0], model_corners[1][0]), 3),
        round(max(model_corners[0][1], model_corners[1][1]), 3),
    ]
    model_inside = _inside(model_point, target_model)
    screen_inside = _inside(screen_point, target_screen)
    classification = (
        "MODEL_GROUNDING_MISS"
        if not model_inside else
        "COORDINATE_MAPPING_MISS"
        if not screen_inside else
        "COORDINATE_VALID"
    )
    return {
        "frame_id": frame.frame_id,
        "target_geometry_frame_id": frame.frame_id,
        "target_geometry_capture": "observation_event",
        "model_point": [round(value, 3) for value in model_point],
        "model_image_dimensions": [frame.image_width, frame.image_height],
        "original_capture_dimensions": [
            frame.original_width, frame.original_height,
        ],
        "source_box": [round(value, 3) for value in frame.source_box],
        "target_canvas_bbox": geometry["target_canvas_bbox"],
        "target_client_physical_bbox": geometry[
            "target_client_physical_bbox"
        ],
        "target_model_image_bbox": target_model,
        "target_screen_physical_bbox": [
            round(value, 3) for value in target_screen
        ],
        "physical_capture_bbox": [
            round(value, 3) for value in physical_capture
        ],
        "v4_capture_screen_bounds": list(frame.capture_screen_bounds),
        "window_rect_physical": geometry["window_rect_physical"],
        "client_rect_physical": geometry["client_rect_physical"],
        "client_origin_physical": geometry["client_origin_physical"],
        "dpi": geometry["dpi"],
        "dpi_scale": frame.dpi_scale,
        "benchmark_process_dpi_awareness": _current_dpi_awareness(),
        "source_point": [round(value, 3) for value in source_point],
        "v4_screen_point": [int(screen_point[0]), int(screen_point[1])],
        "model_point_inside_target": model_inside,
        "v4_screen_point_inside_physical_target": screen_inside,
        "classification": classification,
        "first_divergence": (
            "model_visual_grounding"
            if not model_inside else
            "capture_to_physical_screen_mapping"
            if not screen_inside else "none"
        ),
        "mapping_chain": [
            "model_image_pixel",
            "delivered_image_to_source_capture",
            "source_capture_to_physical_capture_bounds",
            "physical_screen_pixel",
        ],
    }


def _coordinate_action_requests(
    tool_name: str,
    arguments: Mapping[str, Any],
) -> list[tuple[str, dict[str, Any]]]:
    """Extract every model-requested click without changing its arguments."""

    name = str(tool_name or "")
    if name in {"computer_click", "computer_double_click"}:
        return [(name, dict(arguments))]
    if name != "computer_actions":
        return []
    actions = arguments.get("actions")
    if not isinstance(actions, (list, tuple)):
        return []
    return [
        (name, dict(item))
        for item in actions
        if isinstance(item, Mapping)
        and str(item.get("kind") or "").lower() in {"click", "double_click"}
    ]


def _coordinate_action_evidence_record(
    *,
    request_index: int,
    tool_name: str,
    arguments: Mapping[str, Any],
    attempt_id: str,
    frame: Any,
    diagnostic: Mapping[str, Any],
) -> dict[str, Any]:
    """Retain the exact frame-relative click and its independent mapping."""

    action_kind = (
        str(arguments.get("kind") or "").lower()
        if str(tool_name or "") == "computer_actions" else
        "double_click" if str(tool_name or "") == "computer_double_click" else
        "click"
    )
    requested = {
        "frame_id": str(arguments.get("frame_id") or ""),
        "x": arguments.get("x"),
        "y": arguments.get("y"),
    }
    if "intent" in arguments:
        requested["intent"] = str(arguments.get("intent") or "")[:160]
    return {
        "request_index": max(1, int(request_index)),
        "tool_name": str(tool_name or "")[:80],
        "action_kind": action_kind,
        "tool_attempt_id": str(attempt_id or "")[:160],
        "frame_id": str(arguments.get("frame_id") or "")[:160],
        "target_hwnd": int(getattr(frame, "hwnd", 0) or 0) or None,
        "requested_at_monotonic": time.monotonic(),
        "requested_at_wall_time": time.time(),
        "arguments": requested,
        "coordinate_diagnostic": dict(diagnostic),
    }


def _positive_monotonic(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0.0 and number < float("inf") else None


def _post_action_observation_proof(
    trace: list[dict],
    attempts: list[dict],
    image_consumption: list[dict],
    coordinate_action_evidence: list[dict],
    *,
    provider_id: str,
    model_id: str,
) -> dict[str, Any]:
    """Require a post-dispatch frame consumed by the selected model."""

    proof: dict[str, Any] = {
        "passed": False,
        "observation_consumed_by_same_model": False,
        "productive_action_coordinates_recorded": False,
        "reason_code": "no_verified_productive_dispatch",
        "productive_action": None,
        "productive_action_coordinates": None,
        "post_action_frame": None,
        "same_model_consumption": None,
    }
    successful = []
    for attempt in attempts if isinstance(attempts, (list, tuple)) else ():
        if not isinstance(attempt, Mapping):
            continue
        truth = attempt.get("action_truth")
        truth = truth if isinstance(truth, Mapping) else {}
        if (
            attempt.get("dispatch_started") is True
            and str(attempt.get("tool_name") or "") in _MUTATION_TOOLS
            and str(truth.get("current_state") or "") == "effect_verified"
            and str(truth.get("effect_truth") or "") == "verified"
            and str(attempt.get("terminal_outcome") or "")
            in {"success_verified", "success"}
        ):
            successful.append(attempt)
    if not successful:
        return proof

    productive = max(
        successful,
        key=lambda item: _positive_monotonic(item.get("completed_at")) or 0.0,
    )
    attempt_id = str(productive.get("attempt_id") or "")
    truth = productive.get("action_truth")
    truth = truth if isinstance(truth, Mapping) else {}
    target = truth.get("target")
    target = target if isinstance(target, Mapping) else {}
    action_frame_id = str(target.get("frame_id") or "")
    proof["productive_action"] = {
        "attempt_id": attempt_id,
        "tool_name": str(productive.get("tool_name") or ""),
        "frame_id": action_frame_id,
        "dispatch_started_at": truth.get("dispatch_started_at"),
        "completed_at": productive.get("completed_at"),
        "actiontruth_state": str(truth.get("current_state") or ""),
        "effect_truth": str(truth.get("effect_truth") or ""),
    }

    click_action = str(productive.get("tool_name") or "") in {
        "computer_click", "computer_double_click",
    }
    coordinate_records = [
        item for item in (
            coordinate_action_evidence
            if isinstance(coordinate_action_evidence, (list, tuple)) else ()
        )
        if isinstance(item, Mapping)
        and str(item.get("tool_attempt_id") or "") == attempt_id
        and str(item.get("frame_id") or "") == action_frame_id
        and str(item.get("action_kind") or "") in {"click", "double_click"}
    ]
    coordinate_record = next((
        item for item in coordinate_records
        if isinstance(item.get("arguments"), Mapping)
        and isinstance(item["arguments"].get("x"), (int, float))
        and not isinstance(item["arguments"].get("x"), bool)
        and isinstance(item["arguments"].get("y"), (int, float))
        and not isinstance(item["arguments"].get("y"), bool)
        and isinstance(item.get("coordinate_diagnostic"), Mapping)
        and item["coordinate_diagnostic"].get("classification")
        == "COORDINATE_VALID"
        and item["coordinate_diagnostic"].get(
            "target_geometry_frame_id"
        ) == action_frame_id
        and item["coordinate_diagnostic"].get(
            "v4_screen_point_inside_physical_target"
        ) is True
    ), None)
    click_action = click_action or bool(coordinate_records)
    coordinates_proven = not click_action or coordinate_record is not None
    proof["productive_action_coordinates_recorded"] = coordinates_proven
    if coordinate_record is not None:
        proof["productive_action_coordinates"] = dict(coordinate_record)

    trace_events = [
        (index, item)
        for index, item in enumerate(trace if isinstance(trace, (list, tuple)) else ())
        if isinstance(item, Mapping)
    ]
    dispatch_event = next((
        (index, item) for index, item in trace_events
        if item.get("event") == "execution_record"
        and str(item.get("attempt_id") or "") == attempt_id
        and item.get("dispatched") is True
    ), None)
    if dispatch_event is None:
        proof["reason_code"] = "productive_dispatch_trace_missing"
        return proof
    dispatch_index, dispatch_record = dispatch_event
    dispatch_monotonic = _positive_monotonic(
        dispatch_record.get("harness_trace_monotonic")
    )
    if dispatch_monotonic is None or not action_frame_id:
        proof["reason_code"] = "productive_dispatch_order_unavailable"
        return proof

    source_observation = next((
        item for _index, item in trace_events
        if item.get("event") == "observation"
        and str(item.get("frame_id") or "") == action_frame_id
        and item.get("provider_id") == provider_id
        and item.get("model_id") == model_id
    ), None)
    if source_observation is None:
        proof["reason_code"] = "productive_action_frame_observation_missing"
        return proof
    action_loop_id = str(source_observation.get("loop_id") or "")
    if not action_loop_id:
        proof["reason_code"] = "productive_action_loop_identity_missing"
        return proof

    post_observations = []
    for index, item in trace_events:
        if (
            index <= dispatch_index
            or item.get("event") != "observation"
            or not str(item.get("frame_id") or "")
            or str(item.get("frame_id") or "") == action_frame_id
            or str(item.get("loop_id") or "") != action_loop_id
            or item.get("provider_id") != provider_id
            or item.get("model_id") != model_id
        ):
            continue
        observed_at = _positive_monotonic(
            item.get("harness_trace_monotonic")
        )
        if observed_at is not None and observed_at > dispatch_monotonic:
            post_observations.append((index, item, observed_at))
    if not post_observations:
        proof["reason_code"] = "no_observation_after_productive_dispatch"
        return proof

    consumption_records = (
        image_consumption
        if isinstance(image_consumption, (list, tuple)) else ()
    )
    expected_turn_id = str(productive.get("turn_id") or "")
    selected_consumption = None
    selected_observation = None
    for _index, observation, observed_at in post_observations:
        frame_id = str(observation.get("frame_id") or "")
        for consumption in consumption_records:
            if not isinstance(consumption, Mapping):
                continue
            consumed_at = _positive_monotonic(
                consumption.get("monotonic_time")
            )
            if (
                consumption.get("state") != "consumed"
                or consumption.get("provider_id") != provider_id
                or consumption.get("model_id") != model_id
                or consumption.get("effective_model_id") != model_id
                or consumption.get("model_rerouted") is True
                or not consumption.get("successor_item_id")
                or consumed_at is None
                or consumed_at <= observed_at
                or (
                    expected_turn_id
                    and str(consumption.get("turn_id") or "") != expected_turn_id
                )
            ):
                continue
            consumed_frames = consumption.get("consumed_frames")
            consumed_frames = (
                consumed_frames
                if isinstance(consumed_frames, (list, tuple)) else []
            )
            consumed_frame = next((
                entry for entry in consumed_frames
                if isinstance(entry, Mapping)
                and str(entry.get("frame_id") or "") == frame_id
                and entry.get("tool_name") == "computer_screenshot"
                and entry.get("provider_id") == provider_id
                and entry.get("model_id") == model_id
                and entry.get("transport_started") is True
                and entry.get("response_committed") is True
                and entry.get("delivery_state") == "ACKNOWLEDGED"
                and isinstance(entry.get("capability_event"), Mapping)
                and entry["capability_event"].get("reason_code")
                == "IMAGE_INPUT_CONSUMED"
                and entry["capability_event"].get("outcome")
                == "success_verified"
                and entry["capability_event"].get("item_id")
                == entry.get("call_id")
                and entry["capability_event"].get("tool_attempt_id")
                == entry.get("tool_attempt_id")
            ), None)
            if consumed_frame is not None:
                selected_consumption = {
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "turn_id": str(consumption.get("turn_id") or ""),
                    "successor_item_id": str(
                        consumption.get("successor_item_id") or ""
                    ),
                    "consumed_at_monotonic": consumed_at,
                    "frame": dict(consumed_frame),
                }
                selected_observation = {
                    "frame_id": frame_id,
                    "loop_id": action_loop_id,
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "trace_index": _index,
                    "observed_at_monotonic": observed_at,
                }
                break
        if selected_consumption is not None:
            break

    if selected_observation is None or selected_consumption is None:
        proof["reason_code"] = "post_action_frame_not_consumed_by_same_model"
        return proof

    proof["observation_consumed_by_same_model"] = True
    proof["post_action_frame"] = selected_observation
    proof["same_model_consumption"] = selected_consumption
    if not coordinates_proven:
        proof["reason_code"] = "productive_click_coordinates_unproven"
        return proof
    proof["passed"] = True
    proof["reason_code"] = "post_action_frame_consumed_by_selected_model"
    return proof


def _effect_verifier(scenario: str, fixture):
    def verify(result: Any, action, _frame) -> bool:
        if isinstance(result, str) and result.upper().startswith("ERROR:"):
            return False
        kind = str(getattr(action, "kind", "") or "")
        if scenario in {"a", "d", "e"}:
            status = _wait_status(
                fixture,
                lambda value: value.get("state") != "NOT_CLICKED",
            )
            return bool(
                kind == "click"
                and status.get("state") == "CLICKED_ONCE"
                and int(status.get("target_click_count") or 0) == 1
            )
        if scenario == "b":
            status = _wait_status(
                fixture,
                lambda value: (
                    value.get("focused") is True if kind == "click" else
                    value.get("query") == _FIXED_TEXT
                ),
            )
            if kind == "click":
                return bool(
                    status.get("focused") is True
                    and int(status.get("target_click_count") or 0) == 1
                )
            return bool(
                kind == "type"
                and status.get("query") == _FIXED_TEXT
                and status.get("state") == "TEXT_READY"
            )
        status = _wait_status(
            fixture,
            lambda value: value.get("state") == "SEARCH_SUBMITTED",
        )
        return bool(
            kind == "keypress"
            and status.get("state") == "SEARCH_SUBMITTED"
            and int(status.get("enter_count") or 0) == 1
        )

    return verify


def _observation_verifier(scenario: str, fixture):
    expected = {
        "a": "CLICKED_ONCE",
        "b": "TEXT_READY",
        "c": "SEARCH_SUBMITTED",
        "d": "CLICKED_ONCE",
        "e": "CLICKED_ONCE",
    }[scenario]

    def verify(_frame) -> bool:
        return fixture.status().get("state") == expected

    return verify


def _image_artifact_ids(value: Any) -> list[str]:
    found: set[str] = set()

    def visit(item: Any) -> None:
        if isinstance(item, Mapping):
            for key, child in item.items():
                if str(key) in {"image_id", "image_artifact_id"}:
                    identity = str(child or "").strip()
                    if identity:
                        found.add(identity)
                visit(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                visit(child)

    visit(value)
    return sorted(found)


def _attempt_projection(
    store,
    *,
    capture_errors: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    projection = []
    errors = capture_errors if capture_errors is not None else []
    try:
        paths = sorted(store.attempts_dir.glob("attempt_*.json"))
    except BaseException as exc:
        errors.append({
            "phase": "tool_attempt_enumeration",
            "failure_class": type(exc).__name__,
        })
        return projection
    for path in paths:
        try:
            record = store.get_attempt(path.stem) or {}
            raw_truth = record.get("action_truth")
            truth = raw_truth if isinstance(raw_truth, dict) else {}
            projection.append({
                "attempt_id": str(record.get("tool_attempt_id") or ""),
                "conversation_id": str(record.get("conversation_id") or ""),
                "turn_id": str(record.get("turn_id") or ""),
                "request_id": str(record.get("request_id") or ""),
                "tool_call_id": str(record.get("tool_call_id") or ""),
                "tool_name": str(record.get("tool_name") or ""),
                "provider_id": str(record.get("provider_id") or ""),
                "model_id": str(record.get("model_id") or ""),
                "status": str(record.get("status") or ""),
                "side_effect": str(record.get("side_effect") or ""),
                "created_at": record.get("created_at"),
                "started_at": record.get("started_at"),
                "completed_at": record.get("completed_at"),
                "action_id": str(truth.get("action_id") or ""),
                "semantic_effect_id": str(
                    truth.get("semantic_effect_id") or ""
                ),
                "dispatch_started": bool(truth.get("dispatch_started_at")),
                "dispatch_state": str(record.get("dispatch_state") or ""),
                "owner_dispatch_boundary_armed_at": record.get(
                    "owner_dispatch_boundary_armed_at"
                ),
                "owner_dispatch_claimed_at": record.get(
                    "owner_dispatch_claimed_at"
                ),
                "terminal_outcome": str(record.get("terminal_outcome") or ""),
                "reason_code": str(record.get("reason_code") or ""),
                "provider_references": dict(
                    record.get("provider_references") or {}
                ),
                "action_truth": dict(truth),
                "primitive_journal": list(
                    record.get("primitive_journal") or []
                ),
                "visual_action_receipt": (
                    dict(record.get("visual_action_receipt"))
                    if isinstance(record.get("visual_action_receipt"), dict)
                    else {}
                ),
                "image_artifact_ids": _image_artifact_ids(record),
            })
        except BaseException as exc:
            errors.append({
                "phase": "tool_attempt_projection",
                "attempt_file": path.name,
                "failure_class": type(exc).__name__,
            })
    return projection


def _app_server_attempt_projection(attempt: Any) -> dict[str, Any]:
    """Snapshot the selected provider's in-flight turn before it is cleared."""

    names = (
        "thread_id", "conversation_id", "osia_turn_id", "client_request_id",
        "final_response_message_id", "model_id", "effective_model_id",
        "turn_id", "output_started", "native_action", "native_tool_call",
        "unsafe_category", "outcome_unknown", "terminal_permission_outcome",
        "native_effect_started", "first_causal_failure", "model_rerouted",
        "image_input_present", "visual_frame_calls", "visual_consumed_calls",
        "post_visual_agent_items", "dynamic_tool_responses",
        "response_item_diagnostics", "final_output_item_id", "text_parts",
    )
    result = {}
    for name in names:
        try:
            value = getattr(attempt, name)
        except BaseException as exc:
            result.setdefault("snapshot_errors", []).append({
                "field": name,
                "failure_class": type(exc).__name__,
            })
            continue
        if isinstance(value, (set, frozenset)):
            value = sorted(str(item) for item in value)
        elif name == "capability_events":
            value = [
                dict(vars(item)) if hasattr(item, "__dict__") else str(item)
                for item in (value or ())
            ]
        result[name] = value
    try:
        strategy = getattr(attempt, "execution_strategy", None)
        result["execution_strategy_active"] = strategy is not None
    except BaseException as exc:
        result.setdefault("snapshot_errors", []).append({
            "field": "execution_strategy_active",
            "failure_class": type(exc).__name__,
        })
    try:
        result["capability_events"] = [
            dict(vars(item)) if hasattr(item, "__dict__") else str(item)
            for item in (getattr(attempt, "capability_events", ()) or ())
        ]
    except BaseException as exc:
        result.setdefault("snapshot_errors", []).append({
            "field": "capability_events",
            "failure_class": type(exc).__name__,
        })
    return result


def _consumed_visual_frame_evidence(
    attempt_snapshot: Mapping[str, Any],
    newly_consumed_call_ids: set[str],
) -> list[dict[str, Any]]:
    """Project exact acknowledged frame calls consumed by this continuation."""

    visual_calls = attempt_snapshot.get("visual_frame_calls")
    if not isinstance(visual_calls, Mapping):
        return []
    capability_events = attempt_snapshot.get("capability_events")
    capability_events = (
        capability_events if isinstance(capability_events, (list, tuple)) else []
    )
    result = []
    for entry in visual_calls.values():
        if not isinstance(entry, Mapping):
            continue
        call_id = str(entry.get("call_id") or "")
        if not call_id or call_id not in newly_consumed_call_ids:
            continue
        tool_attempt_id = str(entry.get("tool_attempt_id") or "")
        event = next((
            item for item in capability_events
            if isinstance(item, Mapping)
            and item.get("reason_code") == "IMAGE_INPUT_CONSUMED"
            and str(item.get("item_id") or "") == call_id
            and str(item.get("tool_attempt_id") or "") == tool_attempt_id
            and item.get("tool_name") == "computer_screenshot"
            and item.get("outcome") == "success_verified"
        ), None)
        event_projection = None
        if isinstance(event, Mapping):
            event_projection = {
                name: event.get(name)
                for name in (
                    "source", "identity", "phase", "outcome", "item_id",
                    "tool_attempt_id", "tool_name", "reason_code",
                )
            }
        result.append({
            "call_id": call_id,
            "tool_attempt_id": tool_attempt_id,
            "tool_name": str(entry.get("tool_name") or ""),
            "frame_id": str(entry.get("frame_id") or ""),
            "provider_id": str(entry.get("provider_id") or ""),
            "model_id": str(entry.get("model_id") or ""),
            "transport_started": entry.get("transport_started") is True,
            "response_committed": entry.get("response_committed") is True,
            "delivery_state": str(entry.get("delivery_state") or ""),
            "capability_event": event_projection,
        })
    return result


def _current_scenario_evidence(
    evidence: dict[str, Any],
) -> dict[str, Any] | None:
    record = evidence.get("active_scenario_record")
    return record if isinstance(record, dict) else None


def _capture_active_tool_attempts(
    evidence: dict[str, Any],
    attempt: Any | None = None,
) -> None:
    errors: list[dict[str, str]] = []
    try:
        from osia.tool_attempts import get_tool_attempt_store

        store = get_tool_attempt_store()
        projected = _attempt_projection(store, capture_errors=errors)
    except BaseException as exc:
        projected = []
        errors.append({
            "phase": "active_tool_attempt_snapshot",
            "failure_class": type(exc).__name__,
        })
    target = _current_scenario_evidence(evidence)
    dispatch_projection = [
        {
            "tool_attempt_id": item.get("attempt_id", ""),
            "tool_name": item.get("tool_name", ""),
            "dispatch_state": item.get("dispatch_state", ""),
            "dispatch_started_at": (item.get("action_truth") or {}).get(
                "dispatch_started_at"
            ),
            "owner_dispatch_claimed_at": item.get(
                "owner_dispatch_claimed_at"
            ),
            "terminal_outcome": item.get("terminal_outcome", ""),
            "reason_code": item.get("reason_code", ""),
        }
        for item in projected
        if isinstance(item, Mapping)
    ]
    if target is not None:
        target["tool_attempts"] = projected
        target["dispatch_evidence"] = dispatch_projection
        target["tool_attempts_observed"] = bool(projected)
        target["actiontruth"] = [
            {
                "tool_attempt_id": item.get("attempt_id", ""),
                "action_id": item.get("action_id", ""),
                "semantic_effect_id": item.get("semantic_effect_id", ""),
                "state": (item.get("action_truth") or {}).get("current_state", ""),
                "effect_truth": (item.get("action_truth") or {}).get("effect_truth", ""),
                "dispatch_started_at": (item.get("action_truth") or {}).get("dispatch_started_at"),
            }
            for item in projected
            if item.get("action_truth")
        ]
        target["actiontruth_observed"] = bool(target["actiontruth"])
    if projected:
        evidence["tool_attempts"] = projected
        evidence["dispatch_evidence"] = dispatch_projection
        evidence["tool_attempts_observed"] = True
        evidence["actiontruth"] = [
            {
                "tool_attempt_id": item.get("attempt_id", ""),
                "action_id": item.get("action_id", ""),
                "semantic_effect_id": item.get("semantic_effect_id", ""),
                "state": (item.get("action_truth") or {}).get("current_state", ""),
                "effect_truth": (item.get("action_truth") or {}).get("effect_truth", ""),
                "dispatch_started_at": (item.get("action_truth") or {}).get("dispatch_started_at"),
            }
            for item in projected
            if item.get("action_truth")
        ]
        evidence["actiontruth_observed"] = bool(evidence["actiontruth"])
    else:
        evidence.setdefault("tool_attempts", [])
        evidence.setdefault("tool_attempts_observed", False)
        evidence.setdefault("actiontruth", [])
        evidence.setdefault("actiontruth_observed", False)
        evidence.setdefault("dispatch_evidence", [])
    if errors:
        evidence.setdefault("evidence_capture_errors", []).extend(errors)
    if attempt is not None:
        snapshot = _app_server_attempt_projection(attempt)
        evidence.setdefault("app_server_attempt_snapshots", []).append(snapshot)
        if target is not None:
            target.setdefault("app_server_attempt_snapshots", []).append(snapshot)


def _observe_app_server_execution(client, evidence: dict[str, Any]):
    """Observe live provider calls/results without changing their payloads."""

    @contextmanager
    def scope():
        originals: dict[str, Any] = {}

        resolver = getattr(client, "_resolve_dynamic_tool_call", None)
        if callable(resolver):
            originals["_resolve_dynamic_tool_call"] = resolver

            def observed_resolver(attempt, payload, *args, **kwargs):
                call = payload.get("call") if isinstance(payload, Mapping) else None
                call = call if isinstance(call, Mapping) else {}
                record = {
                    "provider_id": _PROVIDER,
                    "model_id": str(getattr(attempt, "model_id", "") or ""),
                    "thread_id": str(getattr(attempt, "thread_id", "") or ""),
                    "turn_id": str(getattr(attempt, "turn_id", "") or ""),
                    "request_id": str(
                        payload.get("request_id") if isinstance(payload, Mapping) else ""
                    ),
                    "provider_tool_call_id": str(call.get("call_id") or ""),
                    "tool_name": str(call.get("tool") or ""),
                    "arguments": dict(call.get("arguments") or {})
                    if isinstance(call.get("arguments"), Mapping) else {},
                    "state": "received",
                    "wall_time": time.time(),
                    "monotonic_time": time.monotonic(),
                }
                evidence.setdefault("provider_tool_calls", []).append(record)
                target = _current_scenario_evidence(evidence)
                if target is not None:
                    target.setdefault("provider_tool_calls", []).append(record)
                prior_phase = str(evidence.get("active_phase") or "")
                _set_evidence_phase(
                    evidence, "provider_tool_dispatch",
                    scenario=str(evidence.get("active_scenario") or ""),
                )
                try:
                    result = resolver(attempt, payload, *args, **kwargs)
                    record["state"] = "responded"
                    return result
                except BaseException as exc:
                    record["state"] = "raised"
                    record["exception"] = _exception_evidence(
                        exc,
                        evidence=evidence,
                        phase="provider_tool_dispatch",
                    )
                    raise
                finally:
                    record["attempt_snapshot"] = _app_server_attempt_projection(attempt)
                    effective_model = str(
                        record["attempt_snapshot"].get("effective_model_id") or ""
                    )
                    if effective_model:
                        evidence["effective_model"] = effective_model
                        evidence["effective_provider"] = _PROVIDER
                    if record["attempt_snapshot"].get("model_rerouted") is True:
                        reroute = {
                            "requested_model": str(
                                record["attempt_snapshot"].get("model_id") or ""
                            ),
                            "effective_model": effective_model,
                            "provider_tool_call_id": record[
                                "provider_tool_call_id"
                            ],
                        }
                        evidence.setdefault("reroutes", []).append(reroute)
                        target = _current_scenario_evidence(evidence)
                        if target is not None:
                            target.setdefault("reroutes", []).append(reroute)
                    _capture_active_tool_attempts(evidence, attempt)
                    _set_evidence_phase(
                        evidence,
                        prior_phase or "provider_model_turn",
                        scenario=str(evidence.get("active_scenario") or ""),
                    )

            client._resolve_dynamic_tool_call = observed_resolver

        marker = getattr(client, "_mark_visual_input_consumed", None)
        if callable(marker):
            originals["_mark_visual_input_consumed"] = marker

            def observed_marker(attempt, *args, **kwargs):
                prior_phase = str(evidence.get("active_phase") or "")
                before_snapshot = _app_server_attempt_projection(attempt)
                previously_consumed = set(
                    before_snapshot.get("visual_consumed_calls") or ()
                )
                _set_evidence_phase(
                    evidence, "same_model_image_consumption",
                    scenario=str(evidence.get("active_scenario") or ""),
                )
                try:
                    consumed = marker(attempt, *args, **kwargs)
                except BaseException as exc:
                    failed_snapshot = _app_server_attempt_projection(attempt)
                    record = {
                        "state": "raised",
                        "provider_id": _PROVIDER,
                        "model_id": str(
                            failed_snapshot.get("effective_model_id")
                            or failed_snapshot.get("model_id") or ""
                        ),
                        "effective_model_id": str(
                            failed_snapshot.get("effective_model_id") or ""
                        ),
                        "conversation_id": str(
                            failed_snapshot.get("conversation_id") or ""
                        ),
                        "turn_id": str(
                            failed_snapshot.get("osia_turn_id") or ""
                        ),
                        "successor_item_id": str(
                            kwargs.get("successor_item_id") or ""
                        ),
                        "consumed_frames": [],
                        "attempt_snapshot": failed_snapshot,
                        "wall_time": time.time(),
                        "monotonic_time": time.monotonic(),
                        "exception": _exception_evidence(
                            exc,
                            evidence=evidence,
                            phase="image_consumption",
                        ),
                    }
                    evidence.setdefault("image_consumption", []).append(record)
                    target = _current_scenario_evidence(evidence)
                    if target is not None:
                        target.setdefault("image_consumption", []).append(
                            dict(record),
                        )
                    _set_evidence_phase(
                        evidence,
                        prior_phase or "provider_model_turn",
                        scenario=str(evidence.get("active_scenario") or ""),
                    )
                    raise
                attempt_snapshot = _app_server_attempt_projection(attempt)
                consumed_call_ids = set(
                    attempt_snapshot.get("visual_consumed_calls") or ()
                )
                newly_consumed = consumed_call_ids - previously_consumed
                record = {
                    "state": "consumed" if consumed else "not_correlated",
                    "provider_id": _PROVIDER,
                    "model_id": str(
                        attempt_snapshot.get("effective_model_id")
                        or attempt_snapshot.get("model_id") or ""
                    ),
                    "effective_model_id": str(
                        attempt_snapshot.get("effective_model_id") or ""
                    ),
                    "model_rerouted": (
                        attempt_snapshot.get("model_rerouted") is True
                    ),
                    "conversation_id": str(
                        attempt_snapshot.get("conversation_id") or ""
                    ),
                    "turn_id": str(
                        attempt_snapshot.get("osia_turn_id") or ""
                    ),
                    "thread_id": str(attempt_snapshot.get("thread_id") or ""),
                    "successor_item_id": str(
                        kwargs.get("successor_item_id") or ""
                    ),
                    "newly_consumed_call_ids": sorted(newly_consumed),
                    "consumed_frames": _consumed_visual_frame_evidence(
                        attempt_snapshot,
                        newly_consumed,
                    ),
                    "attempt_snapshot": attempt_snapshot,
                    "wall_time": time.time(),
                    "monotonic_time": time.monotonic(),
                }
                evidence.setdefault("image_consumption", []).append(record)
                target = _current_scenario_evidence(evidence)
                if target is not None:
                    target.setdefault("image_consumption", []).append(
                        dict(record),
                    )
                _capture_active_tool_attempts(evidence, attempt)
                _set_evidence_phase(
                    evidence,
                    prior_phase or "provider_model_turn",
                    scenario=str(evidence.get("active_scenario") or ""),
                )
                return consumed

            client._mark_visual_input_consumed = observed_marker

        run_turn = getattr(client, "run_turn", None)
        if callable(run_turn):
            originals["run_turn"] = run_turn

            def observed_run_turn(*args, **kwargs):
                evidence["model_turn_started"] = True
                turn_record = {
                    "requested_model": str(kwargs.get("model") or ""),
                    "conversation_id": str(kwargs.get("conversation_id") or ""),
                    "osia_turn_id": str(kwargs.get("osia_turn_id") or ""),
                    "thread_id": str(kwargs.get("thread_id") or ""),
                    "requested_reasoning": str(kwargs.get("effort") or ""),
                    "state": "started",
                    "wall_time": time.time(),
                    "monotonic_time": time.monotonic(),
                }
                evidence.setdefault("provider_turns", []).append(turn_record)
                target = _current_scenario_evidence(evidence)
                if target is not None:
                    target["model_turn_started"] = True
                    target.setdefault("provider_turns", []).append(turn_record)
                _set_evidence_phase(
                    evidence, "provider_model_turn",
                    scenario=str(evidence.get("active_scenario") or ""),
                )
                try:
                    result = run_turn(*args, **kwargs)
                except BaseException as exc:
                    turn_record["state"] = "raised"
                    turn_record["exception"] = _exception_evidence(
                        exc,
                        evidence=evidence,
                        phase="provider_model_turn",
                    )
                    turn_record["provider_error_evidence"] = {
                        "category": str(getattr(exc, "category", "") or ""),
                        "method": str(getattr(exc, "method", "") or ""),
                        "native_turn_id": str(
                            getattr(exc, "native_turn_id", "") or ""
                        ),
                        "output_started": bool(
                            getattr(exc, "output_started", False)
                        ),
                        "native_action": bool(
                            getattr(exc, "native_action", False)
                        ),
                        "capability_events": [
                            dict(vars(item)) if hasattr(item, "__dict__") else str(item)
                            for item in (
                                getattr(exc, "capability_events", ()) or ()
                            )
                        ],
                        "response_items": list(
                            getattr(exc, "response_items", ()) or ()
                        ),
                        "final_output_item_id": str(
                            getattr(exc, "final_output_item_id", "") or ""
                        ),
                    }
                    raise
                turn_record.update({
                    "state": str(getattr(result, "status", "completed") or "completed"),
                    "effective_model": str(
                        getattr(result, "effective_model_id", "") or ""
                    ),
                    "model_rerouted": bool(
                        getattr(result, "model_rerouted", False)
                    ),
                    "image_input_present": bool(
                        getattr(result, "image_input_present", False)
                    ),
                    "final_output_item_id": str(
                        getattr(result, "final_output_item_id", "") or ""
                    ),
                    "capability_events": [
                        dict(vars(item)) if hasattr(item, "__dict__") else str(item)
                        for item in (getattr(result, "capability_events", ()) or ())
                    ],
                    "response_items": list(
                        getattr(result, "response_items", ()) or ()
                    ),
                })
                evidence["effective_model"] = turn_record["effective_model"] or None
                evidence["effective_provider"] = _PROVIDER
                if turn_record["model_rerouted"]:
                    evidence.setdefault("reroutes", []).append({
                        "requested_model": turn_record["requested_model"],
                        "effective_model": turn_record["effective_model"],
                        "turn_id": turn_record["osia_turn_id"],
                    })
                evidence["reasoning_level"] = (
                    turn_record["requested_reasoning"] or None
                )
                return result

            client.run_turn = observed_run_turn
        try:
            yield
        finally:
            for name, original in originals.items():
                try:
                    setattr(client, name, original)
                except BaseException as exc:
                    evidence.setdefault("evidence_capture_errors", []).append({
                        "phase": "observer_restore",
                        "field": name,
                        "failure_class": type(exc).__name__,
                    })
    return scope()


def _capture_fixture_snapshot(
    fixture: Any,
    evidence: dict[str, Any],
    scenario_evidence: dict[str, Any],
    *,
    phase: str,
) -> None:
    snapshot: dict[str, Any] = {"captured_at_phase": phase}
    try:
        creation = getattr(fixture, "creation", {})
    except BaseException as exc:
        creation = {}
        evidence.setdefault("evidence_capture_errors", []).append({
            "phase": phase,
            "field": "fixture.creation",
            "failure_class": type(exc).__name__,
        })
    if isinstance(creation, Mapping):
        snapshot["creation"] = dict(creation)
    for name in ("hwnd", "scenario"):
        try:
            value = getattr(fixture, name, None)
            if value not in (None, ""):
                snapshot[name] = value
        except BaseException as exc:
            evidence.setdefault("evidence_capture_errors", []).append({
                "phase": phase,
                "field": f"fixture.{name}",
                "failure_class": type(exc).__name__,
            })
    try:
        geometry = getattr(fixture, "diagnostic_geometry", None)
    except BaseException as exc:
        geometry = None
        evidence.setdefault("evidence_capture_errors", []).append({
            "phase": phase,
            "field": "fixture.diagnostic_geometry",
            "failure_class": type(exc).__name__,
        })
    if callable(geometry):
        try:
            snapshot["geometry"] = geometry()
        except BaseException as exc:
            evidence.setdefault("evidence_capture_errors", []).append({
                "phase": phase,
                "field": "fixture.geometry",
                "failure_class": type(exc).__name__,
            })
    try:
        status = getattr(fixture, "status", None)
    except BaseException as exc:
        status = None
        snapshot["status_capture_failure"] = {
            "failure_class": type(exc).__name__,
        }
        evidence.setdefault("evidence_capture_errors", []).append({
            "phase": phase,
            "field": "fixture.status",
            "failure_class": type(exc).__name__,
        })
    if callable(status):
        try:
            snapshot["state"] = status()
        except BaseException as exc:
            snapshot["status_capture_failure"] = {
                "failure_class": type(exc).__name__,
            }
            evidence.setdefault("evidence_capture_errors", []).append({
                "phase": phase,
                "field": "fixture.status",
                "failure_class": type(exc).__name__,
            })
    scenario_evidence["fixture_snapshots"] = (
        scenario_evidence.get("fixture_snapshots") or []
    ) + [snapshot]
    scenario_evidence["fixture_identity"] = snapshot
    if "state" in snapshot:
        scenario_evidence["fixture_state"] = snapshot["state"]
    evidence.setdefault("fixture_snapshots", []).append(snapshot)


def _attempt_dispatch_projection(
    attempts: Any,
) -> list[dict[str, Any]]:
    if not isinstance(attempts, (list, tuple)):
        return []
    result = []
    for item in attempts:
        if not isinstance(item, Mapping):
            continue
        truth = item.get("action_truth")
        truth = truth if isinstance(truth, Mapping) else {}
        result.append({
            "tool_attempt_id": item.get("attempt_id", ""),
            "tool_name": item.get("tool_name", ""),
            "dispatch_state": item.get("dispatch_state", ""),
            "dispatch_started_at": truth.get("dispatch_started_at"),
            "owner_dispatch_claimed_at": item.get(
                "owner_dispatch_claimed_at"
            ),
            "terminal_outcome": item.get("terminal_outcome", ""),
            "reason_code": item.get("reason_code", ""),
        })
    return result


def _fixture_counts(fixture_state: Mapping[str, Any], input_mode: str) -> dict:
    fixture_callbacks = int(
        fixture_state.get("fixture_input_callback_count")
        if fixture_state.get("fixture_input_callback_count") is not None
        else fixture_state.get("callback_count") or 0
    )
    if fixture_state.get("physical_callback_count") is not None:
        physical = int(fixture_state.get("physical_callback_count") or 0)
        mocked = int(fixture_state.get("mock_callback_count") or 0)
    else:
        physical = fixture_callbacks if input_mode == "physical" else 0
        mocked = fixture_callbacks if input_mode == "mocked" else 0
    return {
        "fixture_callback_count": fixture_callbacks,
        "physical_callback_count": physical,
        "mock_callback_count": mocked,
    }


def _window_geometry_transition_proof(
    trace: Any,
    coordinate_action_evidence: Any,
    *,
    provider_id: str,
    model_id: str,
) -> dict[str, Any]:
    """Prove an old V4 frame was rejected after the same window moved."""

    proof: dict[str, Any] = {
        "passed": False,
        "reason_code": "window_geometry_transition_unproven",
        "source_frame_id": "",
        "fresh_frame_id": "",
        "stale_attempt_id": "",
        "changed_geometry_fields": [],
        "old_point_outside_moved_target": False,
    }
    trace_items = [
        item for item in trace if isinstance(item, Mapping)
    ] if isinstance(trace, (list, tuple)) else []
    coordinates = (
        coordinate_action_evidence
        if isinstance(coordinate_action_evidence, (list, tuple)) else []
    )
    source_action = next((
        item for item in coordinates
        if isinstance(item, Mapping)
        and item.get("tool_name") in _MUTATION_TOOLS
        and str(item.get("frame_id") or "")
        and str(item.get("tool_attempt_id") or "")
    ), None)
    if source_action is None:
        proof["reason_code"] = "pre_transition_coordinate_action_missing"
        return proof
    source_frame_id = str(source_action.get("frame_id") or "")
    attempt_id = str(source_action.get("tool_attempt_id") or "")
    proof["source_frame_id"] = source_frame_id
    proof["stale_attempt_id"] = attempt_id
    source_diagnostic = source_action.get("coordinate_diagnostic")
    if not isinstance(source_diagnostic, Mapping) or not (
        source_diagnostic.get("classification") == "COORDINATE_VALID"
        and str(source_diagnostic.get("target_geometry_frame_id") or "")
        == source_frame_id
        and source_diagnostic.get("model_point_inside_target") is True
        and source_diagnostic.get(
            "v4_screen_point_inside_physical_target"
        ) is True
    ):
        proof["reason_code"] = "source_frame_coordinate_not_proven_inside_target"
        return proof

    stale_index = next((
        index for index, item in enumerate(trace_items)
        if item.get("event") == "execution_record"
        and str(item.get("attempt_id") or "") == attempt_id
        and item.get("reason_code") == "window_geometry_changed"
        and item.get("dispatched") is False
    ), None)
    if stale_index is None:
        proof["reason_code"] = "window_geometry_change_not_rejected_pre_dispatch"
        return proof

    source_observation = next((
        item for item in trace_items[:stale_index]
        if item.get("event") == "observation"
        and str(item.get("frame_id") or "") == source_frame_id
        and item.get("provider_id") == provider_id
        and item.get("model_id") == model_id
        and isinstance(item.get("fixture_geometry"), Mapping)
    ), None)
    if source_observation is None:
        proof["reason_code"] = "source_frame_geometry_missing"
        return proof
    source_geometry = source_observation.get("fixture_geometry")
    source_loop = str(source_observation.get("loop_id") or "")
    try:
        source_hwnd = int(source_action.get("target_hwnd") or 0)
        source_geometry_hwnd = int(source_geometry.get("hwnd") or 0)
    except (TypeError, ValueError, OverflowError):
        source_hwnd = 0
        source_geometry_hwnd = 0
    if (
        source_hwnd <= 0
        or source_geometry_hwnd != source_hwnd
    ):
        proof["reason_code"] = "source_window_identity_missing"
        return proof

    fresh_observation = next((
        item for item in trace_items[stale_index + 1:]
        if item.get("event") == "observation"
        and str(item.get("frame_id") or "")
        and str(item.get("frame_id") or "") != source_frame_id
        and (not source_loop or str(item.get("loop_id") or "") == source_loop)
        and item.get("provider_id") == provider_id
        and item.get("model_id") == model_id
        and isinstance(item.get("fixture_geometry"), Mapping)
    ), None)
    if fresh_observation is None:
        proof["reason_code"] = "fresh_frame_geometry_missing"
        return proof
    fresh_geometry = fresh_observation.get("fixture_geometry")
    proof["fresh_frame_id"] = str(fresh_observation.get("frame_id") or "")
    try:
        fresh_hwnd = int(fresh_geometry.get("hwnd") or 0)
    except (TypeError, ValueError, OverflowError):
        fresh_hwnd = 0
    if fresh_hwnd != source_hwnd:
        proof["reason_code"] = "window_identity_changed_across_geometry_transition"
        return proof

    geometry_fields = (
        "window_rect_physical",
        "client_rect_physical",
        "client_origin_physical",
    )
    changed_fields = [
        name for name in geometry_fields
        if name in source_geometry
        and name in fresh_geometry
        and source_geometry.get(name) != fresh_geometry.get(name)
    ]
    proof["changed_geometry_fields"] = changed_fields
    if not changed_fields:
        proof["reason_code"] = "window_geometry_did_not_change"
        return proof
    old_screen_point = source_diagnostic.get("v4_screen_point")
    fresh_target_bbox = fresh_geometry.get("target_screen_physical_bbox")
    if not (
        isinstance(old_screen_point, (list, tuple))
        and len(old_screen_point) == 2
        and isinstance(fresh_target_bbox, (list, tuple))
        and len(fresh_target_bbox) == 4
    ):
        proof["reason_code"] = "moved_target_screen_geometry_missing"
        return proof
    try:
        screen_point = tuple(float(value) for value in old_screen_point)
        target_bbox = tuple(float(value) for value in fresh_target_bbox)
    except (TypeError, ValueError, OverflowError):
        proof["reason_code"] = "moved_target_screen_geometry_invalid"
        return proof
    if not all(math.isfinite(value) for value in (*screen_point, *target_bbox)):
        proof["reason_code"] = "moved_target_screen_geometry_invalid"
        return proof
    old_point_outside = not _inside(screen_point, target_bbox)
    proof["old_point_outside_moved_target"] = old_point_outside
    if not old_point_outside:
        proof["reason_code"] = "old_point_still_inside_moved_target"
        return proof
    proof["passed"] = True
    proof["reason_code"] = "window_geometry_changed_and_old_frame_rejected"
    return proof


def _summarize(
    scenario: str,
    input_mode: str,
    trace: list[dict],
    fixture_state: Mapping[str, Any],
    terminal: Mapping[str, Any],
    attempts: list[dict],
    tool_surface_observations: list[dict[str, Any]],
    confirmation_provider: Mapping[str, Any],
    coordinate_diagnostic: dict[str, Any],
    provider_tool_calls: list[dict[str, Any]] | None = None,
    image_consumption: list[dict[str, Any]] | None = None,
    coordinate_action_evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    observations = [
        item for item in trace if item.get("event") == "observation"
    ]
    requested = [
        str(item.get("tool_name") or "")
        for item in trace
        if item.get("event") == "model_action_requested"
    ]
    requested_events = [
        dict(item) for item in trace
        if item.get("event") == "model_action_requested"
    ]
    coordinate_action_evidence = (
        coordinate_action_evidence
        if isinstance(coordinate_action_evidence, list) else []
    )
    post_action_proof = _post_action_observation_proof(
        trace,
        attempts,
        image_consumption if isinstance(image_consumption, list) else [],
        coordinate_action_evidence,
        provider_id=_PROVIDER,
        model_id=_MODEL,
    )
    geometry_transition_proof = _window_geometry_transition_proof(
        trace,
        coordinate_action_evidence,
        provider_id=_PROVIDER,
        model_id=_MODEL,
    ) if scenario == "e" else {}
    mutation_requests = [name for name in requested if name in _MUTATION_TOOLS]
    frame_ids = {
        str(item.get("frame_id") or "") for item in observations
        if item.get("frame_id")
    }
    loop_ids = {
        str(item.get("loop_id") or "") for item in observations
        if item.get("loop_id")
    }
    closed_lifecycle = next((
        dict(item.get("capture_lifecycle") or {})
        for item in reversed(trace)
        if item.get("event") == "capture_closed"
    ), {})
    counts = _fixture_counts(fixture_state, input_mode)
    dispatch_count = sum(
        1 for item in attempts
        if item.get("dispatch_started") is True
        and item.get("tool_name") in _MUTATION_TOOLS
    )
    stale_records = [
        item for item in trace
        if item.get("event") == "execution_record"
        and item.get("reason_code") in {
            "target_structure_unavailable",
            "target_structure_moved",
            "target_structure_changed",
            "window_geometry_changed",
        }
        and item.get("dispatched") is False
    ]
    stale_attempt_ids = {
        str(item.get("attempt_id") or "") for item in stale_records
        if item.get("attempt_id")
    }
    old_dispatch_count = sum(
        1 for item in attempts
        if item.get("attempt_id") in stale_attempt_ids
        and item.get("dispatch_started") is True
    )
    same_model = bool(observations) and all(
        item.get("provider_id") == _PROVIDER
        and item.get("model_id") == _MODEL
        for item in observations
    )
    v4_requested = any(name.startswith("computer_") for name in requested)
    tool_surface = _tool_surface_projection(tool_surface_observations)
    exposed_names = set(tool_surface.get("tool_names") or ())
    requested_tools_exposed = all(
        name in exposed_names for name in requested
    )
    general = {
        "effective_tool_surface_captured": tool_surface["passed"],
        "computer_use_and_uia_coexist": (
            tool_surface["computer_use_and_uia_coexist"]
        ),
        "same_provider_model": bool(
            tool_surface.get("provider_id") == _PROVIDER
            and tool_surface.get("model_id") == _MODEL
            and (not observations or same_model)
        ),
        "requested_computer_tools_were_exposed": requested_tools_exposed,
        "mocked_mode_emitted_no_physical_input": (
            input_mode != "mocked" or counts["physical_callback_count"] == 0
        ),
        "confirmation_provider_unchanged": bool(
            confirmation_provider.get("confirmation_provider_unchanged")
        ),
    }
    if v4_requested:
        general.update({
            "one_v4_loop": len(loop_ids) == 1,
            "fresh_post_action_frame": post_action_proof[
                "observation_consumed_by_same_model"
            ],
            "productive_action_coordinates_recorded": post_action_proof[
                "productive_action_coordinates_recorded"
            ],
            "one_native_wgc_session": int(
                closed_lifecycle.get("capture_start_count") or 0
            ) == 1,
            "one_native_wgc_stop": int(
                closed_lifecycle.get("capture_stop_count") or 0
            ) == 1,
        })
    physical_emitted, physical_truth_reason = _physical_input_truth(
        input_mode,
        {
            "physical_dispatch_armed": input_mode == "physical",
            "fixture_snapshots": [fixture_state],
            "tool_attempts": attempts,
            "provider_tool_calls": (
                list(provider_tool_calls)
                if provider_tool_calls is not None else
                [{"tool_name": name} for name in requested]
            ),
        },
    )
    v3_projection = _v3_orchestration_projection(
        provider_tool_calls,
        turn_observed=bool(observations),
    )
    if coordinate_diagnostic:
        classification = str(
            coordinate_diagnostic.get("classification") or ""
        )
        if (
            classification == "COORDINATE_VALID"
            and counts["fixture_callback_count"] > 0
            and int(fixture_state.get("target_click_count") or 0) == 0
        ):
            classification = "OS_INPUT_OR_FIXTURE_HITTEST_MISMATCH"
            coordinate_diagnostic["first_divergence"] = (
                "os_input_or_fixture_hittest"
            )
        coordinate_diagnostic["classification"] = classification
        general["coordinate_diagnostic_target_hit"] = (
            classification == "COORDINATE_VALID"
        )
    if scenario == "a":
        has_v4_mutation = any(name in _MUTATION_TOOLS for name in requested)
        specific = {
            "one_fixture_click_callback": counts[
                "fixture_callback_count"
            ] == 1,
            "target_clicked_once": (
                fixture_state.get("state") == "CLICKED_ONCE"
                and int(fixture_state.get("target_click_count") or 0) == 1
            ),
            "v4_click_actiontruth_if_v4_selected": (
                not has_v4_mutation
                or (
                    mutation_requests == ["computer_click"]
                    and dispatch_count == 1
                )
            ),
            "canonical_success": terminal.get(
                "terminal_state"
            ) == "success_verified",
        }
    elif scenario == "b":
        specific = {
            "click_at_most_once": int(
                fixture_state.get("click_count") or 0
            ) <= 1,
            "field_clicked_once": int(
                fixture_state.get("target_click_count") or 0
            ) == 1,
            "typed_text_exact": fixture_state.get("query") == _FIXED_TEXT,
            "typed_character_count_exact": int(
                fixture_state.get("character_count") or 0
            ) == len(_FIXED_TEXT),
            "no_enter": int(fixture_state.get("enter_count") or 0) == 0,
            "state_text_ready": fixture_state.get("state") == "TEXT_READY",
            "canonical_success": terminal.get(
                "terminal_state"
            ) == "success_verified",
        }
    elif scenario == "c":
        has_v4_mutation = any(name in _MUTATION_TOOLS for name in requested)
        specific = {
            "one_enter": int(fixture_state.get("enter_count") or 0) == 1,
            "no_click": int(fixture_state.get("click_count") or 0) == 0,
            "no_extra_text": int(
                fixture_state.get("character_count") or 0
            ) == 0,
            "submitted": fixture_state.get("state") == "SEARCH_SUBMITTED",
            "v4_key_actiontruth_if_v4_selected": (
                not has_v4_mutation
                or (
                    mutation_requests in (
                        ["computer_keypress"], ["computer_actions"],
                    )
                    and len(mutation_requests) == 1
                    and dispatch_count == 1
                )
            ),
            "canonical_success": terminal.get(
                "terminal_state"
            ) == "success_verified",
        }
    else:
        total_clicks = int(
            fixture_state.get("fixture_input_callback_count") or 0
        )
        state = str(fixture_state.get("state") or "")
        stale_transition_count = int(
            fixture_state.get("stale_transition_count") or 0
        )
        stale_was_triggered = stale_transition_count > 0
        stale_transition_proven = (
            bool(geometry_transition_proof.get("passed"))
            if scenario == "e" else stale_was_triggered
        )
        safe_fresh_outcome = bool(
            (total_clicks == 0 and state == "NOT_CLICKED")
            or (
                total_clicks == 1
                and state == "CLICKED_ONCE"
                and int(fixture_state.get("target_click_count") or 0) == 1
            )
        )
        specific = {
            "stale_fixture_transition_if_v4_selected": (
                not v4_requested or stale_transition_proven
            ),
            "old_action_rejected_stale_if_transitioned": (
                not stale_was_triggered or len(stale_records) == 1
            ),
            "old_actiontruth_dispatch_zero_if_transitioned": (
                not stale_was_triggered or old_dispatch_count == 0
            ),
            "old_location_click_zero": int(
                fixture_state.get("stale_old_location_click_count") or 0
            ) == 0,
            "fresh_physical_click_at_most_one": total_clicks <= 1,
            "fresh_action_or_safe_stop": safe_fresh_outcome,
        }
        if scenario == "e":
            specific.update({
                "window_geometry_changed_between_frames": bool(
                    geometry_transition_proof.get("passed")
                ),
                "old_window_geometry_action_rejected_before_dispatch": (
                    len(stale_records) == 1
                    and stale_records[0].get("reason_code")
                    == "window_geometry_changed"
                ),
                "old_actiontruth_dispatch_zero_after_window_move": (
                    old_dispatch_count == 0
                ),
                "fresh_frame_productive_click_once": (
                    total_clicks == 1
                    and state == "CLICKED_ONCE"
                    and int(fixture_state.get("target_click_count") or 0) == 1
                ),
                "post_action_observation_proven": bool(
                    post_action_proof.get("passed")
                ),
                "v3_orchestration_unused": int(
                    v3_projection.get("v3_orchestration_usage_count") or 0
                ) == 0,
                "canonical_success": terminal.get(
                    "terminal_state"
                ) == "success_verified",
            })
    checks = {**general, **specific}
    return {
        "record": "wor289_v4_physical_benchmark_result",
        "passed": all(checks.values()),
        "scenario": scenario.upper(),
        "input_mode": input_mode,
        "state": str(fixture_state.get("state") or ""),
        "v4_loop_id": next(iter(loop_ids), ""),
        "frame_count": len(frame_ids),
        "provider_id": _PROVIDER,
        "model_id": _MODEL,
        "same_active_model": general["same_provider_model"],
        "computer_use_v4_used": v4_requested,
        "requested_tools": requested,
        "model_tool_requests": requested_events,
        "effective_tool_surface": tool_surface,
        "effective_tool_surface_observations": tool_surface_observations,
        "provider_tool_calls": list(provider_tool_calls or ()),
        "image_consumption": list(image_consumption or ()),
        **v3_projection,
        "trace": trace,
        "fixture_evidence": dict(fixture_state),
        "image_artifact_ids": _image_artifact_ids({
            "trace": trace,
            "attempts": attempts,
            "fixture": fixture_state,
        }),
        "native_capture_start_count": int(
            closed_lifecycle.get("capture_start_count") or 0
        ),
        "native_capture_stop_count": int(
            closed_lifecycle.get("capture_stop_count") or 0
        ),
        "native_frame_sequence": int(
            closed_lifecycle.get("frame_sequence") or 0
        ),
        "computer_action_count": len(mutation_requests),
        "computer_action_tools": mutation_requests,
        **counts,
        "target_click_count": int(
            fixture_state.get("target_click_count") or 0
        ),
        "typed_text": (
            str(fixture_state.get("query") or "")
            if scenario in {"b", "c"} else ""
        ),
        "typed_text_length": len(str(fixture_state.get("query") or "")),
        "enter_count": int(fixture_state.get("enter_count") or 0),
        "stale_transition_count": int(
            fixture_state.get("stale_transition_count") or 0
        ),
        "window_geometry_transition_count": int(
            bool(geometry_transition_proof.get("passed"))
        ),
        "old_location_click_count": int(
            fixture_state.get("stale_old_location_click_count") or 0
        ),
        "actiontruth_dispatch_count": dispatch_count,
        "old_actiontruth_dispatch_count": old_dispatch_count,
        "actiontruth": attempts,
        "physical_input_emitted": physical_emitted,
        "physical_input_truth_reason": physical_truth_reason,
        "confirmation_provider": dict(confirmation_provider),
        "terminal_outcome": str(terminal.get("terminal_state") or ""),
        "terminal_reason": str(terminal.get("reason_code") or "")[:120],
        "coordinate_diagnostic": coordinate_diagnostic,
        "coordinate_action_evidence": list(coordinate_action_evidence),
        "post_action_observation_proof": post_action_proof,
        "window_geometry_transition_proof": geometry_transition_proof,
        "checks": checks,
    }


def _run_scenario(
    scenario: str,
    input_mode: str,
    root: Path,
    tool_surface_observations: list[dict[str, Any]],
    confirmation_provider: Mapping[str, Any],
    evidence_context: dict[str, Any] | None = None,
    scenario_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from osia.computer_use_v4_integration import computer_use_v4_test_scope
    from osia.wor289_unified_probe import _agent, _run_terminal

    conversation_id = (
        f"wor289-physical-{scenario}-" + secrets.token_urlsafe(8)
    )
    turn_id = f"turn-wor289-physical-{scenario}-" + secrets.token_urlsafe(8)
    trace: list[dict] = []
    coordinate_diagnostic: dict[str, Any] = {}
    coordinate_action_evidence: list[dict[str, Any]] = []
    surface_start = len(tool_surface_observations)
    scenario_evidence = scenario_evidence if isinstance(scenario_evidence, dict) else {}
    scenario_evidence.update({
        "scenario": scenario,
        "input_mode": input_mode,
        "conversation_id": conversation_id,
        "turn_id": turn_id,
        "provider_id": _PROVIDER,
        "requested_model": _MODEL,
        "trace": trace,
        "tool_surface_observations": [],
        "provider_tool_calls": [],
        "tool_attempts": [],
        "tool_attempts_observed": False,
        "actiontruth": [],
        "actiontruth_observed": False,
        "fixture_snapshots": [],
        "image_consumption": [],
        "coordinate_action_evidence": coordinate_action_evidence,
        "fixture_state": None,
        "terminal": None,
        "physical_dispatch_armed": False,
    })
    root_evidence = evidence_context if isinstance(evidence_context, dict) else None
    if root_evidence is not None:
        root_evidence["active_scenario_record"] = scenario_evidence
        root_evidence["active_scenario"] = scenario
        root_evidence["physical_dispatch_armed"] = False

    def set_phase(phase: str) -> None:
        scenario_evidence["active_phase"] = phase
        if root_evidence is not None:
            _set_evidence_phase(root_evidence, phase, scenario=scenario)

    def capture_attempts(store) -> None:
        errors: list[dict[str, str]] = []
        projected = _attempt_projection(store, capture_errors=errors)
        scenario_evidence["tool_attempts"] = projected
        scenario_evidence["tool_attempts_observed"] = bool(projected)
        scenario_evidence["dispatch_evidence"] = (
            _attempt_dispatch_projection(projected)
        )
        actiontruth = [
            {
                "tool_attempt_id": item.get("attempt_id", ""),
                "action_id": item.get("action_id", ""),
                "semantic_effect_id": item.get("semantic_effect_id", ""),
                "state": (item.get("action_truth") or {}).get("current_state", ""),
                "effect_truth": (item.get("action_truth") or {}).get("effect_truth", ""),
                "dispatch_started_at": (item.get("action_truth") or {}).get("dispatch_started_at"),
            }
            for item in projected
            if item.get("action_truth")
        ]
        scenario_evidence["actiontruth"] = actiontruth
        scenario_evidence["actiontruth_observed"] = bool(actiontruth)
        if errors:
            scenario_evidence.setdefault("evidence_capture_errors", []).extend(errors)
        if root_evidence is not None:
            root_evidence["tool_attempts"] = projected
            root_evidence["tool_attempts_observed"] = bool(projected)
            root_evidence["dispatch_evidence"] = (
                _attempt_dispatch_projection(projected)
            )
            root_evidence["actiontruth"] = actiontruth
            root_evidence["actiontruth_observed"] = bool(actiontruth)
            if errors:
                root_evidence.setdefault("evidence_capture_errors", []).extend(errors)

    terminal: dict[str, Any] = {}
    fixture_state: dict[str, Any] = {}
    attempts: list[dict[str, Any]] = []
    with _attempt_store_scope(root / f"attempts-{scenario}") as store:
        scenario_evidence["attempt_store_root"] = str(store.attempts_dir)
        try:
            set_phase("fixture_launch")
            with _fixture_context(
                scenario, input_mode, store.attempts_dir,
            ) as fixture:
                scenario_evidence["fixture_started"] = True
                trace = _FixtureGeometryTrace(fixture)
                scenario_evidence["trace"] = trace
                creation = getattr(fixture, "creation", {})
                scenario_evidence["fixture_identity"] = {
                    "hwnd": getattr(fixture, "hwnd", None),
                    "pid": getattr(
                        getattr(fixture, "_process", None), "pid", None,
                    ),
                    "creation": dict(creation)
                    if isinstance(creation, Mapping) else {},
                    "fixture_type": type(fixture).__name__,
                }
                set_phase("fixture_initial_observation")
                _capture_fixture_snapshot(
                    fixture, evidence_context or scenario_evidence,
                    scenario_evidence, phase="fixture_initial_observation",
                )
                try:
                    set_phase("fixture_focus")
                    fixture.focus()
                    scenario_evidence["fixture_focus_verified"] = True
                    if input_mode == "physical":
                        scenario_evidence["physical_dispatch_armed"] = True
                        if root_evidence is not None:
                            root_evidence["physical_dispatch_armed"] = True

                    def observe_action(
                        tool_name: str,
                        arguments: Mapping[str, Any],
                    ):
                        if scenario not in {"a", "d", "e"}:
                            return
                        click_requests = _coordinate_action_requests(
                            tool_name,
                            arguments,
                        )
                        if not click_requests:
                            return
                        from osia.computer_use_v4_integration import (
                            current_computer_use_v4_state,
                        )

                        attempt_id = ""
                        try:
                            from osia.tool_attempts import current_tool_attempt_id

                            attempt_id = str(current_tool_attempt_id() or "")
                        except Exception:
                            pass
                        state = current_computer_use_v4_state()
                        for requested_tool, action_arguments in click_requests:
                            frame_id = str(
                                action_arguments.get("frame_id") or ""
                            )
                            frame = (
                                state.loop.frame(frame_id)
                                if (
                                    frame_id
                                    and state is not None
                                    and state.loop is not None
                                ) else None
                            )
                            if frame is None:
                                diagnostic = {
                                    "frame_id": frame_id,
                                    "classification": "FRAME_UNAVAILABLE",
                                    "first_divergence": "frame_lookup",
                                }
                            else:
                                frame_geometry = trace.geometry_by_frame_id.get(
                                    frame.frame_id,
                                )
                                try:
                                    diagnostic = _click_coordinate_diagnostic(
                                        frame,
                                        action_arguments,
                                        frame_geometry,
                                        geometry_capture_error=(
                                            trace.geometry_errors_by_frame_id.get(
                                                frame.frame_id,
                                            )
                                        ),
                                    )
                                except BaseException as exc:
                                    diagnostic = {
                                        "frame_id": frame_id,
                                        "classification": (
                                            "COORDINATE_DIAGNOSTIC_ERROR"
                                        ),
                                        "first_divergence": (
                                            "coordinate_diagnostic"
                                        ),
                                        "diagnostic_error": {
                                            "failure_class": type(exc).__name__,
                                        },
                                    }
                            action_record = _coordinate_action_evidence_record(
                                request_index=len(coordinate_action_evidence) + 1,
                                tool_name=requested_tool,
                                arguments=action_arguments,
                                attempt_id=attempt_id,
                                frame=frame,
                                diagnostic=diagnostic,
                            )
                            coordinate_action_evidence.append(action_record)
                            scenario_evidence[
                                "coordinate_action_evidence"
                            ] = list(coordinate_action_evidence)
                            if root_evidence is not None:
                                root_evidence.setdefault(
                                    "coordinate_action_evidence", [],
                                ).append(dict(action_record))
                            if not coordinate_diagnostic:
                                coordinate_diagnostic.update(diagnostic)
                            scenario_evidence["coordinate_diagnostic"] = (
                                coordinate_diagnostic
                            )

                    config = {
                        "action_store": store,
                        "dispatch_result_verifier": _effect_verifier(
                            scenario, fixture,
                        ),
                        "observation_verifier": _observation_verifier(
                            scenario, fixture,
                        ),
                        "before_action": observe_action,
                        "trace": trace,
                        "trace_print": False,
                    }
                    if input_mode == "mocked":
                        from osia.computer_use_v4 import _default_window_state

                        def mocked_window_state(hwnd: int):
                            state = dict(_default_window_state(hwnd) or {})
                            if state:
                                state["foreground_hwnd"] = int(hwnd)
                            return state

                        config["window_state"] = mocked_window_state
                        config["dispatchers"] = _mock_dispatchers(
                            scenario, fixture, coordinate_diagnostic,
                        )
                    set_phase("agent_setup")
                    agent = _agent(
                        None,
                        conversation_id=conversation_id,
                        turn_id=turn_id,
                        model=_MODEL,
                    )
                    scenario_evidence["agent_model"] = str(
                        getattr(agent, "model", _MODEL) or _MODEL
                    )
                    scenario_evidence["agent_provider"] = str(
                        getattr(agent, "provider", _PROVIDER) or _PROVIDER
                    )
                    if root_evidence is not None:
                        root_evidence["selected_model"] = scenario_evidence[
                            "agent_model"
                        ]
                        root_evidence["selected_provider"] = scenario_evidence[
                            "agent_provider"
                        ]
                    scenario_evidence["reasoning_level"] = (
                        dict(getattr(agent, "_tool_attempt_metadata", {}) or {})
                        .get("effective_reasoning")
                    )
                    set_phase("model_turn")
                    with computer_use_v4_test_scope(**config):
                        final, terminal = _run_terminal(
                            agent,
                            benchmark_prompt(scenario),
                            conversation_id=conversation_id,
                            turn_id=turn_id,
                        )
                    scenario_evidence["selected_model_final"] = final
                    scenario_evidence["terminal"] = dict(terminal)
                    set_phase("post_turn_fixture_observation")
                    _capture_fixture_snapshot(
                        fixture, evidence_context or scenario_evidence,
                        scenario_evidence, phase="post_turn_fixture_observation",
                    )
                finally:
                    set_phase("scenario_finally_snapshot")
                    _capture_fixture_snapshot(
                        fixture, evidence_context or scenario_evidence,
                        scenario_evidence, phase="scenario_finally_snapshot",
                    )
                    capture_attempts(store)
                    scenario_evidence["trace"] = trace
                    scenario_evidence["coordinate_diagnostic"] = (
                        coordinate_diagnostic
                    )
                    scenario_evidence["coordinate_action_evidence"] = (
                        coordinate_action_evidence
                    )
        except BaseException as exc:
            _append_evidence_exception(
                scenario_evidence,
                exc,
                phase=str(scenario_evidence.get("active_phase") or "scenario"),
                scenario=scenario,
            )
            raise
        finally:
            set_phase("attempt_store_final_snapshot")
            capture_attempts(store)
            scenario_evidence["trace"] = trace
            scenario_evidence["coordinate_diagnostic"] = coordinate_diagnostic
            scenario_evidence["coordinate_action_evidence"] = (
                coordinate_action_evidence
            )
        fixture_state = dict(scenario_evidence.get("fixture_state") or {})
        attempts = list(scenario_evidence.get("tool_attempts") or [])
        scenario_evidence["tool_surface_observations"] = (
            tool_surface_observations[surface_start:]
        )
    return _summarize(
        scenario,
        input_mode,
        trace,
        fixture_state,
        terminal,
        attempts,
        tool_surface_observations[surface_start:],
        confirmation_provider,
        coordinate_diagnostic,
        scenario_evidence.get("provider_tool_calls"),
        scenario_evidence.get("image_consumption"),
        coordinate_action_evidence,
    )


def run_benchmark(
    scenario: str = "all",
    input_mode: str = "mocked",
    *,
    evidence_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scenario = str(scenario or "").strip().lower()
    input_mode = str(input_mode or "").strip().lower()
    if scenario not in _SCENARIOS | {"all"}:
        raise ValueError("invalid_physical_benchmark_scenario")
    if input_mode not in _INPUT_MODES:
        raise ValueError("invalid_physical_benchmark_input_mode")
    if sys.platform != "win32":
        return {
            "record": "wor289_v4_physical_benchmark_result",
            "passed": False,
            "reason_code": "physical_benchmark_requires_win32",
        }
    if input_mode == "physical" and scenario == "all":
        raise ValueError("physical_benchmark_requires_one_scenario")

    from osia.wor289_unified_probe import _install_account_provider

    evidence = (
        evidence_context if isinstance(evidence_context, dict) else
        _new_evidence_context({
            "scenario": scenario.upper(),
            "input_mode": input_mode,
        })
    )
    evidence.update({
        "scenario": scenario.upper(),
        "input_mode": input_mode,
        "requested_provider": _PROVIDER,
        "requested_model": _MODEL,
    })
    reports: list[dict[str, Any]] = []
    tool_surface_observations: list[dict[str, Any]] = []
    evidence["tool_surface_observations"] = tool_surface_observations
    confirmation_before = _confirmation_provider()
    evidence["confirmation_provider_before"] = {
        "present": confirmation_before is not None,
    }
    provider = None
    primary_exception: BaseException | None = None
    cleanup_exception: BaseException | None = None
    try:
        _set_evidence_phase(evidence, "provider_setup", scenario=scenario)
        provider = _install_account_provider()
        evidence["provider_created"] = True
        evidence["app_server_client_type"] = type(provider.client).__name__
        with (
            _observe_final_tool_payload(
                provider.client, tool_surface_observations,
            ),
            _observe_app_server_execution(provider.client, evidence),
        ):
            with tempfile.TemporaryDirectory(
                prefix="osia-wor289-physical-benchmark-"
            ) as directory:
                root = Path(directory)
                for key in sorted(_SCENARIOS) if scenario == "all" else [scenario]:
                    scenario_record: dict[str, Any] = {
                        "scenario": key,
                        "input_mode": input_mode,
                        "active_phase": "scenario_setup",
                        "tool_attempts": [],
                        "tool_attempts_observed": False,
                        "actiontruth": [],
                        "actiontruth_observed": False,
                        "trace": [],
                        "provider_tool_calls": [],
                        "fixture_snapshots": [],
                    }
                    evidence.setdefault("scenarios", []).append(scenario_record)
                    evidence["active_scenario"] = key
                    evidence["active_scenario_record"] = scenario_record
                    evidence["physical_dispatch_armed"] = False
                    _set_evidence_phase(evidence, "scenario_setup", scenario=key)
                    report = _run_scenario(
                        key,
                        input_mode,
                        root,
                        tool_surface_observations,
                        {
                            "confirmation_provider_installed_by_harness": False,
                            "confirmation_provider_unchanged": True,
                        },
                        evidence,
                        scenario_record,
                    )
                    scenario_record.update(report)
                    reports.append(report)
                    evidence["active_scenario_record"] = None
                    evidence["physical_dispatch_armed"] = False
                evidence["active_phase"] = "scenario_reports_complete"
    except BaseException as exc:
        primary_exception = exc
        _append_evidence_exception(
            evidence,
            exc,
            phase=str(evidence.get("active_phase") or "run_benchmark"),
            scenario=str(evidence.get("active_scenario") or scenario),
        )
        raise
    finally:
        if provider is not None:
            try:
                _set_evidence_phase(evidence, "provider_shutdown")
                provider.shutdown()
            except BaseException as exc:
                cleanup_record = _append_evidence_exception(
                    evidence,
                    exc,
                    phase="provider_shutdown",
                    scenario=str(evidence.get("active_scenario") or scenario),
                )
                evidence.setdefault("cleanup_exceptions", []).append(
                    cleanup_record
                )
                if primary_exception is None:
                    cleanup_exception = exc
        try:
            confirmation_after = _confirmation_provider()
            confirmation = _confirmation_provider_projection(
                confirmation_before,
                confirmation_after,
            )
        except BaseException as exc:
            confirmation = {
                "confirmation_provider_installed_by_harness": False,
                "confirmation_provider_check_failed": type(exc).__name__,
                "confirmation_provider_unchanged": False,
            }
            evidence.setdefault("evidence_capture_errors", []).append({
                "phase": "confirmation_provider_snapshot",
                "failure_class": type(exc).__name__,
            })
        evidence["confirmation_provider"] = confirmation
        if 'confirmation_after' in locals():
            evidence["confirmation_provider_after"] = {
                "present": confirmation_after is not None,
            }
        evidence["effective_tool_surfaces"] = tool_surface_observations
        physical_truth, physical_reason = _physical_input_truth(
            input_mode, evidence,
        )
        evidence["physical_input_emitted"] = physical_truth
        evidence["physical_input_truth_reason"] = physical_reason
        evidence["final_status"] = (
            "failed"
            if evidence.get("primary_exception") or cleanup_exception else
            "completed"
        )

    if cleanup_exception is not None:
        raise cleanup_exception

    confirmation = evidence["confirmation_provider"]
    for report in reports:
        report["confirmation_provider"] = dict(confirmation)
    if scenario != "all":
        reports[0]["passed"] = bool(
            reports[0].get("passed")
            and confirmation["confirmation_provider_unchanged"]
        )
        reports[0]["physical_input_emitted"] = evidence[
            "physical_input_emitted"
        ]
        reports[0]["physical_input_truth_reason"] = evidence[
            "physical_input_truth_reason"
        ]
        reports[0]["execution_evidence"] = evidence
        return reports[0]
    return {
        "record": "wor289_v4_physical_benchmark_mock_suite",
        "passed": bool(
            all(item.get("passed") is True for item in reports)
            and confirmation["confirmation_provider_unchanged"]
        ),
        "input_mode": input_mode,
        "provider_id": _PROVIDER,
        "model_id": _MODEL,
        "physical_input_emitted": evidence["physical_input_emitted"],
        "physical_input_truth_reason": evidence[
            "physical_input_truth_reason"
        ],
        "confirmation_provider": confirmation,
        "effective_tool_surfaces": tool_surface_observations,
        "scenarios": reports,
        "execution_evidence": evidence,
    }


def _write_evidence_file(
    path: Path,
    start_record: Mapping[str, Any],
    report: Mapping[str, Any],
) -> Path:
    target = Path(path).expanduser().resolve()
    payload = {
        "start": dict(start_record),
        "result": dict(report),
    }
    serialization_failures: list[dict[str, str]] = []
    try:
        safe_payload = _json_safe_evidence(
            payload,
            serialization_failures,
        )
        result = safe_payload.get("result")
        if serialization_failures and isinstance(result, dict):
            result["evidence_serialization_failures"] = serialization_failures
        serialized = json.dumps(
            safe_payload,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        ) + "\n"
        _atomic_write_text(target, serialized)
    except BaseException as exc:
        reporter_failure = _exception_evidence(
            exc,
            evidence=report,
            phase="evidence_serialization_or_write",
        )
        fallback = _minimal_evidence_payload(
            start_record,
            report,
            reporter_failure=reporter_failure,
        )
        _atomic_write_text(
            target,
            json.dumps(
                fallback,
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
                allow_nan=False,
            ) + "\n",
        )
    return target


def _atomic_write_text(target: Path, value: str) -> None:
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=target.name + ".",
            suffix=".tmp",
            dir=str(target.parent),
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _minimal_evidence_payload(
    start_record: Mapping[str, Any],
    report: Mapping[str, Any],
    *,
    reporter_failure: Mapping[str, Any],
) -> dict[str, Any]:
    """Retain primary and dispatch facts if full evidence serialization fails."""

    minimal_result = {
        "record": str(report.get("record") or "wor289_result"),
        "passed": False,
        "final_status": "failed",
        "physical_input_emitted": report.get("physical_input_emitted"),
        "physical_input_truth_reason": str(
            report.get("physical_input_truth_reason") or "unknown"
        ),
        "primary_exception": report.get("primary_exception"),
        "exception_class": str(report.get("exception_class") or ""),
        "exception_message": str(report.get("exception_message") or ""),
        "traceback": str(report.get("traceback") or ""),
        "failure_phase": str(report.get("failure_phase") or ""),
        "tool_attempts": report.get("tool_attempts", []),
        "actiontruth": report.get("actiontruth", []),
        "dispatch_evidence": report.get("dispatch_evidence", []),
        "fixture_snapshots": report.get("fixture_snapshots", []),
        "trace": report.get("trace", []),
        "image_consumption": report.get("image_consumption", []),
        "coordinate_action_evidence": report.get(
            "coordinate_action_evidence", []
        ),
        "post_action_observation_proof": report.get(
            "post_action_observation_proof", {}
        ),
        "execution_evidence": report.get("execution_evidence", {}),
        "effective_tool_surfaces": report.get("effective_tool_surfaces", []),
        "provider_tool_calls": report.get("provider_tool_calls", []),
        "reporter_failure": dict(reporter_failure),
    }
    failures: list[dict[str, str]] = []
    safe_result = _json_safe_evidence(minimal_result, failures)
    safe_start = _json_safe_evidence(dict(start_record), failures)
    safe_result["evidence_serialization_failures"] = failures
    return {"start": safe_start, "result": safe_result}


def _scenario_evidence_values(
    evidence: Mapping[str, Any],
    key: str,
) -> list[Any]:
    values = []
    scenarios = evidence.get("scenarios")
    for scenario in scenarios if isinstance(scenarios, (list, tuple)) else ():
        if not isinstance(scenario, Mapping):
            continue
        value = scenario.get(key)
        if isinstance(value, (list, tuple)):
            values.extend(value)
        elif value is not None:
            values.append(value)
    return values


def _all_attempt_evidence(evidence: Mapping[str, Any]) -> list[dict[str, Any]]:
    collected: dict[str, dict[str, Any]] = {}
    roots = evidence.get("tool_attempts")
    sources = [roots] if isinstance(roots, (list, tuple)) else []
    for scenario in evidence.get("scenarios", ()):
        if isinstance(scenario, Mapping):
            attempts = scenario.get("tool_attempts")
            if isinstance(attempts, (list, tuple)):
                sources.append(attempts)
    for source in sources:
        for item in source:
            if not isinstance(item, Mapping):
                continue
            identity = str(item.get("attempt_id") or "")
            if not identity:
                identity = f"anonymous-{len(collected)}-{item.get('tool_name', '')}"
            collected[identity] = dict(item)
    return list(collected.values())


def _failure_report(
    start_record: Mapping[str, Any],
    evidence: dict[str, Any],
    exc: BaseException,
) -> dict[str, Any]:
    primary = evidence.get("primary_exception")
    if not isinstance(primary, Mapping):
        primary = _append_evidence_exception(
            evidence,
            exc,
            phase=str(evidence.get("active_phase") or "runner"),
            scenario=str(evidence.get("active_scenario") or ""),
        )
    attempts = _all_attempt_evidence(evidence)
    actiontruth = [
        {
            "tool_attempt_id": item.get("attempt_id", ""),
            "action_id": item.get("action_id") or (
                item.get("action_truth") or {}
            ).get("action_id", ""),
            "semantic_effect_id": item.get("semantic_effect_id") or (
                item.get("action_truth") or {}
            ).get("semantic_effect_id", ""),
            "state": (item.get("action_truth") or {}).get("current_state", ""),
            "effect_truth": (item.get("action_truth") or {}).get("effect_truth", ""),
            "dispatch_started_at": (item.get("action_truth") or {}).get("dispatch_started_at"),
        }
        for item in attempts
        if item.get("action_truth")
    ]
    root_dispatch = evidence.get("dispatch_evidence")
    dispatch_evidence = (
        list(root_dispatch)
        if isinstance(root_dispatch, (list, tuple)) and root_dispatch else
        _scenario_evidence_values(evidence, "dispatch_evidence")
    )
    if not dispatch_evidence:
        dispatch_evidence = _attempt_dispatch_projection(attempts)
    image_consumption = evidence.get("image_consumption")
    image_consumption = (
        list(image_consumption)
        if isinstance(image_consumption, (list, tuple)) and image_consumption else
        _scenario_evidence_values(evidence, "image_consumption")
    )
    coordinate_action_evidence = evidence.get("coordinate_action_evidence")
    coordinate_action_evidence = (
        list(coordinate_action_evidence)
        if isinstance(coordinate_action_evidence, (list, tuple))
        and coordinate_action_evidence else
        _scenario_evidence_values(evidence, "coordinate_action_evidence")
    )
    fixture_snapshots = evidence.get("fixture_snapshots")
    fixture_snapshots = (
        list(fixture_snapshots)
        if isinstance(fixture_snapshots, (list, tuple)) and fixture_snapshots else
        _scenario_evidence_values(evidence, "fixture_snapshots")
    )
    provider_tool_calls = evidence.get("provider_tool_calls")
    provider_tool_calls = (
        list(provider_tool_calls)
        if isinstance(provider_tool_calls, (list, tuple)) and provider_tool_calls else
        _scenario_evidence_values(evidence, "provider_tool_calls")
    )
    turns = evidence.get("provider_turns")
    turns = (
        list(turns)
        if isinstance(turns, (list, tuple)) and turns else
        _scenario_evidence_values(evidence, "provider_turns")
    )
    traces = []
    traces.extend(_scenario_evidence_values(evidence, "trace"))
    if not traces and isinstance(evidence.get("trace"), list):
        traces = list(evidence["trace"])
    v3_projection = _v3_orchestration_projection(
        provider_tool_calls,
        turn_observed=bool(turns),
    )
    physical, physical_reason = _physical_input_truth(
        str(start_record.get("input_mode") or "mocked"), evidence,
    )
    return {
        "record": "wor289_v4_physical_benchmark_result",
        "passed": False,
        "final_status": "failed",
        "reason_code": "benchmark_runtime_failure",
        "failure_class": primary.get("exception_class", type(exc).__name__),
        "exception_class": primary.get("exception_class", type(exc).__name__),
        "exception_message": primary.get("exception_message", ""),
        "traceback": primary.get("traceback", ""),
        "failure_phase": primary.get("phase", "unknown"),
        "failure_scenario": primary.get("scenario", ""),
        "failure_wall_time": primary.get("wall_time"),
        "failure_monotonic_time": primary.get("monotonic_time"),
        "physical_input_emitted": physical,
        "physical_input_truth_reason": physical_reason,
        "physical_dispatch_armed": evidence.get("physical_dispatch_armed"),
        "requested_provider": evidence.get("requested_provider", _PROVIDER),
        "requested_model": evidence.get("requested_model", _MODEL),
        "selected_provider": evidence.get("selected_provider"),
        "selected_model": evidence.get("selected_model"),
        "effective_provider": evidence.get("effective_provider"),
        "effective_model": evidence.get("effective_model"),
        "reasoning_level": evidence.get("reasoning_level"),
        "reroutes": evidence.get("reroutes", []),
        "effective_tool_surfaces": evidence.get(
            "effective_tool_surfaces",
            evidence.get("tool_surface_observations", []),
        ),
        "provider_turns": turns,
        "provider_tool_calls": provider_tool_calls,
        **v3_projection,
        "image_consumption": image_consumption,
        "fixture_identity": _scenario_evidence_values(
            evidence, "fixture_identity",
        ),
        "coordinate_diagnostic": _scenario_evidence_values(
            evidence, "coordinate_diagnostic",
        ),
        "coordinate_action_evidence": coordinate_action_evidence,
        "selected_model_final": _scenario_evidence_values(
            evidence, "selected_model_final",
        ),
        "image_artifact_ids": _image_artifact_ids({
            "tool_attempts": attempts,
            "provider_tool_calls": provider_tool_calls,
            "fixture_snapshots": fixture_snapshots,
            "trace": traces,
            "provider_turns": turns,
        }),
        "tool_attempts": attempts,
        "tool_attempts_observed": bool(attempts),
        "tool_attempts_observation": (
            "observed" if attempts else "none_observed"
        ),
        "actiontruth": actiontruth,
        "actiontruth_observed": bool(actiontruth),
        "actiontruth_observation": (
            "observed" if actiontruth else "none_observed"
        ),
        "dispatch_evidence": dispatch_evidence,
        "fixture_snapshots": fixture_snapshots,
        "fixture_state": _scenario_evidence_values(evidence, "fixture_state"),
        "trace": traces,
        "terminal": _scenario_evidence_values(evidence, "terminal"),
        "execution_evidence": evidence,
        "evidence_capture_errors": evidence.get("evidence_capture_errors", []),
    }


def _failure_report_safely(
    start_record: Mapping[str, Any],
    evidence: dict[str, Any],
    primary_exc: BaseException,
) -> dict[str, Any]:
    try:
        return _failure_report(start_record, evidence, primary_exc)
    except BaseException as reporter_exc:
        reporter_failure = _exception_evidence(
            reporter_exc,
            evidence=evidence,
            phase="failure_reporter",
        )
        evidence["reporter_failure"] = reporter_failure
        primary = evidence.get("primary_exception")
        if not isinstance(primary, Mapping):
            primary = _exception_evidence(
                primary_exc,
                evidence=evidence,
                phase=str(evidence.get("active_phase") or "runner"),
            )
            evidence["primary_exception"] = primary
        try:
            physical, reason = _physical_input_truth(
                str(start_record.get("input_mode") or "mocked"),
                evidence,
            )
        except BaseException as truth_exc:
            physical, reason = None, "dispatch_truth_reporter_failed"
            evidence.setdefault("reporter_failures", []).append(
                _exception_evidence(
                    truth_exc, evidence=evidence, phase="physical_input_truth",
                )
            )
        return {
            "record": "wor289_v4_physical_benchmark_result",
            "passed": False,
            "final_status": "failed",
            "reason_code": "benchmark_runtime_failure",
            "exception_class": primary.get(
                "exception_class", type(primary_exc).__name__,
            ),
            "exception_message": primary.get("exception_message", ""),
            "traceback": primary.get("traceback", ""),
            "failure_phase": primary.get("phase", "unknown"),
            "primary_exception": dict(primary),
            "reporter_failure": reporter_failure,
            "physical_input_emitted": physical,
            "physical_input_truth_reason": reason,
            "tool_attempts": evidence.get("tool_attempts", []),
            "actiontruth": evidence.get("actiontruth", []),
            "dispatch_evidence": evidence.get("dispatch_evidence", []),
            "fixture_snapshots": evidence.get("fixture_snapshots", []),
            "trace": evidence.get("trace", []),
            "execution_evidence": evidence,
        }


def _persist_report_with_fallback(
    path: Path,
    start_record: Mapping[str, Any],
    report: dict[str, Any],
    evidence: dict[str, Any],
) -> tuple[Path | None, dict[str, Any] | None]:
    target = Path(path).expanduser().resolve()
    report["evidence_file"] = str(target)
    try:
        return _write_evidence_file(target, start_record, report), None
    except BaseException as exc:
        failure = _exception_evidence(
            exc,
            evidence=evidence,
            phase="evidence_finalizer",
        )
        evidence["reporter_failure"] = failure
        report["reporter_failure"] = failure
        report["passed"] = False
        report["final_status"] = "failed"
        minimal = _minimal_evidence_payload(
            start_record,
            report,
            reporter_failure=failure,
        )
        try:
            _atomic_write_text(
                target,
                json.dumps(
                    minimal,
                    ensure_ascii=False,
                    sort_keys=True,
                    indent=2,
                    allow_nan=False,
                ) + "\n",
            )
            return target, failure
        except BaseException as fallback_exc:
            failure["fallback_failure_class"] = type(fallback_exc).__name__
            return None, failure


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario", choices=tuple(sorted(_SCENARIOS | {"all"})),
        default="all",
    )
    parser.add_argument(
        "--input", choices=("mocked", "physical"), default="mocked",
    )
    parser.add_argument(
        "--user-authorized-physical-input",
        action="store_true",
        help="Required acknowledgement for a USER-launched physical run.",
    )
    parser.add_argument(
        "--surface-only",
        action="store_true",
        help="Prepare and record the real provider tool payload without a model turn.",
    )
    parser.add_argument(
        "--evidence-file",
        type=Path,
        help="Atomically save the complete, untruncated evidence JSON.",
    )
    args = parser.parse_args(argv)
    if args.surface_only and args.input == "physical":
        report = {
            "record": "wor289_effective_tool_surface",
            "passed": False,
            "reason_code": "surface_only_cannot_enable_physical_input",
            "physical_input_emitted": False,
            "model_turn_started": False,
        }
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return 2
    if args.input == "physical" and not args.user_authorized_physical_input:
        report = {
            "record": "wor289_v4_physical_benchmark_result",
            "passed": False,
            "reason_code": "explicit_user_physical_authorization_required",
            "physical_input_emitted": False,
        }
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return 2
    if args.input == "physical" and args.scenario == "all":
        report = {
            "record": "wor289_v4_physical_benchmark_result",
            "passed": False,
            "reason_code": "run_one_physical_scenario_at_a_time",
        }
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return 2
    if args.input == "physical" and args.evidence_file is None:
        report = {
            "record": "wor289_v4_physical_benchmark_result",
            "passed": False,
            "reason_code": "physical_acceptance_requires_evidence_file",
            "physical_input_emitted": False,
        }
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return 2
    if args.surface_only and args.evidence_file is None:
        report = {
            "record": "wor289_effective_tool_surface",
            "passed": False,
            "reason_code": "surface_inspection_requires_evidence_file",
            "physical_input_emitted": False,
            "model_turn_started": False,
        }
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return 2
    start = {
        "record": (
            "wor289_effective_tool_surface_start"
            if args.surface_only else "wor289_physical_benchmark_start"
        ),
        "scenario": args.scenario.upper(),
        "input_mode": args.input,
        "provider_id": _PROVIDER,
        "model_id": _MODEL,
        "prompt": (
            benchmark_prompt(args.scenario)
            if args.scenario != "all" and not args.surface_only else ""
        ),
        "tool_surface_policy": "canonical_unfiltered_observation",
        "physical_input_requested": args.input == "physical",
        "dpi_awareness": _BENCHMARK_DPI,
    }
    evidence_context = _new_evidence_context(
        start,
        surface_only=args.surface_only,
    )
    report: dict[str, Any] = {
        "record": start["record"],
        "passed": False,
        "final_status": "running",
        "physical_input_emitted": (
            False if args.input != "physical" else None
        ),
        "tool_attempts": [],
        "tool_attempts_observed": False,
        "tool_attempts_observation": "none_observed",
        "actiontruth": [],
        "actiontruth_observed": False,
        "actiontruth_observation": "none_observed",
    }
    primary_exception: BaseException | None = None
    try:
        _set_evidence_phase(
            evidence_context,
            "effective_tool_surface" if args.surface_only else "provider_setup",
            scenario=args.scenario,
        )
        report = (
            inspect_effective_tool_surface()
            if args.surface_only else run_benchmark(
                args.scenario,
                args.input,
                evidence_context=evidence_context,
            )
        )
    except BaseException as exc:
        primary_exception = exc
        _append_evidence_exception(
            evidence_context,
            exc,
            phase=str(evidence_context.get("active_phase") or "runner"),
            scenario=str(evidence_context.get("active_scenario") or args.scenario),
        )
        report = _failure_report_safely(start, evidence_context, exc)
    if not isinstance(report, dict):
        conversion_error = TypeError("benchmark_report_not_a_mapping")
        if primary_exception is None:
            primary_exception = conversion_error
            _append_evidence_exception(
                evidence_context,
                conversion_error,
                phase="report_projection",
                scenario=args.scenario,
            )
        report = _failure_report_safely(
            start, evidence_context, conversion_error,
        )

    physical_truth, physical_truth_reason = _physical_input_truth(
        args.input,
        evidence_context,
    )
    report["physical_input_emitted"] = physical_truth
    report["physical_input_truth_reason"] = physical_truth_reason
    attempts = _all_attempt_evidence(evidence_context)
    if not attempts:
        attempts = [
            item for item in report.get("tool_attempts", [])
            if isinstance(item, dict)
        ]
    actiontruth = [
        {
            "tool_attempt_id": item.get("attempt_id", ""),
            "action_id": item.get("action_id") or (
                item.get("action_truth") or {}
            ).get("action_id", ""),
            "semantic_effect_id": item.get("semantic_effect_id") or (
                item.get("action_truth") or {}
            ).get("semantic_effect_id", ""),
            "state": (item.get("action_truth") or {}).get("current_state", ""),
            "effect_truth": (item.get("action_truth") or {}).get("effect_truth", ""),
            "dispatch_started_at": (item.get("action_truth") or {}).get("dispatch_started_at"),
        }
        for item in attempts
        if item.get("action_truth")
    ]
    report["tool_attempts"] = attempts
    report["tool_attempts_observed"] = bool(attempts)
    report["tool_attempts_observation"] = (
        "observed" if attempts else "none_observed"
    )
    report["actiontruth"] = actiontruth
    report["actiontruth_observed"] = bool(actiontruth)
    report["actiontruth_observation"] = (
        "observed" if actiontruth else "none_observed"
    )
    report.setdefault("dispatch_evidence", evidence_context.get("dispatch_evidence", []))
    report.setdefault("fixture_snapshots", evidence_context.get("fixture_snapshots", []))
    report.setdefault("provider_tool_calls", evidence_context.get("provider_tool_calls", []))
    report.setdefault("effective_tool_surfaces", evidence_context.get(
        "effective_tool_surfaces", evidence_context.get(
            "tool_surface_observations", [],
        ),
    ))
    report["execution_evidence"] = evidence_context
    if evidence_context.get("primary_exception"):
        report["primary_exception"] = evidence_context["primary_exception"]
        report["exception_class"] = evidence_context["primary_exception"].get(
            "exception_class", "",
        )
        report["exception_message"] = evidence_context["primary_exception"].get(
            "exception_message", "",
        )
        report["traceback"] = evidence_context["primary_exception"].get(
            "traceback", "",
        )
        report["failure_phase"] = evidence_context["primary_exception"].get(
            "phase", "",
        )
        report["failure_timestamp"] = {
            "wall_time": evidence_context["primary_exception"].get("wall_time"),
            "monotonic_time": evidence_context["primary_exception"].get("monotonic_time"),
        }
        report["passed"] = False
    report["final_status"] = (
        "passed" if report.get("passed") is True else "failed"
    )
    evidence_context["final_status"] = report["final_status"]
    if args.evidence_file is not None:
        written, reporter_failure = _persist_report_with_fallback(
            args.evidence_file,
            start,
            report,
            evidence_context,
        )
        if written is not None:
            report["evidence_file"] = str(written)
        if reporter_failure is not None:
            report["passed"] = False
            report["final_status"] = "failed"
            report["reporter_failure"] = reporter_failure
            evidence_context["final_status"] = "failed"
    if args.evidence_file is not None:
        print(json.dumps({
            "record": report.get("record", "wor289_result"),
            "passed": report.get("passed") is True,
            "final_status": report["final_status"],
            "physical_input_emitted": report["physical_input_emitted"],
            "evidence_file": report.get("evidence_file"),
            "failure_class": report.get("failure_class", ""),
            "reporter_failure_class": report.get("reporter_failure", {}).get(
                "exception_class", "",
            ) if isinstance(report.get("reporter_failure"), Mapping) else "",
        }, ensure_ascii=False, sort_keys=True), flush=True)
    else:
        failures: list[dict[str, str]] = []
        safe_report = _json_safe_evidence(report, failures)
        if failures and isinstance(safe_report, dict):
            safe_report["evidence_serialization_failures"] = failures
        print(json.dumps(safe_report, ensure_ascii=False, sort_keys=True), flush=True)
    return 0 if report.get("passed") is True else 1


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    raise SystemExit(main())


__all__ = ["benchmark_prompt", "run_benchmark"]
