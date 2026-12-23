"""Observation-scoped targets and conservative cross-observation lineages.

These references prove neither mutation outcome nor semantic goal completion.
Only opaque lineage IDs enter mutation identity; frame refs/points do not.
"""
from dataclasses import dataclass
import hashlib
import io
import math
import secrets

from osia.computer_use_v4 import _structural_edge_map, _target_structure_validity
from osia.semantic_execution_loop_v2 import SemanticLoopError


def pixels(frame):
    from PIL import Image
    with Image.open(io.BytesIO(frame.image_bytes)) as image:
        return image.convert("RGB")


def original_pixels(frame):
    image = pixels(frame)
    if tuple(frame.source_box) != (0, 0, frame.original_width, frame.original_height):
        raise SemanticLoopError("visual_reference_requires_full_frame")
    return image.resize((frame.original_width, frame.original_height))


def valid_bounds(frame, bounds, point):
    if isinstance(bounds, dict) and set(bounds) == {"left", "top", "right", "bottom"}:
        bounds = [bounds[key] for key in ("left", "top", "right", "bottom")]
    if (not isinstance(bounds, (list, tuple)) or len(bounds) != 4
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in bounds)):
        raise SemanticLoopError("visual_target_bounds_required")
    l, t, r, b = map(float, bounds)
    if not (0 <= l < r <= frame.image_width and 0 <= t < b <= frame.image_height
            and l <= point[0] < r and t <= point[1] < b and r-l >= 4 and b-t >= 4):
        raise SemanticLoopError("visual_target_geometry_invalid")
    return l, t, r, b


def signature(frame, bounds):
    import numpy as np
    image = pixels(frame).crop(tuple(map(round, bounds)))
    edges = _structural_edge_map(image)
    if np.count_nonzero(edges) < 6:
        raise SemanticLoopError("visual_structure_unproven")
    # A descriptor of a grounded region, never a coordinate grid or effect ID.
    from PIL import Image
    normalized = Image.fromarray((edges * 255).astype("uint8")).resize((96, 72))
    return hashlib.sha256(normalized.tobytes()).hexdigest()


def overlap(a, b):
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return width * height / max(1, min((a[2]-a[0])*(a[3]-a[1]), (b[2]-b[0])*(b[3]-b[1])))


def same_scene(a, b):
    import numpy as np
    if a.window_token != b.window_token or a.image_width != b.image_width or a.image_height != b.image_height:
        return False
    if a.frame_id == b.frame_id:
        return True
    # Structural layout only: theme/RGB changes are not navigation evidence.
    x = _structural_edge_map(pixels(a).resize((192, 144)))
    y = _structural_edge_map(pixels(b).resize((192, 144)))
    total = max(1, np.count_nonzero(x | y))
    return np.count_nonzero(x & y) / total >= 0.62


@dataclass(frozen=True)
class ObservationTarget:
    reference: str
    lineage: str
    frame: object
    bounds: tuple
    point: tuple
    role_context: str
    goal_id: str
    semantic_target: str
    modality: str
    native_identity: str = ""
    potential_aliases: tuple = ()


class TargetContinuity:
    def __init__(self):
        self.targets = []
        self.descriptors = {}
        self.viewports = {}

    def _add(self, frame, bounds, point, context, goal, modality, lineage, native="", aliases=()):
        target = ObservationTarget("visual_ref_" + secrets.token_hex(12), lineage, frame, tuple(bounds), tuple(point),
                                   context, goal.goal_id, goal.semantic_target, modality, native, tuple(sorted(aliases)))
        self.targets.append(target)
        return target

    def _continuous(self, prior, frame, point):
        if prior.frame.window_token != frame.window_token:
            return False
        if not (prior.bounds[0] - 3 <= point[0] < prior.bounds[2] + 3
                and prior.bounds[1] - 3 <= point[1] < prior.bounds[3] + 3):
            return False
        if same_scene(prior.frame, frame):
            return True
        if prior.frame.original_width != frame.original_width or prior.frame.original_height != frame.original_height:
            return False
        return _target_structure_validity(prior.frame, original_pixels(frame), x=prior.point[0], y=prior.point[1])[0]

    def visual(self, frame, bounds, point, context, goal, *, native_identity=""):
        bounds = valid_bounds(frame, bounds, point)
        descriptor = signature(frame, bounds)
        if not _target_structure_validity(frame, original_pixels(frame), x=point[0], y=point[1])[0]:
            raise SemanticLoopError("visual_structure_unproven")
        candidates = []
        possible = set()
        for prior in self.targets:
            if prior.modality == "viewport" or prior.frame.window_token != frame.window_token:
                continue
            if prior.native_identity and native_identity and prior.native_identity != native_identity:
                continue
            matched = bool(native_identity and prior.native_identity == native_identity)
            matched |= overlap(prior.bounds, bounds) > 0.2 and self._continuous(prior, frame, point)
            # A returning/moved unique structural region retains its tombstone.
            matched |= descriptor in self.descriptors.get(prior.lineage, set()) and (
                overlap(prior.bounds, bounds) > 0.2 or not self._continuous(prior, frame, prior.point))
            if matched:
                if prior.native_identity != native_identity:
                    # Geometry can suggest a replay alias in either direction;
                    # it cannot establish a native/visual identity correlation.
                    possible.add(prior.lineage)
                else:
                    candidates.append(prior.lineage)
        candidates = set(candidates)
        if len(candidates) > 1:
            raise SemanticLoopError("visual_target_identity_ambiguous")
        lineage = next(iter(candidates)) if candidates else native_identity or "visual_target_" + secrets.token_hex(16)
        self.descriptors.setdefault(lineage, set()).add(descriptor)
        return self._add(frame, bounds, point, context, goal, "visual", lineage, native_identity, possible - {lineage})

    def native(self, frame, bounds, point, context, goal, identity):
        try:
            descriptor = signature(frame, bounds)
        except SemanticLoopError:
            descriptor = None  # Actual native identity does not require pixels.
        strong = {p.lineage for p in self.targets if p.native_identity == identity and p.frame.window_token == frame.window_token}
        if len(strong) > 1:
            raise SemanticLoopError("native_visual_identity_conflict")
        lineage = next(iter(strong)) if strong else identity
        # Do not merge visual/native just by label or proximity. Retain possible
        # aliases for the effect gate so changing modality cannot bypass replay.
        possible = {p.lineage for p in self.targets if not p.native_identity and p.modality == "visual"
                    and p.frame.window_token == frame.window_token
                    and (overlap(p.bounds, bounds) > 0.2 and self._continuous(p, frame, point)
                         or descriptor is not None and descriptor in self.descriptors.get(p.lineage, set()))}
        if descriptor is not None:
            self.descriptors.setdefault(lineage, set()).add(descriptor)
        return self._add(frame, bounds, point, context, goal, "native", lineage, identity), possible - {lineage}

    def viewport(self, frame, bounds, point, context, goal):
        bounds = valid_bounds(frame, bounds, point)
        # Scroll acts on the observed window viewport. New frames cannot rename
        # an unresolved scroll. Direction/amount remain the primitive payload.
        lineage = self.viewports.setdefault(frame.window_token, "visual_viewport_" + secrets.token_hex(16))
        return self._add(frame, bounds, point, context, goal, "viewport", lineage)

    @staticmethod
    def current(target, frame, goal):
        return bool(target.frame is frame and target.goal_id == goal.goal_id
                    and target.semantic_target == goal.semantic_target and target.role_context)
