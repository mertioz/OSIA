"""Application selection must survive native renderer/process decomposition."""
import json
from types import SimpleNamespace

import pytest

from test_wor293_live_gate import binding


@pytest.mark.parametrize("application,host", [("UnseenCanvas", "UnseenCanvas.exe"),
    ("UnseenCanvas", "renderer-helper"), ("UnseenCanvas", "UNSEENCANVAS")])
def test_legacy_v2_selection_reaches_compiler_with_grounded_application(tmp_path, monkeypatch, application, host):
    from osia import agent as agents, computer_use_v4, desktop_scene as ds
    from osia import production_semantic_authority_v2 as production, semantic_v2_chat as gate
    from osia import goal_contract_v2_repair as compiler, turn_terminality, tool_attempts
    from osia.tool_attempts import ToolAttemptStore
    monkeypatch.setattr(gate, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(turn_terminality, "CONFIG_DIR", str(tmp_path))
    store = ToolAttemptStore(tmp_path / "attempts")
    monkeypatch.setattr(tool_attempts, "get_tool_attempt_store", lambda: store)
    b = binding()
    objective = "Open a record in " + application
    admission = gate._admit(b, objective, application_selector=application, storage_root=tmp_path / "diag")
    agent = agents.OSIAAgent(model="llama3", lang="en")
    agent.model, agent.provider = b["model_id"], b["provider_id"]
    agent.client = SimpleNamespace(provider=SimpleNamespace(release_ephemeral_conversation=lambda _: None),
                                   set_conversation_id=lambda _: None)
    agent.configure_execution_trace(**b)
    monkeypatch.setattr(agents._execution_strategy, "build_execution_strategy",
                        lambda *_a, **_k: pytest.fail("V1 fallback"))
    native = SimpleNamespace(pid=701, native_window_id=702, process_started_at=123.0, class_name="Canvas")
    scene = SimpleNamespace(application_id=host, window_ref=SimpleNamespace(ref_id="selected-window"))
    selection = SimpleNamespace(target_scene=scene, target_conflict=False, status="exact_target",
                                requested_application=application, identity_strength=300,
                                identity_evidence="exact_window_title:" + application, candidate_count=1)
    monkeypatch.setattr(ds, "_ensure_thread_physical_pixels", lambda: None)
    monkeypatch.setattr(ds, "_select_desktop_target", lambda selector: selection)
    monkeypatch.setattr(ds.DESKTOP_SURFACE_REGISTRY, "native_identity", lambda _: native)
    lineage = [{"pid": 701, "started_at": 123.0, "executable": "C:/Example/UnseenCanvas/bin/" + host + ".exe"},
               {"pid": 700, "started_at": 122.0, "executable": "C:/Example/UnseenCanvas/" + application + ".exe"}]
    monkeypatch.setattr(production, "_application_process_lineage", lambda *_: lineage, raising=False)
    class ReadOnlyComputer:
        def __init__(self, *_args, **_kwargs):
            pass
        def screenshot(self, hwnd):
            assert hwnd == 702
            return SimpleNamespace(capture_method="injected_read_only", hwnd=702, pid=701,
                process_started_at=123.0, window_class="Canvas", window_token="window-token")
        def close(self):
            pass
        def capture_lifecycle_snapshot(self):
            return {}
    monkeypatch.setattr(computer_use_v4, "ComputerUseV4", ReadOnlyComputer)
    monkeypatch.setattr(production, "observe_native_frame", lambda f: {"application": host,
        "hwnd": f.hwnd, "pid": f.pid, "process_started_at": f.process_started_at,
        "window_generation": f.window_token})
    compiled = []
    def stop_before_model(*_args, **kwargs):
        compiled.append(kwargs)
        raise RuntimeError("read_only_compiler_boundary_reached")
    monkeypatch.setattr(compiler, "propose_execution_contract_v2", stop_before_model)
    # WOR-305 removes canonical Chat's private V2 cut-in. Preserve the legacy
    # application-binding assertions through the retained private runner.
    gate.run_admitted_v2_turn(
        agent, admission, objective=objective,
        conversation_id=b["conversation_id"], history=[],
    )
    diagnostics = json.loads(gate._diagnostic_path(b["turn_id"], admission.storage_root).read_text())
    assert diagnostics.get("reason") == "read_only_compiler_boundary_reached", diagnostics
    assert compiled[0]["authoritative_context"]["required_application"].casefold() == application.casefold()
    assert not list(store.attempts_dir.glob("attempt_*.json"))
    assert diagnostics["v1_fallback_count"] == diagnostics["v3_usage"] == 0


def selection_and_lineage(monkeypatch, *, structured=False):
    from osia import desktop_scene as ds, production_semantic_authority_v2 as production
    native = SimpleNamespace(pid=5, native_window_id=7, process_started_at=9.0, class_name="Canvas")
    monkeypatch.setattr(ds.DESKTOP_SURFACE_REGISTRY, "native_identity", lambda _: native)
    scene = SimpleNamespace(application_id="Canvas" if structured else "render", window_ref=SimpleNamespace(ref_id="ref"))
    selection = SimpleNamespace(target_scene=scene, target_conflict=False, status="exact_target",
        requested_application="Canvas", identity_strength=400 if structured else 300, candidate_count=1)
    lineage = [{"pid": 5, "started_at": 9.0, "executable": "C:/Apps/Canvas/bin/render.exe"},
               {"pid": 4, "started_at": 8.0, "executable": "C:/Apps/Canvas/Canvas.exe"}]
    monkeypatch.setattr(production, "_application_process_lineage", lambda *_: lineage)
    return selection, lineage


@pytest.mark.parametrize("mutation", ["unrelated_parent", "no_lineage", "ambiguous", "wrong_selector", "title_only"])
def test_application_binding_rejects_unproven_scope(tmp_path, monkeypatch, mutation):
    from osia.production_semantic_authority_v2 import bind_selected_application
    from osia.semantic_execution_loop_v2 import SemanticLoopError
    selection, lineage = selection_and_lineage(monkeypatch)
    if mutation == "unrelated_parent":
        lineage[0]["executable"] = "C:/OtherApplication/render.exe"
    elif mutation == "no_lineage":
        lineage.clear()
    elif mutation == "ambiguous":
        selection.candidate_count = 2
    elif mutation == "wrong_selector":
        selection.requested_application = "Foreign"
    else:
        lineage.pop()
    with pytest.raises(SemanticLoopError):
        bind_selected_application(selection)


@pytest.mark.parametrize("changed", ["hwnd", "pid", "process_started_at", "window_class", "application", "ancestor"])
def test_application_witness_is_pinned_and_revalidated(monkeypatch, changed):
    from osia.production_semantic_authority_v2 import bind_selected_application
    from osia.semantic_execution_loop_v2 import SemanticLoopError
    selection, lineage = selection_and_lineage(monkeypatch)
    binding = bind_selected_application(selection)
    frame = SimpleNamespace(hwnd=7, pid=5, process_started_at=9.0, window_class="Canvas", window_token="token")
    native = {"application": "render", "hwnd": 7, "pid": 5, "process_started_at": 9.0, "window_generation": "token"}
    assert binding.project(native, frame)["application"] == "Canvas"
    assert binding.project(native, frame)["native_application"] == "render"
    if changed == "ancestor":
        lineage[1]["started_at"] = 10.0
    elif changed == "application":
        native["application"] = "foreign"
    else:
        setattr(frame, changed, "changed")
    with pytest.raises(SemanticLoopError, match="selected_application_window_binding_changed"):
        binding.project(native, frame)


def test_structured_content_application_does_not_require_named_host_executable(monkeypatch):
    from osia.production_semantic_authority_v2 import bind_selected_application
    selection, lineage = selection_and_lineage(monkeypatch, structured=True)
    lineage.pop()
    assert bind_selected_application(selection).process_witness[0] == 5


@pytest.mark.parametrize("root", ["C:/Applications/Canvas", "/opt/canvas", "/Applications/Canvas.app/Contents"])
def test_renderer_binding_parses_cross_platform_installation_paths(monkeypatch, root):
    from osia.production_semantic_authority_v2 import bind_selected_application
    selection, lineage = selection_and_lineage(monkeypatch)
    lineage[0]["executable"] = root + "/bin/render"
    lineage[1]["executable"] = root + "/Canvas"
    assert bind_selected_application(selection).application == "Canvas"


def test_inaccessible_ancestor_does_not_discard_proven_own_process(monkeypatch):
    import psutil
    from osia.production_semantic_authority_v2 import _application_process_lineage
    class Process:
        def __init__(self, pid):
            self.pid = pid
        def create_time(self):
            return float(self.pid)
        def exe(self):
            if self.pid == 4:
                raise psutil.AccessDenied(self.pid)
            return "C:/App/Canvas.exe"
        def parent(self):
            return Process(4)
    monkeypatch.setattr(psutil, "Process", Process)
    assert _application_process_lineage(5, 5.0) == [{"pid": 5, "started_at": 5.0, "executable": "C:/App/Canvas.exe"}]


def test_v2_final_does_not_claim_method_exhaustion_before_observation():
    from osia.agent import OSIAAgent
    for lang in ("en", "fr"):
        agent = OSIAAgent(model="llama3", lang=lang)
        snapshot = {"execution_runtime": "semantic_execution_loop_v2", "v2_failure_boundary": "application_binding"}
        text = agent._terminal_final_text("blocked_verified", "", snapshot=snapshot)
        assert "No valid way" not in text and "Aucun moyen valide" not in text
        assert ("No action was executed" in text) if lang == "en" else ("Aucune action" in text)
        snapshot["unknown_effects"] = {"one": {}}
        text = agent._terminal_final_text("blocked_verified", "", snapshot=snapshot)
        assert "No action was executed" not in text and "Aucune action" not in text


def test_lost_application_witness_after_permission_stops_before_dispatch(tmp_path, monkeypatch):
    from test_wor293_production_authority import install_authority
    from osia import production_semantic_authority_v2 as production
    from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
    world, loop, authority, store, _ = install_authority(tmp_path / "attempts", True)
    lineage = [{"pid": 294, "started_at": 1.0, "executable": "C:/Apps/generic.exe"}]
    monkeypatch.setattr(production, "_application_process_lineage", lambda *_: lineage)
    authority.application_binding = production.SelectedApplicationBinding(
        "generic", "generic", 294, 294, 1.0, "Generic", (294, 1.0, "C:/Apps/generic.exe"))
    events = []
    def event(name, ref):
        events.append(name)
        if name == "permission_allowed":
            lineage[0]["started_at"] = 2.0
    bridge = SemanticV2PermissionBridge(loop.contract.execution_binding, loop.contract, store,
                                        cancelled=lambda: False, event=event)
    authority.lifecycle = bridge
    bridge.ready_check = authority.verify_dispatch_target
    loop.computer._permission_check = bridge.permission
    result = loop.run(294)
    assert result["terminal_state"] == "blocked" and world.count == 0
    assert events == ["method_prepared", "permission_allowed", "method_finished"]
    attempts = [store.get_attempt(path.stem) for path in store.attempts_dir.glob("attempt_*.json")]
    assert len(attempts) == 1
    assert not attempts[0]["action_truth"].get("dispatch_started_at")
