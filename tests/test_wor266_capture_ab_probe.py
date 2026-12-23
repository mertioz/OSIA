from __future__ import annotations

import inspect
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from osia import wor266_capture_ab_probe as probe
from osia.desktop_surface import (
    DesktopSurfaceRegistry,
    NativeSurfaceIdentity,
    SurfaceBounds,
    SurfaceKind,
    process_reference,
    window_generation,
)


def _monitor(
    bounds: probe.PhysicalRect | None = None,
) -> probe.MonitorGeometry:
    bounds = bounds or probe.PhysicalRect(0, 0, 1920, 1080)
    return probe.MonitorGeometry(
        index=1,
        handle=101,
        device_name=r"\\.\DISPLAY1",
        bounds=bounds,
        work_bounds=bounds,
        primary=True,
    )


def _target(
    *,
    bounds: probe.PhysicalRect | None = None,
    monitor: probe.MonitorGeometry | None = None,
    dpi: int = 96,
) -> probe.ResolvedCaptureTarget:
    bounds = bounds or probe.PhysicalRect(100, 120, 500, 420)
    monitor = monitor or _monitor()
    proc_ref = process_reference("fixture", 42, 1234.5)
    generation = window_generation(proc_ref, 202, "FixtureWindow")
    scene = SimpleNamespace(
        foreground=True,
        window_ref=SimpleNamespace(
            ref_id="surface",
            process_ref=proc_ref,
            window_generation=generation,
            accessible_label="Fixture App",
        ),
    )
    return probe.ResolvedCaptureTarget(
        requested_target="Fixture App",
        application_id="fixture",
        pid=42,
        process_started_at=1234.5,
        window_thread_id=7,
        semantic_hwnd=201,
        capture_hwnd=202,
        root_hwnd=202,
        content_hwnd=203,
        window_class="FixtureWindow",
        title="Fixture App",
        window_generation=generation,
        identity_evidence="fixture",
        canonical_bounds=bounds,
        get_window_rect=bounds,
        dwm_extended_frame_bounds=bounds,
        client_bounds=bounds,
        monitor=monitor,
        dpi=dpi,
        advanced_color_enabled=False,
        foreground=True,
        minimized=False,
        cloaked=False,
        capture_protection="",
        scene=scene,
    )


def _install_capture_identity_recheck(monkeypatch, target):
    from osia import desktop_scene
    from osia.desktop_surface import DESKTOP_SURFACE_REGISTRY
    from osia.tools import desktop_control

    class Win32Gui:
        @staticmethod
        def IsWindow(_hwnd):
            return True

        @staticmethod
        def IsWindowVisible(_hwnd):
            return True

        @staticmethod
        def GetClassName(_hwnd):
            return target.window_class

        @staticmethod
        def GetWindowText(_hwnd):
            return target.title

    class Win32Process:
        @staticmethod
        def GetWindowThreadProcessId(_hwnd):
            return target.window_thread_id, target.pid

    monkeypatch.setattr(
        desktop_control,
        "_load_win32",
        lambda: (Win32Gui, Win32Process),
    )
    monkeypatch.setattr(
        desktop_scene,
        "_process_details",
        lambda _pid: (target.application_id, target.process_started_at),
    )
    monkeypatch.setattr(
        desktop_scene,
        "_observe_window_scene",
        lambda *_args, **_kwargs: target.scene,
    )
    monkeypatch.setattr(
        DESKTOP_SURFACE_REGISTRY,
        "resolve",
        lambda _ref: SimpleNamespace(status="resolved"),
    )


def _sample(
    driver: str,
    bounds: probe.PhysicalRect,
    *,
    stamp: float,
    color: tuple[int, int, int],
) -> probe.CaptureSample:
    return probe.CaptureSample(
        driver=driver,
        image=Image.new("RGB", (bounds.width, bounds.height), color),
        captured_at=time.time(),
        frame_monotonic=stamp,
        capture_started_monotonic=stamp - 0.01,
        capture_completed_monotonic=stamp,
        physical_bounds=bounds,
        provenance={"fixture": True},
    )


def _install_discovery_fixture(
    monkeypatch,
    windows,
    *,
    processes,
    foreground_hwnd=0,
    destroyed_hwnds=(),
    recycled_pids=None,
    replacement_titles=None,
    observer_returns_none=False,
):
    from osia import desktop_scene, desktop_surface
    from osia.tools import desktop_control

    windows = tuple(windows)
    by_hwnd = {int(item[0]): item for item in windows}
    destroyed = {int(item) for item in destroyed_hwnds}
    recycled_pids = dict(recycled_pids or {})
    replacement_titles = dict(replacement_titles or {})
    pid_query_counts = {}
    title_query_counts = {}
    calls = {"enumeration": 0, "native_enumeration": 0, "observation": []}

    class Registry:
        def __init__(self):
            self._records = {}
            self._stable_refs = {}
            self._native = {}

        def native_identity(self, ref_id):
            return self._native.get(ref_id)

        def resolve(self, ref_id):
            return SimpleNamespace(
                status="resolved" if ref_id in self._native else "unknown"
            )

        def safe_snapshot(self, ref_ids):
            return [
                {"ref_id": ref_id, "application_id": "synthetic"}
                for ref_id in ref_ids
            ]

    registry = Registry()

    class Win32Gui:
        @staticmethod
        def EnumWindows(callback, lparam):
            calls["native_enumeration"] += 1
            for hwnd in by_hwnd:
                if callback(hwnd, lparam) is False:
                    break

        @staticmethod
        def GetWindow(_hwnd, _command):
            return 0

        @staticmethod
        def GetWindowLong(_hwnd, _index):
            return 0

        @staticmethod
        def IsWindow(hwnd):
            return int(hwnd) in by_hwnd and int(hwnd) not in destroyed

        @staticmethod
        def IsWindowVisible(hwnd):
            return int(hwnd) in by_hwnd

        @staticmethod
        def GetClassName(hwnd):
            return by_hwnd[int(hwnd)][3]

        @staticmethod
        def GetWindowText(hwnd):
            hwnd = int(hwnd)
            count = int(title_query_counts.get(hwnd) or 0)
            title_query_counts[hwnd] = count + 1
            return (
                replacement_titles[hwnd]
                if hwnd in replacement_titles and count >= 1 else
                by_hwnd[hwnd][1]
            )

    class Win32Process:
        @staticmethod
        def GetWindowThreadProcessId(hwnd):
            hwnd = int(hwnd)
            original = int(by_hwnd[hwnd][2])
            count = int(pid_query_counts.get(hwnd) or 0)
            pid_query_counts[hwnd] = count + 1
            return 1, int(
                recycled_pids.get(hwnd, original) if count >= 2 else original
            )

    loaded = (Win32Gui, Win32Process)

    def process_details(pid):
        return processes[int(pid)]

    def enum_windows():
        calls["enumeration"] += 1
        return list(windows)

    def window_bounds(hwnd):
        left = int(hwnd) % 50
        return SurfaceBounds(left, 20, left + 640, 500, dpi_scale=1.0)

    def observe(window, *, target, foreground, class_name_hint=""):
        calls["observation"].append((window, target, foreground, class_name_hint))
        if observer_returns_none:
            return None
        hwnd, title, pid = window
        process_name, started_at = processes[int(pid)]
        proc_ref = process_reference(process_name, int(pid), float(started_at))
        generation = window_generation(proc_ref, int(hwnd), class_name_hint)
        ref_id = f"surface-{int(hwnd)}"
        native = NativeSurfaceIdentity(
            pid=int(pid),
            process_started_at=float(started_at),
            native_window_id=int(hwnd),
            class_name=class_name_hint,
        )
        registry._records[ref_id] = object()
        registry._stable_refs[ref_id] = ref_id
        registry._native[ref_id] = native
        return SimpleNamespace(
            application_id=process_name,
            host_application_id=process_name,
            content_application_id="",
            packaged_application_id="",
            foreground=bool(foreground),
            minimized=False,
            uia_tree_observed=False,
            surfaces=(),
            observed_at=time.time(),
            window_ref=SimpleNamespace(
                ref_id=ref_id,
                application_id=process_name,
                process_ref=proc_ref,
                window_generation=generation,
                surface_kind=SurfaceKind.WINDOW,
                parent_ref=None,
                accessible_label=title,
                bounds=window_bounds(hwnd),
            ),
        )

    monkeypatch.setattr(desktop_surface, "DESKTOP_SURFACE_REGISTRY", registry)
    monkeypatch.setattr(desktop_control, "_load_win32", lambda: loaded)
    monkeypatch.setattr(
        desktop_control,
        "_foreground_window_win32",
        lambda: (
            (foreground_hwnd, by_hwnd[foreground_hwnd][1], by_hwnd[foreground_hwnd][2])
            if foreground_hwnd in by_hwnd else
            (0, "", 0)
        ),
    )
    monkeypatch.setattr(desktop_control, "_enum_app_windows_win32", enum_windows)
    monkeypatch.setattr(desktop_scene, "_process_details", process_details)
    monkeypatch.setattr(
        desktop_scene,
        "_window_packaged_application_id",
        lambda _hwnd: "",
    )
    monkeypatch.setattr(desktop_scene, "_window_bounds", window_bounds)
    monkeypatch.setattr(desktop_scene, "_observe_window_scene", observe)
    return registry, calls


def test_standalone_empty_registry_freshly_discovers_visible_window(monkeypatch):
    registry, calls = _install_discovery_fixture(
        monkeypatch,
        ((101, "Fixture App", 41, "FixtureWindow"),),
        processes={41: ("fixture", 1000.0)},
    )

    scene, evidence, diagnostics = probe._fresh_discover_explicit_target(
        "Fixture App"
    )

    assert diagnostics["registry_before_discovery"]["size"] == 0
    assert diagnostics["registry_after_discovery"]["size"] == 1
    assert diagnostics["resolution_outcome"] == "TARGET_RESOLVED"
    assert diagnostics["native_discovery"]["called"] is True
    assert calls["native_enumeration"] == 1
    assert calls["enumeration"] == 0
    assert calls["observation"][0][0][0] == 101
    assert registry.native_identity(scene.window_ref.ref_id).native_window_id == 101
    assert evidence == "executable_application:fixture"


@pytest.mark.skipif(sys.platform != "win32", reason="real HWND integration")
def test_real_windows_synthetic_window_populates_fresh_local_registry(monkeypatch):
    from osia import desktop_scene, desktop_surface
    from osia.tools import desktop_control

    registry = DesktopSurfaceRegistry()
    monkeypatch.setattr(desktop_surface, "DESKTOP_SURFACE_REGISTRY", registry)
    monkeypatch.setattr(desktop_scene, "DESKTOP_SURFACE_REGISTRY", registry)
    title = f"OSIA WOR266 Synthetic {os.getpid()} {time.time_ns()}"
    child_source = "\n".join((
        "import tkinter as tk",
        "root = tk.Tk()",
        f"root.title({title!r})",
        "root.geometry('420x240+80+80')",
        "root.update()",
        "print('READY', flush=True)",
        "root.after(20000, root.destroy)",
        "root.mainloop()",
    ))
    creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    child = subprocess.Popen(
        [sys.executable, "-c", child_source],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=creationflags,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "READY"
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if any(
                item[1] == title
                for item in desktop_control._enum_app_windows_win32()
            ):
                break
            time.sleep(0.05)
        else:
            stderr = child.stderr.read() if child.stderr is not None else ""
            pytest.fail(f"synthetic HWND was not enumerated: {stderr[:200]}")

        scene, evidence, diagnostics = probe._fresh_discover_explicit_target(
            title
        )
        assert diagnostics["registry_before_discovery"]["size"] == 0
        assert diagnostics["registry_after_discovery"]["size"] >= 1
        assert diagnostics["resolution_outcome"] == "TARGET_RESOLVED"
        assert evidence == f"exact_window_title:{title}"
        native = registry.native_identity(scene.window_ref.ref_id)
        assert native is not None
        import psutil

        assert native.pid == child.pid or psutil.Process(native.pid).ppid() == child.pid
    finally:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)


def test_explicit_probe_target_bypasses_free_form_target_parsing(
    monkeypatch,
):
    _install_discovery_fixture(
        monkeypatch,
        ((102, "Visual Studio Code", 42, "Chrome_WidgetWin_1"),),
        processes={42: ("code", 1001.0)},
    )
    from osia import desktop_scene

    def forbidden(*_args, **_kwargs):
        pytest.fail("free-form production target parsing must not run")

    monkeypatch.setattr(desktop_scene, "_target_candidates", forbidden)
    monkeypatch.setattr(desktop_scene, "_requested_application", forbidden)
    monkeypatch.setattr(desktop_scene, "_select_desktop_target", forbidden)

    _scene, _evidence, diagnostics = probe._fresh_discover_explicit_target(
        "Visual Studio Code"
    )
    assert diagnostics["explicit_target_authority"] is True
    assert diagnostics["free_form_language_parser_used"] is False


def test_display_title_correlates_with_different_executable_identity(monkeypatch):
    _install_discovery_fixture(
        monkeypatch,
        ((103, "MSI Center", 43, "DCv2Window"),),
        processes={43: ("dcv2", 1002.0)},
    )

    scene, evidence, diagnostics = probe._fresh_discover_explicit_target(
        "MSI Center"
    )

    assert scene.application_id == "dcv2"
    assert evidence == "exact_window_title:MSI Center"
    assert diagnostics["application_aliases"] == [{
        "requested_display_name": "MSI Center",
        "observed_process_name": "dcv2",
        "observed_window_title": "MSI Center",
        "correlation_evidence": "exact_window_title:MSI Center",
        "hardcoded_alias_used": False,
    }]


def test_unique_current_window_resolves_without_foreground_scene(monkeypatch):
    _install_discovery_fixture(
        monkeypatch,
        (
            (104, "Unrelated", 44, "OtherWindow"),
            (105, "Discord", 45, "Chrome_WidgetWin_1"),
        ),
        processes={
            44: ("other", 1003.0),
            45: ("discord", 1004.0),
        },
        foreground_hwnd=0,
    )

    scene, _evidence, diagnostics = probe._fresh_discover_explicit_target(
        "Discord"
    )
    assert scene.window_ref.ref_id == "surface-105"
    assert diagnostics["native_discovery"]["foreground"] == {
        "hwnd": "",
        "available": False,
        "required_for_resolution": False,
    }


def test_ambiguous_duplicate_windows_fail_closed(monkeypatch):
    _registry, calls = _install_discovery_fixture(
        monkeypatch,
        (
            (106, "Discord", 46, "DiscordWindow"),
            (107, "Discord", 47, "DiscordWindow"),
        ),
        processes={
            46: ("discord", 1005.0),
            47: ("discord", 1006.0),
        },
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._fresh_discover_explicit_target("Discord")
    assert exc.value.code == "TARGET_AMBIGUOUS"
    assert exc.value.diagnostics["native_discovery"][
        "ambiguous_candidate_count"
    ] == 2
    assert calls["observation"] == []


def test_destroyed_hwnd_fails_closed_during_fresh_binding(monkeypatch):
    _install_discovery_fixture(
        monkeypatch,
        ((108, "Fixture App", 48, "FixtureWindow"),),
        processes={48: ("fixture", 1007.0)},
        destroyed_hwnds=(108,),
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._fresh_discover_explicit_target("Fixture App")
    assert exc.value.code == "SURFACE_STALE"
    assert exc.value.detail == "hwnd_destroyed"


def test_recycled_hwnd_fails_closed_during_fresh_binding(monkeypatch):
    _install_discovery_fixture(
        monkeypatch,
        ((109, "Fixture App", 49, "FixtureWindow"),),
        processes={
            49: ("fixture", 1008.0),
            149: ("replacement", 2008.0),
        },
        recycled_pids={109: 149},
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._fresh_discover_explicit_target("Fixture App")
    assert exc.value.code == "SURFACE_STALE"
    assert exc.value.detail == "hwnd_recycled_or_process_identity_changed"


def test_same_process_recycled_window_title_fails_closed(monkeypatch):
    _install_discovery_fixture(
        monkeypatch,
        ((116, "Fixture App", 55, "FixtureWindow"),),
        processes={55: ("fixture", 1014.0)},
        replacement_titles={116: "Replacement Window"},
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._fresh_discover_explicit_target("Fixture App")
    assert exc.value.code == "SURFACE_STALE"
    assert exc.value.detail == "window_title_changed"


def test_native_enumwindows_failure_is_not_reported_as_no_window(monkeypatch):
    _install_discovery_fixture(
        monkeypatch,
        ((117, "Fixture App", 56, "FixtureWindow"),),
        processes={56: ("fixture", 1015.0)},
    )
    from osia.tools import desktop_control

    gui, win32process = desktop_control._load_win32()

    class BrokenEnumGui:
        IsWindow = gui.IsWindow
        IsWindowVisible = gui.IsWindowVisible
        GetClassName = gui.GetClassName
        GetWindowText = gui.GetWindowText

        @staticmethod
        def EnumWindows(_callback, _lparam):
            raise OSError("synthetic EnumWindows failure")

    monkeypatch.setattr(
        desktop_control,
        "_load_win32",
        lambda: (BrokenEnumGui, win32process),
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._fresh_discover_explicit_target("Fixture App")
    assert exc.value.code == "REGISTRY_EMPTY_FRESH_DISCOVERY_FAILED"
    assert exc.value.detail == "native_enumwindows_failed:OSError"


def test_surface_registration_failure_is_precisely_typed(monkeypatch):
    _install_discovery_fixture(
        monkeypatch,
        ((110, "Fixture App", 50, "FixtureWindow"),),
        processes={50: ("fixture", 1009.0)},
        observer_returns_none=True,
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._fresh_discover_explicit_target("Fixture App")
    assert exc.value.code == "SURFACE_REGISTRATION_FAILED"


def test_probe_uses_real_native_discovery_path_not_gui_registry(monkeypatch):
    registry, calls = _install_discovery_fixture(
        monkeypatch,
        ((111, "Fixture App", 51, "FixtureWindow"),),
        processes={51: ("fixture", 1010.0)},
    )
    assert registry._records == {}
    probe._fresh_discover_explicit_target("Fixture App")
    assert calls["native_enumeration"] == 1
    assert calls["enumeration"] == 0
    assert len(registry._records) == 1


def test_steam_like_multi_process_multi_hwnd_prefers_exact_process(monkeypatch):
    _install_discovery_fixture(
        monkeypatch,
        (
            (112, "Steam", 52, "vguiPopupWindow"),
            (113, "Steam - News", 53, "Chrome_WidgetWin_1"),
            (114, "Friends List", 53, "Chrome_WidgetWin_1"),
        ),
        processes={
            52: ("steam", 1011.0),
            53: ("steamwebhelper", 1012.0),
        },
    )
    scene, evidence, diagnostics = probe._fresh_discover_explicit_target("Steam")
    assert scene.window_ref.ref_id == "surface-112"
    assert evidence == "executable_application:steam"
    candidates = diagnostics["native_discovery"]["candidates"]
    assert [item["identity_rank"] for item in candidates] == [400, 200]
    assert diagnostics["native_discovery"][
        "nonmatching_candidate_summary"
    ] == {
        "count": 1,
        "details_persisted": False,
        "reason_counts": {"explicit_target_identity_not_matched": 1},
    }


def test_no_native_identity_match_returns_precise_failure(monkeypatch):
    _install_discovery_fixture(
        monkeypatch,
        ((115, "Unrelated", 54, "OtherWindow"),),
        processes={54: ("other", 1013.0)},
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._fresh_discover_explicit_target("Missing App")
    assert exc.value.code == "WINDOW_TITLE_NOT_MATCHED"
    assert exc.value.diagnostics["native_discovery"]["candidates"] == []
    summary = exc.value.diagnostics["native_discovery"][
        "nonmatching_candidate_summary"
    ]
    assert summary["count"] == 1
    assert summary["details_persisted"] is False
    assert "Unrelated" not in json.dumps(exc.value.safe_dict())


def _pair_result(target: probe.ResolvedCaptureTarget):
    wgc_a = _sample("WGC", target.canonical_bounds, stamp=10.0, color=(10, 20, 30))
    dxgi_a = _sample(
        "DXGI_DESKTOP_DUPLICATION",
        target.canonical_bounds,
        stamp=10.1,
        color=(10, 20, 30),
    )
    wgc_b = _sample("WGC", target.canonical_bounds, stamp=20.02, color=(10, 20, 30))
    dxgi_b = _sample(
        "DXGI_DESKTOP_DUPLICATION",
        target.canonical_bounds,
        stamp=20.0,
        color=(10, 20, 30),
    )
    first = probe.CapturePair("WGC_THEN_DXGI", wgc_a, dxgi_a)
    second = probe.CapturePair("DXGI_THEN_WGC", wgc_b, dxgi_b)
    return second, (first, second)


def test_same_resolved_target_object_is_used_for_both_paths():
    target = _target()
    seen = []

    def capture_wgc(item):
        seen.append(("wgc", id(item)))
        return _sample("WGC", item.canonical_bounds, stamp=1.0 + len(seen), color=(1, 2, 3))

    def capture_dxgi(item, bounds):
        seen.append(("dxgi", id(item)))
        assert bounds == target.canonical_bounds
        return _sample(
            "DXGI_DESKTOP_DUPLICATION",
            bounds,
            stamp=1.0 + len(seen),
            color=(1, 2, 3),
        )

    _selected, _pairs = probe._capture_pairs(
        target,
        capture_wgc=capture_wgc,
        capture_dxgi=capture_dxgi,
    )
    assert [name for name, _identity in seen] == ["wgc", "dxgi", "dxgi", "wgc"]
    assert {identity for _name, identity in seen} == {id(target)}


def test_pair_delta_uses_frame_timestamp_not_call_return_time():
    bounds = probe.PhysicalRect(0, 0, 2, 2)
    wgc = _sample("WGC", bounds, stamp=1.0, color=(1, 2, 3))
    dxgi = _sample("DXGI_DESKTOP_DUPLICATION", bounds, stamp=1.1, color=(1, 2, 3))
    wgc.capture_completed_monotonic = 2.0
    dxgi.capture_completed_monotonic = 2.01
    pair = probe.CapturePair("WGC_THEN_DXGI", wgc, dxgi)
    assert pair.delta_ms == pytest.approx(100.0)
    assert pair.safe_dict()["wgc_frame_monotonic"] == 1.0


def test_monitor_mapping_handles_negative_monitor_origin():
    monitor = probe.PhysicalRect(-2560, -200, 0, 1240)
    target = probe.PhysicalRect(-2500, -100, -500, 900)
    assert probe.map_physical_bounds_to_monitor_crop(
        target, monitor, dpi_scale=1.5
    ) == (60, 100, 2060, 1100)


@pytest.mark.parametrize("dpi", [96, 120, 144, 192])
def test_physical_monitor_mapping_does_not_double_apply_dpi(dpi):
    monitor = probe.PhysicalRect(1920, 0, 4480, 1440)
    target = probe.PhysicalRect(2040, 80, 3040, 880)
    assert probe.map_physical_bounds_to_monitor_crop(
        target,
        monitor,
        dpi_scale=dpi / 96.0,
    ) == (120, 80, 1120, 880)


def test_target_crop_may_not_escape_monitor_frame():
    with pytest.raises(probe.CaptureABError, match="TARGET_BOUNDS_ESCAPE_MONITOR") as exc:
        probe.map_physical_bounds_to_monitor_crop(
            probe.PhysicalRect(-1, 0, 100, 100),
            probe.PhysicalRect(0, 0, 1920, 1080),
            dpi_scale=1.0,
        )
    assert exc.value.code == "TARGET_BOUNDS_ESCAPE_MONITOR"


class _Frame:
    def __init__(self, pixels: np.ndarray, color_format: str):
        self._pixels = pixels
        self.height, self.width = pixels.shape[:2]
        self.color_format = color_format

    def to_numpy(self):
        return self._pixels


def test_bgra_to_rgb_conversion_is_exact_and_target_only():
    pixels = np.zeros((4, 5, 4), dtype=np.uint8)
    pixels[:, :, :] = [231, 232, 233, 234]
    pixels[1:3, 2:4, :] = [30, 20, 10, 255]
    image, provenance = probe._dxgi_crop_to_rgb(
        _Frame(pixels, "bgra8"), (2, 1, 4, 3)
    )
    assert image.size == (2, 2)
    assert np.asarray(image).tolist() == [
        [[10, 20, 30], [10, 20, 30]],
        [[10, 20, 30], [10, 20, 30]],
    ]
    assert provenance["decoded_channel_order"] == "BGRA"
    assert provenance["alpha_summary"] == {
        "minimum": 255.0,
        "maximum": 255.0,
        "mean": 255.0,
    }
    assert not any(
        isinstance(value, np.ndarray) for value in provenance.values()
    )


def test_rgba_to_rgb_conversion_is_exact():
    pixels = np.array([[[10, 20, 30, 40]]], dtype=np.uint8)
    image, provenance = probe._dxgi_crop_to_rgb(
        _Frame(pixels, "rgba8"), (0, 0, 1, 1)
    )
    assert image.getpixel((0, 0)) == (10, 20, 30)
    assert provenance["pixel_format_conversion"] == "RGBA8_TO_RGB8_DROP_ALPHA"


def test_hdr_format_fails_closed_without_unproven_tone_mapping():
    pixels = np.ones((1, 1, 4), dtype=np.float16)
    with pytest.raises(probe.CaptureABError) as exc:
        probe._dxgi_crop_to_rgb(_Frame(pixels, "rgba16f"), (0, 0, 1, 1))
    assert exc.value.code == "DXGI_HDR_FORMAT_UNSUPPORTED"


def test_pixel_comparison_never_resizes_geometric_mismatch():
    report, diff = probe.compare_target_images(
        Image.new("RGB", (10, 10), (1, 2, 3)),
        Image.new("RGB", (11, 10), (1, 2, 3)),
    )
    assert report["geometric_alignment_valid"] is False
    assert report["alignment"] == "none"
    assert report["pixel_difference"] is None
    assert diff is None


def test_pixel_comparison_reports_exact_identity_alignment():
    wgc = Image.new("RGB", (2, 1), (10, 20, 30))
    dxgi = Image.new("RGB", (2, 1), (10, 20, 30))
    dxgi.putpixel((1, 0), (15, 20, 30))
    report, diff = probe.compare_target_images(wgc, dxgi)
    assert report["geometric_alignment_valid"] is True
    assert report["alignment"] == "identity_pixel_grid_no_resize_no_registration"
    assert report["pixel_difference"] == {
        "differing_pixel_percentage": 50.0,
        "maximum_channel_delta": 5,
        "mean_absolute_channel_delta": pytest.approx(0.833333),
    }
    assert diff is not None
    assert diff.getpixel((1, 0)) == (5, 0, 0)


def test_diagnostic_output_contains_only_target_crops_diff_and_report(tmp_path):
    target = _target(bounds=probe.PhysicalRect(100, 100, 104, 103))
    output, report = probe.run_probe(
        target.requested_target,
        output_root=tmp_path,
        resolver=lambda _name: target,
        pair_capture=_pair_result,
    )
    names = {item.name for item in output.iterdir()}
    assert names == {
        "wgc_target.png",
        "desktop_duplication_target_crop.png",
        "diff.png",
        "report.json",
    }
    assert set(report["privacy"]["output_files"]) == names
    assert report["privacy"]["full_monitor_frame_persisted"] is False
    assert report["privacy"]["provider_or_model_invoked"] is False
    with Image.open(output / "wgc_target.png") as image:
        assert image.size == (4, 3)
    with Image.open(output / "desktop_duplication_target_crop.png") as image:
        assert image.size == (4, 3)
    serialized = (output / "report.json").read_text(encoding="utf-8")
    assert "data:image" not in serialized
    assert "base64" in serialized.lower()  # only the explicit false privacy claim
    assert json.loads(serialized)["outcome"] == "complete"


def test_wgc_failure_is_typed_and_never_calls_fallback(monkeypatch):
    target = _target()
    from osia import desktop_scene

    monkeypatch.setattr(probe, "_assert_target_identity", lambda _target: None)
    monkeypatch.setattr(
        desktop_scene,
        "_capture_window_graphics_image",
        lambda _hwnd: (_ for _ in ()).throw(
            RuntimeError("windows_graphics_capture_frame_unavailable")
        ),
    )
    monkeypatch.setattr(
        desktop_scene,
        "_capture_exact_window_image",
        lambda *_args: pytest.fail("fallback dispatcher must not be called"),
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._capture_wgc(target)
    assert exc.value.code == "WGC_FRAME_UNAVAILABLE"


def test_desktop_duplication_unavailable_is_typed(monkeypatch):
    target = _target()
    monkeypatch.setattr(probe, "_assert_target_identity", lambda _target: None)

    def unavailable(_index):
        raise RuntimeError("backend unavailable")

    with pytest.raises(probe.CaptureABError) as exc:
        probe._capture_dxgi(
            target,
            target.canonical_bounds,
            session_factory=unavailable,
        )
    assert exc.value.code == "DXGI_DESKTOP_DUPLICATION_UNAVAILABLE"


def test_desktop_duplication_receives_one_based_monitor_index(monkeypatch):
    monitor = _monitor(probe.PhysicalRect(0, 0, 4, 4))
    target = _target(
        bounds=probe.PhysicalRect(1, 1, 3, 3),
        monitor=monitor,
    )
    monkeypatch.setattr(probe, "_assert_target_identity", lambda _target: None)
    seen = []
    frame = _Frame(np.zeros((4, 4, 4), dtype=np.uint8), "bgra8")

    def session_factory(index):
        seen.append(index)
        return SimpleNamespace(acquire_frame=lambda timeout_ms: frame)

    sample = probe._capture_dxgi(
        target,
        target.canonical_bounds,
        session_factory=session_factory,
    )
    assert seen == [1]
    assert sample.image.size == (2, 2)
    assert sample.provenance["monitor_index"] == 1


def test_dxgi_monitor_identity_requires_exact_frame_dimensions(monkeypatch):
    target = _target()
    monkeypatch.setattr(probe, "_assert_target_identity", lambda _target: None)
    frame = _Frame(np.zeros((720, 1280, 4), dtype=np.uint8), "bgra8")
    session = SimpleNamespace(acquire_frame=lambda timeout_ms: frame)
    with pytest.raises(probe.CaptureABError) as exc:
        probe._capture_dxgi(
            target,
            target.canonical_bounds,
            session_factory=lambda _index: session,
        )
    assert exc.value.code == "DXGI_MONITOR_MAPPING_UNPROVEN"


def test_expired_cleanup_is_bounded_to_owned_run_directories(tmp_path):
    valid = tmp_path / "20260827T010203.123456Z-fixture"
    invalid = tmp_path / "user-folder"
    valid.mkdir()
    invalid.mkdir()
    old = time.time() - 1000
    os.utime(valid, (old, old))
    os.utime(invalid, (old, old))
    removed = probe.cleanup_expired_outputs(
        root=tmp_path,
        now=time.time(),
        retention_seconds=1,
    )
    assert removed == (str(valid),)
    assert not valid.exists()
    assert invalid.exists()


def test_linked_output_root_is_rejected_and_never_cleaned(tmp_path):
    external = tmp_path / "external"
    external.mkdir()
    linked = tmp_path / "linked-root"
    try:
        linked.symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks are unavailable on this host")
    owned_name = external / "20260827T010203.123456Z-fixture"
    owned_name.mkdir()
    old = time.time() - 1000
    os.utime(owned_name, (old, old))

    assert probe.cleanup_expired_outputs(
        root=linked,
        now=time.time(),
        retention_seconds=1,
    ) == ()
    assert owned_name.exists()
    with pytest.raises(probe.CaptureABError) as exc:
        probe._new_output_directory("Fixture", root=linked)
    assert exc.value.code == "DIAGNOSTIC_OUTPUT_PATH_REJECTED"


def test_output_root_beneath_linked_ancestor_is_rejected_before_creation(tmp_path):
    external = tmp_path / "ancestor-target"
    external.mkdir()
    linked_parent = tmp_path / "linked-parent"
    try:
        linked_parent.symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks are unavailable on this host")
    nested_root = linked_parent / "capture-root"
    with pytest.raises(probe.CaptureABError) as exc:
        probe._new_output_directory("Fixture", root=nested_root)
    assert exc.value.code == "DIAGNOSTIC_OUTPUT_PATH_REJECTED"
    assert not (external / "capture-root").exists()


def test_failed_cleanup_reports_locked_crop_and_exact_directory(tmp_path, monkeypatch):
    output = probe._new_output_directory("Fixture", root=tmp_path)
    crop = output / "wgc_target.png"
    crop.write_bytes(b"target-only-fixture")
    real_unlink = Path.unlink

    def locked_unlink(path, *args, **kwargs):
        if path == crop:
            raise PermissionError("locked fixture")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", locked_unlink)
    monkeypatch.setattr(probe, "_schedule_delete_on_reboot", lambda _path: False)
    with pytest.raises(probe.CaptureABError) as exc:
        probe._cleanup_failed_output(output)
    assert exc.value.code == "DIAGNOSTIC_CLEANUP_FAILED"
    assert str(output) in exc.value.detail
    assert "wgc_target.png" in exc.value.detail
    assert crop.exists()


def test_capture_protection_is_revalidated_before_each_capture(monkeypatch):
    target = _target()
    _install_capture_identity_recheck(monkeypatch, target)
    from osia import desktop_scene
    from osia.desktop_surface import DESKTOP_SURFACE_REGISTRY

    native = SimpleNamespace(
        native_window_id=target.capture_hwnd,
        pid=target.pid,
        process_started_at=target.process_started_at,
        class_name=target.window_class,
    )
    monkeypatch.setattr(
        DESKTOP_SURFACE_REGISTRY,
        "native_identity",
        lambda _ref: native,
    )
    monkeypatch.setattr(
        desktop_scene,
        "_window_bounds",
        lambda _hwnd: SimpleNamespace(
            left=target.canonical_bounds.left,
            top=target.canonical_bounds.top,
            right=target.canonical_bounds.right,
            bottom=target.canonical_bounds.bottom,
        ),
    )
    monkeypatch.setattr(desktop_scene, "_window_is_minimized", lambda _hwnd: False)
    monkeypatch.setattr(desktop_scene, "_window_is_cloaked", lambda _hwnd: False)
    monkeypatch.setattr(
        desktop_scene,
        "_window_capture_protection_reason",
        lambda _hwnd: "window_excluded_from_capture",
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._assert_target_identity(target)
    assert exc.value.code == "CAPTURE_PROTECTED"


def test_sensitive_field_policy_is_revalidated_during_capture(monkeypatch):
    target = _target()
    _install_capture_identity_recheck(monkeypatch, target)
    from osia import desktop_scene
    from osia.desktop_surface import DESKTOP_SURFACE_REGISTRY

    native = SimpleNamespace(
        native_window_id=target.capture_hwnd,
        pid=target.pid,
        process_started_at=target.process_started_at,
        class_name=target.window_class,
    )
    monkeypatch.setattr(
        DESKTOP_SURFACE_REGISTRY,
        "native_identity",
        lambda _ref: native,
    )
    monkeypatch.setattr(
        desktop_scene,
        "_window_bounds",
        lambda _hwnd: SimpleNamespace(
            left=target.canonical_bounds.left,
            top=target.canonical_bounds.top,
            right=target.canonical_bounds.right,
            bottom=target.canonical_bounds.bottom,
        ),
    )
    monkeypatch.setattr(desktop_scene, "_window_is_minimized", lambda _hwnd: False)
    monkeypatch.setattr(desktop_scene, "_window_is_cloaked", lambda _hwnd: False)
    monkeypatch.setattr(
        desktop_scene,
        "_window_capture_protection_reason",
        lambda _hwnd: "",
    )
    monkeypatch.setattr(probe, "_window_sensitive_field_state", lambda _hwnd: True)
    with pytest.raises(probe.CaptureABError) as exc:
        probe._assert_target_identity(target)
    assert exc.value.code == "CAPTURE_ACCESS_DENIED"


def test_post_resolution_recycled_hwnd_fails_before_capture(monkeypatch):
    target = _target()
    _install_capture_identity_recheck(monkeypatch, target)
    from osia import desktop_scene
    from osia.desktop_surface import DESKTOP_SURFACE_REGISTRY
    from osia.tools import desktop_control

    native = SimpleNamespace(
        native_window_id=target.capture_hwnd,
        pid=target.pid,
        process_started_at=target.process_started_at,
        class_name=target.window_class,
    )
    monkeypatch.setattr(
        DESKTOP_SURFACE_REGISTRY,
        "native_identity",
        lambda _ref: native,
    )
    monkeypatch.setattr(
        desktop_scene,
        "_window_bounds",
        lambda _hwnd: SimpleNamespace(
            left=target.canonical_bounds.left,
            top=target.canonical_bounds.top,
            right=target.canonical_bounds.right,
            bottom=target.canonical_bounds.bottom,
        ),
    )
    monkeypatch.setattr(desktop_scene, "_window_is_minimized", lambda _hwnd: False)
    monkeypatch.setattr(desktop_scene, "_window_is_cloaked", lambda _hwnd: False)
    monkeypatch.setattr(
        desktop_scene,
        "_window_capture_protection_reason",
        lambda _hwnd: "",
    )
    gui, _process = desktop_control._load_win32()
    recycled_process = SimpleNamespace(
        GetWindowThreadProcessId=lambda _hwnd: (
            target.window_thread_id + 1,
            target.pid + 100,
        )
    )
    monkeypatch.setattr(
        desktop_control,
        "_load_win32",
        lambda: (gui, recycled_process),
    )
    monkeypatch.setattr(
        desktop_scene,
        "_process_details",
        lambda _pid: ("replacement", target.process_started_at + 10.0),
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._assert_target_identity(target)
    assert exc.value.code == "TARGET_CHANGED_DURING_PROBE"


def test_post_resolution_hidden_window_fails_before_capture(monkeypatch):
    target = _target()
    _install_capture_identity_recheck(monkeypatch, target)
    from osia import desktop_scene
    from osia.desktop_surface import DESKTOP_SURFACE_REGISTRY
    from osia.tools import desktop_control

    native = SimpleNamespace(
        native_window_id=target.capture_hwnd,
        pid=target.pid,
        process_started_at=target.process_started_at,
        class_name=target.window_class,
    )
    monkeypatch.setattr(
        DESKTOP_SURFACE_REGISTRY,
        "native_identity",
        lambda _ref: native,
    )
    monkeypatch.setattr(
        desktop_scene,
        "_window_bounds",
        lambda _hwnd: SimpleNamespace(
            left=target.canonical_bounds.left,
            top=target.canonical_bounds.top,
            right=target.canonical_bounds.right,
            bottom=target.canonical_bounds.bottom,
        ),
    )
    monkeypatch.setattr(desktop_scene, "_window_is_minimized", lambda _hwnd: False)
    monkeypatch.setattr(desktop_scene, "_window_is_cloaked", lambda _hwnd: False)
    monkeypatch.setattr(
        desktop_scene,
        "_window_capture_protection_reason",
        lambda _hwnd: "",
    )
    gui, win32process = desktop_control._load_win32()

    class HiddenGui:
        IsWindow = gui.IsWindow
        GetClassName = gui.GetClassName
        GetWindowText = gui.GetWindowText

        @staticmethod
        def IsWindowVisible(_hwnd):
            return False

    monkeypatch.setattr(
        desktop_control,
        "_load_win32",
        lambda: (HiddenGui, win32process),
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._assert_target_identity(target)
    assert exc.value.code == "TARGET_CHANGED_DURING_PROBE"


def test_post_resolution_same_native_structure_replacement_fails(monkeypatch):
    target = _target()
    _install_capture_identity_recheck(monkeypatch, target)
    from osia import desktop_scene
    from osia.desktop_surface import DESKTOP_SURFACE_REGISTRY

    native = SimpleNamespace(
        native_window_id=target.capture_hwnd,
        pid=target.pid,
        process_started_at=target.process_started_at,
        class_name=target.window_class,
    )
    monkeypatch.setattr(
        DESKTOP_SURFACE_REGISTRY,
        "native_identity",
        lambda _ref: native,
    )
    monkeypatch.setattr(
        DESKTOP_SURFACE_REGISTRY,
        "resolve",
        lambda _ref: SimpleNamespace(status="stale"),
    )
    monkeypatch.setattr(
        desktop_scene,
        "_window_bounds",
        lambda _hwnd: SimpleNamespace(
            left=target.canonical_bounds.left,
            top=target.canonical_bounds.top,
            right=target.canonical_bounds.right,
            bottom=target.canonical_bounds.bottom,
        ),
    )
    monkeypatch.setattr(desktop_scene, "_window_is_minimized", lambda _hwnd: False)
    monkeypatch.setattr(desktop_scene, "_window_is_cloaked", lambda _hwnd: False)
    monkeypatch.setattr(
        desktop_scene,
        "_window_capture_protection_reason",
        lambda _hwnd: "",
    )
    replacement_scene = SimpleNamespace(
        window_ref=SimpleNamespace(
            ref_id="replacement-surface",
            window_generation=target.window_generation,
        )
    )
    monkeypatch.setattr(
        desktop_scene,
        "_observe_window_scene",
        lambda *_args, **_kwargs: replacement_scene,
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._assert_target_identity(target)
    assert exc.value.code == "TARGET_CHANGED_DURING_PROBE"


def test_sensitive_field_audit_fails_closed_when_node_budget_truncates(monkeypatch):
    if probe.sys.platform != "win32":
        pytest.skip("Windows-only UIA audit")
    from osia.tools import desktop_control

    class Control:
        def __init__(self, password=False):
            self.IsPassword = password
            self.children = []

        def GetChildren(self):
            return self.children

    controls = [Control() for _index in range(321)]
    controls[-1].IsPassword = True
    for current, following in zip(controls, controls[1:]):
        current.children = [following]

    class Initializer:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    auto = SimpleNamespace(
        UIAutomationInitializerInThread=lambda: Initializer(),
        ControlFromHandle=lambda _hwnd: controls[0],
    )
    monkeypatch.setattr(desktop_control, "_load_uiautomation", lambda: auto)
    assert probe._window_sensitive_field_state(101) is None


@pytest.mark.parametrize("failure", ["password", "children"])
def test_sensitive_field_audit_fails_closed_on_uia_read_error(monkeypatch, failure):
    if probe.sys.platform != "win32":
        pytest.skip("Windows-only UIA audit")
    from osia.tools import desktop_control

    class Control:
        @property
        def IsPassword(self):
            if failure == "password":
                raise RuntimeError("fixture password read failure")
            return False

        def GetChildren(self):
            if failure == "children":
                raise RuntimeError("fixture children read failure")
            return []

    class Initializer:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    auto = SimpleNamespace(
        UIAutomationInitializerInThread=lambda: Initializer(),
        ControlFromHandle=lambda _hwnd: Control(),
    )
    monkeypatch.setattr(desktop_control, "_load_uiautomation", lambda: auto)
    assert probe._window_sensitive_field_state(101) is None


def test_occlusion_signature_is_revalidated_during_capture(monkeypatch):
    target = _target()
    _install_capture_identity_recheck(monkeypatch, target)
    from osia import desktop_scene
    from osia.desktop_surface import DESKTOP_SURFACE_REGISTRY

    native = SimpleNamespace(
        native_window_id=target.capture_hwnd,
        pid=target.pid,
        process_started_at=target.process_started_at,
        class_name=target.window_class,
    )
    monkeypatch.setattr(
        DESKTOP_SURFACE_REGISTRY,
        "native_identity",
        lambda _ref: native,
    )
    monkeypatch.setattr(
        desktop_scene,
        "_window_bounds",
        lambda _hwnd: SimpleNamespace(
            left=target.canonical_bounds.left,
            top=target.canonical_bounds.top,
            right=target.canonical_bounds.right,
            bottom=target.canonical_bounds.bottom,
        ),
    )
    monkeypatch.setattr(desktop_scene, "_window_is_minimized", lambda _hwnd: False)
    monkeypatch.setattr(desktop_scene, "_window_is_cloaked", lambda _hwnd: False)
    monkeypatch.setattr(
        desktop_scene,
        "_window_capture_protection_reason",
        lambda _hwnd: "",
    )
    monkeypatch.setattr(probe, "_window_sensitive_field_state", lambda _hwnd: False)
    monkeypatch.setattr(
        probe,
        "_window_occlusion_audit",
        lambda *_args: (
            ({
                "hwnd": "999",
                "pid": 77,
                "intersection_bounds": [10, 10, 20, 20],
                "intersection_area": 100,
            },),
            (),
        ),
    )
    with pytest.raises(probe.CaptureABError) as exc:
        probe._assert_target_identity(target)
    assert exc.value.code == "OCCLUSION_CHANGED_DURING_PROBE"


def test_occlusion_audit_unavailable_fails_closed(monkeypatch):
    if probe.sys.platform != "win32":
        pytest.skip("Windows-only audit")
    from osia.tools import desktop_control

    monkeypatch.setattr(desktop_control, "_load_win32", lambda: None)
    with pytest.raises(probe.CaptureABError) as exc:
        probe._window_occlusion_audit(
            101, 42, probe.PhysicalRect(0, 0, 100, 100)
        )
    assert exc.value.code == "OCCLUSION_AUDIT_UNAVAILABLE"


def test_probe_source_has_no_model_transport_image_artifact_or_app_mutation():
    source = inspect.getsource(probe)
    assert "osia.image_inputs" not in source
    assert "ImageArtifact" not in source
    assert "chatgpt_account" not in source
    assert "effective_model_image_route" not in source
    assert "SetForegroundWindow" not in source
    assert "ShowWindow" not in source
    assert "mouse_event" not in source
    assert "SendInput" not in source
    assert "pyautogui" not in source
    assert "DxgiDuplicationSession" in source
    assert "NativeDxgiDuplication" in source
    assert "IDXGIOutputDuplication.AcquireNextFrame" in source


def test_run_probe_calls_only_injected_resolution_and_capture(tmp_path):
    target = _target(bounds=probe.PhysicalRect(0, 0, 2, 2))
    calls = []

    def resolver(name):
        calls.append(("resolve", name))
        return target

    def capture(item):
        calls.append(("capture", item.binding_id))
        return _pair_result(item)

    probe.run_probe(
        target.requested_target,
        output_root=tmp_path,
        resolver=resolver,
        pair_capture=capture,
        on_target_resolved=lambda item: calls.append(
            ("target_resolved", item.binding_id)
        ),
    )
    assert calls == [
        ("resolve", "Fixture App"),
        ("target_resolved", target.binding_id),
        ("capture", target.binding_id),
    ]


def test_production_wgc_geometry_choice_reports_client_vs_window_without_resize():
    target = _target(bounds=probe.PhysicalRect(0, 0, 420, 340))
    object.__setattr__(target, "client_bounds", probe.PhysicalRect(10, 30, 410, 330))
    chosen, extent, evidence = probe._infer_production_wgc_bounds(target, (400, 300))
    assert chosen == target.client_bounds
    assert extent == "client_content"
    assert evidence["selection_rule"].startswith("production_auto_geometry")


def test_report_visibility_is_invalid_when_foreign_window_overlaps():
    target = _target()
    object.__setattr__(
        target,
        "foreign_occluders",
        ({"hwnd": "999", "intersection_area": 100},),
    )
    payload = target.safe_dict()
    assert payload["visibility_audit"]["valid_for_visible_pixel_fidelity"] is False
    assert "foreign_window_occlusion_detected" in payload["visibility_audit"]["invalid_reasons"]


def test_report_visibility_is_invalid_when_same_process_overlay_exists():
    target = _target()
    object.__setattr__(
        target,
        "same_target_overlays",
        ({"hwnd": "998", "intersection_area": 100},),
    )
    payload = target.safe_dict()
    assert payload["visibility_audit"]["valid_for_visible_pixel_fidelity"] is False
    assert "same_process_secondary_window_detected" in payload["visibility_audit"]["invalid_reasons"]
