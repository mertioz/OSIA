"""Destination access through the production authority; no physical PC input."""
from dataclasses import replace
import json

import pytest

from osia.semantic_execution_loop_v2 import SemanticLoopError
from test_wor292_visual_continuation import Canvas, MODES, fixture_verification, harness


def transition_harness(tmp_path, monkeypatch, mode="visual", *, family="visible", account=""):
    original_contract = Canvas.contract
    def contract(world):
        from osia.goal_contract_v2 import goal_contract_v2_from_model_proposal
        value = original_contract(world)
        raw = value.to_dict()
        for goal in raw["goals"]:
            goal["required_surface"] = "Record details"
            goal["required_account"] = account
        return goal_contract_v2_from_model_proposal(value.root_objective, raw, execution_binding=world.binding)
    monkeypatch.setattr(Canvas, "contract", contract)
    world, loop, authority, store = harness(tmp_path, monkeypatch, mode, family)
    world.stage = "records"
    model = loop.selected_model
    def reply(packet, frame):
        result = model(packet, frame)
        purposes = {c["context_ref"]: c["purpose"] for c in packet["state"]["claim_contexts"]}
        for claim in result.payload["claims"]:
            purpose = purposes[claim["context_ref"]]
            if purpose == "surface_scope":
                claim.update(value=world.stage == "details", status="satisfied" if world.stage == "details" else "not_satisfied")
            elif purpose == "surface":
                claim["value"] = ["records", "Record details"] if world.stage == "details" else ["records"]
            elif purpose == "target_role":
                claim["value"]["destination_surface"] = "Record details"
            elif purpose == "account":
                claim.update(value=account, status="satisfied")
        return result
    loop.selected_model = reply
    original_verifier = world.verify_entailment
    world.transition_truth = True
    world.account_truth = True
    world.queries = []
    def verify(request):
        world.queries.extend(request.queries)
        original = original_verifier(request)
        answers = dict(original.answers)
        for query in request.queries:
            if query.purpose in {"surface_scope", "surface_transition", "account"}:
                truth = (world.stage == "details" if query.purpose == "surface_scope" else
                         world.account_truth if query.purpose == "account" else world.transition_truth)
                answers[query.query_id] = next(choice for choice, state, _ in query.choices if state == truth)
        return replace(original, answers=answers)
    authority.entailment.verifier = verify
    return world, loop, authority, store


@pytest.mark.parametrize("mode", MODES)
def test_parent_content_can_enter_destination_without_completing_goal(tmp_path, monkeypatch, mode):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch, mode)
    try:
        frame = loop.observe(402)
        reply = loop._ask(frame)
        assert loop.method(reply, frame) == "method_progress"
        assert world.stage == "details" and len(world.dispatches) == 1
        assert not loop.state.completion_evidence
        assert loop.verify_boundary(loop.observe(402), "destination_check") == "satisfied"
        assert loop.terminal_state == "success_verified"
    finally:
        loop.computer.close()


@pytest.mark.parametrize("fault", ["destination", "goal", "role", "branch", "irrelevant", "unsafe",
    "dependency", "operation", "batch", "ungrounded", "point", "bounds", "missing_support", "partial_support"])
def test_invalid_access_relation_never_dispatches(tmp_path, monkeypatch, fault):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch)
    original = loop.selected_model
    def altered(packet, frame):
        reply = original(packet, frame)
        claim = next(c for c in reply.payload["claims"] if isinstance(c.get("value"), dict) and "role" in c["value"])
        role = claim["value"]
        if fault == "destination": role["destination_surface"] = "Other details"
        elif fault == "goal": role["goal_id"] = "future_goal"
        elif fault == "role": role["role"] = "deep_link_arbitrary_role"
        elif fault == "branch": role["branch_id"] = "apply"
        elif fault == "irrelevant": role["relevant"] = False
        elif fault == "unsafe": role["current_state_sufficient"] = False
        elif fault == "dependency": role["dependency_attempts"] = ["unknown_attempt"]
        elif fault == "operation": reply.payload["actions"][0]["kind"] = "type"
        elif fault == "batch": reply.payload["actions"] *= 2
        elif fault == "ungrounded": reply.payload["claims"].remove(claim)
        elif fault == "point": role["x"] += 10
        elif fault == "bounds": role["bounds"] = [0, 0, 10, 10]
        elif fault == "missing_support": claim.pop("support")
        elif fault == "partial_support": claim["coverage"] = "partial"
        return reply
    loop.selected_model = altered
    try:
        with pytest.raises(SemanticLoopError, match="observed_execution_scope_unproven"):
            loop._ask(loop.observe(402))
        assert not world.dispatches and not loop.state.completion_evidence
    finally:
        loop.computer.close()


@pytest.mark.parametrize("truth", [False, "inconclusive"])
def test_destination_string_cannot_overrule_independent_perception(tmp_path, monkeypatch, truth):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch)
    world.transition_truth = truth
    try:
        with pytest.raises(SemanticLoopError, match="observed_execution_scope_unproven"):
            loop._ask(loop.observe(402))
        assert len([q for q in world.queries if q.purpose == "surface_transition"]) == 1
        assert not world.dispatches
    finally:
        loop.computer.close()


@pytest.mark.parametrize("fault", ["app", "window", "account", "cancelled", "delivery", "native_hit"])
def test_source_identity_and_delivery_remain_mandatory(tmp_path, monkeypatch, fault):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch, "rich", account="Alice")
    if fault == "app": world.wrong_app = True
    elif fault == "window":
        original = authority.native_observer
        authority.native_observer = lambda frame: {**original(frame), "window_generation": "other"}
    elif fault == "account": world.account_truth = False
    elif fault == "cancelled": authority.cancelled = lambda: True
    elif fault == "delivery": authority.delivery_reader = lambda *_: None
    elif fault == "native_hit": authority.native_target_check = lambda *_: False
    try:
        with pytest.raises(SemanticLoopError):
            frame = loop.observe(402)
            loop.method(loop._ask(frame), frame)
        assert not world.dispatches and not loop.state.completion_evidence
    finally:
        loop.computer.close()


def test_account_verified_and_access_proof_is_reused_only_for_same_edge(tmp_path, monkeypatch):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch, account="Alice")
    try:
        frame = loop.observe(402)
        reply = loop._ask(frame)
        assert loop.method(reply, frame) == "method_progress"
        assert len([q for q in world.queries if q.purpose == "surface_transition"]) == 1
        assert len([q for q in world.queries if q.purpose == "account"]) == 1
        assert not authority.scope_compatible(loop.active_goal, reply, replace(frame, frame_id="foreign"))
    finally:
        loop.computer.close()


def test_access_does_not_require_future_branch_predicates(tmp_path, monkeypatch):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch, family="primary")
    try:
        frame = loop.observe(402)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert world.stage == "details" and not world.outcome and not loop.state.completion_evidence
        assert not any(q.purpose in {"branch_state", "branch_result"} for q in world.queries)
    finally:
        loop.computer.close()


def test_unknown_access_effect_cannot_be_replayed_or_reported_as_arrival(tmp_path, monkeypatch):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch)
    def no_effect(action, point):
        world.dispatches.append({"kind": action.kind})
        return "ERROR: input outcome unknown"
    loop.computer._dispatchers["click"] = no_effect
    try:
        frame = loop.observe(402)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert world.stage == "records" and len(world.dispatches) == 1
        frame = loop.observe(402)
        reply = loop._ask(frame)
        with pytest.raises(SemanticLoopError, match="same_semantic_effect_replay_blocked"):
            loop.method(reply, frame)
        with pytest.raises(SemanticLoopError, match="observed_execution_scope_unproven"):
            loop.verify_boundary(loop.observe(402), "destination_check")
        assert len(world.dispatches) == 1 and not loop.state.completion_evidence
    finally:
        loop.computer.close()


def test_required_search_is_not_bypassed_by_destination_access(tmp_path, monkeypatch):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch, family="required")
    world.scrolled = True
    world.script = [("result", ["click"])]
    try:
        frame = loop.observe(402)
        with pytest.raises(SemanticLoopError, match="required_method_not_used"):
            loop.method(loop._ask(frame), frame)
        assert not world.dispatches
    finally:
        loop.computer.close()


def test_legacy_permission_refusal_no_longer_prevents_access_dispatch(
    tmp_path, monkeypatch,
):
    """WOR-301: only technical/integrity gates can stop an access dispatch."""

    from osia.mcp_client import registry
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch)
    # A legacy denial provider must never be consulted for an eligible access
    # dispatch; the dispatch claim itself is the integrity boundary.
    monkeypatch.setattr(registry, "get_confirmation_provider", lambda: (lambda *_: False))
    try:
        frame = loop.observe(402)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert world.dispatches
        assert any(
            (store.get_attempt(p.stem).get("action_truth") or {}).get(
                "dispatch_started_at"
            )
            for p in store.attempts_dir.glob("attempt_*.json")
        )
    finally:
        loop.computer.close()


@pytest.mark.parametrize("fault", ["image", "response", "consumption", "expired", "unavailable"])
def test_transition_verifier_failure_never_grants_access(tmp_path, monkeypatch, fault):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch)
    original = authority.entailment.verifier
    def verify(request):
        reply = original(request)
        if fault == "image": return replace(reply, image_sha256="wrong")
        if fault == "response": return replace(reply, response_id="")
        if fault == "consumption": return replace(reply, consumption_ref="")
        if fault == "expired": authority.entailment.clock = lambda: request.frame.expires_at + 1
        if fault == "unavailable": raise RuntimeError("provider unavailable")
        return reply
    authority.entailment.verifier = verify
    try:
        with pytest.raises(SemanticLoopError, match="observed_execution_scope_unproven"):
            loop._ask(loop.observe(402))
        assert not world.dispatches
    finally:
        loop.computer.close()


@pytest.mark.parametrize("witness", ["exact", "other_edge", "missing_edge", "contradiction"])
def test_native_relation_requires_exact_host_context(tmp_path, monkeypatch, witness):
    from osia.evidence_arbitration import ClaimStatus
    from osia.visual_entailment_v2 import VisualEntailmentGate
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch)
    captured = []
    original = authority.entailment.resolve
    def resolve(entries, **kwargs):
        captured.extend(item for item in entries if item[0].purpose == "surface_transition")
        return original(entries, **kwargs)
    authority.entailment.resolve = resolve
    try:
        frame = loop.observe(402)
        loop._ask(frame)
        context, raw, evidence = captured[0]
        native = {"semantic_witnesses": [{"frame_id": frame.frame_id, "window_generation": frame.window_token,
            "hwnd": frame.hwnd, "property_id": "surface_access_transition", "target": world.entity,
            "purpose": "surface_transition", "value": witness != "contradiction", "coverage": "complete",
            "witness_ref": "observer-owned-resource-edge", "context_ref": context.reference if witness in {"exact", "contradiction"}
            else "other" if witness == "other_edge" else ""}]}
        proof = VisualEntailmentGate(world.binding).resolve([captured[0]], goal=loop.active_goal,
            frame=frame, native=native, epoch=0)[context.reference]
        assert (proof.status is ClaimStatus.PRESENT) is (witness == "exact")
        assert not world.dispatches and not loop.state.completion_evidence
    finally:
        loop.computer.close()


def test_native_hyperlink_uses_same_access_contract(tmp_path, monkeypatch):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch, "rich")
    original = authority.native_observer
    def native(frame):
        result = original(frame)
        for control in result["controls"]:
            if control["ref"] == "result": control["native_role"] = "HyperlinkControl"
        return result
    authority.native_observer = native
    try:
        frame = loop.observe(402)
        assert loop.method(loop._ask(frame), frame) == "method_progress"
        assert world.stage == "details" and not loop.state.completion_evidence
    finally:
        loop.computer.close()


def test_closed_provider_schema_can_express_access_support(tmp_path, monkeypatch):
    import jsonschema
    from osia.semantic_v2_model import production_decision_schema, normalize_production_reply
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch)
    try:
        frame = loop.observe(402)
        authority.bind_goal(loop.active_goal, frame)
        state = authority.state(frame)
        packet = {"active_goal": loop.active_goal.to_dict(), "state": state, "boundary": ""}
        reply = loop.selected_model(packet, frame)
        role = next(c for c in reply.payload["claims"] if isinstance(c.get("value"), dict) and "role" in c["value"])
        role["value"]["bounds"] = dict(zip(("left", "top", "right", "bottom"), role["value"]["bounds"]))
        role["support"]["bbox"] = dict(zip(("left", "top", "right", "bottom"), role["support"]["bbox"]))
        schema = production_decision_schema(claim_contexts=state["claim_contexts"], goal_id=loop.active_goal.goal_id,
            active_goal=loop.active_goal.to_dict(), frame_geometry=frame.safe_dict(), structured_protocol=True)
        candidate = {k: v for k, v in role.items() if k != "context_ref"}
        validator = jsonschema.Draft202012Validator(schema["$defs"]["chosen_role"])
        assert validator.is_valid(candidate), list(validator.iter_errors(candidate))
        assert not validator.is_valid({k: v for k, v in candidate.items() if k != "support"})
        closed = {"decision": {"kind": "method", "target_ref": "visual", "role_claim": candidate,
            "actions": [{k: v for k, v in reply.payload["actions"][0].items() if k != "target_ref"}]}, "claims": {}}
        normalized = normalize_production_reply(closed, state["claim_contexts"])
        assert normalized["claims"][0]["support"] == role["support"]
    finally:
        loop.computer.close()


@pytest.mark.parametrize("scope_value", [None, True, False])
def test_unknown_destination_scope_is_not_a_native_contradiction(tmp_path, monkeypatch, scope_value):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch)
    original_native, original_model = authority.native_observer, loop.selected_model
    def native(frame):
        return {**original_native(frame), "semantic_witnesses": [{"frame_id": frame.frame_id,
            "window_generation": frame.window_token, "hwnd": frame.hwnd, "property_id": "surface_active",
            "purpose": "surface_scope", "target": "Record details", "value": False,
            "coverage": "complete", "witness_ref": "current-location-outside-destination"}]}
    def model(packet, frame):
        reply = original_model(packet, frame)
        refs = {c["context_ref"] for c in packet["state"]["claim_contexts"] if c["purpose"] == "surface_scope"}
        for claim in reply.payload["claims"]:
            if claim["context_ref"] in refs:
                claim.update(value=scope_value, status="inconclusive" if scope_value is None else "satisfied" if scope_value else "not_satisfied")
        return reply
    authority.native_observer, loop.selected_model = native, model
    try:
        frame = loop.observe(402)
        if scope_value is True:
            with pytest.raises(SemanticLoopError, match="native_semantic_contradiction"):
                loop._ask(frame)
            assert not world.dispatches
        else:
            assert loop.method(loop._ask(frame), frame) == "method_progress"
            assert world.stage == "details" and not loop.state.completion_evidence
    finally:
        loop.computer.close()


@pytest.mark.parametrize("change", ["point", "modality", "role"])
def test_same_observed_access_cannot_revote_by_renaming(tmp_path, monkeypatch, change):
    world, loop, authority, store = transition_harness(tmp_path, monkeypatch, "rich")
    world.transition_truth = "inconclusive"
    original = loop.selected_model
    def altered(packet, frame):
        reply = original(packet, frame)
        claim = next(c for c in reply.payload["claims"] if isinstance(c.get("value"), dict) and "role" in c["value"])
        if change == "point":
            claim["value"]["x"] += 1
            reply.payload["actions"][0]["x"] += 1
        elif change == "modality":
            claim["context_ref"] = next(c["context_ref"] for c in packet["state"]["claim_contexts"]
                if c["purpose"] == "target_role" and c["target_ref"] == "visual")
            reply.payload["actions"][0]["target_ref"] = "visual"
        else:
            claim["value"]["role"] = "navigation"
        return reply
    try:
        frame = loop.observe(402)
        with pytest.raises(SemanticLoopError, match="observed_execution_scope_unproven"):
            loop._ask(frame)
        loop.selected_model = altered
        world.transition_truth = True
        with pytest.raises(SemanticLoopError, match="observed_execution_scope_unproven"):
            loop._ask(frame)
        assert len([q for q in world.queries if q.purpose == "surface_transition"]) == 1
        assert not world.dispatches
    finally:
        loop.computer.close()
