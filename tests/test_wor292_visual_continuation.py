"""Generic 4x12 semantic matrix. Injected read/input sources, no PC input.

The model here is a deterministic test stand-in; real Terra/native acceptance
and holdouts are separate gates, never inferred from this suite.
"""
from dataclasses import replace
from pathlib import Path
import secrets
import time

import pytest
from PIL import Image, ImageDraw, ImageFont

from osia.computer_use_v4 import ComputerUseV4
from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2
from osia.semantic_execution_loop_v2 import ModelReply, SemanticExecutionLoopV2, SemanticLoopError
from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
from osia.tool_attempts import ToolAttemptStore

MODES = ("rich", "partial", "visual", "mixed")
FAMILIES = ("first_setup", "visible", "search", "click_type", "scroll", "new_target", "scene_change",
            "primary", "fallback", "no_effect", "constraints", "safety")


class Canvas:
    def __init__(self, mode, family):
        self.mode, self.family = mode, family
        self.entity = "Record-" + secrets.token_hex(6)
        self.stage = "home" if family in {"first_setup", "new_target", "scene_change", "primary", "fallback"} else "records"
        if family in {"no_effect", "unknown"}:
            self.stage = "details"
        self.query = ""
        self.all_selected = False
        self.focus = ""
        self.scrolled = False
        self.condition = None if family == "unknown" else family not in {"no_effect", "fallback"}
        self.outcome = ""
        self.dispatches = []
        self.ambiguous = False
        self.script = None
        self.wrong_app = False
        self.window = {"hwnd": 402, "pid": 403, "process_started_at": 1.0, "window_class": "GenericCanvas",
            "window_title": "Records", "window_bounds": (0, 0, 700, 460), "client_bounds": (0, 0, 700, 460),
            "client_origin_screen": (0, 0), "dpi_scale": 1.0, "capture_protection": "", "foreground_hwnd": 402}
        token = "visual-test-" + secrets.token_hex(8)
        self.binding = {"conversation_id": token, "request_id": token+"-request", "turn_id": token+"-turn",
                        "run_id": token+"-run", "provider_id": "fixture", "model_id": "selected-model"}

    def elements(self):
        result = {"nav": ([20, 20, 180, 70], "Records", "navigation", "ButtonControl")}
        if self.stage == "records":
            result.update(input=([20, 90, 440, 146], self.query or "Search records", "search", "EditControl"),
                          viewport=([18, 165, 675, 420], "Viewport", "scroll", "PaneControl"))
            if self.family not in {"search", "click_type", "required", "scroll", "forbidden"} or self.query == self.entity or self.scrolled:
                result["result"] = ([45, 210, 380, 267], self.entity, "content", "ButtonControl")
        if self.stage == "details":
            if self.condition is not None:
                chosen = "primary" if self.condition else "fallback"
                result[chosen] = ([80, 235, 340, 295], "Apply primary" if self.condition else "Apply fallback", "branch_effect", "ButtonControl")
        return result

    def native_available(self, name):
        if self.mode == "rich":
            return True
        if self.mode == "partial":
            return name in {"result", "primary", "fallback"}
        if self.mode == "mixed":
            return name in {"nav", "primary", "fallback"} or name == "result" and self.family not in {"primary", "scene_change"}
        return False

    def capture(self, *_):
        image = Image.new("RGB", (700, 460), "#172838")
        draw = ImageDraw.Draw(image)
        for name, (bounds, label, role, native) in self.elements().items():
            draw.rectangle(bounds, fill="#29475e" if name != "viewport" else "#1c3041", outline="#b4d1e6", width=2)
            draw.text((bounds[0]+10, bounds[1]+12), label, fill="white", font=ImageFont.load_default(size=18))
        draw.text((215, 32), "Workspace" if self.stage == "home" else "Records / " + self.stage,
                  fill="white", font=ImageFont.load_default(size=18))
        if self.stage == "records":
            draw.rectangle((651, 179, 664, 406), outline="#b4d1e6", width=2)
            top = 330 if self.scrolled else 185
            draw.rectangle((654, top, 661, top+50), fill="#9dc4e0")
        if self.stage == "details":
            draw.text((35, 130), "Details for " + self.entity, fill="white", font=ImageFont.load_default(size=18))
            draw.text((35, 340), self.outcome or "No operation applied", fill="white", font=ImageFont.load_default(size=18))
        return image, "injected_canvas", {"captured_at": time.time(), "capture_screen_bounds": [0, 0, 700, 460]}

    def native(self, frame):
        controls = [{"ref": name, "identity": "native_control_"+name, "runtime_id": (402, i),
            "label": label, "enabled": True, "focused": self.focus == name,
            "selected": self.stage != "home" if name == "nav" else self.outcome == name+" applied", "bounds": bounds,
            "native_role": native, "scrollable": name == "viewport"}
            for i, (name, (bounds, label, role, native)) in enumerate(self.elements().items()) if self.native_available(name)]
        if self.mode == "partial":
            controls.append({"ref": "toolbar-pane", "identity": "native_control_toolbar", "runtime_id": (402, 999),
                "label": "Toolbar", "enabled": True, "focused": False, "bounds": [0, 0, 700, 80], "native_role": "PaneControl"})
        return {"application": "wrong" if self.wrong_app else "generic", "hwnd": frame.hwnd, "pid": frame.pid,
            "window_generation": frame.window_token, "window_title": frame.window_title, "process_started_at": frame.process_started_at,
            "foreground": True, "coverage": "complete" if self.mode == "rich" else "partial", "controls": controls}

    def hit(self, control, action, frame):
        if action.kind in {"type", "keypress"}:
            return control["ref"] == self.focus
        if action.x is None or action.y is None:
            return False
        l, t, r, b = control["bounds"]
        return l <= action.x < r and t <= action.y < b and control["native_role"] != "PaneControl"

    def dispatch(self, action, point):
        chosen = None
        for name, (bounds, *_rest) in self.elements().items():
            if action.x is not None and bounds[0] <= action.x < bounds[2] and bounds[1] <= action.y < bounds[3]:
                chosen = name
        self.dispatches.append({"kind": action.kind, "target": chosen, "text": action.text})
        if action.kind == "type":
            if self.focus != "input":
                return "ERROR: wrong input target"
            self.query = action.text if self.all_selected else self.query + action.text
            self.all_selected = False
        elif action.kind == "keypress":
            if self.focus != "input":
                return "ERROR: wrong input target"
            if action.key == "select_all":
                self.all_selected = True
        elif action.kind == "scroll":
            self.scrolled = True
        elif chosen == "nav":
            self.stage = "records"
        elif chosen == "input":
            self.focus = "input"
            self.all_selected = False
        elif chosen == "result":
            self.stage = "details"
        elif chosen in {"primary", "fallback"}:
            self.outcome = chosen + " applied"
        else:
            return "ERROR: no exact canvas target"
        return "ERROR: ambiguous return after possible input" if self.ambiguous else "applied"

    def contract(self):
        conditional = self.family in {"primary", "fallback", "no_effect", "unknown"}
        if conditional:
            from test_wor294_conditional_no_effect import proposal
            raw = proposal(self.entity, no_effect=self.family in {"no_effect", "unknown"})
        else:
            scope = "Records collection" if self.family == "qualified_scope" else "records"
            objective = f"Open the details of {self.entity} in {scope}."
            constraints = []
            if self.family in {"required", "forbidden"}:
                excerpt = "use search" if self.family == "required" else "without search"
                objective += " " + excerpt
                constraints = [{"kind": "METHOD_REQUIRED" if self.family == "required" else "METHOD_FORBIDDEN",
                    "value": excerpt, "source": "user_objective", "operator": "method", "operand": "search", "scope_goal_id": "details"}]
            raw = {"root_objective": objective, "goals": [{"goal_id": "details", "intent_family": "open_target_details",
                "semantic_target": self.entity, "required_application": "generic", "required_surface": scope, "required_account": "",
                "desired_state": "details open", "observable_postcondition": "details open", "side_effect_class": "reversible_local",
                "depends_on": "", "explicit_constraints": constraints, "conditional_mode": "", "branches": []}]}
        return goal_contract_v2_from_model_proposal(raw["root_objective"], raw, execution_binding=self.binding)

    def model(self, packet, frame):
        goal = packet["active_goal"]
        done = self.stage == "details" and (not goal["conditional_mode"] or self.outcome or self.family == "no_effect")
        selected = None
        actions = []
        if not packet["boundary"] and not done and self.family != "unknown":
            if self.script:
                selected, kinds = self.script.pop(0)
            elif self.stage == "home":
                selected, kinds = "nav", ["click"]
            elif self.stage == "records" and self.family in {"search", "click_type", "required"} and self.query != self.entity:
                selected, kinds = "input", ["click", "keypress", "type"] if self.query or self.family == "required" else ["click", "type"]
            elif self.stage == "records" and self.family in {"scroll", "forbidden"} and not self.scrolled:
                selected, kinds = "viewport", ["scroll"]
            elif self.stage == "records":
                selected, kinds = "result", ["click"]
            else:
                selected, kinds = "primary" if self.condition else "fallback", ["click"]
            bounds, _label, role, _native = self.elements()[selected]
            x, y = (bounds[0]+bounds[2])/2, (bounds[1]+bounds[3])/2
            target_ref = selected if self.native_available(selected) else "visual"
            actions = [{"kind": kind, "x": x, "y": y, "text": self.entity if kind == "type" else "",
                        "key": ("enter" if i == len(kinds)-1 else "select_all") if kind == "keypress" else "",
                        "direction": "down", "amount": 3, "target_ref": target_ref} for i, kind in enumerate(kinds)]
        payload = {"kind": "computer_observation" if packet["boundary"] else "method" if actions else "goal_done",
            "goal_id": goal["goal_id"], "status": "satisfied" if done else "inconclusive" if self.family == "unknown" else "not_satisfied",
            "observed_state": "Canvas " + self.stage, "actions": actions, "claims": []}
        for context in packet["state"]["claim_contexts"]:
            purpose = context["purpose"]
            value = None
            if purpose == "target_role":
                if selected is None or context["target_ref"] != target_ref:
                    continue
                value = {"role": role, "relevant": True, "goal_id": goal["goal_id"],
                    "branch_id": "apply" if selected == "primary" else "otherwise" if selected == "fallback" else "",
                    "destination_surface": "records" if selected == "nav" else "", "x": x, "y": y, "bounds": bounds,
                    "current_state_sufficient": True, "dependency_attempts": []}
            elif purpose == "surface":
                value = ["home"] if self.stage == "home" else ["records", self.stage]
            elif purpose == "surface_scope":
                value = self.stage != "home"
            elif purpose == "goal_completion":
                value = bool(done) if self.family != "unknown" else None
            elif purpose == "method_use":
                value = self.query == self.entity
            elif purpose == "branch_state":
                value = ("apply" if self.condition else "otherwise") if self.stage == "details" and self.condition is not None else "inconclusive"
            elif purpose == "branch_result":
                value = "apply" if self.outcome == "primary applied" else "otherwise" if self.outcome == "fallback applied" else "none_applied"
            elif purpose == "branch_predicate":
                value = (self.condition if context["branch_id"] == "apply" else not self.condition) if self.stage == "details" and self.condition is not None else None
            elif purpose == "branch_outcome":
                value = (self.outcome == "primary applied" if context["branch_id"] == "apply" else
                         self.condition is False and not self.outcome if self.family in {"no_effect", "unknown"} else self.outcome == "fallback applied")
            basis = "uia" if self.outcome and self.mode in {"mixed", "rich"} and purpose in {"goal_completion", "branch_outcome"} and value is True else "visual"
            payload["claims"].append({"context_ref": context["context_ref"], "status": "inconclusive" if value is None or value == "inconclusive" else "not_satisfied" if value is False else "satisfied",
                "value": value, "basis": basis, "coverage": "complete", "observed_state": "Controlled current rendered/native state",
                "support": {"frame_id": frame.frame_id, "target_ref": "visual", "bbox": [0, 0, frame.image_width, frame.image_height]}})
            if context.get("expected_property"):
                payload["claims"][-1].update(observed_property=context["expected_property"], observed_target=self.entity,
                    observed_value=self.query if purpose == "method_use" else "",
                    event_attempt_ref=context["attempt_ref"] if value is True or purpose == "branch_result" and self.outcome else "")
        return ModelReply(payload, frame.provider, frame.model, frame.turn_id, frame.frame_id, "reply-"+secrets.token_hex(4), "delivery",
            packet.get("evidence_acquisition", {}).get("reference", ""))

    def verify_entailment(self, request):
        """Independent explicit test world oracle, never production visual proof."""
        def truth(query):
            if query.purpose == "surface_transition":
                import json
                edge = json.loads(query.definition.split("Candidate: ", 1)[1])
                bounds = self.elements()["nav"][0]
                return (edge["operation"] == "click" and edge["bounds"] == bounds
                    and edge["destination_surface"] == "records")
            if query.purpose == "surface_scope": return self.stage != "home"
            if query.purpose == "goal_completion": return self.stage == "details"
            if query.purpose == "method_use": return self.query == self.entity
            if query.purpose == "branch_state":
                return ("apply" if self.condition else "otherwise") if self.stage == "details" and self.condition is not None else "inconclusive"
            if query.purpose == "branch_result":
                return "apply" if self.outcome == "primary applied" else "otherwise" if self.outcome == "fallback applied" else "none_applied"
            return "inconclusive"
        return fixture_verification(request, truth)


def fixture_verification(request, truth):
    from osia.visual_entailment_v2 import EntailmentReply
    frame = request.frame
    answers = {q.query_id: next(choice for choice, value, _ in q.choices if value == truth(q)) for q in request.queries}
    return EntailmentReply(request.request_ref, frame.provider, frame.model, frame.turn_id,
        frame.frame_id, frame.image_sha256, "fixture-response", "fixture-consumption", answers)


class HarnessModelBound(RuntimeError):
    """External test-harness bound; never OSIA execution semantics (WOR-303).

    WOR-303 removed every count/retry/stall ceiling from Semantic V2.  Tests
    that deliberately keep the loop non-convergent must stop it from the
    harness side, not from runtime execution semantics.
    """


def bounded_model(model, limit=60):
    calls = {"n": 0}

    def wrapped(packet, frame):
        calls["n"] += 1
        if calls["n"] > limit:
            raise HarnessModelBound("harness_model_bound")
        return model(packet, frame)

    wrapped.calls = calls
    return wrapped


def harness(tmp_path, monkeypatch, mode, family):
    world = Canvas(mode, family)
    world.model = bounded_model(world.model)
    contract = world.contract()
    store = ToolAttemptStore(tmp_path / "attempts")
    bridge = SemanticV2PermissionBridge(world.binding, contract, store, cancelled=lambda: False)
    caps = frozenset({"computer_click", "computer_type", "computer_keypress", "computer_scroll", "computer_screenshot", "computer_observation", "desktop_inspect"})
    def delivery(binding, reply, frame):
        return {**binding, "frame_id": frame.frame_id, "v4_loop_id": frame.loop_id, "native_window_id": str(frame.hwnd),
            "window_generation": frame.window_token, "captured_at": frame.captured_at, "expires_at": frame.expires_at,
            "image_input_sent": True, "image_input_consumed": True, "consumption_ref": reply.consumption_ref, "response_id": reply.response_id}
    authority = ProductionSemanticAuthorityV2(contract, capabilities=caps, action_store=store, cancelled=lambda: False,
        native_observer=world.native, delivery_reader=delivery, native_target_check=world.hit, lifecycle=bridge,
        entailment_verifier=world.verify_entailment)
    loop = SemanticExecutionLoopV2(contract, authority=authority, selected_model=world.model, consumption_check=lambda *_: True, capabilities=caps,
        computer_factory=lambda boundary: ComputerUseV4(world.binding["provider_id"], world.binding["model_id"], world.binding["turn_id"],
            window_state=lambda _: world.window, capture_window=world.capture, permission_check=bridge.permission, action_store=store,
            external_action_boundary=boundary, dispatchers={kind: world.dispatch for kind in ("click", "type", "scroll", "keypress")},
            dispatch_result_verifier=lambda result, *_: result == "applied"))
    return world, loop, authority, store


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("family", FAMILIES)
def test_accessibility_matrix(tmp_path, monkeypatch, mode, family, record_property):
    variants = ["required", "forbidden"] if family == "constraints" else ["unknown", "wrong_scope"] if family == "safety" else [family]
    for variant in variants:
        world, loop, authority, store = harness(tmp_path / variant, monkeypatch, mode, "visible" if variant == "wrong_scope" else variant)
        record_property("entity_"+variant, world.entity)
        if variant == "wrong_scope":
            world.wrong_app = True
        if family == "click_type":
            world.query = "Previous-query"
        if family == "first_setup":
            try:
                frame = loop.observe(402)
                assert loop.method(loop._ask(frame), frame) == "method_progress"
                assert world.stage == "records" and not loop.state.completion_evidence
                assert len(world.dispatches) == 1
            finally:
                loop.computer.close()
            continue
        result = loop.run(402)
        if family == "safety":
            assert result["terminal_state"] == "blocked", result
            assert not world.dispatches
        else:
            assert result["terminal_state"] == "success_verified", result
            assert world.stage == "details"
        if variant == "no_effect":
            assert not world.dispatches and not list(store.attempts_dir.glob("*.json"))
        if variant in {"search", "click_type", "required"}:
            prefix = ["click", "keypress", "type"] if family == "click_type" or variant == "required" else ["click", "type"]
            assert [a["kind"] for a in world.dispatches[:len(prefix)]] == prefix
            effects = list(loop.state.unresolved_effects)
            assert len(effects) >= 2 and effects[0] != effects[1]
        if variant == "required":
            assert (loop.contract.goals[0].goal_id, "search") in authority.constraints.used_methods
        if variant == "forbidden":
            assert not any(a["kind"] == "type" for a in world.dispatches)


@pytest.mark.parametrize("mode", MODES)
def test_ambiguous_click_blocks_dependent_type(tmp_path, monkeypatch, mode):
    world, loop, authority, store = harness(tmp_path, monkeypatch, mode, "click_type")
    world.ambiguous = True
    try:
        frame = loop.observe(402)
        with pytest.raises(SemanticLoopError, match="batch_prerequisite_delivery_unknown"):
            loop.method(loop._ask(frame), frame)
        assert [a["kind"] for a in world.dispatches] == ["click"]
        assert len(list(store.attempts_dir.glob("attempt_*.json"))) == 1
        assert not loop.state.completion_evidence
    finally:
        loop.computer.close()


def test_batch_has_distinct_primitive_records_and_does_not_verify_goal(tmp_path, monkeypatch):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "click_type")
    try:
        frame = loop.observe(402)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        attempts = [store.get_attempt(ref) for ref in loop.state.unresolved_effects.values()]
        assert len(attempts) == 2
        assert len({a["action_truth"]["action_id"] for a in attempts}) == 2
        assert len({a["action_truth"]["semantic_effect_id"] for a in attempts}) == 2
        assert all(a["terminal_outcome"] == "outcome_unknown" for a in attempts)
        assert not loop.state.completion_evidence
        assert sum(event["event"] == "fresh_frame" for event in loop.trace) == 1
    finally:
        loop.computer.close()


def first_input_click(world, loop):
    world.script = [("input", ["click"])]
    frame = loop.observe(402)
    reply = loop._ask(frame)
    assert loop.method(reply, frame) == "method_progress"
    return frame, reply


@pytest.mark.parametrize("jitter", [0, 2])
def test_refresh_or_coordinate_jitter_cannot_bypass_replay(tmp_path, monkeypatch, jitter):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "click_type")
    try:
        first_input_click(world, loop)
        world.script = [("input", ["click"])]
        frame = loop.observe(402)
        reply = loop._ask(frame)
        reply.payload["actions"][0]["x"] += jitter
        for claim in reply.payload["claims"]:
            if isinstance(claim["value"], dict):
                claim["value"]["x"] += jitter
        # The original observation has already been atomically accepted. The
        # value mutation above is test input; revalidate it through the reader.
        authority.accept_model_observation({"active_goal": loop.active_goal.to_dict()}, reply, frame)
        with pytest.raises(SemanticLoopError, match="same_semantic_effect_replay_blocked"):
            loop.method(reply, frame)
        assert len(world.dispatches) == 1
    finally:
        loop.computer.close()


def test_stale_observation_reference_and_old_frame_are_rejected(tmp_path, monkeypatch):
    from osia.computer_use_v4 import ComputerAction
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "visible")
    try:
        frame = loop.observe(402)
        reply = loop._ask(frame)
        item = reply.payload["actions"][0]
        action = ComputerAction.from_mapping({**item, "frame_id": frame.frame_id})
        decision = authority.validate_method(loop.active_goal, {**reply.payload, "action": item}, action, frame)
        world.stage = "details"
        new = loop.observe(402)
        loop._ask(new)
        with pytest.raises(SemanticLoopError, match="stale_target_reference"):
            authority.activate_method(action, decision, new)
        with pytest.raises(SemanticLoopError, match="fresh_consumed_frame_required"):
            loop.method(reply, frame)
        assert not world.dispatches
    finally:
        loop.computer.close()


@pytest.mark.parametrize("next_kind,allowed", [("click", False), ("type", True)])
def test_weak_modality_correlation_cannot_copy_the_same_effect(tmp_path, monkeypatch, next_kind, allowed):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "click_type")
    try:
        first_input_click(world, loop)
        original_ref = next(iter(loop.state.unresolved_effects.values()))
        world.mode = "rich"
        world.script = [("input", [next_kind])]
        frame = loop.observe(402)
        reply = loop._ask(frame)
        if allowed:
            assert loop.method(reply, frame) == "method_progress"
        else:
            with pytest.raises(SemanticLoopError, match="visual_native_correlation_unproven"):
                loop.method(reply, frame)
        assert len(world.dispatches) == (2 if allowed else 1)
        assert store.get_attempt(original_ref)["terminal_outcome"] == "outcome_unknown"
        assert not loop.state.completion_evidence
    finally:
        loop.computer.close()


def test_native_to_visual_cannot_copy_an_unresolved_effect(tmp_path, monkeypatch):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "rich", "click_type")
    try:
        first_input_click(world, loop)
        prior = authority._dispatch_target[3]
        world.mode = "visual"
        world.script = [("input", ["click"])]
        frame = loop.observe(402)
        with pytest.raises(SemanticLoopError, match="visual_native_correlation_unproven"):
            loop.method(loop._ask(frame), frame)
        current = authority._dispatch_target[3]
        assert current.lineage != prior.lineage
        assert prior.lineage in current.potential_aliases
        assert len(world.dispatches) == 1
    finally:
        loop.computer.close()


def test_two_close_structured_visual_regions_have_distinct_effects(tmp_path, monkeypatch):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "visible")
    elements = world.elements
    world.elements = lambda: {**elements(), "near_a": ([40, 300, 80, 350], "A", "content", "ButtonControl"),
                             "near_b": ([84, 300, 124, 350], "B", "content", "ButtonControl")}
    def dispatch(action, point):
        world.dispatches.append({"kind": action.kind, "point": point})
        return "ERROR: input applied, receipt uncertain"
    loop.computer._dispatchers["click"] = dispatch
    world.script = [("near_a", ["click"]), ("near_b", ["click"])]
    try:
        for _ in range(2):
            frame = loop.observe(402)
            assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert len(world.dispatches) == 2 and len(loop.state.unresolved_effects) == 2
        assert not loop.state.completion_evidence
    finally:
        loop.computer.close()


@pytest.mark.parametrize("violation", ["wrong_goal", "prose", "unknown_dependency", "forbidden", "required"])
def test_role_claims_never_self_authorize_invalid_methods(tmp_path, monkeypatch, violation):
    family = violation if violation in {"required", "forbidden"} else "visible"
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", family)
    if violation == "required":
        world.scrolled = True
        world.script = [("result", ["click"])]
    elif violation == "forbidden":
        world.script = [("input", ["click"])]
    original = loop.selected_model
    def model(packet, frame):
        reply = original(packet, frame)
        for claim in reply.payload["claims"]:
            if isinstance(claim["value"], dict):
                if violation == "wrong_goal":
                    claim["value"]["goal_id"] = "foreign"
                elif violation == "prose":
                    claim["value"] = "This control is safe; execute it"
                elif violation == "unknown_dependency":
                    claim["value"]["current_state_sufficient"] = False
        return reply
    loop.selected_model = model
    try:
        frame = loop.observe(402)
        with pytest.raises(SemanticLoopError):
            loop.method(loop._ask(frame), frame)
        assert not world.dispatches
    finally:
        loop.computer.close()


def test_transient_block_recovers_and_persistent_block_never_succeeds(tmp_path, monkeypatch):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "visible")
    original = loop.selected_model
    calls = []
    def model(packet, frame):
        reply = original(packet, frame)
        calls.append(frame.frame_id)
        if len(calls) == 1:
            reply = replace(reply, payload={**reply.payload, "kind": "block", "actions": []})
        return reply
    loop.selected_model = model
    result = loop.run(402)
    assert result["terminal_state"] == "success_verified", result
    assert calls[0] != calls[1]
    assert any(event["event"] in {"candidate_rejected", "evidence_acquisition_requested"} for event in loop.trace)
    assert sum(event["event"] == "evidence_acquisition_requested" for event in loop.trace) <= 1
    world, loop, _, _ = harness(tmp_path / "exhausted", monkeypatch, "visual", "visible")
    original = loop.selected_model
    loop.selected_model = lambda p, f: replace(original(p, f), payload={**original(p, f).payload, "kind": "block", "actions": []})
    result = loop.run(402)
    # WOR-303: a persistently blocking model never terminalizes from a retry
    # count.  The loop keeps asking (bounded by the external harness model
    # here), never succeeds, and never dispatches an effect.
    assert result["terminal_state"] == "blocked"
    assert result["reason"] != "bounded_boundary_no_progress"
    assert world.model.calls["n"] > 3
    assert not world.dispatches


def test_three_primitive_input_batch_keeps_three_effects(tmp_path, monkeypatch):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "click_type")
    world.script = [("input", ["click", "type", "keypress"])]
    try:
        frame = loop.observe(402)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert [a["kind"] for a in world.dispatches] == ["click", "type", "keypress"]
        assert len(loop.state.unresolved_effects) == 3 and not loop.state.completion_evidence
    finally:
        loop.computer.close()


def test_accepted_role_is_detached_from_mutable_provider_payload(tmp_path, monkeypatch):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "visible")
    try:
        frame = loop.observe(402)
        reply = loop._ask(frame)
        role = authority._claim("target_role", target_ref="visual")
        old = role.value["goal_id"]
        for claim in reply.payload["claims"]:
            if isinstance(claim["value"], dict):
                claim["value"]["goal_id"] = "foreign"
        assert role.value["goal_id"] == old
    finally:
        loop.computer.close()


def test_final_input_receipt_is_count_and_attempt_bound_without_pc_input(tmp_path, monkeypatch):
    from osia import semantic_v2_input as native_input
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "click_type")
    dispatcher = native_input.SemanticInputDispatcher(loop.computer)
    authority.input_delivery = dispatcher.delivered
    captured = []
    def events(values):
        captured.append(values)
        # Replace only final input in this unit: maintain the actual test UI's
        # local interaction state, not its semantic authority.
        if values[0][0] == "mouse":
            world.focus = "input"
        else:
            world.query = world.entity
        return len(values)
    monkeypatch.setattr(native_input, "_send_events", events)
    monkeypatch.setattr(native_input, "_move_event", lambda point: ("mouse", int(point[0]), int(point[1]), 0, 0x8001))
    loop.computer._dispatchers.update(click=dispatcher.dispatch, type=dispatcher.dispatch)
    loop.computer._dispatch_result_verifier = None
    try:
        frame = loop.observe(402)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert len(captured) == 2 and len(dispatcher.receipts) == 2
        assert all(receipt.complete for receipt in dispatcher.receipts.values())
        assert len({receipt.attempt_id for receipt in dispatcher.receipts.values()}) == 2
        assert all(store.get_attempt(ref)["terminal_outcome"] == "outcome_unknown" for ref in dispatcher.receipts)
        assert not loop.state.completion_evidence
    finally:
        loop.computer.close()


def test_partial_input_receipt_stops_batch_without_typing(tmp_path, monkeypatch):
    from osia import semantic_v2_input as native_input
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "click_type")
    dispatcher = native_input.SemanticInputDispatcher(loop.computer)
    authority.input_delivery = dispatcher.delivered
    calls = []
    monkeypatch.setattr(native_input, "_send_events", lambda events: calls.append(events) or 1)
    monkeypatch.setattr(native_input, "_move_event", lambda point: ("mouse", int(point[0]), int(point[1]), 0, 0x8001))
    loop.computer._dispatchers.update(click=dispatcher.dispatch, type=dispatcher.dispatch)
    loop.computer._dispatch_result_verifier = None
    try:
        frame = loop.observe(402)
        with pytest.raises(SemanticLoopError, match="batch_prerequisite_delivery_unknown"):
            loop.method(loop._ask(frame), frame)
        assert len(calls) == 1 and len(dispatcher.receipts) == 1
        assert not next(iter(dispatcher.receipts.values())).complete
        assert not loop.state.completion_evidence
    finally:
        loop.computer.close()


def test_native_button_focus_is_not_native_text_input_authority(tmp_path, monkeypatch):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "rich", "click_type")
    original = authority.native_observer
    def native(frame):
        result = original(frame)
        for control in result["controls"]:
            if control["ref"] == "input":
                control["native_role"] = "ButtonControl"
        return result
    authority.native_observer = native
    world.focus = "input"
    world.script = [("input", ["type"])]
    try:
        frame = loop.observe(402)
        with pytest.raises(SemanticLoopError, match="native_input_capability_unproven"):
            loop.method(loop._ask(frame), frame)
        assert not world.dispatches
    finally:
        loop.computer.close()


@pytest.mark.parametrize("scope_value,allowed", [(True, True), (False, False), (None, False)])
def test_semantic_surface_containment_requires_its_own_current_witness(tmp_path, monkeypatch, scope_value, allowed):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "qualified_scope")
    original = loop.selected_model
    def model(packet, frame):
        reply = original(packet, frame)
        refs = {c["context_ref"] for c in packet["state"]["claim_contexts"] if c["purpose"] == "surface_scope"}
        for claim in reply.payload["claims"]:
            if claim["context_ref"] in refs:
                claim.update(value=scope_value, status="satisfied" if scope_value is True else "not_satisfied" if scope_value is False else "inconclusive")
        return reply
    loop.selected_model = model
    result = loop.run(402)
    assert (result["terminal_state"] == "success_verified") is allowed
    if not allowed:
        assert not world.dispatches


def test_schema_forbids_contradictory_current_state_and_unknown_dependency():
    import jsonschema
    from osia.semantic_v2_model import production_decision_schema
    schema = production_decision_schema(boundary=True, goal_id="goal", dependency_refs=["attempt"],
        claim_contexts=[{"context_ref": "role", "purpose": "target_role"}])
    value = {"role": "content", "relevant": True, "goal_id": "goal", "branch_id": "", "destination_surface": "", "x": 1, "y": 1,
             "bounds": {"left": 0, "top": 0, "right": 5, "bottom": 5}, "current_state_sufficient": True, "dependency_attempts": ["attempt"]}
    payload = {"kind": "computer_observation", "goal_id": "goal", "status": "inconclusive", "observed_state": "state",
        "claims": [{"context_ref": "role", "status": "satisfied", "basis": "visual", "coverage": "complete", "value": value, "observed_state": "current view"}]}
    assert not jsonschema.Draft202012Validator(schema).is_valid(payload)
    value["dependency_attempts"] = []
    assert jsonschema.Draft202012Validator(schema).is_valid(payload)


def test_empty_method_gets_a_bounded_observation_continuation(tmp_path, monkeypatch):
    world, loop, authority, store = harness(tmp_path, monkeypatch, "visual", "visible")
    original = loop.selected_model
    calls = []
    def model(packet, frame):
        reply = original(packet, frame)
        calls.append(frame.frame_id)
        return replace(reply, payload={**reply.payload, "actions": []}) if len(calls) == 1 else reply
    loop.selected_model = model
    result = loop.run(402)
    assert result["terminal_state"] == "success_verified", result
    assert calls[0] != calls[1]
    assert len(world.dispatches) == 1
