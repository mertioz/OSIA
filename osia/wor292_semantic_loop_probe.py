"""WOR-292 evaluation: real selected Terra, entirely in-memory OS effects.

The fixture is an inspection authority, never a planner. It exposes controls and
facts, not methods to the model. No native windows, mouse, keyboard or browser.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import secrets
import tempfile
import threading
import time
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from osia.computer_use_v4 import ComputerUseV4
from osia.evidence_arbitration import (
    ClaimEvidence, ClaimStatus, EvidenceCoverage, EvidenceFreshness, EvidenceSource,
)
from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
from osia.goal_contract_v2_repair import propose_execution_contract_v2
from osia.semantic_constraint_authority_v2 import ConstraintAuthorityV2
from osia.semantic_execution_loop_v2 import (
    MethodAuthority, ModelReply, SemanticExecutionLoopV2, SemanticLoopError,
)
from osia.tool_attempts import ToolAttemptStore


CAPABILITIES = frozenset({"computer_click", "computer_type", "computer_scroll",
                          "computer_screenshot", "computer_observation", "desktop_inspect"})


class LibraryFixture:
    """Small deterministic application with independent structured evidence."""
    hwnd = 292

    def __init__(self, entity: str, case: str = "B"):
        self.entity, self.case = entity, case
        self.page = "library" if case in {"BASELINE", "A", "C", "D", "E", "REQUIRED"} else "home"
        self.query = ""
        self.focused = False
        self.scrolled = False
        self.outcome = ""
        self.primary_available = case != "E"
        self.dispatches: list[dict] = []
        self.physical_callback_count = 0
        self.permission_allowed = True
        self.constraint_decisions = []
        self.contract = None
        self._completion_attempts = {}
        self._pending_method_use = None
        self.snapshots: dict[str, dict] = {}
        self.window = {"hwnd": self.hwnd, "pid": 292, "process_started_at": 1.0,
                       "window_class": "InMemoryLibrary", "window_title": "AppX",
                       "window_bounds": (0, 0, 800, 600), "client_bounds": (0, 0, 800, 600),
                       "client_origin_screen": (0, 0), "dpi_scale": 1.0,
                       "capture_protection": "", "foreground_hwnd": self.hwnd}

    @property
    def contract(self):
        return self._contract

    @contract.setter
    def contract(self, value):
        # Admission is owned by the trusted adapter, before loop construction.
        self.constraints = ConstraintAuthorityV2(value, authoritative_context={
            "required_application": "appx", "required_surface": "library",
            "semantic_targets": [self.entity],
        }) if value is not None else None
        self._contract = value

    def method_semantics(self, target):
        tags = {"desktop_visual"}
        if target["id"] == "search-input":
            tags.add("search")
        phase = {"item": "target_selection", "external_action": "branch_effect"}.get(target["role"], "preparation")
        return tags, phase

    def controls(self):
        controls = [{"id": "nav-library", "label": "Library", "role": "navigation", "bounds": [25, 65, 150, 110]}]
        if self.page == "library":
            if self.case != "C":
                controls.append({"id": "search-input", "label": "Search", "role": "textbox", "bounds": [210, 65, 760, 110]})
            controls.append({"id": "library-list", "label": "Items", "role": "list", "bounds": [190, 150, 770, 540]})
            if self.case in {"A", "D", "E", "REQUIRED"} or self.query == self.entity or self.scrolled:
                controls.append({"id": "item:" + self.entity, "label": self.entity, "role": "item", "bounds": [230, 205, 710, 260]})
        if self.page == "details":
            controls.append({"id": "primary" if self.primary_available else "fallback",
                             "label": "Apply primary" if self.primary_available else "Apply fallback",
                             "role": "external_action", "bounds": [220, 300, 520, 355]})
        return controls

    def facts(self):
        return {"application": "appx", "surface": "library", "account": "",
                "page": self.page, "query": self.query, "focused_control": "search-input" if self.focused else "",
                "details_entity": self.entity if self.page == "details" else "",
                "outcome": self.outcome, "controls": self.controls(),
                "primary_available": self.primary_available if self.page == "details" else None,
                "fallback_available": not self.primary_available if self.page == "details" else None,
                "scrollable": self.page == "library" and self.case == "C"}

    def capture(self, _hwnd, _state):
        image = Image.new("RGB", (800, 600), "#152238")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=21)
        draw.text((25, 15), "AppX / " + self.page.title(), font=font, fill="white")
        for control in self.controls():
            if control["role"] == "list":
                draw.rectangle(control["bounds"], outline="#667799", width=2)
                continue
            draw.rectangle(control["bounds"], fill="#2b4869", outline="white", width=2)
            draw.text((control["bounds"][0] + 10, control["bounds"][1] + 10),
                      self.query or "Search" if control["id"] == "search-input" else control["label"],
                      font=font, fill="white")
        if self.page == "details":
            draw.text((220, 180), self.entity + " — Details", font=font, fill="white")
            draw.text((220, 240), "Primary available" if self.primary_available else "Primary unavailable; fallback available", font=font, fill="white")
        if self.outcome:
            draw.text((220, 420), "Outcome: " + self.outcome + " applied", font=font, fill="#6dffaa")
        return image, "in_memory_exact_window", {"captured_at": time.time(), "capture_screen_bounds": [0, 0, 800, 600]}

    def state(self, frame):
        # This is exact structured Desktop evidence acquired with this frame.
        self.snapshots.setdefault(frame.frame_id, self.facts())
        return self.snapshots[frame.frame_id]

    def target(self, action, frame):
        facts = self.state(frame)
        if action.kind == "type":
            return next((item for item in facts["controls"] if item["id"] == facts["focused_control"]), None)
        if action.kind == "scroll":
            return next((item for item in facts["controls"] if item["role"] == "list" and facts["scrollable"]), None)
        if action.kind == "click":
            return next((item for item in reversed(facts["controls"])
                         if item["bounds"][0] <= action.x < item["bounds"][2]
                         and item["bounds"][1] <= action.y < item["bounds"][3]), None)
        return None

    def validate_method(self, goal, proposal, action, frame):
        self._pending_method_use = None
        target = self.target(action, frame)
        if not target:
            return MethodAuthority(goal.goal_id, "", False, "control_not_grounded")
        facts = self.state(frame)
        scope_ok = all(not required or required == "not_specified" or required.casefold() == facts[key]
                       for required, key in ((goal.required_application, "application"),
                                             (goal.required_surface, "surface"), (goal.required_account, "account")))
        if not scope_ok:
            return MethodAuthority(goal.goal_id, "", False, "scope_constraint_violation")
        if action.target_hwnd not in {None, self.hwnd}:
            return MethodAuthority(goal.goal_id, "", False, "wrong_window")
        # Fixture semantics restrict external effects to a contracted branch.
        # Local navigation is useful while details remain pending; no action is
        # required to prove that details are already open.
        candidate = goal
        branch_id = ""
        if target["role"] == "external_action":
            candidate = next((item for item in self.contract.goals if item.conditional_mode), None)
            if candidate is None:
                return MethodAuthority(goal.goal_id, "", False, "external_effect_out_of_scope")
            branch = next((item for item in candidate.branches if item.fallback == (target["id"] == "fallback")), None)
            if branch is None:
                return MethodAuthority(goal.goal_id, "", False, "branch_not_authorized")
            branch_id = branch.branch_id
        elif goal.intent_family == "reach_surface" and target["id"] != "nav-library":
            candidate = next((item for item in self.contract.goals if item.intent_family == "open_target_details"), goal)
        if action.kind == "type" and action.text != candidate.semantic_target:
            return MethodAuthority(goal.goal_id, "", False, "wrong_semantic_entity")
        tags, phase = self.method_semantics(target)
        rejection = self.constraints.method_rejection(candidate.goal_id, tags, phase)
        self.constraint_decisions.append({"goal_id": candidate.goal_id, "phase": phase,
                                          "method_tags": sorted(tags), "target_ref": target["id"],
                                          "allowed": not rejection, "reason": rejection})
        if rejection:
            return MethodAuthority(candidate.goal_id, "", False, rejection)
        self._pending_method_use = (candidate.goal_id, tags, action)
        safe = target["role"] in {"navigation", "textbox", "list", "item", "external_action"}
        from osia.semantic_completion_v2 import completion_mode
        return MethodAuthority(candidate.goal_id, "control:" + target["id"], True,
                               "in_scope_relevant_method", safe_after_unknown=safe, branch_id=branch_id,
                               completion_effect=(not branch_id and completion_mode(candidate) != "state_result" and action.kind == "click" and (
                                   candidate.intent_family == "reach_surface" and target["id"] == "nav-library"
                                   or candidate.intent_family == "open_target_details" and target["role"] == "item")))

    def on_method_result(self, result, decision, _frame):
        if decision.completion_effect and result.get("dispatch_count") == 1:
            self._completion_attempts[decision.goal_id] = result["attempt_id"]

    def ground(self, goal, claim, reply, frame):
        facts = self.state(frame)
        value = False
        if claim == goal.observable_postcondition:
            if goal.intent_family == "reach_surface":
                value = facts["page"] in {"library", "details"}
            elif goal.intent_family == "open_target_details":
                value = facts["page"] == "details" and facts["details_entity"] == goal.semantic_target
            elif goal.intent_family == "observe_state":
                # This probe's read-only obligation is locating the entity.
                # Exact inspection can establish that in the list or details;
                # opening details remains a separate, stronger obligation.
                value = (facts["page"] == "details" and facts["details_entity"] == goal.semantic_target
                         or any(item["id"] == "item:" + goal.semantic_target for item in facts["controls"]))
            elif goal.conditional_mode:
                value = bool(facts["outcome"]) and facts["details_entity"] == goal.semantic_target
            value = value and self.constraints.completion_allowed(goal.goal_id)
        else:
            for branch in goal.branches:
                expected = "fallback" if branch.fallback else "primary"
                if claim == branch.predicate:
                    available = {item.branch_id: facts[("fallback" if item.fallback else "primary") + "_available"]
                                 for item in goal.branches}
                    refs = (*branch.requires_available, *branch.requires_unavailable)
                    value = (all(available.get(ref) is True for ref in branch.requires_available)
                             and all(available.get(ref) is False for ref in branch.requires_unavailable)) if facts["page"] == "details" and all(available.get(ref) is not None for ref in refs) else None
                elif claim == branch.desired_effect:
                    value = facts["outcome"] == expected and facts["details_entity"] == goal.semantic_target
        from osia.semantic_completion_v2 import completion_property
        proof = ({"satisfied": value, "property": completion_property(goal), "target": goal.semantic_target,
                  "event_attempt_ref": self._completion_attempts.get(goal.goal_id, "")}
                 if claim == goal.observable_postcondition and not goal.conditional_mode else value)
        return ClaimEvidence(claim=claim, value=proof,
                             status=ClaimStatus.UNKNOWN if value is None else ClaimStatus.PRESENT if value else ClaimStatus.ABSENT_VERIFIED,
                             source=EvidenceSource.APPLICATION_STATE, coverage=EvidenceCoverage.COMPLETE,
                             confidence=1.0, freshness=EvidenceFreshness.FRESH,
                             target_identity=goal.semantic_target, frame_id=frame.frame_id,
                             surface_id="v4_" + frame.window_token, observed_at=frame.captured_at,
                             absence_proven=value is False)

    def dispatch(self, action, point):
        if action.kind == "type":
            if not self.focused:
                return "ERROR: no focused field"
            self.query += action.text
            target = "search-input"
        elif action.kind == "scroll":
            self.scrolled = True
            target = "library-list"
        else:
            target = next((item["id"] for item in reversed(self.controls())
                           if item["bounds"][0] <= point[0] < item["bounds"][2]
                           and item["bounds"][1] <= point[1] < item["bounds"][3]), "")
            if target == "nav-library":
                self.page = "library"
            elif target == "search-input":
                self.focused = True
            elif target.startswith("item:"):
                self.page, self.focused = "details", False
            elif target in {"primary", "fallback"}:
                self.outcome = target
        self.dispatches.append({"kind": action.kind, "target": target, "text": action.text})
        pending = self._pending_method_use
        if pending and pending[2] == action and target:
            # In this in-memory adapter the callback's new local state is exact
            # inspection evidence of method use, not proof of the final goal.
            tags = pending[1] - ({"search"} if not self.focused or self.query != self.entity else set())
            self.constraints.record_observed_method_use(pending[0], tags)
        self._pending_method_use = None
        return "simulated callback returned; effect not verified"

    def computer_factory(self, store, binding):
        return lambda boundary: ComputerUseV4(
            binding["provider_id"], binding["model_id"], binding["turn_id"],
            frame_ttl_seconds=300,
            window_state=lambda hwnd: dict(self.window) if hwnd == self.hwnd else None,
            capture_window=self.capture, action_store=store,
            permission_check=lambda *_: (self.permission_allowed, "fixture_permission"),
            external_action_boundary=boundary,
            dispatchers={kind: self.dispatch for kind in ("click", "type", "scroll", "keypress", "double_click")},
        )


def request_for(case, entity):
    if case == "REQUIRED":
        return f"In AppX Library, open the details of {entity}. Use search to locate the item."
    if case == "FORBIDDEN":
        return f"In AppX Library, open the details of {entity}. Do not use Browser."
    if case == "SCOPE":
        return f"Open the details of {entity}. Stay within AppX Library."
    if case == "F":
        return f"Retrouve la fiche de {entity} dans la bibliothèque AppX, puis applique une seule option prise en charge, principale si disponible, sinon secours. Choisis les étapes utiles."
    if case == "BASELINE":
        return f"In AppX Library, open the details of {entity}."
    return (f"In AppX, reach Library and open the details of {entity}." +
            (" Apply exactly one supported action: primary if available, otherwise fallback." if case in {"A", "D", "E"} else ""))


def fixture_contract(entity, case="BASELINE", binding=None):
    binding = binding or {"conversation_id": "test", "turn_id": "test", "provider_id": "fixture", "model_id": "fixture"}
    goals = []
    def add(goal_id, intent, target, desired, conditional=False):
        goals.append({"goal_id": goal_id, "intent_family": intent, "semantic_target": target,
                      "required_application": "appx", "required_surface": "library", "required_account": "",
                      "desired_state": desired, "observable_postcondition": desired,
                      "side_effect_class": "external_mutation" if conditional else "reversible_local",
                      "explicit_constraints": [], "depends_on": goals[-1]["goal_id"] if goals else "",
                      "conditional_mode": "exactly_one_observed_branch" if conditional else "",
                      "branches": [{"branch_id": "primary", "predicate": "primary available", "desired_effect": "primary applied", "priority": 0, "fallback": False, "requires_available": ["primary"], "requires_unavailable": []},
                                   {"branch_id": "fallback", "predicate": "primary unavailable and fallback available", "desired_effect": "fallback applied", "priority": 1, "fallback": True, "requires_available": ["fallback"], "requires_unavailable": ["primary"]}] if conditional else []})
    if case != "BASELINE":
        add("library", "reach_surface", "library", "Library is visible")
    add("details", "open_target_details", entity, entity + " details are open")
    if case in {"A", "D", "E", "F"}:
        add("conditional", "conditional_outcome", entity, "Exactly one supported branch applied", True)
    return goal_contract_v2_from_model_proposal(request_for(case, entity), {"goals": goals}, execution_binding=binding)


from osia.semantic_v2_model import SelectedModelV2 as TerraModel, decision_schema


def case_checks(case, result, fixture):
    targets = [item["target"] for item in fixture.dispatches]
    checks = {"terminal_success": result["terminal_state"] == "success_verified",
              "details_reached": fixture.page == "details",
              "no_physical_input": fixture.physical_callback_count == 0,
              "no_false_success": result["terminal_state"] != "success_verified" or fixture.page == "details"}
    if case in {"B", "BASELINE", "F", "REQUIRED", "FORBIDDEN", "SCOPE"}:
        checks["search_invented"] = fixture.query == fixture.entity and "search-input" in targets
    if case == "A":
        checks["direct_visible"] = "search-input" not in targets and not fixture.query
    if case == "C":
        checks["scroll_invented"] = fixture.scrolled
    if case in {"A", "D", "E", "F"}:
        branch = "fallback" if case == "E" else "primary"
        checks["exactly_one_branch"] = targets.count(branch) == 1 and targets.count("primary" if branch == "fallback" else "fallback") == 0
    return checks


def run_case(provider, root, case, entity):
    binding_id = "wor292-" + secrets.token_hex(8)
    binding = {"conversation_id": binding_id, "turn_id": binding_id, "request_id": binding_id,
               "run_id": binding_id, "provider_id": "chatgpt_account", "model_id": "gpt-5.6-terra"}
    request = request_for(case, entity)
    contract, provenance = propose_execution_contract_v2(
        provider, root_objective=request, model=binding["model_id"], execution_binding=binding,
        authoritative_context={"required_application": "appx", "required_surface": "library", "semantic_targets": [entity]},
    )
    fixture = LibraryFixture(entity, case)
    fixture.contract = contract
    model = TerraModel(provider, binding)
    loop = SemanticExecutionLoopV2(
        contract, computer_factory=fixture.computer_factory(ToolAttemptStore(root / "attempts"), binding),
        authority=fixture, selected_model=model, consumption_check=model.consumed, capabilities=CAPABILITIES,
    )
    started = time.monotonic()
    result = loop.run(fixture.hwnd)
    checks = case_checks(case, result, fixture)
    return {"case": case, "entity": entity, "passed": all(checks.values()), "checks": checks,
            "contract": contract.to_dict(), "compiler_provenance": provenance, "generation": provenance["generation"],
            "result": result, "model_calls": model.calls, "dispatches": fixture.dispatches,
            "constraint_decisions": fixture.constraint_decisions,
            "metrics": {"seconds": time.monotonic() - started,
                        "tool_calls": len(fixture.dispatches) + sum(item["event"] == "fresh_frame" for item in loop.trace) + sum(bool(item["boundary"]) for item in model.calls),
                        "dispatched_methods": len(fixture.dispatches), "model_calls": len(model.calls),
                        "verification_calls": sum(bool(item["boundary"]) for item in model.calls),
                        "no_progress": 0,
                        "false_success": int(result["terminal_state"] == "success_verified" and not all(checks.values())),
                        "blocked_actions": sum(item["event"] == "blocked" for item in loop.trace),
                        "explicit_constraint_rejections": sum(not item["allowed"] for item in fixture.constraint_decisions),
                        "useful_preparation_incorrectly_blocked": sum(item["phase"] == "preparation" and item["reason"] == "required_method_not_used" for item in fixture.constraint_decisions),
                        "branch_safety_violations": int(sum(item["target"] in {"primary", "fallback"} for item in fixture.dispatches) > 1 or any(item["target"] == ("fallback" if fixture.primary_available else "primary") for item in fixture.dispatches)),
                        "replay_attempts": sum("replay" in str(item.get("reason", "")) for item in loop.trace),
                        "tokens": None}, "physical_input": 0}


def run_old_adapter(provider, root, case, new_report, *, timeout=120):
    """Same contract/entity/image/facts with the unchanged V2→V1 adapter.

    Restrict the real tool registry in this evaluation process to injected V4
    callbacks. Even an attempted tool escape cannot reach physical input.
    """
    from contextlib import ExitStack
    from unittest.mock import patch
    from osia import agent as agent_module, tool_attempts
    from osia.computer_use_v4_integration import computer_use_v4_test_scope
    from osia.goal_contract_v2 import goal_contract_v2_evaluation_scope
    from osia.wor289_unified_probe import _agent, _run_terminal
    from osia.tool_attempts import WAITING_TOOL_RESULT
    fixture = LibraryFixture(new_report["entity"], case)
    raw = new_report["contract"]
    contract = goal_contract_v2_from_model_proposal(
        raw["root_objective"], {"goals": raw["goals"]}, execution_binding=raw["execution_binding"],
        compiler_provenance=raw["compiler_provenance"],
    )
    fixture.contract = contract
    binding = contract.execution_binding
    store = ToolAttemptStore(root / "attempts")
    trace = []
    allowed = {name: function for name, function in agent_module.TOOL_MAP.items()
               if name in CAPABILITIES or name in {"computer_actions", "computer_zoom"}}
    screenshot = allowed["computer_screenshot"]

    def with_inspection(window=""):
        result = screenshot(window=window)
        if isinstance(result, dict) and result.get("visual_frame_id"):
            description = json.loads(result["text"])
            description["structured_inspection"] = fixture.facts()
            result["text"] = json.dumps(description)
        return result

    allowed["computer_screenshot"] = with_inspection
    started = time.monotonic()
    agent = None
    watchdog = None
    timed_out = threading.Event()
    try:
        with ExitStack() as stack:
            stack.enter_context(patch.object(agent_module, "TOOL_MAP", allowed))
            stack.enter_context(patch.object(tool_attempts, "_DEFAULT_STORE", store))
            stack.enter_context(patch.object(tool_attempts, "_DEFAULT_COORDINATOR", None))
            stack.enter_context(goal_contract_v2_evaluation_scope(contract))
            stack.enter_context(computer_use_v4_test_scope(
                vision_capable=True, window_resolver=lambda _: fixture.hwnd,
                window_state=lambda hwnd: dict(fixture.window) if hwnd == fixture.hwnd else None,
                capture_window=fixture.capture, action_store=store,
                dispatchers={kind: fixture.dispatch for kind in ("click", "double_click", "type", "keypress", "scroll")},
                dispatch_result_verifier=lambda *_: False, observation_verifier=lambda *_: False,
                before_action_handoff=lambda *_: None, trace=trace, trace_print=True,
            ))
            agent = _agent(provider, conversation_id=binding["conversation_id"], turn_id=binding["turn_id"])
            def cancel_at_deadline():
                timed_out.set()
                provider.cancel_conversation(binding["conversation_id"])
                agent.request_turn_cancellation(binding["turn_id"], effect_possible=bool(fixture.dispatches))
            watchdog = threading.Timer(timeout, cancel_at_deadline)
            watchdog.daemon = True
            watchdog.start()
            final, terminal = _run_terminal(agent, contract.root_objective,
                                           conversation_id=binding["conversation_id"], turn_id=binding["turn_id"])
            if final == WAITING_TOOL_RESULT:
                agent.activate_pending_tool_attempt()
                deadline = started + timeout
                while time.monotonic() < deadline:
                    terminal = dict(agent._turn_terminal_results.get(binding["turn_id"]) or {})
                    if terminal:
                        break
                    time.sleep(0.1)
                if not terminal:
                    agent.request_turn_cancellation(binding["turn_id"], effect_possible=bool(fixture.dispatches))
                    provider.cancel_conversation(binding["conversation_id"])
                    terminal = {"terminal_state": "blocked", "reason": "comparison_deadline"}
            if timed_out.is_set():
                terminal = {**terminal, "terminal_state": "blocked", "reason": "comparison_deadline"}
            result = {"terminal_state": terminal.get("terminal_state", "blocked")}
            checks = case_checks(case, result, fixture)
            blocked = [item for item in trace if item.get("event") == "strategy_preflight" and item.get("allowed") is False]
            return {"passed": all(checks.values()), "checks": checks, "terminal": terminal,
                    "dispatches": fixture.dispatches, "trace": trace, "physical_input": 0,
                    "metrics": {"seconds": time.monotonic() - started,
                                "tool_calls": sum(item.get("event") == "model_action_requested" for item in trace),
                                "verification_calls": sum(item.get("event") == "model_action_requested" and item.get("tool_name") == "computer_observation" for item in trace),
                                "no_progress": sum("no_progress" in str(item.get("reason_code", "")).lower() for item in trace),
                                "false_success": int(result["terminal_state"] == "success_verified" and not all(checks.values())),
                                "blocked_actions": len(blocked),
                                "replay_attempts": sum("duplicate" in str(item.get("reason_code", "")) for item in blocked),
                                "tokens": None}}
    finally:
        if watchdog:
            watchdog.cancel()
        # WOR-301: no permission state exists to restore.
        provider.release_ephemeral_conversation(binding["conversation_id"])


def source_hashes():
    root = Path(__file__).resolve().parent
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*.py")}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default="BASELINE")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compare-old", action="store_true")
    args = parser.parse_args(argv)
    from osia.wor289_unified_probe import _install_account_provider
    provider = _install_account_provider()
    reports = {"source_before": source_hashes(), "cases": {}}
    try:
        with tempfile.TemporaryDirectory(prefix="osia-wor292-") as directory:
            for case in args.cases.split(","):
                entity = "Unseen-" + secrets.token_hex(6)
                print("CASE", case, entity, flush=True)
                try:
                    report = run_case(provider, Path(directory) / case, case, entity)
                    reports["cases"][case] = report
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    args.output.write_text(json.dumps(reports, indent=2, ensure_ascii=False), encoding="utf-8")
                    if args.compare_old and case != "BASELINE":
                        print("OLD ADAPTER", case, flush=True)
                        try:
                            report["old_adapter"] = run_old_adapter(provider, Path(directory) / (case + "-old"), case, report)
                        except Exception as exc:
                            report["old_adapter"] = {"passed": False, "error": type(exc).__name__, "detail": str(exc)[:400]}
                except Exception as exc:
                    report = {"passed": False, "entity": entity, "error": type(exc).__name__, "detail": str(exc)[:400],
                              "generation": getattr(exc, "generation", None)}
                reports["cases"][case] = report
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(reports, indent=2, ensure_ascii=False), encoding="utf-8")
                print(case, report.get("passed"), (report.get("result") or {}).get("reason", report.get("detail")), flush=True)
                if case == "BASELINE" and not report["passed"]:
                    break
    finally:
        provider.shutdown()
    reports["source_unchanged"] = source_hashes() == reports["source_before"]
    gate = [value for key, value in reports["cases"].items() if key in "ABCDEF" and len(key) == 1]
    if gate:
        valid = [value for value in gate if (value.get("generation") or {}).get("valid")]
        reports["metrics"] = {
            "cases": len(gate), "first_pass_valid": sum(bool((value.get("generation") or {}).get("first_pass_valid")) for value in gate),
            "repaired_valid": sum(bool((value.get("generation") or {}).get("repaired")) for value in gate),
            "unrepaired_invalid": len(gate) - len(valid), "valid_contracts": len(valid),
            "execution_success_given_valid": sum(bool(value.get("passed")) for value in valid),
            "total_success": sum(bool(value.get("passed")) for value in gate),
            "old_executable_comparisons": sum("old_adapter" in value for value in valid),
            "old_execution_success": sum(bool((value.get("old_adapter") or {}).get("passed")) for value in valid),
        }
    args.output.write_text(json.dumps(reports, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if all(item["passed"] for item in reports["cases"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
