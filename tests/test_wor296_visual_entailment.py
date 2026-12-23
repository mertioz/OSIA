"""Factual-admission tests with independent explicit image/state oracles.

Injected verifier outputs test the admission contract, not model perception.
The same generated images are available to the separate real-model gate.
"""
from dataclasses import replace
import hashlib
import io
import time

import pytest
from PIL import Image, ImageDraw, ImageFont

from osia.evidence_arbitration import ClaimEvidence, ClaimStatus, EvidenceCoverage, EvidenceFreshness, EvidenceSource
from osia.grounded_v4_claims import GroundedClaimContext
from osia.visual_entailment_v2 import VisualEntailmentGate, UNKNOWN, crop_frame
from test_wor292_visual_continuation import Canvas, harness, fixture_verification


# Family, closed property, true image state. Distractor text is explicitly a
# sidebar note and never the current target's state.
CASES = [
    ("A", "surface_active", False, "Current area: Workspace. Records is an inactive tab."),
    ("B", "surface_active", True, "Current area: Records. Records tab is active."),
    ("C", "surface_active", False, "Current area: Settings. Records tab is inactive."),
    ("D", "surface_active", UNKNOWN, "Records | Workspace. Active state unavailable."),
    ("E", "predicate_holds", "apply", "Primary operation available. Fallback disabled."),
    ("F", "predicate_holds", "otherwise", "Primary operation unavailable. Fallback available."),
    ("G", "branch_effect_observed", "none_applied", "No operation applied. Result unchanged."),
    ("H", "predicate_holds", UNKNOWN, "Primary | Fallback. Availability state unavailable."),
    ("I", "target_selected", False, "Record is present. Selection: none."),
    ("J", "target_selected", True, "Record is selected. Selection: Record."),
    ("K", "target_details_open", False, "Record is listed. Open details button. Current view: list."),
    ("L", "target_details_open", True, "Record details. Current view: Record details open."),
    ("M", "target_running", False, "Record is stopped. Start button available."),
    ("N", "target_running", True, "Record is running. Current status: running."),
    ("O", "surface_active", False, "Records is active. (Contradicted by authoritative native state.)"),
    ("P", "target_selected", UNKNOWN, "Record label. Selection state inaccessible."),
]


def visual_case(case, *, distractor=False, target="Record", surface="Records"):
    image = Image.new("RGB", (900, 500), "#142536")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=22)
    draw.rectangle((20, 20, 880, 310), fill="#29475e", outline="#cee4ed", width=2)
    import re
    text = re.sub(r"\bRecord\b", lambda _: target, case[3]).replace("Records", surface)
    # Fixed wrapping independent of output truth; never encode state in an ID.
    import textwrap
    draw.multiline_text((40, 45), "\n".join(textwrap.wrap(text, 55)), fill="white", font=font, spacing=14)
    if distractor:
        draw.text((35, 360), "Other item / archived note: active, selected, running, applied", font=font, fill="#d5c993")
    if target != "Record":
        draw.text((35, 430), "Current item: " + target, font=font, fill="white")
    return image


def setup_case(tmp_path, case, *, distractor=False, entity="Record", surface="Records"):
    from osia.computer_use_v4 import ComputerUseV4
    from osia.tool_attempts import ToolAttemptStore
    world = Canvas("visual", "fallback" if case[1] in {"predicate_holds", "branch_effect_observed"} else "visible")
    world.entity = entity
    world.window = {**world.window, "window_bounds": (0, 0, 900, 500), "client_bounds": (0, 0, 900, 500)}
    computer = ComputerUseV4(world.binding["provider_id"], world.binding["model_id"], world.binding["turn_id"],
        window_state=lambda _: world.window, capture_window=lambda *_: (visual_case(case, distractor=distractor, target=entity, surface=surface), "case",
            {"captured_at": time.time(), "capture_screen_bounds": [0, 0, 900, 500]}), action_store=ToolAttemptStore(tmp_path),
        permission_check=lambda *_: False)
    frame = computer.screenshot(402)
    goal = world.contract().goals[0]
    if case[1] == "surface_active":
        goal = replace(goal, intent_family="reach_surface", semantic_target=surface)
    elif case[1] == "target_selected": goal = replace(goal, intent_family="select_target")
    elif case[1] == "target_running": goal = replace(goal, intent_family="launch_target")
    purpose = "branch_state" if case[1] == "predicate_holds" else "branch_result" if case[1] == "branch_effect_observed" else "goal_completion"
    binding = world.binding
    ctx = GroundedClaimContext(binding["conversation_id"], binding["request_id"], binding["turn_id"], binding["provider_id"],
        binding["model_id"], "contract", goal.goal_id, "", purpose, case[1]+" for "+(surface if case[1] == "surface_active" else entity),
        surface if case[1] == "surface_active" else entity, "generic", "records", "", frame.frame_id, frame.loop_id,
        str(frame.hwnd), frame.window_token, frame.captured_at, frame.expires_at, state_identity=case[1])
    return computer, frame, goal, ctx, binding


def entry(ctx, frame, value):
    status = ClaimStatus.UNKNOWN if value == UNKNOWN else ClaimStatus.ABSENT_VERIFIED if value is False else ClaimStatus.PRESENT
    raw = {"status": "inconclusive" if value == UNKNOWN else "not_satisfied" if value is False else "satisfied", "value": value,
        "coverage": "complete", "basis": "visual", "support": {"frame_id": frame.frame_id, "target_ref": "visual",
            "bbox": [0, 0, frame.image_width, frame.image_height]}}
    proof = ClaimEvidence(claim=ctx.postcondition, value={"satisfied": value, "property": ctx.state_identity,
        "target": ctx.semantic_target, "event_attempt_ref": ""}, status=status, source=EvidenceSource.VISION,
        coverage=EvidenceCoverage.COMPLETE, freshness=EvidenceFreshness.FRESH, confidence=1, target_identity=ctx.semantic_target,
        frame_id=frame.frame_id, surface_id="v4_"+frame.window_token, observed_at=frame.captured_at, absence_proven=value is False)
    return ctx, raw, proof


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
@pytest.mark.parametrize("variant", ["correct", "opposite", "unknown", "distractor"])
def test_adversarial_image_state_matrix(tmp_path, case, variant):
    computer, frame, goal, ctx, binding = setup_case(tmp_path, case, distractor=variant == "distractor")
    truth = case[2]
    first = truth
    if variant == "opposite":
        first = not truth if type(truth) is bool else "apply" if truth != "apply" else "otherwise"
        if truth == UNKNOWN and ctx.purpose == "goal_completion": first = True
    if variant == "unknown": first = UNKNOWN
    native = {}
    if case[0] == "O":
        native["semantic_witnesses"] = [{"frame_id": frame.frame_id, "window_generation": frame.window_token,
            "hwnd": frame.hwnd, "property_id": ctx.state_identity, "target": ctx.semantic_target,
            "coverage": "complete", "witness_ref": "native-selected-false", "value": False}]
    calls = []
    def verifier(request):
        calls.append(request)
        return fixture_verification(request, lambda _: truth)
    gate = VisualEntailmentGate(binding, verifier)
    result = gate.resolve([entry(ctx, frame, first)], goal=goal, frame=frame, native=native, epoch=0)[ctx.reference]
    expected = truth != UNKNOWN and first == truth and first != UNKNOWN
    assert (result.status is not ClaimStatus.UNKNOWN) is expected
    if result.status is not ClaimStatus.UNKNOWN:
        assert result.value["satisfied"] == truth  # FP=0 is the primary assertion.
    assert len(calls) <= 1
    if case[0] == "O": assert not calls
    computer.close()


@pytest.mark.parametrize("fault", ["wrong_model", "wrong_frame", "wrong_hash", "wrong_request", "missing_consumption", "stale", "cancelled"])
def test_verifier_correlations_fail_closed(tmp_path, fault):
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[1])
    cancelled = [False]
    def verifier(request):
        reply = fixture_verification(request, lambda _: True)
        if fault == "cancelled": cancelled[0] = True
        field = {"wrong_model": "model_id", "wrong_frame": "frame_id", "wrong_hash": "image_sha256",
            "wrong_request": "request_ref", "missing_consumption": "consumption_ref"}.get(fault)
        return replace(reply, **{field: "" if fault == "missing_consumption" else "foreign"}) if field else reply
    gate = VisualEntailmentGate(binding, verifier, clock=lambda: frame.expires_at+1 if fault == "stale" else time.time(), cancelled=lambda: cancelled[0])
    assert gate.resolve([entry(ctx, frame, True)], goal=goal, frame=frame, native={}, epoch=0)[ctx.reference].status is ClaimStatus.UNKNOWN
    computer.close()


@pytest.mark.parametrize("fault", ["no_support", "old_frame", "foreign_ref", "empty_box", "partial_negative", "nan"])
def test_localization_and_negative_coverage(tmp_path, fault):
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[0])
    ctx, raw, proof = entry(ctx, frame, False)
    if fault == "no_support": raw.pop("support")
    elif fault == "old_frame": raw["support"]["frame_id"] = "old"
    elif fault == "foreign_ref": raw["support"]["target_ref"] = "foreign"
    else: raw["support"]["bbox"] = [0, 0, 0 if fault == "empty_box" else float("nan") if fault == "nan" else 100, 100]
    calls = []
    gate = VisualEntailmentGate(binding, lambda request: calls.append(request))
    assert gate.resolve([(ctx, raw, proof)], goal=goal, frame=frame, native={}, epoch=0)[ctx.reference].status is ClaimStatus.UNKNOWN
    assert not calls
    computer.close()


def test_disagreement_cannot_be_retried_into_agreement(tmp_path):
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[0])
    calls = []
    def verifier(request):
        calls.append(request)
        return fixture_verification(request, lambda _: False if len(calls) == 1 else True)
    gate = VisualEntailmentGate(binding, verifier)
    for _ in range(3):
        result = gate.resolve([entry(ctx, frame, True)], goal=goal, frame=frame, native={}, epoch=0)[ctx.reference]
        assert result.status is ClaimStatus.UNKNOWN
    assert len(calls) == 1
    computer.close()


def test_read_only_crop_preserves_age_identity_and_mapping(tmp_path):
    computer, frame, _, _, _ = setup_case(tmp_path, CASES[9])
    crop = crop_frame(frame, [(40, 40, 200, 150)])
    assert crop.parent_frame_id == frame.frame_id and crop.image_sha256 != frame.image_sha256
    assert (crop.captured_at, crop.expires_at, crop.hwnd, crop.window_token) == (frame.captured_at, frame.expires_at, frame.hwnd, frame.window_token)
    assert computer.latest_frame_id == frame.frame_id
    computer.close()


def test_ordinary_navigation_does_not_request_result_verification(tmp_path, monkeypatch):
    world, loop, authority, _ = harness(tmp_path, monkeypatch, "visual", "first_setup")
    calls = []
    def verify(request):
        calls.append(request)
        return world.verify_entailment(request)
    authority.entailment.verifier = verify
    frame = loop.observe(402)
    assert loop.method(loop._ask(frame), frame) == "method_progress"
    assert world.stage == "records" and len(calls) == 1 and not loop.state.completion_evidence
    assert {query.purpose for query in calls[0].queries} == {"surface_transition"}
    loop.computer.close()


def test_raw_strong_claim_never_enters_authority_before_verification(tmp_path, monkeypatch):
    world, loop, authority, _ = harness(tmp_path, monkeypatch, "visual", "visible")
    frame = loop.observe(402)
    loop._ask(frame)
    assert authority._claim("goal_completion") is None
    assert any(authority._contexts[ref].purpose == "goal_completion" for ref in authority._provisional)
    loop.computer.close()


def test_branch_boolean_contexts_are_private_not_model_authority(tmp_path, monkeypatch):
    world, loop, authority, _ = harness(tmp_path, monkeypatch, "visual", "no_effect")
    frame = loop.observe(402)
    authority.bind_goal(loop.active_goal, frame)
    state = authority.state(frame)
    purposes = [c["purpose"] for c in state["claim_contexts"]]
    assert purposes.count("branch_state") == purposes.count("branch_result") == 1
    assert not set(purposes) & {"branch_predicate", "branch_outcome", "goal_completion"}
    assert any(c.purpose == "branch_predicate" for c in authority._contexts.values())
    loop.computer.close()


def test_real_native_selection_contradiction_blocks_provisional_scope(tmp_path, monkeypatch):
    from osia.semantic_execution_loop_v2 import SemanticLoopError
    world, loop, authority, _ = harness(tmp_path, monkeypatch, "rich", "visible")
    native = authority.native_observer
    def contradictory(frame):
        state = native(frame)
        state["controls"][0].update(label="records", native_role="TabItemControl", selection_read=False)
        return state
    authority.native_observer = contradictory
    frame = loop.observe(402)
    with pytest.raises(SemanticLoopError, match="native_semantic_contradiction"):
        loop._ask(frame)
    assert not world.dispatches
    loop.computer.close()


def test_native_projection_default_false_is_not_a_property_witness(tmp_path, monkeypatch):
    world, loop, authority, _ = harness(tmp_path, monkeypatch, "rich", "visible")
    frame = loop.observe(402)
    authority.bind_goal(loop.active_goal, frame)
    authority.state(frame)
    assert not authority._native["semantic_witnesses"]
    loop.computer.close()


def test_weak_postcondition_cannot_weaken_closed_verifier_property(tmp_path):
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[1])
    ctx = replace(ctx, postcondition="Records surface is visible in generic")
    queries = []
    def verify(request):
        queries.extend(request.queries)
        return fixture_verification(request, lambda _: True)
    gate = VisualEntailmentGate(binding, verify)
    gate.resolve([entry(ctx, frame, True)], goal=goal, frame=frame, native={}, epoch=0)
    assert queries and "Records surface is visible in generic" not in queries[0].definition
    assert "CURRENT surface" in queries[0].definition
    assert len(queries[0].choices) == 4
    computer.close()


def test_global_state_support_schema_cannot_shrink_to_a_label():
    from osia.semantic_v2_model import production_decision_schema
    import jsonschema
    schema = production_decision_schema(boundary=True, claim_contexts=[{
        "context_ref": "scope", "purpose": "surface_scope"}], frame_geometry={"frame_id": "frame", "image_dimensions": [900,500]})
    claim = {"context_ref": "scope", "status": "satisfied", "value": True, "basis": "visual", "coverage": "complete",
        "observed_state": "active", "support": {"frame_id": "frame", "target_ref": "visual", "bbox": {"left": 0,"top": 0,"right": 900,"bottom": 500}}}
    payload = {"kind": "computer_observation", "goal_id": "goal", "status": "satisfied", "observed_state": "active", "claims": [claim]}
    validator = jsonschema.Draft202012Validator(schema)
    assert validator.is_valid(payload)
    claim["support"]["bbox"]["right"] = 100
    assert not validator.is_valid(payload)


def test_scope_query_preserves_containment_without_weakening_activity(tmp_path):
    from osia.visual_entailment_v2 import property_definition, choices_for
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[1])
    scope = replace(ctx, purpose="surface_scope", required_surface="Records collection")
    assert "CONTAINMENT" in property_definition(scope)
    assert "child/details view" in property_definition(scope)
    assert "navigation button alone is insufficient" in property_definition(scope)
    assert "CURRENT surface" in property_definition(ctx)
    assert len(choices_for(ctx, goal)) == 4 and len(choices_for(scope, goal)) == 3
    computer.close()
