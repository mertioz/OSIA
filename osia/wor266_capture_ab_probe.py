"""WOR-266 local WGC versus DXGI Desktop Duplication capture probe.

This diagnostic deliberately stays outside the normal Vision transport.  It
resolves one canonical desktop target, captures the same physical target bounds
through production WGC and DXGI Desktop Duplication, and persists target-only
PNGs plus a privacy-safe report under the operating-system temporary directory.
"""

from __future__ import annotations

import argparse
import contextvars
import ctypes
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image


_SCHEMA_VERSION = 1
_OUTPUT_ROOT_NAME = "OSIA-WOR266-CaptureAB"
_OUTPUT_RETENTION_SECONDS = 72 * 60 * 60
_RUN_NAME_PATTERN = re.compile(
    r"^\d{8}T\d{6}\.\d{6}Z-[a-z0-9][a-z0-9_-]{0,63}$"
)
_ALLOWED_OUTPUT_NAMES = frozenset({
    "wgc_target.png",
    "desktop_duplication_target_crop.png",
    "diff.png",
    "report.json",
})


class CaptureABError(RuntimeError):
    """Typed, privacy-safe terminal failure from the diagnostic probe."""

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        diagnostics: dict[str, Any] | None = None,
    ) -> None:
        self.code = _reason_code(code, "CAPTURE_AB_FAILED")
        self.detail = _safe_text(detail, 240)
        self.diagnostics = _json_safe(diagnostics or {})
        super().__init__(self.code)

    def safe_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"reason_code": self.code}
        if self.detail:
            payload["detail"] = self.detail
        if self.diagnostics:
            payload["diagnostics"] = self.diagnostics
        return payload


@dataclass(frozen=True)
class PhysicalRect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return int(self.right) - int(self.left)

    @property
    def height(self) -> int:
        return int(self.bottom) - int(self.top)

    @property
    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)

    def valid(self) -> bool:
        return self.width > 0 and self.height > 0

    def as_list(self) -> list[int]:
        return [self.left, self.top, self.right, self.bottom]

    def intersection(self, other: "PhysicalRect") -> "PhysicalRect | None":
        candidate = PhysicalRect(
            max(self.left, other.left),
            max(self.top, other.top),
            min(self.right, other.right),
            min(self.bottom, other.bottom),
        )
        return candidate if candidate.valid() else None


@dataclass(frozen=True)
class MonitorGeometry:
    index: int
    handle: int
    device_name: str
    bounds: PhysicalRect
    work_bounds: PhysicalRect
    primary: bool

    def safe_dict(self) -> dict[str, Any]:
        return {
            "dxgi_monitor_index": int(self.index),
            "enum_display_monitors_index": int(self.index) - 1,
            "monitor_handle": str(self.handle),
            "device_name": _safe_text(self.device_name, 80),
            "physical_bounds": self.bounds.as_list(),
            "work_bounds": self.work_bounds.as_list(),
            "primary": bool(self.primary),
            "index_basis": (
                "windows_capture_Monitor.from_index_one_based_over_"
                "EnumDisplayMonitors_order"
            ),
        }


@dataclass(frozen=True)
class ResolvedCaptureTarget:
    requested_target: str
    application_id: str
    pid: int
    process_started_at: float
    window_thread_id: int
    semantic_hwnd: int
    capture_hwnd: int
    root_hwnd: int
    content_hwnd: int
    window_class: str
    title: str
    window_generation: str
    identity_evidence: str
    canonical_bounds: PhysicalRect
    get_window_rect: PhysicalRect
    dwm_extended_frame_bounds: PhysicalRect | None
    client_bounds: PhysicalRect | None
    monitor: MonitorGeometry
    dpi: int
    advanced_color_enabled: bool | None
    foreground: bool
    minimized: bool
    cloaked: bool
    capture_protection: str
    foreign_occluders: tuple[dict[str, Any], ...] = ()
    same_target_overlays: tuple[dict[str, Any], ...] = ()
    scene: Any = field(default=None, repr=False, compare=False)
    resolution_diagnostics: dict[str, Any] = field(
        default_factory=dict,
        repr=False,
        compare=False,
    )

    @property
    def dpi_scale(self) -> float:
        return float(self.dpi) / 96.0

    @property
    def visible_comparison_valid(self) -> bool:
        return bool(
            not self.minimized
            and not self.cloaked
            and not self.capture_protection
            and not self.foreign_occluders
            and not self.same_target_overlays
            and self.monitor.bounds.intersection(self.canonical_bounds)
            == self.canonical_bounds
        )

    @property
    def binding_id(self) -> str:
        import hashlib

        identity = (
            self.pid,
            round(self.process_started_at, 6),
            self.window_thread_id,
            self.capture_hwnd,
            self.window_class,
            self.window_generation,
        )
        return "cab_" + hashlib.sha256(
            repr(identity).encode("utf-8", errors="replace")
        ).hexdigest()[:24]

    def safe_dict(self) -> dict[str, Any]:
        invalid_reasons = []
        if self.minimized:
            invalid_reasons.append("target_minimized")
        if self.cloaked:
            invalid_reasons.append("target_cloaked")
        if self.capture_protection:
            invalid_reasons.append("capture_protected")
        if self.foreign_occluders:
            invalid_reasons.append("foreign_window_occlusion_detected")
        if self.same_target_overlays:
            invalid_reasons.append("same_process_secondary_window_detected")
        if self.monitor.bounds.intersection(self.canonical_bounds) != self.canonical_bounds:
            invalid_reasons.append("target_not_fully_within_one_monitor")
        return {
            "requested_target": _safe_text(self.requested_target, 160),
            "application_id": _safe_text(self.application_id, 160),
            "pid": int(self.pid),
            "process_started_at": round(float(self.process_started_at), 6),
            "window_thread_id": int(self.window_thread_id),
            "semantic_hwnd": str(self.semantic_hwnd),
            "capture_hwnd": str(self.capture_hwnd),
            "root_hwnd": str(self.root_hwnd),
            "content_hwnd": str(self.content_hwnd),
            "root_differs_from_semantic": self.root_hwnd != self.semantic_hwnd,
            "content_differs_from_capture": self.content_hwnd != self.capture_hwnd,
            "window_class": _safe_text(self.window_class, 160),
            "window_title": _safe_text(self.title, 160),
            "window_generation": _safe_text(self.window_generation, 180),
            "identity_evidence": _safe_text(self.identity_evidence, 160),
            "target_binding_id": self.binding_id,
            "canonical_production_bounds_source": "GetWindowRect",
            "canonical_physical_bounds": self.canonical_bounds.as_list(),
            "get_window_rect": self.get_window_rect.as_list(),
            "dwm_extended_frame_bounds": (
                self.dwm_extended_frame_bounds.as_list()
                if self.dwm_extended_frame_bounds is not None else None
            ),
            "client_physical_bounds": (
                self.client_bounds.as_list()
                if self.client_bounds is not None else None
            ),
            "dpi": int(self.dpi),
            "dpi_scale": round(self.dpi_scale, 4),
            "coordinate_space": "per_monitor_v2_physical_pixels",
            "advanced_color_enabled": self.advanced_color_enabled,
            "foreground": bool(self.foreground),
            "minimized": bool(self.minimized),
            "cloaked": bool(self.cloaked),
            "capture_protection": self.capture_protection,
            "monitor": self.monitor.safe_dict(),
            "visibility_audit": {
                "valid_for_visible_pixel_fidelity": self.visible_comparison_valid,
                "invalid_reasons": invalid_reasons,
                "foreign_occluders": list(self.foreign_occluders),
                "same_target_overlays": list(self.same_target_overlays),
            },
            "resolution_diagnostics": _json_safe(
                self.resolution_diagnostics
            ),
        }


@dataclass
class CaptureSample:
    driver: str
    image: Image.Image = field(repr=False)
    captured_at: float
    frame_monotonic: float
    capture_started_monotonic: float
    capture_completed_monotonic: float
    physical_bounds: PhysicalRect
    provenance: dict[str, Any]

    @property
    def dimensions(self) -> tuple[int, int]:
        return int(self.image.width), int(self.image.height)

    def safe_dict(self, *, report_built_at: float) -> dict[str, Any]:
        return {
            "driver": self.driver,
            "capture_timestamp_utc": _utc_timestamp(self.captured_at),
            "capture_started_monotonic": round(
                self.capture_started_monotonic, 6
            ),
            "frame_timestamp_monotonic": round(self.frame_monotonic, 6),
            "capture_completed_monotonic": round(
                self.capture_completed_monotonic, 6
            ),
            "capture_latency_ms": round(
                max(
                    0.0,
                    self.capture_completed_monotonic
                    - self.capture_started_monotonic,
                ) * 1000.0,
                3,
            ),
            "frame_to_call_return_ms": round(
                max(
                    0.0,
                    self.capture_completed_monotonic - self.frame_monotonic,
                ) * 1000.0,
                3,
            ),
            "frame_age_ms_at_report": round(
                max(0.0, report_built_at - self.captured_at) * 1000.0,
                3,
            ),
            "frame_age_basis": "capture_completion_timestamp",
            "physical_bounds": self.physical_bounds.as_list(),
            "output_dimensions": {
                "width": self.dimensions[0],
                "height": self.dimensions[1],
            },
            "png_dimensions": {
                "width": self.dimensions[0],
                "height": self.dimensions[1],
            },
            **_json_safe(self.provenance),
        }


@dataclass(frozen=True)
class CapturePair:
    order: str
    wgc: CaptureSample
    dxgi: CaptureSample

    @property
    def delta_ms(self) -> float:
        return abs(
            self.wgc.frame_monotonic - self.dxgi.frame_monotonic
        ) * 1000.0

    def safe_dict(self) -> dict[str, Any]:
        return {
            "order": self.order,
            "capture_delta_ms": round(self.delta_ms, 3),
            "wgc_frame_monotonic": round(
                self.wgc.frame_monotonic, 6
            ),
            "desktop_duplication_frame_monotonic": round(
                self.dxgi.frame_monotonic, 6
            ),
        }


def _safe_text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _reason_code(value: Any, fallback: str) -> str:
    candidate = str(value or "").strip().upper()
    return candidate if re.fullmatch(r"[A-Z0-9_]{1,100}", candidate) else fallback


def _utc_timestamp(value: float) -> str:
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace(
        "+00:00", "Z"
    )


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return round(value, 6) if math.isfinite(value) else None
    if isinstance(value, dict):
        return {
            _safe_text(key, 120): _json_safe(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return _safe_text(type(value).__name__, 80)


def _rect_from_bounds(bounds: Any) -> PhysicalRect | None:
    if bounds is None:
        return None
    try:
        rect = PhysicalRect(
            int(bounds.left), int(bounds.top),
            int(bounds.right), int(bounds.bottom),
        )
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None
    return rect if rect.valid() else None


def _dwm_extended_frame_bounds(hwnd: int) -> PhysicalRect | None:
    if sys.platform != "win32":
        return None
    try:
        rect = wintypes.RECT()
        result = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            int(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect)
        )
        candidate = PhysicalRect(rect.left, rect.top, rect.right, rect.bottom)
        return candidate if result == 0 and candidate.valid() else None
    except Exception:
        return None


def _enumerate_monitors() -> tuple[MonitorGeometry, ...]:
    if sys.platform != "win32":
        raise CaptureABError("PLATFORM_UNSUPPORTED", "Windows is required")
    from osia import desktop_scene

    user32 = ctypes.windll.user32
    handles: list[int] = []
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.c_bool,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.RECT),
        ctypes.c_void_p,
    )

    @callback_type
    def collect(handle, _dc, _rect, _data):
        handles.append(int(handle))
        return True

    if not user32.EnumDisplayMonitors(None, None, collect, None):
        raise CaptureABError("MONITOR_ENUMERATION_FAILED")
    monitors = []
    for zero_based_index, handle in enumerate(handles):
        info = desktop_scene._MonitorInfoExW()
        info.cbSize = ctypes.sizeof(info)
        if not user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            continue
        monitor_bounds = PhysicalRect(
            info.rcMonitor.left,
            info.rcMonitor.top,
            info.rcMonitor.right,
            info.rcMonitor.bottom,
        )
        work_bounds = PhysicalRect(
            info.rcWork.left,
            info.rcWork.top,
            info.rcWork.right,
            info.rcWork.bottom,
        )
        if monitor_bounds.valid() and work_bounds.valid():
            monitors.append(MonitorGeometry(
                index=zero_based_index + 1,
                handle=handle,
                device_name=str(info.szDevice),
                bounds=monitor_bounds,
                work_bounds=work_bounds,
                primary=bool(info.dwFlags & 1),
            ))
    if not monitors:
        raise CaptureABError("MONITOR_ENUMERATION_FAILED")
    return tuple(monitors)


def _monitor_for_window(hwnd: int) -> MonitorGeometry:
    handle = int(ctypes.windll.user32.MonitorFromWindow(int(hwnd), 2) or 0)
    monitor = next(
        (item for item in _enumerate_monitors() if item.handle == handle),
        None,
    )
    if monitor is None:
        raise CaptureABError("TARGET_MONITOR_UNAVAILABLE")
    return monitor


def map_physical_bounds_to_monitor_crop(
    target_bounds: PhysicalRect,
    monitor_bounds: PhysicalRect,
    *,
    dpi_scale: float,
) -> tuple[int, int, int, int]:
    """Map physical screen bounds to output-local pixels without DPI rescaling."""

    if not (
        target_bounds.valid()
        and monitor_bounds.valid()
        and math.isfinite(float(dpi_scale))
        and float(dpi_scale) > 0.0
    ):
        raise CaptureABError("INVALID_PHYSICAL_GEOMETRY")
    if monitor_bounds.intersection(target_bounds) != target_bounds:
        raise CaptureABError(
            "TARGET_BOUNDS_ESCAPE_MONITOR",
            "The exact target spans or lies outside the selected monitor",
        )
    # Both rectangles were obtained after enabling per-monitor-V2 awareness.
    # Applying ``dpi_scale`` again would corrupt 125/150/200% mappings.
    return (
        target_bounds.left - monitor_bounds.left,
        target_bounds.top - monitor_bounds.top,
        target_bounds.right - monitor_bounds.left,
        target_bounds.bottom - monitor_bounds.top,
    )


def _window_occlusion_audit(
    target_hwnd: int,
    target_pid: int,
    bounds: PhysicalRect,
) -> tuple[tuple[dict[str, Any], ...], tuple[dict[str, Any], ...]]:
    """Conservatively list visible top-level windows above the target."""

    if sys.platform != "win32":
        raise CaptureABError("OCCLUSION_AUDIT_UNAVAILABLE")
    try:
        from osia import desktop_scene
        from osia.tools import desktop_control as dc

        loaded = dc._load_win32()
        if not loaded:
            raise CaptureABError("OCCLUSION_AUDIT_UNAVAILABLE")
        win32gui, win32process = loaded
        target_root = int(win32gui.GetAncestor(int(target_hwnd), 2) or target_hwnd)
        foreign = []
        same_target = []
        reached_target = False

        def inspect(hwnd, _extra):
            nonlocal reached_target
            hwnd = int(hwnd)
            root = int(win32gui.GetAncestor(hwnd, 2) or hwnd)
            if hwnd == int(target_hwnd) or root == target_root:
                reached_target = True
                return False
            if reached_target:
                return False
            if (
                not win32gui.IsWindowVisible(hwnd)
                or win32gui.IsIconic(hwnd)
                or desktop_scene._window_is_cloaked(hwnd)
            ):
                return True
            candidate = _rect_from_bounds(desktop_scene._window_bounds(hwnd))
            overlap = candidate.intersection(bounds) if candidate else None
            if overlap is None:
                return True
            _thread, pid = win32process.GetWindowThreadProcessId(hwnd)
            item = {
                "hwnd": str(hwnd),
                "pid": int(pid or 0),
                "window_class": _safe_text(win32gui.GetClassName(hwnd), 120),
                "title": _safe_text(win32gui.GetWindowText(hwnd), 120),
                "intersection_bounds": overlap.as_list(),
                "intersection_area": overlap.area,
            }
            (same_target if int(pid or 0) == int(target_pid) else foreign).append(
                item
            )
            return len(foreign) + len(same_target) < 40

        win32gui.EnumWindows(inspect, None)
        if not reached_target:
            raise CaptureABError("OCCLUSION_AUDIT_TARGET_NOT_FOUND")
        return tuple(foreign[:20]), tuple(same_target[:20])
    except CaptureABError:
        raise
    except Exception as exc:
        raise CaptureABError("OCCLUSION_AUDIT_UNAVAILABLE") from exc


def _window_sensitive_field_state(hwnd: int) -> bool | None:
    """Read only UIA password flags without retaining labels or values."""

    if sys.platform != "win32":
        return None
    try:
        from osia.tools import desktop_control as dc

        auto = dc._load_uiautomation()
        if auto is None:
            return None
        with auto.UIAutomationInitializerInThread():
            root = auto.ControlFromHandle(int(hwnd))
            if root is None:
                return None
            frontier = [root]
            observed = 0
            while frontier and observed < 320:
                control = frontier.pop(0)
                observed += 1
                try:
                    if bool(control.IsPassword):
                        return True
                except Exception:
                    return None
                try:
                    frontier.extend(tuple(control.GetChildren() or ()))
                except Exception:
                    return None
            return None if frontier else False
    except Exception:
        return None


def _registry_diagnostic_state(registry: Any) -> dict[str, Any]:
    records = getattr(registry, "_records", {})
    stable_refs = getattr(registry, "_stable_refs", {})
    ref_ids = tuple(records) if isinstance(records, dict) else ()
    return {
        "size": len(ref_ids),
        "stable_ref_count": (
            len(stable_refs) if isinstance(stable_refs, dict) else 0
        ),
        "opaque_ref_sample": [_safe_text(item, 80) for item in ref_ids[:20]],
        "opaque_ref_sample_truncated": len(ref_ids) > 20,
        "process_local": True,
        "accessible_labels_persisted": False,
    }


def _probe_resolution_context(target_name: str, registry: Any) -> dict[str, Any]:
    from osia import desktop_scene

    try:
        from osia.execution_strategy import current_execution_strategy

        strategy = current_execution_strategy()
    except Exception:
        strategy = None
    try:
        goal_contract = strategy.goal_contract_dict() if strategy else {}
    except Exception:
        goal_contract = {}
    active_contexts = sorted(
        (
            {
                "name": variable.name,
                "value_type": type(value).__name__,
                "present": value is not None,
            }
            for variable, value in contextvars.copy_context().items()
        ),
        key=lambda item: item["name"],
    )
    last_scene = desktop_scene._LAST_SCENE.get()
    return {
        "probe_pid": os.getpid(),
        "process_role": "standalone_diagnostic_process",
        "target_input": target_name,
        "normalized_target": desktop_scene._application_identity(target_name),
        "explicit_target_authority": True,
        "free_form_language_parser_used": False,
        "active_contextvars": active_contexts,
        "execution_strategy_present": strategy is not None,
        "goal_contract_present": bool(goal_contract),
        "current_world_state_present": False,
        "current_world_state_note": (
            "world state is turn-owned, not a standalone process global"
        ),
        "desktop_scene_context": {
            "observation_store_present": desktop_scene._SCENE_STORES.get()
            is not None,
            "last_scene_present": last_scene is not None,
            "visual_frame_store_present": desktop_scene._VISUAL_FRAMES.get()
            is not None,
            "model_route_present": desktop_scene._MODEL_ROUTE.get() is not None,
        },
        "recent_process_window_observations": (
            [{
                "application_id": _safe_text(last_scene.application_id, 120),
                "surface_ref": _safe_text(
                    last_scene.window_ref.ref_id, 80
                ),
                "accessible_labels_persisted": False,
            }] if last_scene is not None else []
        ),
        "application_aliases": [],
        "registry_before_discovery": _registry_diagnostic_state(registry),
    }


def _explicit_candidate_identity_rank(
    target_name: str,
    *,
    title: str,
    process_name: str,
    packaged_application_id: str,
) -> tuple[int, str]:
    """Mirror production identity evidence without parsing the CLI target."""

    from osia import desktop_scene

    target = desktop_scene._application_identity(target_name)
    process = desktop_scene._application_identity(process_name)
    if target and process == target:
        return 400, f"executable_application:{_safe_text(process_name, 120)}"
    if packaged_application_id:
        try:
            from osia.tools import desktop_control as dc

            if dc._packaged_app_identity_score(
                target_name, packaged_application_id
            ):
                return 350, (
                    "packaged_application_id:"
                    + _safe_text(packaged_application_id, 160)
                )
        except Exception:
            pass
    if target and desktop_scene._application_identity(title) == target:
        return 300, f"exact_window_title:{_safe_text(title, 120)}"
    if desktop_scene._window_title_matches_application(title, target_name):
        return 200, f"structured_window_title:{_safe_text(title, 120)}"
    return 0, ""


def _validate_fresh_surface_binding(
    scene: Any,
    *,
    target_name: str,
    expected_hwnd: int,
    expected_pid: int,
    expected_process_started_at: float,
    expected_class_name: str,
    expected_title: str,
    expected_thread_id: int,
    diagnostics: dict[str, Any],
) -> None:
    from osia import desktop_scene
    from osia.desktop_surface import (
        DESKTOP_SURFACE_REGISTRY,
        process_reference,
        window_generation,
    )
    from osia.tools import desktop_control as dc

    def stale(detail: str) -> None:
        diagnostics["registry_after_discovery"] = _registry_diagnostic_state(
            DESKTOP_SURFACE_REGISTRY
        )
        raise CaptureABError(
            "SURFACE_STALE",
            detail,
            diagnostics=diagnostics,
        )

    native = DESKTOP_SURFACE_REGISTRY.native_identity(
        scene.window_ref.ref_id
    )
    if native is None:
        raise CaptureABError(
            "SURFACE_REGISTRATION_FAILED",
            "registered_surface_has_no_native_identity",
            diagnostics=diagnostics,
        )
    if (
        int(native.native_window_id or 0) != int(expected_hwnd)
        or int(native.pid) != int(expected_pid)
        or abs(
            float(native.process_started_at)
            - float(expected_process_started_at)
        ) > 0.05
        or str(native.class_name or "") != str(expected_class_name or "")
    ):
        stale("registry_native_identity_changed")

    loaded = dc._load_win32()
    if not loaded:
        stale("native_validation_unavailable")
    win32gui, win32process = loaded
    try:
        if not win32gui.IsWindow(expected_hwnd):
            stale("hwnd_destroyed")
        if not win32gui.IsWindowVisible(expected_hwnd):
            stale("window_no_longer_visible")
        current_thread_id, current_pid = win32process.GetWindowThreadProcessId(
            expected_hwnd
        )
        current_class = str(win32gui.GetClassName(expected_hwnd) or "")
        current_title = str(win32gui.GetWindowText(expected_hwnd) or "")
    except CaptureABError:
        raise
    except Exception as exc:
        raise CaptureABError(
            "SURFACE_STALE",
            "native_identity_recheck_failed",
            diagnostics=diagnostics,
        ) from exc
    current_process, current_started_at = desktop_scene._process_details(
        int(current_pid or 0)
    )
    current_aumid = _safe_text(
        desktop_scene._window_packaged_application_id(expected_hwnd), 240
    )
    current_rank, _current_evidence = _explicit_candidate_identity_rank(
        target_name,
        title=current_title,
        process_name=current_process,
        packaged_application_id=current_aumid,
    )
    if (
        int(current_pid or 0) != int(expected_pid)
        or int(current_thread_id or 0) != int(expected_thread_id)
        or abs(float(current_started_at) - float(expected_process_started_at))
        > 0.05
        or current_class != str(expected_class_name or "")
    ):
        stale("hwnd_recycled_or_process_identity_changed")
    if current_title != str(expected_title or ""):
        stale("window_title_changed")
    if current_rank <= 0:
        stale("explicit_target_identity_changed")
    current_bounds = _rect_from_bounds(
        desktop_scene._window_bounds(expected_hwnd)
    )
    registered_bounds = _rect_from_bounds(scene.window_ref.bounds)
    if current_bounds is None or registered_bounds != current_bounds:
        stale("registered_surface_geometry_changed")
    current_process_ref = process_reference(
        scene.application_id,
        int(current_pid),
        float(current_started_at),
    )
    current_generation = window_generation(
        current_process_ref,
        expected_hwnd,
        current_class,
    )
    if current_generation != scene.window_ref.window_generation:
        stale("window_generation_changed")
    reobserved = desktop_scene._observe_window_scene(
        (expected_hwnd, current_title, int(current_pid)),
        target=target_name,
        foreground=bool(scene.foreground),
        class_name_hint=current_class,
    )
    original_resolution = DESKTOP_SURFACE_REGISTRY.resolve(
        scene.window_ref.ref_id
    )
    if (
        reobserved is None
        or original_resolution.status != "resolved"
        or reobserved.window_ref.ref_id != scene.window_ref.ref_id
        or reobserved.window_ref.window_generation != current_generation
    ):
        stale("canonical_surface_structure_changed")
    diagnostics["native_binding_validation"] = {
        "status": "validated",
        "hwnd": str(expected_hwnd),
        "pid": int(current_pid),
        "window_thread_id": int(current_thread_id),
        "process_name": _safe_text(current_process, 120),
        "window_class": _safe_text(current_class, 160),
        "window_generation": _safe_text(current_generation, 180),
        "identity_rank": current_rank,
        "canonical_scene_reobserved": True,
        "original_surface_ref_still_resolved": True,
    }


def _enumerate_probe_app_windows_win32() -> tuple[tuple[tuple, ...], dict[str, Any]]:
    """One non-swallowing EnumWindows pass with production-equivalent filters."""

    from osia.tools import desktop_control as dc

    loaded = dc._load_win32()
    if not loaded:
        raise CaptureABError(
            "REGISTRY_EMPTY_FRESH_DISCOVERY_FAILED",
            "native_window_enumeration_unavailable",
        )
    win32gui, win32process = loaded
    try:
        import win32con

        ex_tool = win32con.WS_EX_TOOLWINDOW
        gwl_exstyle = win32con.GWL_EXSTYLE
        gw_owner = win32con.GW_OWNER
    except Exception:
        ex_tool, gwl_exstyle, gw_owner = 0x00000080, -20, 4
    console_classes = set(getattr(dc, "_WIN_CONSOLE_CLASSES", ()))
    shell_classes = set(getattr(dc, "_WIN_SHELL_CLASSES", ()))
    own_pid = os.getpid()
    rows = []
    callback_errors = []
    raw_count = 0
    filtered_reason_counts: dict[str, int] = {}

    def rejected(reason: str) -> None:
        filtered_reason_counts[reason] = (
            int(filtered_reason_counts.get(reason) or 0) + 1
        )

    def inspect(hwnd: int, _lparam: Any) -> bool:
        nonlocal raw_count
        raw_count += 1
        try:
            if not win32gui.IsWindowVisible(hwnd):
                rejected("not_visible")
                return True
            if win32gui.GetWindow(hwnd, gw_owner):
                rejected("owned_window")
                return True
            title = str(win32gui.GetWindowText(hwnd) or "")
            if not title.strip():
                rejected("untitled_window")
                return True
            try:
                class_name = str(win32gui.GetClassName(hwnd) or "")
            except Exception:
                class_name = ""
            if class_name in console_classes:
                rejected("console_window")
                return True
            if class_name in shell_classes:
                rejected("shell_window")
                return True
            try:
                if win32gui.GetWindowLong(hwnd, gwl_exstyle) & ex_tool:
                    rejected("tool_window")
                    return True
            except Exception:
                pass
            try:
                _thread_id, pid = win32process.GetWindowThreadProcessId(hwnd)
            except Exception:
                pid = 0
            if not pid:
                rejected("pid_unavailable")
                return True
            if int(pid) == own_pid:
                rejected("probe_process_window")
                return True
            rows.append((int(hwnd), title, int(pid), class_name))
        except Exception as exc:
            callback_errors.append(type(exc).__name__)
        return True

    try:
        win32gui.EnumWindows(inspect, None)
    except Exception as exc:
        raise CaptureABError(
            "REGISTRY_EMPTY_FRESH_DISCOVERY_FAILED",
            f"native_enumwindows_failed:{type(exc).__name__}",
        ) from exc
    if callback_errors:
        raise CaptureABError(
            "REGISTRY_EMPTY_FRESH_DISCOVERY_FAILED",
            "native_enumwindows_callback_failed:"
            + _safe_text(callback_errors[0], 80),
        )
    return tuple(rows), {
        "status": "succeeded",
        "raw_top_level_count": raw_count,
        "eligible_application_window_count": len(rows),
        "filtered_reason_counts": filtered_reason_counts,
        "single_consumed_native_pass": True,
        "production_equivalent_filters": True,
    }


def _fresh_discover_explicit_target(
    target_name: str,
) -> tuple[Any, str, dict[str, Any]]:
    """Resolve an explicit CLI target from fresh native Windows evidence.

    The production selector is foreground-anchored and may stop before its
    all-window scan when a standalone shell is the excluded foreground.  This
    diagnostic boundary therefore reuses production enumeration, identity and
    scene-observation primitives directly, without importing another process's
    registry or upgrading free-form language into target authority.
    """

    from osia import desktop_scene
    from osia.desktop_surface import DESKTOP_SURFACE_REGISTRY
    from osia.tools import desktop_control as dc

    diagnostics = _probe_resolution_context(
        target_name,
        DESKTOP_SURFACE_REGISTRY,
    )
    diagnostics["native_discovery"] = {
        "enumerator": (
            "probe_non_swallowing_EnumWindows_with_production_filters"
        ),
        "called": False,
        "candidates": [],
        "nonmatching_candidate_summary": {
            "count": 0,
            "details_persisted": False,
            "reason_counts": {},
        },
    }

    def fail(code: str, detail: str) -> None:
        diagnostics["registry_after_discovery"] = _registry_diagnostic_state(
            DESKTOP_SURFACE_REGISTRY
        )
        raise CaptureABError(code, detail, diagnostics=diagnostics)

    if not dc._load_win32():
        fail(
            "REGISTRY_EMPTY_FRESH_DISCOVERY_FAILED",
            "native_window_enumeration_unavailable",
        )
    try:
        foreground = dc._foreground_window_win32()
    except Exception:
        foreground = None
    foreground_hwnd = int((foreground or (0,))[0] or 0)
    diagnostics["native_discovery"]["foreground"] = {
        "hwnd": str(foreground_hwnd) if foreground_hwnd else "",
        "available": bool(foreground_hwnd),
        "required_for_resolution": False,
    }
    try:
        enumerated, native_enum_health = _enumerate_probe_app_windows_win32()
    except CaptureABError as exc:
        diagnostics["native_discovery"]["called"] = True
        if not exc.diagnostics:
            exc.diagnostics = _json_safe(diagnostics)
        raise
    diagnostics["native_discovery"]["called"] = True
    diagnostics["native_discovery"]["native_enum_health"] = native_enum_health
    diagnostics["native_discovery"]["enumerated_count"] = len(enumerated)
    if not enumerated:
        fail("WINDOW_NOT_ENUMERATED", "no_visible_top_level_application_window")

    ranked: list[
        tuple[int, str, int, str, int, str, str, float, int, int]
    ] = []
    loaded = dc._load_win32()
    win32gui = loaded[0] if loaded else None
    win32process = loaded[1] if loaded else None
    for hwnd, title, pid, class_name in enumerated:
        hwnd = int(hwnd or 0)
        pid = int(pid or 0)
        title = str(title or "")
        class_name = str(class_name or "")
        process_name, process_started_at = desktop_scene._process_details(pid)
        packaged_application_id = _safe_text(
            desktop_scene._window_packaged_application_id(hwnd), 240
        )
        rank, evidence = _explicit_candidate_identity_rank(
            target_name,
            title=title,
            process_name=process_name,
            packaged_application_id=packaged_application_id,
        )
        bounds = _rect_from_bounds(desktop_scene._window_bounds(hwnd))
        try:
            visible = bool(win32gui and win32gui.IsWindowVisible(hwnd))
        except Exception:
            visible = False
        try:
            window_thread_id, current_pid = (
                win32process.GetWindowThreadProcessId(hwnd)
                if win32process is not None else
                (0, 0)
            )
        except Exception:
            window_thread_id, current_pid = 0, 0
        rejection_reason = ""
        if not visible:
            rejection_reason = "window_not_visible_at_discovery"
        elif bounds is None:
            rejection_reason = "window_geometry_unavailable_or_minimized"
        elif int(current_pid or 0) != pid or int(window_thread_id or 0) <= 0:
            rejection_reason = "native_window_identity_unavailable"
        elif rank <= 0:
            rejection_reason = "explicit_target_identity_not_matched"
        candidate_audit = {
            "title": _safe_text(title, 160),
            "process_name": _safe_text(process_name, 120),
            "pid": pid,
            "window_thread_id": int(window_thread_id or 0),
            "window_class": _safe_text(class_name, 160),
            "aumid": packaged_application_id,
            "hwnd": str(hwnd),
            "bounds": bounds.as_list() if bounds is not None else None,
            "visibility": visible,
            "identity_rank": rank,
            "identity_evidence": _safe_text(evidence, 180),
            "rejection_reason": rejection_reason,
        }
        candidate_index = -1
        if rank > 0:
            candidate_index = len(
                diagnostics["native_discovery"]["candidates"]
            )
            diagnostics["native_discovery"]["candidates"].append(
                candidate_audit
            )
        else:
            summary = diagnostics["native_discovery"][
                "nonmatching_candidate_summary"
            ]
            summary["count"] += 1
            reasons = summary["reason_counts"]
            reason = rejection_reason or "not_selected"
            reasons[reason] = int(reasons.get(reason) or 0) + 1
        if not rejection_reason:
            ranked.append((
                rank,
                evidence,
                hwnd,
                title,
                pid,
                class_name,
                process_name,
                float(process_started_at),
                int(window_thread_id),
                candidate_index,
            ))
    if not ranked:
        fail(
            "WINDOW_TITLE_NOT_MATCHED",
            "no_title_process_or_packaged_identity_match",
        )
    best_rank = max(item[0] for item in ranked)
    best = [item for item in ranked if item[0] == best_rank]
    if len(best) != 1:
        diagnostics["native_discovery"]["ambiguous_candidate_count"] = len(best)
        fail(
            "TARGET_AMBIGUOUS",
            f"{len(best)} equally authoritative visible windows",
        )
    (
        _rank,
        evidence,
        hwnd,
        title,
        pid,
        class_name,
        process_name,
        process_started_at,
        window_thread_id,
        candidate_index,
    ) = best[0]
    scene = desktop_scene._observe_window_scene(
        (hwnd, title, pid),
        target=target_name,
        foreground=hwnd == foreground_hwnd,
        class_name_hint=class_name,
    )
    candidate_audit = diagnostics["native_discovery"]["candidates"][
        candidate_index
    ]
    if scene is None:
        candidate_audit["rejection_reason"] = "surface_observation_failed"
        fail(
            "SURFACE_REGISTRATION_FAILED",
            "native_window_could_not_create_canonical_surface",
        )
    canonical_rank, canonical_evidence = desktop_scene._scene_application_identity(
        scene,
        target_name,
    )
    if canonical_rank <= 0:
        candidate_audit["rejection_reason"] = (
            "canonical_surface_identity_not_correlated"
        )
        fail(
            "PROCESS_IDENTITY_NOT_MATCHED",
            "observed_surface_did_not_retain_explicit_target_evidence",
        )
    evidence = canonical_evidence or evidence
    candidate_audit["canonical_surface_registered"] = True
    candidate_audit["canonical_identity_rank"] = canonical_rank
    candidate_audit["canonical_identity_evidence"] = evidence
    diagnostics["application_aliases"] = [{
        "requested_display_name": target_name,
        "observed_process_name": _safe_text(process_name, 120),
        "observed_window_title": _safe_text(title, 160),
        "correlation_evidence": _safe_text(evidence, 180),
        "hardcoded_alias_used": False,
    }]
    diagnostics["registry_after_registration"] = _registry_diagnostic_state(
        DESKTOP_SURFACE_REGISTRY
    )
    _validate_fresh_surface_binding(
        scene,
        target_name=target_name,
        expected_hwnd=hwnd,
        expected_pid=pid,
        expected_process_started_at=process_started_at,
        expected_class_name=class_name,
        expected_title=title,
        expected_thread_id=window_thread_id,
        diagnostics=diagnostics,
    )
    diagnostics["resolution_outcome"] = "TARGET_RESOLVED"
    diagnostics["selected_candidate_index"] = candidate_index
    diagnostics["registry_after_discovery"] = _registry_diagnostic_state(
        DESKTOP_SURFACE_REGISTRY
    )
    return scene, evidence, diagnostics


def _resolve_canonical_target(target_name: str) -> ResolvedCaptureTarget:
    if sys.platform != "win32":
        raise CaptureABError("PLATFORM_UNSUPPORTED", "Windows is required")
    target_name = _safe_text(target_name, 160)
    if not target_name:
        raise CaptureABError("TARGET_REQUIRED")

    from osia import desktop_scene
    from osia.desktop_surface import DESKTOP_SURFACE_REGISTRY

    desktop_scene._ensure_thread_physical_pixels()
    scene, identity_evidence, resolution_diagnostics = (
        _fresh_discover_explicit_target(target_name)
    )

    original_native = DESKTOP_SURFACE_REGISTRY.native_identity(
        scene.window_ref.ref_id
    )
    if original_native is None:
        raise CaptureABError(
            "SURFACE_REGISTRATION_FAILED",
            "target_native_identity_unavailable_after_discovery",
            diagnostics=resolution_diagnostics,
        )
    semantic_hwnd = int(original_native.native_window_id or 0)
    candidates, visual_selection = desktop_scene._visual_surface_selection_for_scene(
        scene
    )
    selected = visual_selection.capture
    if selected is not None and int(selected.hwnd) != semantic_hwnd:
        corrected = desktop_scene._observe_window_scene(
            (selected.hwnd, selected.title, selected.pid),
            target=target_name,
            foreground=selected.foreground,
            class_name_hint=selected.class_name,
        )
        corrected_native = (
            DESKTOP_SURFACE_REGISTRY.native_identity(corrected.window_ref.ref_id)
            if corrected is not None else None
        )
        same_native = bool(
            corrected_native is not None
            and int(corrected_native.native_window_id) == int(selected.hwnd)
            and int(corrected_native.pid) == int(selected.pid)
            and abs(
                float(corrected_native.process_started_at)
                - float(selected.process_started_at)
            ) <= 0.05
            and str(corrected_native.class_name or "")
            == str(selected.class_name or "")
        )
        same_application = bool(
            corrected is not None
            and (
                desktop_scene._scene_matches_application(
                    corrected,
                    target_name,
                )
                or (
                    desktop_scene._application_identity(
                        corrected.window_ref.accessible_label
                    )
                    == desktop_scene._application_identity(
                        scene.window_ref.accessible_label
                    )
                    and bool(scene.window_ref.accessible_label)
                )
            )
        )
        if corrected is None or not same_native or not same_application:
            raise CaptureABError("VISUAL_CONTENT_SURFACE_AMBIGUOUS")
        scene = corrected
        candidates, visual_selection = (
            desktop_scene._visual_surface_selection_for_scene(scene)
        )

    native = DESKTOP_SURFACE_REGISTRY.native_identity(scene.window_ref.ref_id)
    if native is None:
        raise CaptureABError("TARGET_NATIVE_IDENTITY_UNAVAILABLE")
    capture_hwnd = int(native.native_window_id or 0)
    if not capture_hwnd:
        raise CaptureABError("TARGET_NATIVE_IDENTITY_UNAVAILABLE")
    if (
        visual_selection.capture is not None
        and int(visual_selection.capture.hwnd) != capture_hwnd
    ):
        raise CaptureABError("VISUAL_CONTENT_SURFACE_AMBIGUOUS")
    canonical = _rect_from_bounds(scene.window_ref.bounds)
    current_window = _rect_from_bounds(desktop_scene._window_bounds(capture_hwnd))
    if canonical is None or current_window is None or canonical != current_window:
        raise CaptureABError("TARGET_GEOMETRY_STALE")
    client = _rect_from_bounds(desktop_scene._window_client_bounds(capture_hwnd))
    monitor = _monitor_for_window(capture_hwnd)
    if monitor.bounds.intersection(canonical) != canonical:
        raise CaptureABError("TARGET_SPANS_MULTIPLE_MONITORS")
    protection = desktop_scene._window_capture_protection_reason(capture_hwnd)
    if protection:
        raise CaptureABError("CAPTURE_PROTECTED", protection)
    sensitive = _window_sensitive_field_state(capture_hwnd)
    if sensitive is None:
        raise CaptureABError("SENSITIVE_FIELD_AUDIT_UNAVAILABLE")
    if sensitive:
        raise CaptureABError("CAPTURE_ACCESS_DENIED", "sensitive target")
    if scene.application_id in desktop_scene._SECURE_DESKTOP_PROCESS_NAMES or any(
        item.accessible_label == "[sensitive field]" for item in scene.surfaces
    ):
        raise CaptureABError("CAPTURE_ACCESS_DENIED", "sensitive target")
    if scene.minimized or desktop_scene._window_is_minimized(capture_hwnd):
        raise CaptureABError("TARGET_MINIMIZED")
    try:
        from osia.tools import desktop_control as dc

        loaded = dc._load_win32()
        if not loaded or not loaded[0].IsWindowVisible(capture_hwnd):
            raise CaptureABError("TARGET_NOT_VISIBLE")
    except CaptureABError:
        raise
    except Exception as exc:
        raise CaptureABError("TARGET_VISIBILITY_UNAVAILABLE") from exc
    cloaked = desktop_scene._window_is_cloaked(capture_hwnd)
    if cloaked:
        raise CaptureABError("TARGET_CLOAKED")

    dpi = max(1, int(ctypes.windll.user32.GetDpiForWindow(capture_hwnd) or 96))
    root_hwnd = int(
        visual_selection.capture.root_hwnd
        if visual_selection.capture is not None else capture_hwnd
    )
    content_hwnd = int(
        visual_selection.content.hwnd
        if visual_selection.content is not None else capture_hwnd
    )
    foreign, same_target = _window_occlusion_audit(
        capture_hwnd, int(native.pid), canonical
    )
    try:
        from osia.tools import desktop_control as dc

        loaded = dc._load_win32()
        if not loaded:
            raise RuntimeError("win32_unavailable")
        win32gui, win32process = loaded
        capture_thread_id, capture_pid = (
            win32process.GetWindowThreadProcessId(capture_hwnd)
        )
        capture_class = str(win32gui.GetClassName(capture_hwnd) or "")
        capture_title = str(win32gui.GetWindowText(capture_hwnd) or "")
    except Exception as exc:
        raise CaptureABError(
            "SURFACE_STALE",
            "final_native_identity_recheck_failed",
            diagnostics=resolution_diagnostics,
        ) from exc
    if (
        int(capture_pid or 0) != int(native.pid)
        or int(capture_thread_id or 0) <= 0
        or capture_class != str(native.class_name or "")
        or _safe_text(capture_title, 240)
        != _safe_text(scene.window_ref.accessible_label, 240)
    ):
        raise CaptureABError(
            "SURFACE_STALE",
            "final_native_identity_changed",
            diagnostics=resolution_diagnostics,
        )
    return ResolvedCaptureTarget(
        requested_target=target_name,
        application_id=scene.application_id,
        pid=int(native.pid),
        process_started_at=float(native.process_started_at),
        window_thread_id=int(capture_thread_id),
        semantic_hwnd=semantic_hwnd,
        capture_hwnd=capture_hwnd,
        root_hwnd=root_hwnd,
        content_hwnd=content_hwnd,
        window_class=str(native.class_name or ""),
        title=scene.window_ref.accessible_label,
        window_generation=scene.window_ref.window_generation,
        identity_evidence=identity_evidence,
        canonical_bounds=canonical,
        get_window_rect=current_window,
        dwm_extended_frame_bounds=_dwm_extended_frame_bounds(capture_hwnd),
        client_bounds=client,
        monitor=monitor,
        dpi=dpi,
        advanced_color_enabled=desktop_scene._window_advanced_color_enabled(
            capture_hwnd
        ),
        foreground=bool(scene.foreground),
        minimized=False,
        cloaked=False,
        capture_protection="",
        foreign_occluders=foreign,
        same_target_overlays=same_target,
        scene=scene,
        resolution_diagnostics=resolution_diagnostics,
    )


def _assert_target_identity(target: ResolvedCaptureTarget) -> None:
    from osia import desktop_scene
    from osia.desktop_surface import (
        DESKTOP_SURFACE_REGISTRY,
        process_reference,
        window_generation,
    )

    native = DESKTOP_SURFACE_REGISTRY.native_identity(
        target.scene.window_ref.ref_id
    )
    current = _rect_from_bounds(desktop_scene._window_bounds(target.capture_hwnd))
    protection = desktop_scene._window_capture_protection_reason(
        target.capture_hwnd
    )
    cloaked = desktop_scene._window_is_cloaked(target.capture_hwnd)
    if (
        native is None
        or int(native.native_window_id or 0) != target.capture_hwnd
        or int(native.pid) != target.pid
        or abs(float(native.process_started_at) - target.process_started_at) > 0.05
        or str(native.class_name or "") != target.window_class
        or current != target.canonical_bounds
        or desktop_scene._window_is_minimized(target.capture_hwnd)
        or cloaked
    ):
        raise CaptureABError("TARGET_CHANGED_DURING_PROBE")
    if protection:
        raise CaptureABError("CAPTURE_PROTECTED", protection)
    try:
        from osia.tools import desktop_control as dc

        loaded = dc._load_win32()
        if not loaded:
            raise RuntimeError("win32_unavailable")
        win32gui, win32process = loaded
        if not win32gui.IsWindow(target.capture_hwnd):
            raise RuntimeError("hwnd_destroyed")
        if not win32gui.IsWindowVisible(target.capture_hwnd):
            raise RuntimeError("window_no_longer_visible")
        current_thread_id, current_pid = (
            win32process.GetWindowThreadProcessId(target.capture_hwnd)
        )
        current_class = str(win32gui.GetClassName(target.capture_hwnd) or "")
        current_title = str(win32gui.GetWindowText(target.capture_hwnd) or "")
        _current_process, current_started_at = desktop_scene._process_details(
            int(current_pid or 0)
        )
    except Exception as exc:
        raise CaptureABError("TARGET_CHANGED_DURING_PROBE") from exc
    current_process_ref = process_reference(
        target.application_id,
        int(current_pid or 0),
        float(current_started_at),
    )
    current_generation = window_generation(
        current_process_ref,
        target.capture_hwnd,
        current_class,
    )
    if (
        int(current_pid or 0) != target.pid
        or int(current_thread_id or 0) != target.window_thread_id
        or abs(float(current_started_at) - target.process_started_at) > 0.05
        or current_class != target.window_class
        or _safe_text(current_title, 240) != _safe_text(target.title, 240)
        or current_generation != target.window_generation
    ):
        raise CaptureABError("TARGET_CHANGED_DURING_PROBE")
    reobserved = desktop_scene._observe_window_scene(
        (target.capture_hwnd, current_title, int(current_pid)),
        target=target.requested_target,
        foreground=bool(target.foreground),
        class_name_hint=current_class,
    )
    original_resolution = DESKTOP_SURFACE_REGISTRY.resolve(
        target.scene.window_ref.ref_id
    )
    if (
        reobserved is None
        or original_resolution.status != "resolved"
        or reobserved.window_ref.ref_id != target.scene.window_ref.ref_id
        or reobserved.window_ref.window_generation != target.window_generation
    ):
        raise CaptureABError("TARGET_CHANGED_DURING_PROBE")
    sensitive = _window_sensitive_field_state(target.capture_hwnd)
    if sensitive is None:
        raise CaptureABError("SENSITIVE_FIELD_AUDIT_UNAVAILABLE")
    if sensitive:
        raise CaptureABError("CAPTURE_ACCESS_DENIED", "sensitive target")
    current_foreign, current_same_target = _window_occlusion_audit(
        target.capture_hwnd,
        target.pid,
        target.canonical_bounds,
    )

    def signature(items: tuple[dict[str, Any], ...]) -> tuple[tuple[Any, ...], ...]:
        return tuple(
            (
                str(item.get("hwnd") or ""),
                int(item.get("pid") or 0),
                tuple(item.get("intersection_bounds") or ()),
                int(item.get("intersection_area") or 0),
            )
            for item in items
        )

    if (
        signature(current_foreign) != signature(target.foreign_occluders)
        or signature(current_same_target)
        != signature(target.same_target_overlays)
    ):
        raise CaptureABError("OCCLUSION_CHANGED_DURING_PROBE")


def _geometry_error(bounds: PhysicalRect | None, dimensions: tuple[int, int]) -> float:
    if bounds is None or not bounds.valid():
        return float("inf")
    width, height = dimensions
    scale_x = bounds.width / float(width)
    scale_y = bounds.height / float(height)
    if not (0.25 <= scale_x <= 4.0 and 0.25 <= scale_y <= 4.0):
        return float("inf")
    return abs(scale_x - scale_y) / max(scale_x, scale_y)


def _infer_production_wgc_bounds(
    target: ResolvedCaptureTarget,
    dimensions: tuple[int, int],
) -> tuple[PhysicalRect, str, dict[str, Any]]:
    window_error = _geometry_error(target.canonical_bounds, dimensions)
    client_error = _geometry_error(target.client_bounds, dimensions)
    use_client = bool(
        target.client_bounds is not None and client_error + 0.01 < window_error
    )
    chosen = target.client_bounds if use_client else target.canonical_bounds
    if chosen is None or not math.isfinite(min(window_error, client_error)):
        raise CaptureABError("WGC_GEOMETRY_UNPROVEN")
    return chosen, "client_content" if use_client else "full_window", {
        "window_geometry_error": (
            round(window_error, 6) if math.isfinite(window_error) else None
        ),
        "client_geometry_error": (
            round(client_error, 6) if math.isfinite(client_error) else None
        ),
        "selection_rule": (
            "production_auto_geometry_client_when_error_plus_0_01_below_window"
        ),
    }


def _capture_wgc(target: ResolvedCaptureTarget) -> CaptureSample:
    """Invoke only production WGC; no fallback candidate is reachable here."""

    from osia import desktop_scene

    _assert_target_identity(target)
    started = time.monotonic()
    try:
        image, provenance = desktop_scene._capture_window_graphics_image(
            target.capture_hwnd
        )
    except Exception as exc:
        raw = str(exc or "")
        mapping = {
            "windows_graphics_capture_advanced_color_unsupported": (
                "WGC_ADVANCED_COLOR_UNSUPPORTED"
            ),
            "windows_graphics_capture_advanced_color_state_unavailable": (
                "WGC_ADVANCED_COLOR_STATE_UNAVAILABLE"
            ),
            "windows_graphics_capture_frame_unavailable": "WGC_FRAME_UNAVAILABLE",
            "windows_graphics_capture_target_closed": "WGC_TARGET_CLOSED",
            "windows_graphics_capture_geometry_unstable": "WGC_GEOMETRY_UNSTABLE",
            "windows_graphics_capture_frame_empty": "WGC_FRAME_EMPTY",
        }
        raise CaptureABError(
            mapping.get(raw, "WGC_CAPTURE_FAILED"),
            raw if re.fullmatch(r"[a-z0-9_]{1,100}", raw) else type(exc).__name__,
        ) from exc
    completed = time.monotonic()
    _assert_target_identity(target)
    image = image.convert("RGB")
    if not desktop_scene._exact_capture_has_visible_pixels(image):
        raise CaptureABError("WGC_FRAME_EMPTY")
    physical_bounds, extent, geometry = _infer_production_wgc_bounds(
        target, image.size
    )
    provenance = {
        **dict(provenance or {}),
        "api": "Windows Graphics Capture",
        "capture_driver": "WGC",
        "native_source_pixel_format": str(
            (provenance or {}).get("source_pixel_format") or "UNKNOWN"
        ),
        "decoded_channel_order": "BGRA",
        "canonical_output_pixel_format": "RGB8",
        "fallback_used": False,
        "fallback_candidates_invoked": [],
        "capture_extent": extent,
        "physical_bounds_inference": geometry,
        "icc_profile_handling": "no_explicit_probe_conversion",
        "gamma_handling": "no_explicit_probe_conversion",
        "frame_timestamp_source": "production_WGC_selected_frame_callback",
    }
    frame_monotonic = float(
        provenance.get("frame_captured_monotonic") or 0.0
    )
    frame_captured_at = float(provenance.get("frame_captured_at") or 0.0)
    if frame_monotonic <= 0.0 or frame_captured_at <= 0.0:
        raise CaptureABError("WGC_FRAME_TIMESTAMP_UNAVAILABLE")
    return CaptureSample(
        driver="WGC",
        image=image,
        captured_at=frame_captured_at,
        frame_monotonic=frame_monotonic,
        capture_started_monotonic=started,
        capture_completed_monotonic=completed,
        physical_bounds=physical_bounds,
        provenance=provenance,
    )


def _dxgi_crop_to_rgb(
    frame: Any,
    crop_box: tuple[int, int, int, int],
) -> tuple[Image.Image, dict[str, Any]]:
    """Copy only the target crop from one mapped full-monitor DXGI frame."""

    left, top, right, bottom = (int(value) for value in crop_box)
    width = int(frame.width)
    height = int(frame.height)
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise CaptureABError("DXGI_CROP_ESCAPE")
    source_format = str(frame.color_format or "").lower()
    full_monitor_pixels = frame.to_numpy()
    if tuple(full_monitor_pixels.shape[:2]) != (height, width):
        raise CaptureABError("DXGI_FRAME_GEOMETRY_INVALID")
    alpha = full_monitor_pixels[top:bottom, left:right, 3]
    alpha_summary = {
        "minimum": float(np.min(alpha)),
        "maximum": float(np.max(alpha)),
        "mean": round(float(np.mean(alpha)), 6),
    }
    del alpha
    if source_format == "bgra8" and full_monitor_pixels.dtype == np.uint8:
        target_rgb = full_monitor_pixels[
            top:bottom, left:right, [2, 1, 0]
        ].copy()
        conversion = "BGRA8_TO_RGB8_CHANNEL_REORDER"
        alpha_handling = "DESKTOP_ALPHA_IGNORED_AFTER_AUDIT"
    elif source_format == "rgba8" and full_monitor_pixels.dtype == np.uint8:
        target_rgb = full_monitor_pixels[top:bottom, left:right, :3].copy()
        conversion = "RGBA8_TO_RGB8_DROP_ALPHA"
        alpha_handling = "DESKTOP_ALPHA_IGNORED_AFTER_AUDIT"
    elif source_format == "rgba16f":
        raise CaptureABError(
            "DXGI_HDR_FORMAT_UNSUPPORTED",
            "No unproven HDR tone map is applied by this diagnostic",
        )
    else:
        raise CaptureABError(
            "DXGI_PIXEL_FORMAT_UNSUPPORTED",
            source_format or str(full_monitor_pixels.dtype),
        )
    del full_monitor_pixels
    image = Image.fromarray(target_rgb, mode="RGB")
    del target_rgb
    return image, {
        "native_source_pixel_format": source_format.upper(),
        "decoded_channel_order": (
            "BGRA" if source_format == "bgra8" else "RGBA"
        ),
        "pixel_format_conversion": conversion,
        "alpha_handling": alpha_handling,
        "alpha_summary": alpha_summary,
        "source_color_space": "DXGI_DESKTOP_DUPLICATION_OUTPUT_AS_DELIVERED",
        "color_space_conversion": "NONE",
        "gamma_handling": "no_probe_transform",
        "icc_profile_handling": "no_probe_transform",
        "hdr_handling": "fail_closed_on_RGBA16F",
        "channel_order_validation": (
            "format_enum_plus_deterministic_BGRA_RGBA_fixture_tests"
        ),
    }


def _capture_dxgi(
    target: ResolvedCaptureTarget,
    physical_bounds: PhysicalRect,
    *,
    session_factory: Callable[[int], Any] | None = None,
) -> CaptureSample:
    """Capture through the package's native DXGI Desktop Duplication session."""

    _assert_target_identity(target)
    crop_box = map_physical_bounds_to_monitor_crop(
        physical_bounds,
        target.monitor.bounds,
        dpi_scale=target.dpi_scale,
    )
    if session_factory is None:
        try:
            from windows_capture import DxgiDuplicationSession
        except (ImportError, AttributeError) as exc:
            raise CaptureABError("DXGI_DESKTOP_DUPLICATION_UNAVAILABLE") from exc
        session_factory = DxgiDuplicationSession

    started = time.monotonic()
    session = None
    frame = None
    try:
        session = session_factory(target.monitor.index)
        frame = session.acquire_frame(timeout_ms=250)
        if frame is None:
            raise CaptureABError("DXGI_FRAME_UNAVAILABLE")
        frame_monotonic = time.monotonic()
        frame_captured_at = time.time()
        monitor_dimensions = (target.monitor.bounds.width, target.monitor.bounds.height)
        frame_dimensions = (int(frame.width), int(frame.height))
        if frame_dimensions != monitor_dimensions:
            raise CaptureABError(
                "DXGI_MONITOR_MAPPING_UNPROVEN",
                f"frame={frame_dimensions};monitor={monitor_dimensions}",
            )
        image, color_provenance = _dxgi_crop_to_rgb(frame, crop_box)
        completed = time.monotonic()
    except CaptureABError:
        raise
    except Exception as exc:
        raw = str(exc or "").lower()
        code = (
            "DXGI_ACCESS_LOST"
            if "access" in raw and "lost" in raw else
            "DXGI_DESKTOP_DUPLICATION_UNAVAILABLE"
        )
        raise CaptureABError(code, type(exc).__name__) from exc
    finally:
        # The mapped full-monitor frame and session never leave this function.
        frame = None
        session = None
    _assert_target_identity(target)
    return CaptureSample(
        driver="DXGI_DESKTOP_DUPLICATION",
        image=image,
        captured_at=frame_captured_at,
        frame_monotonic=frame_monotonic,
        capture_started_monotonic=started,
        capture_completed_monotonic=completed,
        physical_bounds=physical_bounds,
        provenance={
            "api": "DXGI Desktop Duplication",
            "backend": (
                "windows_capture.DxgiDuplicationSession/NativeDxgiDuplication"
            ),
            "acquisition_primitive": "IDXGIOutputDuplication.AcquireNextFrame",
            "monitor_index": target.monitor.index,
            "monitor_frame_dimensions": {
                "width": target.monitor.bounds.width,
                "height": target.monitor.bounds.height,
            },
            "target_crop_box_in_monitor_pixels": list(crop_box),
            "full_monitor_retention": "local_memory_until_target_crop_copy_only",
            "frame_timestamp_source": "AcquireNextFrame_return",
            **color_provenance,
        },
    )


def _capture_pairs(
    target: ResolvedCaptureTarget,
    *,
    capture_wgc: Callable[[ResolvedCaptureTarget], CaptureSample] = _capture_wgc,
    capture_dxgi: Callable[
        [ResolvedCaptureTarget, PhysicalRect], CaptureSample
    ] = _capture_dxgi,
) -> tuple[CapturePair, tuple[CapturePair, CapturePair]]:
    wgc_first = capture_wgc(target)
    dxgi_second = capture_dxgi(target, wgc_first.physical_bounds)
    pair_one = CapturePair("WGC_THEN_DXGI", wgc_first, dxgi_second)

    dxgi_first = capture_dxgi(target, wgc_first.physical_bounds)
    wgc_second = capture_wgc(target)
    if wgc_second.physical_bounds != wgc_first.physical_bounds:
        raise CaptureABError("WGC_GEOMETRY_CHANGED_BETWEEN_PAIRS")
    pair_two = CapturePair("DXGI_THEN_WGC", wgc_second, dxgi_first)
    selected = min((pair_one, pair_two), key=lambda item: item.delta_ms)
    return selected, (pair_one, pair_two)


def _image_statistics(image: Image.Image) -> dict[str, Any]:
    pixels = np.asarray(image.convert("RGB"), dtype=np.uint8)
    flat = pixels.reshape(-1, 3)
    maximum = flat.max(axis=1).astype(np.float32)
    minimum = flat.min(axis=1).astype(np.float32)
    saturation = np.divide(
        maximum - minimum,
        maximum,
        out=np.zeros_like(maximum),
        where=maximum > 0,
    )
    bin_codes = (
        (flat[:, 0].astype(np.uint16) // 32) * 64
        + (flat[:, 1].astype(np.uint16) // 32) * 8
        + (flat[:, 2].astype(np.uint16) // 32)
    )
    counts = np.bincount(bin_codes, minlength=512)
    dominant_codes = np.argsort(counts)[::-1][:8]
    total = max(1, len(flat))
    return {
        "dimensions": {"width": image.width, "height": image.height},
        "mean_rgb": [round(float(value), 3) for value in flat.mean(axis=0)],
        "channel_min_rgb": [int(value) for value in flat.min(axis=0)],
        "channel_max_rgb": [int(value) for value in flat.max(axis=0)],
        "average_saturation": round(float(saturation.mean()), 6),
        "dominant_color_bins": [
            {
                "representative_rgb": [int(value) for value in color],
                "pixel_percentage": round(count / total * 100.0, 4),
            }
            for code in dominant_codes
            if (count := int(counts[code])) > 0
            for color in [
                (
                    (int(code) // 64) * 32 + 16,
                    ((int(code) // 8) % 8) * 32 + 16,
                    (int(code) % 8) * 32 + 16,
                )
            ]
        ],
    }


def compare_target_images(
    wgc: Image.Image,
    dxgi: Image.Image,
) -> tuple[dict[str, Any], Image.Image | None]:
    left = wgc.convert("RGB")
    right = dxgi.convert("RGB")
    report = {
        "wgc": _image_statistics(left),
        "desktop_duplication": _image_statistics(right),
    }
    if left.size != right.size:
        report.update({
            "geometric_alignment_valid": False,
            "alignment": "none",
            "geometric_mismatch_reason": "pixel_dimensions_differ_no_resize_allowed",
            "pixel_difference": None,
        })
        return report, None
    wgc_pixels = np.asarray(left, dtype=np.int16)
    dxgi_pixels = np.asarray(right, dtype=np.int16)
    delta = np.abs(wgc_pixels - dxgi_pixels)
    changed = np.any(delta != 0, axis=2)
    report.update({
        "geometric_alignment_valid": True,
        "alignment": "identity_pixel_grid_no_resize_no_registration",
        "pixel_difference": {
            "differing_pixel_percentage": round(
                float(changed.mean()) * 100.0, 6
            ),
            "maximum_channel_delta": int(delta.max()),
            "mean_absolute_channel_delta": round(float(delta.mean()), 6),
        },
    })
    return report, Image.fromarray(delta.astype(np.uint8), mode="RGB")


def _output_root() -> Path:
    return Path(tempfile.gettempdir()) / _OUTPUT_ROOT_NAME


def _safe_owned_run_directory(path: Path, root: Path) -> bool:
    def linked_or_junction(candidate: Path) -> bool:
        try:
            return bool(
                candidate.is_symlink()
                or (
                    hasattr(candidate, "is_junction")
                    and candidate.is_junction()
                )
            )
        except OSError:
            return True

    def redirected_by_ancestor(candidate: Path) -> bool:
        try:
            absolute = os.path.normcase(os.path.abspath(os.fspath(candidate)))
            resolved = os.path.normcase(os.fspath(candidate.resolve()))
            return absolute != resolved
        except OSError:
            return True

    if (
        linked_or_junction(root)
        or linked_or_junction(path)
        or redirected_by_ancestor(root)
        or redirected_by_ancestor(path)
    ):
        return False
    try:
        resolved_root = root.resolve()
        resolved = path.resolve()
    except OSError:
        return False
    return bool(
        resolved.parent == resolved_root
        and _RUN_NAME_PATTERN.fullmatch(resolved.name)
    )


def cleanup_expired_outputs(
    *,
    root: Path | None = None,
    now: float | None = None,
    retention_seconds: int = _OUTPUT_RETENTION_SECONDS,
) -> tuple[str, ...]:
    root = root or _output_root()
    now = time.time() if now is None else float(now)
    if not root.exists():
        return ()
    if not _safe_owned_run_directory(
        root / "20000101T000000.000000Z-root-check", root
    ):
        return ()
    removed = []
    for candidate in root.iterdir():
        if not candidate.is_dir() or not _safe_owned_run_directory(candidate, root):
            continue
        try:
            expired = now - candidate.stat().st_mtime > retention_seconds
        except OSError:
            continue
        if not expired:
            continue
        shutil.rmtree(candidate)
        removed.append(str(candidate))
    return tuple(removed)


def _new_output_directory(target_name: str, *, root: Path | None = None) -> Path:
    root = root or _output_root()
    if not _safe_owned_run_directory(
        root / "20000101T000000.000000Z-root-check", root
    ):
        raise CaptureABError("DIAGNOSTIC_OUTPUT_PATH_REJECTED")
    root.mkdir(parents=True, exist_ok=True)
    if not _safe_owned_run_directory(
        root / "20000101T000000.000000Z-root-check", root
    ):
        raise CaptureABError("DIAGNOSTIC_OUTPUT_PATH_REJECTED")
    slug = re.sub(r"[^a-z0-9_-]+", "-", target_name.casefold()).strip("-")
    slug = (slug or "target")[:64]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    output = root / f"{stamp}-{slug}"
    if not _safe_owned_run_directory(output, root):
        raise CaptureABError("DIAGNOSTIC_OUTPUT_PATH_REJECTED")
    output.mkdir(exist_ok=False)
    return output


def _write_outputs(
    output: Path,
    *,
    selected: CapturePair,
    report: dict[str, Any],
    diff: Image.Image | None,
) -> tuple[str, ...]:
    if not _safe_owned_run_directory(output, output.parent):
        raise CaptureABError("DIAGNOSTIC_OUTPUT_PATH_REJECTED")
    names = ["wgc_target.png", "desktop_duplication_target_crop.png"]
    if diff is not None:
        names.append("diff.png")
    names.append("report.json")
    if not set(names).issubset(_ALLOWED_OUTPUT_NAMES):
        raise CaptureABError("DIAGNOSTIC_OUTPUT_ALLOWLIST_VIOLATION")
    report["privacy"]["output_files"] = sorted(names)
    serialized_report = json.dumps(
        report, ensure_ascii=False, indent=2, sort_keys=True
    )
    selected.wgc.image.save(output / "wgc_target.png", format="PNG")
    selected.dxgi.image.save(
        output / "desktop_duplication_target_crop.png", format="PNG"
    )
    if diff is not None:
        diff.save(output / "diff.png", format="PNG")
    (output / "report.json").write_text(serialized_report, encoding="utf-8")
    return tuple(sorted(names))


def _schedule_delete_on_reboot(path: Path) -> bool:
    if sys.platform != "win32":
        return False
    try:
        move_file = ctypes.windll.kernel32.MoveFileExW
        move_file.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
        move_file.restype = ctypes.c_bool
        return bool(move_file(str(path), None, 0x4))  # MOVEFILE_DELAY_UNTIL_REBOOT
    except Exception:
        return False


def _cleanup_failed_output(output: Path) -> None:
    deferred = []
    failed = []
    if not _safe_owned_run_directory(output, output.parent):
        raise CaptureABError(
            "DIAGNOSTIC_CLEANUP_FAILED", str(output)
        )
    for candidate in tuple(output.iterdir()):
        if not candidate.is_file() or candidate.name not in _ALLOWED_OUTPUT_NAMES:
            failed.append(candidate.name)
            continue
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            if _schedule_delete_on_reboot(candidate):
                deferred.append(candidate.name)
            else:
                failed.append(candidate.name)
    try:
        output.rmdir()
    except OSError:
        if not deferred and not failed:
            failed.append("diagnostic_directory")
    if failed:
        raise CaptureABError(
            "DIAGNOSTIC_CLEANUP_FAILED",
            f"{output}; remaining={','.join(sorted(failed))}",
        )
    if deferred:
        raise CaptureABError(
            "DIAGNOSTIC_CLEANUP_DEFERRED",
            f"{output}; delete_on_reboot={','.join(sorted(deferred))}",
        )


def run_probe(
    target_name: str,
    *,
    output_root: Path | None = None,
    resolver: Callable[[str], ResolvedCaptureTarget] = _resolve_canonical_target,
    pair_capture: Callable[
        [ResolvedCaptureTarget], tuple[CapturePair, tuple[CapturePair, CapturePair]]
    ] = _capture_pairs,
    on_target_resolved: Callable[[ResolvedCaptureTarget], None] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Run one local target-only comparison without any model/provider path."""

    cleanup_expired_outputs(root=output_root)
    target = resolver(target_name)
    if on_target_resolved is not None:
        on_target_resolved(target)
    output = _new_output_directory(target.requested_target, root=output_root)
    try:
        selected, pairs = pair_capture(target)
        pixel_report, diff = compare_target_images(
            selected.wgc.image, selected.dxgi.image
        )
        report_built_at = time.time()
        report = {
            "schema_version": _SCHEMA_VERSION,
            "probe": "WOR266_CAPTURE_AB",
            "outcome": "complete",
            "generated_at_utc": _utc_timestamp(report_built_at),
            "target": target.safe_dict(),
            "same_target_proof": {
                "binding_id": target.binding_id,
                "one_resolved_target_object_for_both_paths": True,
                "identity_rechecked_before_and_after_each_capture": True,
            },
            "pair_selection": {
                "policy": "smallest_frame_timestamp_delta",
                "selected_order": selected.order,
                "selected_delta_ms": round(selected.delta_ms, 3),
                "pairs": [item.safe_dict() for item in pairs],
            },
            "captures": {
                "wgc": selected.wgc.safe_dict(report_built_at=report_built_at),
                "desktop_duplication": selected.dxgi.safe_dict(
                    report_built_at=report_built_at
                ),
            },
            "pixel_comparison": pixel_report,
            "human_classification": {
                "status": "requires_physical_user_inspection",
                "allowed_cases": ["A", "B", "C", "D", "E"],
                "capture_architecture_change_authorized": False,
            },
            "privacy": {
                "full_monitor_frame_persisted": False,
                "full_monitor_frame_logged": False,
                "full_monitor_frame_sent_to_model": False,
                "target_crop_entered_image_artifact": False,
                "provider_or_model_invoked": False,
                "base64_or_data_url_persisted": False,
                "application_input_or_window_state_mutated": False,
                "output_root": str(output.parent),
                "output_retention_hours": _OUTPUT_RETENTION_SECONDS // 3600,
                "output_files": [],
            },
        }
        _write_outputs(output, selected=selected, report=report, diff=diff)
        return output, report
    except Exception as original_error:
        # A failed run must not leave partial diagnostic images behind.
        try:
            _cleanup_failed_output(output)
        except CaptureABError as cleanup_error:
            raise cleanup_error from original_error
        raise


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Compare production exact-window WGC pixels with a target-only "
            "crop from DXGI Desktop Duplication. No image is sent to a model."
        )
    )
    parser.add_argument("--target", required=True, help="Semantic application name")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        output, report = run_probe(
            args.target,
            on_target_resolved=lambda _target: print(
                "TARGET_RESOLVED",
                flush=True,
            ),
        )
    except CaptureABError as exc:
        print(json.dumps({"outcome": "failed", **exc.safe_dict()}), file=sys.stderr)
        return 2
    except Exception as exc:
        print(json.dumps({
            "outcome": "failed",
            "reason_code": "CAPTURE_AB_INTERNAL_FAILURE",
            "detail": type(exc).__name__,
        }), file=sys.stderr)
        return 3
    print(f"OUTPUT_DIR={output}")
    print(
        "VISIBLE_COMPARISON_VALID="
        + str(
            bool(
                report.get("target", {})
                .get("visibility_audit", {})
                .get("valid_for_visible_pixel_fidelity")
            )
        ).lower()
    )
    print("No image or screenshot bytes were sent to any model/provider.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CaptureABError",
    "CapturePair",
    "CaptureSample",
    "MonitorGeometry",
    "PhysicalRect",
    "ResolvedCaptureTarget",
    "cleanup_expired_outputs",
    "compare_target_images",
    "main",
    "map_physical_bounds_to_monitor_crop",
    "run_probe",
]
