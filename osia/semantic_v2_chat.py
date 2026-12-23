"""Private local-desktop V2 cut-in. No network/config payload enables this path."""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import threading
import time

from osia.config import CONFIG_DIR
from osia.turn_terminality import TurnTerminalityController, TerminalityDecision, live_process_identity, _now

RUNTIME = "semantic_execution_loop_v2"
_LOCAL_TURNS = {}
_LOCK = threading.RLock()


@dataclass
class LocalV2Admission:
    binding: dict
    objective: str
    owner_pid: int
    owner_identity: str
    application_selector: str = ""
    hwnd: int | None = None
    storage_root: Path | None = None
    claimed: bool = False


def _diagnostic_path(turn_id, root=None):
    directory = Path(root) if root is not None else Path(CONFIG_DIR) / "semantic_v2_diagnostics"
    return directory / (hashlib.sha256(str(turn_id).encode()).hexdigest() + ".json")


def _save_diagnostic(admission, payload):
    path = _diagnostic_path(admission.binding["turn_id"], admission.storage_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def admit_local_desktop_text(turn_meta, objective):
    """Called only by the real local Qt text-send handler after persistence."""
    if os.environ.get("OSIA_PRIVATE_SEMANTIC_V2_TEST") != "1":
        return False
    alive, identity = live_process_identity(os.getpid())
    if (not alive or turn_meta.get("_execution_owner") != "desktop"
        or turn_meta.get("_execution_owner_pid") != os.getpid()
        or turn_meta.get("_execution_owner_process_identity") != identity):
        return False
    _admit(turn_meta, objective, application_selector=os.environ.get("OSIA_PRIVATE_SEMANTIC_V2_APPLICATION", ""))
    return True


def _admit(binding, objective, *, application_selector="", hwnd=None, storage_root=None):
    """Host-only internal session override used by the native acceptance probe."""
    keys = ("conversation_id", "request_id", "turn_id", "run_id", "provider_id", "model_id", "effective_reasoning")
    exact = {key: str(binding.get(key) or "") for key in keys}
    if not all(exact.values()) or not isinstance(objective, str) or not objective:
        raise ValueError("local_v2_binding_incomplete")
    alive, identity = live_process_identity(os.getpid())
    if not alive:
        raise ValueError("local_v2_owner_unproven")
    admission = LocalV2Admission(exact, objective, os.getpid(), identity, application_selector, hwnd,
                                 Path(storage_root) if storage_root else None)
    with _LOCK:
        if exact["turn_id"] in _LOCAL_TURNS:
            raise ValueError("local_v2_turn_already_admitted")
        _LOCAL_TURNS[exact["turn_id"]] = admission
    _save_diagnostic(admission, {"execution_runtime": RUNTIME, "binding": exact, "status": "admitted",
                                 "owner_pid": admission.owner_pid, "owner_identity": identity,
                                 "v1_fallback_count": 0, "v3_usage": 0})
    return admission


def known_v2_turn(turn_id):
    with _LOCK:
        if turn_id in _LOCAL_TURNS:
            return True
    return _diagnostic_path(turn_id).is_file()


def recover_interrupted_v2_final(turn_id, objective, binding):
    """A lost local admission is a V2 failure, never a V1 recovery plan."""
    if not known_v2_turn(turn_id):
        return None
    controller = V2TerminalProjection(turn_id=turn_id, objective=objective,
                                      required_postconditions=("semantic_v2_goals_grounded",), execution_required=True)
    controller.set_execution_binding(binding)
    controller.failure = "v2_runtime_interrupted_requires_local_reauthorization"
    controller.reserve_final("blocked_verified", reason_code=controller.failure,
                             final_text="The V2 test turn was interrupted. No action was replayed.")
    return controller


def select_local_runtime(agent, turn_id, objective, conversation_id):
    """None means ordinary V1; a known V2 turn can never fall back to V1."""
    with _LOCK:
        admission = _LOCAL_TURNS.get(turn_id)
        if admission is None:
            if known_v2_turn(turn_id):
                raise RuntimeError("V2 turn requires local reauthorization; V1 fallback forbidden")
            return None
        if admission.claimed:
            raise RuntimeError("V2 turn already claimed; V1 fallback forbidden")
        alive, identity = live_process_identity(os.getpid())
        if not alive or admission.owner_pid != os.getpid() or admission.owner_identity != identity:
            raise RuntimeError("V2 local owner changed; V1 fallback forbidden")
        admission.claimed = True
        return admission


class V2TerminalProjection(TurnTerminalityController):
    """Reuse existing durable final/Stop storage; never run its V1 strategies."""
    loop = None
    failure = ""

    def prepare_failure_projection(self, boundary):
        with self._lock, self._process_lock():
            self._refresh()
            self._state["execution_runtime"] = RUNTIME
            self._state["v2_failure_boundary"] = boundary
            self._persist()

    def reserve_final(self, state, *, reason_code="", provider_route="default", final_text=""):
        if state not in {"success_verified", "blocked_verified"}:
            return super().reserve_final(state, reason_code=reason_code, provider_route=provider_route, final_text=final_text)
        if state == "success_verified":
            from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2
            if not isinstance(self.loop, SemanticExecutionLoopV2) or self.loop.terminal_state != "success_verified":
                return False
            if not all(self.loop.state.completion_evidence.get(goal.goal_id) for goal in self.loop.contract.goals):
                return False
        elif not self.failure:
            return False
        with self._lock, self._process_lock():
            self._refresh()
            if self._state.get("final_reservation") or (self._state.get("cancellation") or {}).get("requested"):
                return False
            binding = self._state.get("execution_binding") or {}
            if self.loop is not None and any(
                binding.get(key) != self.loop.contract.execution_binding.get(key)
                for key in ("conversation_id", "request_id", "turn_id", "provider_id", "model_id")
            ):
                return False
            self._state["execution_runtime"] = RUNTIME
            self._state["runtime_completion_evidence"] = dict(self.loop.state.completion_evidence) if self.loop else {}
            self._state["terminal_state"] = state
            self._state["terminal_reason"] = str(reason_code)[:160]
            if state == "success_verified":
                self._state["remaining_work"] = []
            # Unknown method effects remain unknown in this projection and in
            # ActionTruth. Goal completion does not rewrite mutation truth.
            self._state["final_reservation"] = {"reservation_id": "v2final_" + os.urandom(16).hex(),
                                                "reserved_at": _now(), "final_text": final_text[:32000]}
            self._persist()
            return True


def run_admitted_v2_turn(agent, admission, *, objective, conversation_id, turn_context=None,
                         on_sentence=None, on_first_token=None, history=None):
    """Shared Chat lifecycle around V2, with production dependencies only."""
    from osia.computer_use_v4 import ComputerUseV4
    from osia.goal_contract_v2_repair import propose_execution_contract_v2
    from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2, observe_native_frame, acknowledged_frame_delivery, bind_selected_application
    from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2
    from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
    from osia.semantic_v2_model import SelectedModelV2
    from osia.tool_attempts import get_tool_attempt_store
    from osia.image_inputs import release_media_owner
    from osia import desktop_scene

    b = admission.binding
    controller = V2TerminalProjection(turn_id=b["turn_id"], objective=admission.objective,
                                      required_postconditions=("semantic_v2_goals_grounded",), execution_required=True)
    controller.set_execution_binding(b)
    generation = agent._activate_execution_generation(b["turn_id"], bind_local=True)
    with agent._terminality_cancel_lock:
        agent._terminality_controller = controller
        agent._terminality_strategy = None
        if b["turn_id"] in agent._queued_terminal_cancellations:
            controller.request_cancellation(effect_possible=agent._queued_terminal_cancellations.pop(b["turn_id"]))
    cancelled = lambda: bool((controller.snapshot().get("cancellation") or {}).get("requested")) or not agent._execution_generation_is_current(turn_id=b["turn_id"], generation=generation)
    diagnostics = {"execution_runtime": RUNTIME, "binding": b, "v1_fallback_count": 0, "v3_usage": 0,
                   "owner_pid": admission.owner_pid, "owner_identity": admission.owner_identity,
                   "accepted_objective": admission.objective,
                   "private_local_admission": {"claimed": admission.claimed,
                       "application_selector": admission.application_selector, "explicit_hwnd": admission.hwnd},
                   "boundaries": []}
    def checkpoint(name, **values):
        diagnostics.update(values)
        diagnostics["boundary"] = name
        diagnostics["boundaries"].append({"boundary": name, "at": time.time()})
        _save_diagnostic(admission, diagnostics)
    computer = provider = model = None
    result = None
    try:
        if (objective != admission.objective or conversation_id != b["conversation_id"]
            or agent.provider != b["provider_id"] or agent.model != b["model_id"]):
            raise RuntimeError("local_v2_request_binding_changed")
        if cancelled():
            raise RuntimeError("turn_cancelled")
        if agent.provider != "chatgpt_account":
            raise RuntimeError("selected_provider_v2_transport_unavailable")
        from osia.agent import _SCHEDULED_EXECUTION_CONTEXT
        if _SCHEDULED_EXECUTION_CONTEXT.get() is not None:
            raise RuntimeError("scheduled_v2_cut_in_forbidden")
        if turn_context is not None:
            agent.set_turn_context(turn_context)
        from osia.agent import _sanitize_persisted_history_message, _relevant_image_history, _rehydrate_persisted_image_message
        source_history = history if history is not None else list(agent.messages[1:])
        canonical = []
        for message in _relevant_image_history(list(source_history), objective):
            clean = _sanitize_persisted_history_message(_rehydrate_persisted_image_message(message, conversation_id))
            if clean is not None and not clean.get("_memory_context"):
                canonical.append(clean)
        agent.messages = [{"role": "system", "content": agent._system_prompt_for_current_turn()},
                          *canonical, {"role": "user", "content": objective}]
        provider = agent.client.provider
        agent.client.set_conversation_id(b["conversation_id"])
        if on_first_token is not None:
            on_first_token()
        desktop_scene._ensure_thread_physical_pixels()
        checkpoint("application_selection")
        hwnd = admission.hwnd
        application_binding = None
        if hwnd is None:
            if not admission.application_selector:
                raise RuntimeError("local_test_application_not_configured")
            selection = desktop_scene._select_desktop_target(admission.application_selector)
            checkpoint("application_binding", selection={"status": selection.status,
                "identity_strength": selection.identity_strength, "identity_evidence": selection.identity_evidence,
                "candidate_count": selection.candidate_count,
                "native_application": selection.target_scene.application_id if selection.target_scene else None})
            if desktop_scene._application_identity(selection.requested_application) != desktop_scene._application_identity(admission.application_selector):
                raise RuntimeError("local_test_application_selection_changed")
            application_binding = bind_selected_application(selection)
            hwnd = application_binding.hwnd
            diagnostics["application_binding"] = vars(application_binding)
        store = get_tool_attempt_store()
        holder, boundary = [None], [None]
        computer = ComputerUseV4(b["provider_id"], b["model_id"], b["turn_id"], action_store=store,
            permission_check=lambda a, f: holder[0].permission(a, f) if holder[0] else False,
            external_action_boundary=lambda a, f, i: boundary[0](a, f, i) if boundary[0] else (None, "unbound"))
        checkpoint("initial_observation")
        initial = computer.screenshot(hwnd)
        native = observe_native_frame(initial)
        if application_binding is not None:
            native = application_binding.project(native, initial)
        diagnostics["capture_method"] = initial.capture_method
        checkpoint("contract_generation")
        agent._emit_execution_trace("action", "execution.action.preparing", dedupe_key="v2_planning")
        contract, provenance = propose_execution_contract_v2(provider, root_objective=objective, model=agent.model,
            execution_binding=b, authoritative_context={"required_application": native["application"]},
            shared_turn=True, cancelled=cancelled)
        diagnostics.update(contract_id=contract.fingerprint, contract_generation=provenance["generation"])
        checkpoint("semantic_execution", accepted_contract=contract.to_dict())
        def lifecycle_event(name, ref):
            if name == "method_prepared":
                controller.set_attempt_state(ref, status="accepted")
                agent._emit_execution_trace("action", "execution.action.capability", tool_attempt_id=ref, dedupe_key=ref)
            elif name == "dispatch_claimed":
                controller.record_typed_evidence(outcome="outcome_unknown", attempt_id=ref,
                                                 evidence={"execution_runtime": RUNTIME}, reason_code="v2_method_possible")
            elif name == "method_finished":
                controller.set_attempt_state(ref, status="terminal")
        bridge = SemanticV2PermissionBridge(b, contract, store, cancelled=cancelled, event=lifecycle_event)
        holder[0] = bridge
        caps = frozenset({"computer_click", "computer_type", "computer_keypress", "computer_scroll", "computer_screenshot", "computer_observation", "desktop_inspect"})
        authority = ProductionSemanticAuthorityV2(contract, capabilities=caps, action_store=store,
            cancelled=cancelled, authoritative_context={"required_application": native["application"]}, lifecycle=bridge,
            application_binding=application_binding)
        from osia.semantic_v2_input import SemanticInputDispatcher
        input_dispatcher = SemanticInputDispatcher(computer)
        computer._dispatchers.update({kind: input_dispatcher.dispatch for kind in ("click", "type", "keypress", "scroll")})
        authority.input_delivery = input_dispatcher.delivered
        model = SelectedModelV2(provider, b, production=True, cancelled=cancelled,
            activity=lambda phase: agent._emit_execution_trace("reconciliation" if phase == "verification" else "action",
                "execution.reconciliation.verifying" if phase == "verification" else "execution.action.preparing"))
        def factory(callback):
            boundary[0] = callback
            return computer
        loop = SemanticExecutionLoopV2(contract, authority=authority, computer_factory=factory, selected_model=model,
            consumption_check=lambda reply, frame: bool(acknowledged_frame_delivery(b, reply, frame)), capabilities=caps)
        controller.loop = loop
        result = loop.run(hwnd)
        diagnostics.update(result=result, model_calls=model.calls, rejected_claims=authority.rejected_claims,
                           observations=authority.observation_diagnostics)
        controller.failure = result.get("reason", "v2_blocked")
    except Exception as exc:
        controller.failure = str(getattr(exc, "reason", "") or str(exc))[:160]
        diagnostics.update(error=type(exc).__name__, reason=controller.failure)
        if hasattr(exc, "generation"):
            diagnostics["contract_generation"] = exc.generation
    finally:
        if computer:
            computer.close()
            diagnostics["capture_lifecycle"] = computer.capture_lifecycle_snapshot()
        if provider:
            provider.release_ephemeral_conversation(b["conversation_id"])
            release_media_owner(b["conversation_id"])
        agent._clear_execution_generation_context(b["turn_id"], generation)
    success = bool(result and result.get("terminal_state") == "success_verified" and not cancelled())
    if not success:
        controller.prepare_failure_projection(diagnostics.get("boundary", "runtime_admission"))
    state = "success_verified" if success else "blocked_verified"
    candidate = ("Les objectifs demandés sont vérifiés." if str(agent.lang).startswith("fr") else "The requested goals are verified.") if success else ""
    decision = TerminalityDecision("terminal", terminal_state=state, reason_code=controller.failure or "v2_goals_grounded")
    final = agent._reserve_terminal_final(controller, decision, candidate, on_sentence=on_sentence, provider_route=RUNTIME)
    if not agent._turn_terminal_results.get(b["turn_id"]):
        # Stop may win between the first snapshot and final CAS. Project its
        # existing reservation rather than generating a second answer.
        final = agent._reserve_terminal_final(controller, decision, "", on_sentence=on_sentence, provider_route=RUNTIME)
    if not agent._turn_terminal_results.get(b["turn_id"]):
        diagnostics["reason"] = "v2_terminal_projection_not_reserved"
        _save_diagnostic(admission, diagnostics)
        raise RuntimeError("v2_terminal_projection_not_reserved")
    terminal = agent._turn_terminal_results.get(b["turn_id"], {})
    terminal["execution_runtime"] = RUNTIME
    diagnostics["terminal"] = terminal
    _save_diagnostic(admission, diagnostics)
    return final


def v2_failure_text(snapshot, lang):
    """A missing authority is not proof that all useful methods were exhausted."""
    french = str(lang).startswith("fr")
    if snapshot.get("unknown_effects"):
        return ("Une action a peut-être eu lieu ; son résultat reste à vérifier." if french else
                "An action may have happened; its outcome still needs verification.")
    if snapshot.get("v2_failure_boundary") in {"application_selection", "application_binding", "initial_observation"}:
        return ("Je n’ai pas pu vérifier la fenêtre de l’application demandée. Aucune action n’a été exécutée." if french else
                "I could not verify the requested application's window. No action was executed.")
    return ("L’exécution s’est arrêtée avant que tous les objectifs aient pu être vérifiés." if french else
            "Execution stopped before all requested goals could be verified.")
