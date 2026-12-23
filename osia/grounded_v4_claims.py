"""Shared V4 correlation and goal/branch claim validation, not a proof store."""
from __future__ import annotations
from dataclasses import dataclass
import copy
import hashlib
import json
import math
import time
from typing import Mapping
from osia.evidence_arbitration import ClaimEvidence, ClaimStatus, EvidenceCoverage, EvidenceFreshness, EvidenceSource


def v4_observation_correlates(source, binding, observation, *, require_consumed=False):
    if not isinstance(observation, Mapping) or observation.get("image_input_sent") is not True:
        return False
    if require_consumed and observation.get("image_input_consumed") is not True:
        return False
    if observation.get("frame_id") != source.get("frame_id"):
        return False
    for key in ("conversation_id", "turn_id", "provider_id", "model_id"):
        if observation.get(key) != binding.get(key):
            return False
    for key in ("v4_loop_id", "window_generation", "native_window_id"):
        if source.get(key) and observation.get(key) != source.get(key):
            return False
    return True


@dataclass(frozen=True)
class GroundedClaimContext:
    conversation_id: str
    request_id: str
    turn_id: str
    provider_id: str
    model_id: str
    contract_id: str
    goal_id: str
    branch_id: str
    purpose: str
    postcondition: str
    semantic_target: str
    required_application: str
    required_surface: str
    required_account: str
    frame_id: str
    v4_loop_id: str
    native_window_id: str
    window_generation: str
    captured_at: float
    expires_at: float
    target_ref: str = ""
    attempt_ref: str = ""
    state_identity: str = ""
    completion_mode: str = ""

    @property
    def reference(self):
        return "v4claim_" + hashlib.sha256(json.dumps(vars(self), sort_keys=True).encode()).hexdigest()

    def model_dict(self):
        result = {"context_ref": self.reference, "purpose": self.purpose,
                "goal_id": self.goal_id, "branch_id": self.branch_id,
                "target_ref": self.target_ref, "postcondition": self.postcondition, "attempt_ref": self.attempt_ref}
        if self.state_identity:
            result.update(expected_property=self.state_identity, semantic_target=self.semantic_target,
                          completion_mode=self.completion_mode)
        return result


def validate_grounded_v4_claim(context: GroundedClaimContext, claim, observation, *, now=None):
    """Return existing ClaimEvidence or None; a context is issued by the host."""
    now = time.time() if now is None else now
    fields = vars(context)
    if not all(fields[key] for key in ("conversation_id", "request_id", "turn_id", "provider_id", "model_id",
                                       "contract_id", "goal_id", "purpose", "postcondition", "semantic_target",
                                       "frame_id", "v4_loop_id", "native_window_id", "window_generation")):
        return None
    if not isinstance(claim, Mapping) or claim.get("context_ref") != context.reference:
        return None
    if claim.get("status") not in {"satisfied", "not_satisfied", "inconclusive"}:
        return None
    if context.purpose in {"goal_completion", "branch_predicate", "branch_outcome", "method_use", "surface_scope"}:
        expected_value = {"satisfied": True, "not_satisfied": False, "inconclusive": None}[claim["status"]]
        if claim.get("value") is not expected_value:
            return None
    if claim.get("basis") not in {"visual", "uia"} or claim.get("coverage") not in {"complete", "partial", "unknown"}:
        return None
    if not str(claim.get("observed_state") or "").strip():
        return None
    if not v4_observation_correlates(fields, fields, observation, require_consumed=True):
        return None
    if any(observation.get(key) != fields[key] for key in ("request_id", "captured_at", "expires_at")):
        return None
    if not observation.get("consumption_ref") or not observation.get("response_id"):
        return None
    if not all(math.isfinite(value) for value in (context.captured_at, context.expires_at, now)):
        return None
    if not 0 < context.captured_at <= now <= context.expires_at:
        return None
    coverage = claim["coverage"]
    if claim["basis"] == "uia" and observation.get("uia_coverage") != "complete":
        coverage = observation.get("uia_coverage") if observation.get("uia_coverage") in {"partial", "unknown"} else "unknown"
    status = {"satisfied": ClaimStatus.PRESENT, "not_satisfied": ClaimStatus.ABSENT_VERIFIED,
              "inconclusive": ClaimStatus.UNKNOWN}[claim["status"]]
    value = copy.deepcopy(claim.get("value"))
    if context.state_identity:
        from osia.semantic_completion_v2 import OBSERVED_PROPERTIES
        observed_property = claim.get("observed_property")
        if observed_property not in OBSERVED_PROPERTIES or not isinstance(claim.get("observed_target"), str):
            return None
        if not isinstance(claim.get("observed_value"), str) or not isinstance(claim.get("event_attempt_ref"), str):
            return None
        if observed_property != context.state_identity:
            status = ClaimStatus.UNKNOWN
        if status is not ClaimStatus.UNKNOWN and claim["observed_target"] != context.semantic_target:
            return None
        if status is ClaimStatus.PRESENT and context.state_identity == "search_executed" and claim["observed_value"] != context.semantic_target:
            status = ClaimStatus.UNKNOWN
        if status is ClaimStatus.PRESENT and context.completion_mode in {"transition_result", "effect_event"} and (
            not context.attempt_ref or claim["event_attempt_ref"] != context.attempt_ref):
            status = ClaimStatus.UNKNOWN
        value = {"satisfied": value, "property": observed_property, "target": claim["observed_target"],
                 "observed_value": claim["observed_value"], "event_attempt_ref": claim["event_attempt_ref"]}
    return ClaimEvidence(claim=context.postcondition, value=value, status=status,
                         source=EvidenceSource.VISION if claim["basis"] == "visual" else EvidenceSource.UIA,
                         coverage=EvidenceCoverage(coverage), freshness=EvidenceFreshness.FRESH,
                         confidence=1.0, target_identity=context.semantic_target,
                         frame_id=context.frame_id, surface_id="v4_" + context.window_generation,
                         observed_at=context.captured_at,
                         absence_proven=status is ClaimStatus.ABSENT_VERIFIED and coverage == "complete")
