"""An ineffective action cannot obtain another vote on identical evidence."""
from dataclasses import replace
import hashlib
import importlib.util
import io
from pathlib import Path

import pytest

from osia.evidence_acquisition_v2 import acquire, refine_frame
from osia.evidence_arbitration import ClaimStatus, EvidenceSource
from osia.visual_entailment_v2 import VisualEntailmentGate, UNKNOWN
from test_wor296_visual_entailment import CASES, entry, setup_case, visual_case
from test_wor292_visual_continuation import fixture_verification


@pytest.mark.parametrize("index,first,contrary", [
    (0, True, False), (4, "apply", "otherwise"), (6, "none_applied", "apply"),
])
@pytest.mark.parametrize("initial_verdict", ["contradiction", "inconclusive"])
def test_identical_evidence_cannot_be_revoted_after_dispatch(tmp_path, index, first, contrary, initial_verdict):
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[index])
    calls = []
    def verify(request):
        calls.append(request)
        value = (contrary if initial_verdict == "contradiction" else UNKNOWN) if len(calls) == 1 else first
        return fixture_verification(request, lambda _: value)
    gate = VisualEntailmentGate(binding, verify)
    for epoch in (0, 1, 7):
        fresh = replace(frame, frame_id=frame.frame_id + str(epoch))
        current = replace(ctx, frame_id=fresh.frame_id)
        result = gate.resolve([entry(current, fresh, first)], goal=goal, frame=fresh, native={}, epoch=epoch)[current.reference]
        assert result.status is ClaimStatus.UNKNOWN
    assert len(calls) == 1
    computer.close()


def test_alternate_budget_survives_dispatch_with_identical_material(tmp_path):
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[1])
    calls = []
    def verify(request):
        calls.append(request)
        return fixture_verification(request, lambda _: UNKNOWN if len(calls) <= 2 else True)
    gate = VisualEntailmentGate(binding, verify)
    gate.resolve([entry(ctx, frame, True)], goal=goal, frame=frame, native={}, epoch=0)
    for epoch in (0, 1, 9):
        plan = acquire(frame, goal, epoch, {ctx.purpose})
        result = gate.resolve([entry(ctx, frame, True)], goal=goal, frame=frame, native={}, epoch=epoch, strategy=plan)[ctx.reference]
        assert result.status is ClaimStatus.UNKNOWN
    other = replace(plan, view=refine_frame(frame, maximum=1600))
    result = gate.resolve([entry(ctx, frame, True)], goal=goal, frame=frame, native={}, epoch=9, strategy=other)[ctx.reference]
    assert result.status is ClaimStatus.UNKNOWN and len(calls) == 2
    computer.close()


def test_materially_changed_state_can_be_verified_without_a_dispatch(tmp_path):
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[0])
    calls = []
    def verify(request):
        calls.append(request)
        return fixture_verification(request, lambda _: len(calls) != 1)
    gate = VisualEntailmentGate(binding, verify)
    assert gate.resolve([entry(ctx, frame, True)], goal=goal, frame=frame, native={}, epoch=0)[ctx.reference].status is ClaimStatus.UNKNOWN
    output = io.BytesIO()
    visual_case(CASES[1]).save(output, format="PNG")
    png = output.getvalue()
    changed = replace(frame, frame_id=frame.frame_id + "changed", image_bytes=png, image_sha256=hashlib.sha256(png).hexdigest())
    current = replace(ctx, frame_id=changed.frame_id)
    proof = gate.resolve([entry(current, changed, True)], goal=goal, frame=changed, native={}, epoch=0)[current.reference]
    assert proof.status is ClaimStatus.PRESENT and len(calls) == 2
    computer.close()


def test_new_authoritative_native_evidence_can_resolve_visual_conflict(tmp_path):
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[1])
    calls = []
    def verify(request):
        calls.append(request)
        return fixture_verification(request, lambda _: False)
    gate = VisualEntailmentGate(binding, verify)
    assert gate.resolve([entry(ctx, frame, True)], goal=goal, frame=frame, native={}, epoch=0)[ctx.reference].status is ClaimStatus.UNKNOWN
    native = {"semantic_witnesses": [{"frame_id": frame.frame_id, "window_generation": frame.window_token,
        "hwnd": frame.hwnd, "property_id": ctx.state_identity, "target": ctx.semantic_target,
        "coverage": "complete", "value": True, "witness_ref": "fresh-native-inspection"}]}
    proof = gate.resolve([entry(ctx, frame, True)], goal=goal, frame=frame, native=native, epoch=1)[ctx.reference]
    assert proof.status is ClaimStatus.PRESENT and proof.source is EvidenceSource.APPLICATION_STATE
    assert len(calls) == 1
    computer.close()


def test_campaign_counts_conditional_mutations_separately_from_preparation():
    path = Path(__file__).resolve().parents[1] / "benchmarks/wor296-reachability/real_metamorphic.py"
    spec = importlib.util.spec_from_file_location("material_budget_campaign", path)
    campaign = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(campaign)
    preparation = [{"kind": "scroll", "target": "primary"}, {"kind": "click", "target": "nav"}]
    assert not campaign.conditional_mutations(preparation)
    for kind in ("click", "double_click"):
        for target in ("primary", "fallback"):
            effect = {"kind": kind, "target": target}
            assert campaign.conditional_mutations([*preparation, effect]) == [effect]
