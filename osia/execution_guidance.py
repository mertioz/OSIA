"""Small turn-scoped advisory guidance derived from existing execution state."""

from __future__ import annotations

import contextvars
import hashlib
import json
import re
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence


_GUIDANCE_ENABLED = contextvars.ContextVar(
    "osia_execution_guidance_enabled", default=True,
)


def _normalized(value: object) -> str:
    text = " ".join(str(value or "").casefold().split())
    return "".join(
        char for char in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(char)
    )


@dataclass(frozen=True)
class GuidanceHint:
    hint_id: str
    text: str
    priority: int


@dataclass(frozen=True)
class GuidanceBundle:
    hint_ids: tuple[str, ...] = ()
    rendered_text: str = ""
    fingerprint: str = ""
    approximate_tokens: int = 0

    @property
    def useful(self) -> bool:
        return bool(self.hint_ids and self.rendered_text)

    def diagnostic(self) -> dict[str, object]:
        return {
            "hint_ids": list(self.hint_ids),
            "fingerprint": self.fingerprint,
            "approximate_tokens": self.approximate_tokens,
        }


_HINT_REGISTRY = {
    "implicit_steps": GuidanceHint(
        "implicit_steps",
        "Infer only the necessary in-scope intermediate steps from current state; the user need not enumerate every UI action.",
        70,
    ),
    "application_scope": GuidanceHint(
        "application_scope",
        "Keep actions inside the required application and surface unless the user explicitly requests another application or the web.",
        90,
    ),
    "structured_capability": GuidanceHint(
        "structured_capability",
        "Prefer an available authoritative structured or direct capability when it can perform or prove the current step.",
        50,
    ),
    "visual_capability": GuidanceHint(
        "visual_capability",
        "When structured state is insufficient and Computer Use V4 is available, use the current exact frame and report its grounded checkpoint result.",
        55,
    ),
    "navigation_checkpoint": GuidanceHint(
        "navigation_checkpoint",
        "After navigation or a material scene change, take a fresh read-only observation before choosing the next target.",
        35,
    ),
    "safe_batch": GuidanceHint(
        "safe_batch",
        "Batch a stable field click with typing when no new visual decision is needed.",
        25,
    ),
    "conditional_state": GuidanceHint(
        "conditional_state",
        "For this conditional step, inspect current state and execute exactly the supported branch; never guess or require both branches.",
        10,
    ),
    "grounded_completion": GuidanceHint(
        "grounded_completion",
        "Do not claim completion or an already-active state without current grounded evidence for this node.",
        40,
    ),
    "sensitive_boundary": GuidanceHint(
        "sensitive_boundary",
        "Treat any purchase, submission, send, deletion, publication, or scope expansion as a consequential effect: act only on grounded evidence and never duplicate it without reconciliation.",
        5,
    ),
}


def _active_node(strategy):
    if strategy is None or getattr(strategy, "succeeded", False):
        return None
    try:
        return strategy.goal
    except Exception:
        return None


def _is_web_node(node) -> bool:
    application = _normalized(getattr(node, "required_application", ""))
    source = _normalized(getattr(node, "source_clause", ""))
    return bool(
        application in {"browser", "brave", "chrome", "edge", "firefox"}
        or re.search(r"\b(?:web|website|browser|google|bing)\b", source)
    )


def _is_safe_batch_node(node) -> bool:
    source = _normalized(getattr(node, "source_clause", ""))
    click = re.search(
        r"\b(?:click|select|activate|clique|selectionne|active)\b", source,
    )
    typed = re.search(
        r"\b(?:type|enter|write|saisis|ecris|tape)\b", source,
    )
    return bool(click and typed and click.start() < typed.start())


def _is_sensitive_node(node) -> bool:
    source = _normalized(" ".join((
        str(getattr(node, "source_clause", "") or ""),
        str(getattr(node, "target_object", "") or ""),
    )))
    return bool(re.search(
        r"\b(?:purchase|buy|checkout|payment|send|submit|delete|remove|"
        r"publish|post|share|account|legal|acheter|achat|paiement|envoyer|"
        r"soumettre|supprimer|publier|partager|compte|juridique)\b",
        source,
    ))


def _high_level_outcome(node) -> bool:
    source = _normalized(getattr(node, "source_clause", ""))
    return bool(
        str(getattr(node, "requested_action", "")) in {"open", "create"}
        and not re.search(
            r"\b(?:click|type|press|select|clique|tape|saisis|appuie)\b",
            source,
        )
    )


def build_execution_guidance(
    strategy,
    *,
    provider_id: str,
    model_id: str,
    available_capabilities: Iterable[str] = (),
    vision_supported: bool | None = None,
    permission_mode: str = "",
    enabled: bool | None = None,
) -> GuidanceBundle:
    """Build zero to five immutable advisory hints without changing state."""

    active = _GUIDANCE_ENABLED.get() if enabled is None else bool(enabled)
    node = _active_node(strategy)
    if not active or node is None:
        return GuidanceBundle()
    node_source = _normalized(getattr(node, "source_clause", ""))
    if (
        str(getattr(node, "requested_action", "")) == "observe"
        and not re.search(
            r"\b(?:in|inside|dans|sur|web|browser|visually|visuellement)\b",
            node_source,
        )
    ):
        return GuidanceBundle()
    capabilities = frozenset(
        str(item or "") for item in available_capabilities if str(item or "")
    )
    if vision_supported is None:
        try:
            from osia.model_capabilities import effective_route_capabilities

            vision_supported = effective_route_capabilities(
                provider_id, model_id,
            ).vision_supported
        except Exception:
            vision_supported = None
    web_node = _is_web_node(node)
    desktop_node = bool(
        not web_node
        and (
            getattr(node, "required_application", "")
            or getattr(node, "required_surface", "")
        )
    )
    structured_available = bool(capabilities.intersection({
        "inspect_desktop_surfaces", "activate_desktop_surface",
        "steam_game_state", "web_state", "inspect_browser_page",
    }))
    v4_available = bool(
        vision_supported is True
        and {"computer_screenshot", "computer_observation"}.issubset(
            capabilities
        )
        and capabilities.intersection({
            "computer_click", "computer_type", "computer_actions",
        })
    )
    selected: list[GuidanceHint] = []

    def add(hint_id: str) -> None:
        hint = _HINT_REGISTRY[hint_id]
        if hint not in selected:
            selected.append(hint)

    if getattr(node, "conditional_mode", ""):
        add("conditional_state")
    if _is_sensitive_node(node):
        add("sensitive_boundary")
    if _is_safe_batch_node(node):
        add("safe_batch")
    if desktop_node:
        add("application_scope")
    contextual_capability_choice = bool(
        desktop_node
        or web_node
        or getattr(node, "conditional_mode", "")
        or _is_safe_batch_node(node)
        or _high_level_outcome(node)
    )
    if structured_available and contextual_capability_choice:
        add("structured_capability")
    if v4_available and not web_node:
        add("visual_capability")
    if (
        str(getattr(node, "requested_action", "")) in {
            "open", "navigate", "activate",
        }
        and not getattr(node, "conditional_mode", "")
    ):
        add("navigation_checkpoint")
    if _high_level_outcome(node):
        add("implicit_steps")
    if (
        getattr(node, "requires_execution", False)
        and (
            getattr(node, "conditional_mode", "")
            or _is_sensitive_node(node)
        )
    ):
        add("grounded_completion")

    selected = sorted(selected, key=lambda item: (item.priority, item.hint_id))[:5]
    if not selected:
        return GuidanceBundle()
    lines = [
        "<execution_guidance>",
        "Advisory only; no authority over execution or evidence.",
        *(f"- {item.text}" for item in selected),
        "</execution_guidance>",
    ]
    rendered = "\n".join(lines)
    ids = tuple(item.hint_id for item in selected)
    fingerprint_material = {
        "hint_ids": ids,
        "node_id": str(getattr(node, "node_id", "") or ""),
        "provider_id": str(provider_id or ""),
        "model_id": str(model_id or ""),
        "vision_supported": vision_supported,
        "permission_mode": str(permission_mode or ""),
    }
    fingerprint = hashlib.sha256(json.dumps(
        fingerprint_material,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")).hexdigest()[:24]
    return GuidanceBundle(
        hint_ids=ids,
        rendered_text=rendered,
        fingerprint=fingerprint,
        approximate_tokens=max(1, (len(rendered) + 3) // 4),
    )


def insert_execution_guidance_message(
    messages: Sequence[Mapping[str, object]],
    bundle: GuidanceBundle,
) -> list[dict]:
    """Replace prior turn guidance and keep the actual user request last."""

    cleaned = [
        dict(message) for message in messages
        if not (
            isinstance(message, Mapping)
            and message.get("_execution_guidance") is True
        )
    ]
    if not bundle.useful:
        return cleaned
    insert_at = len(cleaned)
    for index in range(len(cleaned) - 1, -1, -1):
        message = cleaned[index]
        if message.get("role") == "user" and not message.get("_internal"):
            insert_at = index
            break
    cleaned.insert(insert_at, {
        "role": "user",
        "_internal": True,
        "_execution_guidance": True,
        "content": bundle.rendered_text,
    })
    return cleaned


@contextmanager
def execution_guidance_scope(enabled: bool):
    token = _GUIDANCE_ENABLED.set(bool(enabled))
    try:
        yield
    finally:
        _GUIDANCE_ENABLED.reset(token)


def guidance_registry_ids() -> tuple[str, ...]:
    return tuple(sorted(_HINT_REGISTRY))


__all__ = [
    "GuidanceBundle",
    "GuidanceHint",
    "build_execution_guidance",
    "execution_guidance_scope",
    "guidance_registry_ids",
    "insert_execution_guidance_message",
]
