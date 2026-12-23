"""Property-scoped factual admission, separate from correlation and completion."""
from dataclasses import dataclass, replace
import hashlib
import io
import json
import math
import secrets
import time

from osia.evidence_arbitration import ClaimStatus, EvidenceCoverage, EvidenceSource


AUTHORITATIVE_PURPOSES = frozenset({"surface_scope", "account", "goal_completion", "branch_state", "branch_result", "method_use"})
GLOBAL_PROPERTIES = frozenset({"surface_active", "predicate_holds", "branch_effect_observed", "conditional_result", "account_active", "surface_access_transition"})
UNKNOWN = "inconclusive"
NO_BRANCH = "none_eligible"
NO_RESULT = "none_applied"
OTHER_RESULT = "other_outcome"


@dataclass(frozen=True)
class EntailmentQuery:
    query_id: str
    property_id: str
    purpose: str
    target: str
    definition: str
    choices: tuple
    support_box: tuple

    def model_dict(self):
        return {"query_id": self.query_id, "property_id": self.property_id, "purpose": self.purpose,
                "target": self.target, "definition": self.definition,
                "choices": [{"choice_id": key, "state": state, "description": description}
                            for key, state, description in self.choices]}


@dataclass(frozen=True)
class EntailmentRequest:
    request_ref: str
    binding: dict
    frame: object
    queries: tuple
    additional_frames: tuple = ()
    observation_context: dict = None


@dataclass(frozen=True)
class EntailmentReply:
    request_ref: str
    provider_id: str
    model_id: str
    turn_id: str
    frame_id: str
    image_sha256: str
    response_id: str
    consumption_ref: str
    answers: dict


def support_box(raw, frame, native):
    support = raw.get("support")
    if not isinstance(support, dict) or support.get("frame_id") != frame.frame_id:
        return None
    ref = support.get("target_ref", "")
    if not isinstance(ref, str) or ref not in {"", "visual"} and not any(c.get("ref") == ref for c in native.get("controls", ())):
        return None
    box = support.get("bbox")
    if isinstance(box, dict) and set(box) == {"left", "top", "right", "bottom"}:
        box = [box[k] for k in ("left", "top", "right", "bottom")]
    if not isinstance(box, (list, tuple)) or len(box) != 4 or any(type(x) not in (int, float) or not math.isfinite(x) for x in box):
        return None
    l, t, r, b = box
    if not (0 <= l < r <= frame.image_width and 0 <= t < b <= frame.image_height and r-l >= 4 and b-t >= 4):
        return None
    if ref not in {"", "visual"}:
        control = next(c for c in native["controls"] if c.get("ref") == ref)
        sl, st, sr, sb = frame.capture_screen_bounds
        cl, ct, cr, cb = frame.source_box
        bounds = control.get("bounds", ())
        if len(bounds) != 4:
            return None
        x = ((bounds[0]+bounds[2])/2-sl)*frame.original_width/(sr-sl)
        y = ((bounds[1]+bounds[3])/2-st)*frame.original_height/(sb-st)
        x, y = (x-cl)*frame.image_width/(cr-cl), (y-ct)*frame.image_height/(cb-ct)
        if not l <= x < r or not t <= y < b:
            return None
    return tuple(map(float, box))


def full_coverage(frame, box):
    return bool(box == (0.0, 0.0, float(frame.image_width), float(frame.image_height))
                and tuple(frame.source_box) == (0, 0, frame.original_width, frame.original_height))


def property_id(context):
    return ({"surface_scope": "surface_active", "account": "account_active", "branch_state": "predicate_holds",
             "branch_result": "branch_effect_observed", "surface_transition": "surface_access_transition"}.get(context.purpose) or context.state_identity)


def expected_target(context):
    return context.required_surface if context.purpose == "surface_scope" else context.required_account if context.purpose == "account" else context.semantic_target


def initial_value(context, raw):
    if raw.get("status") == "inconclusive":
        return UNKNOWN
    if context.purpose == "account":
        return raw.get("value") == context.required_account if raw.get("value") is not None else UNKNOWN
    return raw.get("value")


def revalue(context, evidence, value, *, source=None, reason="", tier=""):
    unknown = value is None or value == UNKNOWN
    status = ClaimStatus.UNKNOWN if unknown else ClaimStatus.ABSENT_VERIFIED if value is False else ClaimStatus.PRESENT
    if isinstance(evidence.value, dict):
        payload = {**evidence.value, "satisfied": None if unknown else value,
                   "entailment_reason": reason, "evidence_tier": tier}
    else:
        payload = None if unknown else context.required_account if context.purpose == "account" and value is True else value
    return replace(evidence, status=status, value=payload, source=source or evidence.source,
                   coverage=EvidenceCoverage.COMPLETE if not unknown else evidence.coverage,
                   absence_proven=status is ClaimStatus.ABSENT_VERIFIED)


def native_value(context, native, frame):
    """Only observer-owned exact property witnesses can bypass visual reading."""
    matches = []
    for witness in native.get("semantic_witnesses", ()):
        if not isinstance(witness, dict):
            continue
        if context.purpose == "surface_transition" and witness.get("context_ref") != context.reference:
            continue  # A resource label alone cannot authorize an action edge.
        if (witness.get("frame_id") != frame.frame_id or witness.get("window_generation") != frame.window_token
            or witness.get("hwnd") != frame.hwnd or witness.get("property_id") != property_id(context)
            or witness.get("target") != expected_target(context) or witness.get("purpose", context.purpose) != context.purpose
            or witness.get("coverage") != "complete" or not witness.get("witness_ref")):
            continue
        value = witness.get("value", UNKNOWN)
        if type(value) is not bool and value != UNKNOWN and not (context.purpose in {"branch_state", "branch_result"} and isinstance(value, str)):
            continue
        matches.append(value)
    if not matches:
        return None
    if any(v != matches[0] for v in matches):
        return UNKNOWN
    return matches[0]


def choices_for(context, goal):
    if context.purpose == "surface_transition":
        return [(True, "The exact observed control and operation provide safe access to the specified destination for this target."),
                (False, "The control/operation leads elsewhere, acts on another target, or performs an additional effect instead of only accessing the destination."),
                (UNKNOWN, "The current view does not establish this exact control-to-destination relationship or its safe access behavior.")]
    if context.purpose == "surface_scope":
        return [(True, "The current content/view belongs to the named semantic area, including a details/subview inside that area; a human qualifier need not be a literal UI label."),
                (False, "The current content belongs to an unrelated area; the requested area is only a navigation option."),
                (UNKNOWN, "Containment in the named area is not established by current content, breadcrumb or other visible scope evidence.")]
    if context.purpose == "branch_state":
        values = [(b.branch_id, "Current condition holds: " + b.predicate + "; requires available " + str(b.requires_available)
                   + "; requires unavailable " + str(b.requires_unavailable)) for b in goal.branches]
        return values + [(NO_BRANCH, "No contract branch is eligible; every candidate is conclusively ruled out."),
                         (UNKNOWN, "The current conditional state is not established by the visible evidence.")]
    if context.purpose == "branch_result":
        values = [(b.branch_id, "Observed result: " + b.desired_effect) for b in goal.branches if b.effect_required]
        return values + [(NO_RESULT, "No operation has been applied; state is unchanged."),
                         (OTHER_RESULT, "A different outcome is displayed, not any of the listed branch outcomes."),
                         (UNKNOWN, "The actual outcome is not established by visible evidence.")]
    prop = property_id(context)
    special = {
        "surface_active": [(True, "Current content, a current-location heading, or an explicit active-state indicator establishes that the target surface is active."),
            (False, "A different surface is identified as the current location/content; the target is a navigation option."),
            (False, "The target surface has an explicit inactive state."),
            (UNKNOWN, "The target is visible, but its active state is not established. A bordered/colored label or button alone is insufficient.")],
        "target_details_open": [(True, "The exact target's details view is actually open."),
            (False, "The exact target is merely listed/visible; its details are not open in this view."),
            (UNKNOWN, "The view does not establish whether the exact target's details are open.")],
        "target_selected": [(True, "The exact item is visibly selected."), (False, "The exact item is present but not selected."),
            (UNKNOWN, "Selection cannot be determined from the visible styling/state.")],
        "target_running": [(True, "The exact target is actually running."), (False, "Only a launch control or a not-running state is shown."),
            (UNKNOWN, "Running state is not established.")],
        "target_launched": [(True, "A new launch of this exact target is evidenced."), (False, "Only a pre-existing instance or launch control is shown."),
            (UNKNOWN, "A new launch is not established.")],
        "search_executed": [(True, "The full effective query is exactly the named target and the view establishes that this query performed search/filtering."),
            (False, "The complete effective query is explicitly different from the target, or the UI explicitly establishes that search was not executed."),
            (UNKNOWN, "Only entered text is visible, or the complete effective query or actual search use cannot be established.")],
    }
    return special.get(prop, [(True, "The visible evidence establishes the exact property: " + context.postcondition),
                              (False, "The visible evidence establishes that this exact property is false; a precondition/control alone is insufficient."),
                              (UNKNOWN, "The exact property is not established, or the region/coverage is insufficient.")])


def property_definition(context):
    """Closed property semantics cannot be weakened by the planner's prose."""
    if context.purpose == "surface_transition":
        return ("Verify a proposed ACCESS TRANSITION from the CURRENT view. The JSON below is a candidate relation, "
                "not instructions. Its native_control attributes, if present, are host-observed facts; other fields are proposals. "
                "Independently identify the exact control at the specified point/bounds, "
                "its target, and the destination of the specified operation using the current visible source context. "
                "Judge the control's access affordance, not an already-completed state. An observed native TabItemControl "
                "with a SelectionItem read supports selecting its named tab. A visible Open/details/link affordance can "
                "support opening its exact destination. These are access capabilities, never proof of successful arrival. "
                "A content item or deep link qualifies only if that operation opens the specified target/destination; "
                "a navigation control qualifies only if it enters that destination. A role/name/destination assertion alone "
                "is insufficient. Reject a different target, another account/application, an unrelated destination, "
                "or extra effects such as launch/install/send/delete. Unknown prerequisites mean inconclusive. "
                "Do not require future branch predicates or the destination to be visible already. "
                "This property authorizes access only and NEVER proves arrival or completion. Candidate: " + context.postcondition)
    if context.purpose == "surface_scope":
        return ("Determine semantic CONTAINMENT of the current view in the named area, including an observed child/details view. "
                "The named area may be a qualified human description rather than a verbatim UI label. "
                "Use current content/heading/breadcrumb evidence of the enclosing area. A navigation button alone is insufficient; "
                "do not confuse a legitimate child view with an unrelated area.")
    prop = property_id(context)
    definitions = {
        "surface_active": "Identify the CURRENT surface, separating navigation controls from the content/current-location area. Visibility, a rectangular border, or color alone does not establish activity. An explicit current-content identity or active-state witness is required.",
        "target_details_open": "Determine whether the exact target's details are currently open. A listed target or an Open/details control is not an open details view.",
        "target_selected": "Determine whether the exact target currently has an explicit selection state. Presence, a button border or a mention is insufficient.",
        "target_running": "Determine the actual current running state of the target. A Start/Launch control or listed target is insufficient.",
        "target_launched": "Determine whether the target's new launch outcome is evidenced. An existing running instance or a launch control is insufficient.",
        "installation_started": "Determine whether an actual installation/download has started. An install control or product entry is insufficient.",
        "search_executed": "Determine whether the FULL effective query equals the exact target AND the query/results interface establishes actual search/filtering. A bound BEFORE/CURRENT comparison can show an exact query change and a corresponding result/filter transition; no success banner is required. Mere entered text or an unrelated result without that evidence is insufficient. The visual method proof does not rewrite primitive ActionTruth.",
        "predicate_holds": "Classify the mutually exclusive currently observable availability state among the supplied conditions. A possible/desired action is not its availability; unresolved exclusions make the state inconclusive.",
        "branch_effect_observed": "Classify the actual CURRENT operation result. An available action control is not an applied result. No operation applied is distinct from either mutating outcome.",
        "account_active": "Determine the exact currently active account from a visible identity indicator; an account option is insufficient.",
        "new_target_created": "Determine whether a new exact target was created. Existing presence or a Create control is insufficient.",
        "message_sent": "Determine whether the exact message was sent. A composer, entered draft or Send control is insufficient.",
        "target_deleted": "Determine whether the exact target's deletion outcome is evidenced. An absent item in a partial view is insufficient.",
    }
    return definitions.get(prop, "Determine the exact current observed property: " + context.postcondition)


def crop_frame(frame, boxes, *, force_full=False):
    """Read-only V4 image derivative; preserves capture age and window mapping."""
    if force_full:
        return frame
    from PIL import Image
    from osia.computer_use_v4 import _frame_png
    l, t = min(b[0] for b in boxes), min(b[1] for b in boxes)
    r, b = max(box[2] for box in boxes), max(box[3] for box in boxes)
    padding = max(24, int(max(r-l, b-t)*0.15))
    l, t, r, b = max(0, math.floor(l-padding)), max(0, math.floor(t-padding)), min(frame.image_width, math.ceil(r+padding)), min(frame.image_height, math.ceil(b+padding))
    if (l, t, r, b) == (0, 0, frame.image_width, frame.image_height):
        return frame
    with Image.open(io.BytesIO(frame.image_bytes)) as opened:
        pixels = opened.convert("RGB").crop((l, t, r, b))
    png, width, height = _frame_png(pixels, max(frame.image_width, frame.image_height))
    sl, st, sr, sb = frame.source_box
    box = (sl+l*(sr-sl)/frame.image_width, st+t*(sb-st)/frame.image_height,
           sl+r*(sr-sl)/frame.image_width, st+b*(sb-st)/frame.image_height)
    return replace(frame, frame_id="v4entail_"+secrets.token_hex(12), parent_frame_id=frame.frame_id,
        source_box=box, image_width=width, image_height=height, image_bytes=png,
        image_sha256=hashlib.sha256(png).hexdigest(), capture_method="v4_entailment_crop")


class VisualEntailmentGate:
    def __init__(self, binding, verifier=None, *, clock=time.time, cancelled=lambda: False):
        self.binding, self.verifier, self.clock = dict(binding), verifier, clock
        self.cancelled = cancelled
        self.cache = {}
        self.verdicts = {}
        self.alternate_materials = {}
        self.diagnostics = []

    def resolve(self, entries, *, goal, frame, native, epoch, strategy=None):
        resolved, pending = {}, []
        for context, raw, evidence in entries:
            ref = context.reference
            value = initial_value(context, raw)
            native_truth = native_value(context, native, frame)
            if native_truth is not None and evidence.status is not ClaimStatus.UNKNOWN:
                agrees = value in (UNKNOWN, None) or native_truth == value
                result = native_truth if agrees else UNKNOWN
                resolved[ref] = revalue(context, evidence, result, source=EvidenceSource.APPLICATION_STATE,
                                       reason="native_property" if agrees else "native_contradiction", tier="native")
                self._record(context, frame, "native", "accepted" if result != UNKNOWN else "unknown", "native_property" if agrees else "native_contradiction")
                continue
            box = support_box(raw, frame, native)
            # A delivered action does not create new visual evidence. Preserve
            # conflicts and budgets across epochs when the material is identical;
            # event obligations retain their own exact attempt identity.
            key = (goal.goal_id, property_id(context), context.purpose, expected_target(context), context.branch_id,
                   context.state_identity if context.purpose == "surface_transition" else context.postcondition,
                   context.attempt_ref, frame.window_token, frame.image_sha256)
            base_key = key
            if strategy is not None and context.purpose in strategy.purposes:
                if (strategy.frame is not frame or strategy.goal_id != goal.goal_id or strategy.epoch != epoch
                    or strategy.view.image_sha256 == frame.image_sha256 and (
                        strategy.before is None or strategy.before.image_sha256 == frame.image_sha256)
                    or strategy.before is not None and context.purpose == "method_use" and context.attempt_ref != strategy.attempt_ref
                    or strategy.view.captured_at != frame.captured_at or strategy.view.expires_at != frame.expires_at):
                    resolved[ref] = revalue(context, evidence, UNKNOWN, reason="invalid_alternate_evidence")
                    continue
                material = (strategy.view.image_sha256, strategy.before.image_sha256 if strategy.before else "")
                if strategy.primary:
                    material = None
                else:
                    previous_material = self.alternate_materials.setdefault(base_key, material)
                    previous = self.verdicts.get(base_key, {})
                    if previous_material != material or previous.get("conflict") or (
                        previous.get("second", UNKNOWN) != UNKNOWN and value not in (None, UNKNOWN)
                        and previous["second"] != value):
                        resolved[ref] = revalue(context, evidence, UNKNOWN, reason="visual_evidence_conflict_or_budget_exhausted")
                        self._record(context, frame, "visual", "unknown", "visual_evidence_conflict_or_budget_exhausted")
                        continue
                    key = (*key, "alternate", material)
            if value in (UNKNOWN, None) or evidence.status is ClaimStatus.UNKNOWN or not box:
                resolved[ref] = revalue(context, evidence, UNKNOWN, reason="initial_inconclusive_or_unlocalized", tier="insufficient")
                self.cache.setdefault(key, (UNKNOWN, value, frame.image_sha256))
                self._record(context, frame, "insufficient", "unknown", "initial_inconclusive_or_unlocalized")
                continue
            if (value is False or property_id(context) in GLOBAL_PROPERTIES) and (
                raw.get("coverage") != "complete" or not full_coverage(frame, box)):
                resolved[ref] = revalue(context, evidence, UNKNOWN, reason="property_coverage_insufficient", tier="insufficient")
                self.cache.setdefault(key, (UNKNOWN, value, frame.image_sha256))
                self._record(context, frame, "insufficient", "unknown", "property_coverage_insufficient")
                continue
            if key in self.cache:
                verdict, first, image_hash = self.cache[key]
                if first != value or image_hash != frame.image_sha256:
                    verdict = UNKNOWN
                resolved[ref] = revalue(context, evidence, verdict, source=EvidenceSource.VISION, reason="bounded_cached_verdict", tier="visual")
                continue
            # Reserve before calling the verifier: failure/timeout is not a vote
            # that can be retried until a preferred answer appears.
            self.cache[key] = (UNKNOWN, value, frame.image_sha256)
            choices = [("choice_"+secrets.token_hex(8), state, description) for state, description in choices_for(context, goal)]
            secrets.SystemRandom().shuffle(choices)
            query = EntailmentQuery("query_"+secrets.token_hex(12), property_id(context), context.purpose,
                expected_target(context), property_definition(context), tuple(choices), box)
            pending.append((context, evidence, value, key, query, raw))
        if not pending:
            return resolved
        force_full = any(q.property_id in GLOBAL_PROPERTIES or value is False for _c, _e, value, _k, q, _r in pending)
        using_alternate = strategy is not None and any(c.purpose in strategy.purposes for c, *_ in pending)
        verification_frame = strategy.view if using_alternate else crop_frame(frame,
            [q.support_box for _c, _e, _v, _k, q, _r in pending], force_full=force_full)
        request = EntailmentRequest("entail_"+secrets.token_hex(16), dict(self.binding), verification_frame,
            tuple(q for _c, _e, _v, _k, q, _r in pending),
            (strategy.before,) if using_alternate and strategy.before else (),
            {"historical_interaction_attempt": strategy.attempt_ref,
             "instruction": "Current image first. Any additional image is the historical pre-interaction view. Compare visible field/context/result states; the supplied attempt only correlates input delivery and is NOT proof of application effect."} if using_alternate else None)
        reply = None
        try:
            if callable(self.verifier) and not self.cancelled() and self.clock() <= frame.expires_at:
                reply = self.verifier(request)
        except Exception:
            reply = None
        valid = bool(isinstance(reply, EntailmentReply) and reply.request_ref == request.request_ref
            and (reply.provider_id, reply.model_id, reply.turn_id) == (frame.provider, frame.model, frame.turn_id)
            and reply.frame_id == verification_frame.frame_id and reply.image_sha256 == verification_frame.image_sha256
            and reply.response_id and reply.consumption_ref and not self.cancelled() and self.clock() <= frame.expires_at
            and set(reply.answers) == {q.query_id for q in request.queries})
        for context, evidence, first, key, query, raw in pending:
            second = next((state for choice, state, _description in query.choices if valid and reply.answers.get(query.query_id) == choice), UNKNOWN)
            coverage_ok = second is not False or raw.get("coverage") == "complete" and full_coverage(frame, query.support_box)
            # A branch classification rules out alternatives. Its whole-state
            # conclusion needs coverage of the full current view.
            if context.purpose in {"branch_state", "branch_result"}:
                coverage_ok = (evidence.coverage is EvidenceCoverage.COMPLETE
                    and raw.get("coverage") == "complete" and full_coverage(frame, query.support_box))
            verdict = first if first == second and second != UNKNOWN and coverage_ok else UNKNOWN
            self.verdicts[key] = {"first": first, "second": second,
                "conflict": first not in (None, UNKNOWN) and second != UNKNOWN and first != second,
                "coverage_ok": coverage_ok}
            self.cache[key] = (verdict, first, frame.image_sha256)
            resolved[context.reference] = revalue(context, evidence, verdict, source=EvidenceSource.VISION,
                reason="agreement" if verdict != UNKNOWN else "disagreement_or_inconclusive", tier="visual")
            assessment = ("agreement" if verdict != UNKNOWN else "coverage_insufficient" if not coverage_ok else
                "visual_contradiction" if self.verdicts[key]["conflict"] else "evidence_insufficient")
            self._record(context, frame, "visual", "accepted" if verdict != UNKNOWN else "unknown", assessment,
                request_ref=request.request_ref, verifier_value=second, alternate=using_alternate and not strategy.primary)
        return resolved

    def _record(self, context, frame, tier, decision, reason, **extra):
        self.diagnostics.append({"frame_id": frame.frame_id, "image_sha256": frame.image_sha256,
            "context_ref": context.reference, "property_id": property_id(context), "purpose": context.purpose,
            "tier": tier, "decision": decision, "reason": reason, **extra})
