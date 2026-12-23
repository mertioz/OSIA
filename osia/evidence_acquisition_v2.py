"""One ephemeral, materially different observation for a pending V2 goal.

No input, truth inference, persistence or new window/frame authority.
"""
from dataclasses import dataclass, replace
import hashlib
import io
import secrets
import time


def refine_frame(frame, *, maximum=2048):
    """Zoom the full current view, retaining context, capture age and mapping."""
    from PIL import Image
    scale = min(2.0, maximum / max(frame.image_width, frame.image_height))
    if scale < 1.5:
        return None
    with Image.open(io.BytesIO(frame.image_bytes)) as opened:
        pixels = opened.convert("RGB").resize((round(frame.image_width*scale), round(frame.image_height*scale)), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    pixels.save(output, format="PNG")
    png = output.getvalue()
    return replace(frame, frame_id="v4refine_"+secrets.token_hex(12), parent_frame_id=frame.frame_id,
        image_width=pixels.width, image_height=pixels.height, image_bytes=png,
        image_sha256=hashlib.sha256(png).hexdigest(), capture_method="v2_read_only_context_refinement")


@dataclass(frozen=True)
class EvidenceAcquisition:
    reference: str
    goal_id: str
    epoch: int
    frame: object
    view: object
    purposes: frozenset
    before: object = None
    attempt_ref: str = ""
    primary: bool = False

    def safe_dict(self):
        return {"reference": self.reference, "strategy": "bound_interaction_context" if self.primary else "context_refinement", "goal_id": self.goal_id,
            "source_frame_id": self.frame.frame_id, "source_image_sha256": self.frame.image_sha256,
            "view_frame_id": self.view.frame_id, "view_image_sha256": self.view.image_sha256,
            "view_dimensions": [self.view.image_width, self.view.image_height],
            "purposes": sorted(self.purposes), "before_frame_id": self.before.frame_id if self.before else "",
            "before_image_sha256": self.before.image_sha256 if self.before else "", "attempt_ref": self.attempt_ref,
            "instruction": "The first image remains the coordinate/frame authority. The refined current image provides extra legibility/context. A supplied before image is historical evidence of the bound interaction, never current state. Input delivery does not prove application effect."}


def acquire(frame, goal, epoch, purposes, *, before=None, attempt_ref="", now=None):
    now = time.time() if now is None else now
    if now > frame.expires_at:
        return None
    if before is not None and ("method_use" not in purposes or before.window_token != frame.window_token
        or (before.turn_id, before.provider, before.model) != (frame.turn_id, frame.provider, frame.model)
        or before.captured_at > frame.captured_at or now > before.expires_at or not attempt_ref):
        before = None
    view = refine_frame(frame)
    if view is None:
        if before is None or before.image_sha256 == frame.image_sha256:
            return None
        # At the image-size ceiling, a different bound pre-interaction view is
        # still new evidence. Do not manufacture novelty by re-encoding pixels.
        view = frame
    return EvidenceAcquisition("acquire_"+secrets.token_hex(12), goal.goal_id, epoch, frame, view,
        frozenset(purposes), before, attempt_ref if before else "")


def interaction_context(frame, goal, epoch, before, attempt_ref):
    """Use already-owned causal evidence on the first method-use reading."""
    plan = acquire(frame, goal, epoch, {"method_use"}, before=before, attempt_ref=attempt_ref)
    if plan is None or plan.before is None or plan.before.image_sha256 == frame.image_sha256:
        return None
    return replace(plan, view=frame, primary=True)
