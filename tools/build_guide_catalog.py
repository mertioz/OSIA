"""Build the Desktop slideshow and preserve legacy progress IDs offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from osia.desktop_guide import SLIDES  # noqa: E402
from osia.guide_content import (  # noqa: E402
    CATEGORIES,
    CATEGORY_ADVANCED,
    CATEGORY_ESSENTIAL,
    CATEGORY_MASTERY,
    LESSONS_BY_ID,
    GuideLesson,
)

SCHEMA_VERSION = 4
CONTENT_VERSION = 4
CATALOG_PATH = ROOT / "assets" / "guide" / "catalog.v4.json"

Localized = dict[str, str]


def _l(en: str, fr: str) -> Localized:
    return {"en": en, "fr": fr}


ESSENTIAL_SPLITS = {
    "essential.what-is-osia": [
        ("essential.osia-role", _l("OSIA works from your PC", "OSIA fonctionne depuis votre PC")),
        ("essential.requirements", _l("What OSIA needs", "Ce dont OSIA a besoin")),
    ],
    "essential.answer-methods": [
        ("essential.ai-route", _l("Start with a local model", "Commencer avec un modèle local")),
    ],
    "essential.chatgpt-account": [
        ("essential.chatgpt-account", _l("Connect a ChatGPT Account", "Connecter un compte ChatGPT")),
    ],
    "essential.api-key": [
        ("essential.api-key", _l("Add an API key", "Ajouter une clé API")),
    ],
    "essential.mobile-pairing": [
        ("essential.pairing-prepare", _l("Prepare to pair", "Préparer l’association")),
        ("essential.pairing-token", _l("Find the pairing token", "Trouver le jeton d’association")),
        ("essential.pairing-connect", _l("Connect the phone", "Connecter le téléphone")),
        ("essential.pairing-trust", _l("Know what Connected means", "Comprendre l’état Connecté")),
    ],
    "essential.menu-tour": [
        ("essential.pc-settings-map", _l("Find your settings", "Retrouver ses paramètres")),
        ("essential.pc-navigation", _l("Move around OSIA PC", "Naviguer dans OSIA PC")),
        ("essential.mobile-navigation", _l("Move around OSIA Mobile", "Naviguer dans OSIA Mobile")),
    ],
    "essential.first-requests": [
        ("essential.first-request", _l("Make the first request", "Faire la première demande")),
        ("essential.review-actions", _l("Review before action", "Vérifier avant une action")),
        ("essential.voice", _l("Voice is optional", "La voix est facultative")),
    ],
    "essential.ready": [
        ("essential.reconnect", _l("Reconnect calmly", "Se reconnecter sereinement")),
        ("essential.ready", _l("You are ready", "Vous êtes prêt")),
    ],
}

MASTERY_SPLITS = {
    "mastery.mental-model": [
        ("mastery.pc-authority", _l("The PC is the authority", "Le PC fait autorité")),
    ],
    "mastery.conversations-turns": [
        ("mastery.conversation-history", _l("Conversation history", "Historique de conversation")),
        ("mastery.active-turn", _l("One active turn", "Un seul tour actif")),
    ],
    "mastery.providers-accounts": [
        ("mastery.provider-account", _l("Providers and accounts", "Fournisseurs et comptes")),
    ],
    "advanced.provider-api-hierarchy": [
        ("mastery.provider-routes", _l("Provider routes", "Routes des fournisseurs")),
        ("mastery.key-chain", _l("Key rotation comes first", "La rotation des clés d’abord")),
        ("mastery.endpoint-fallback", _l("Endpoint fallback", "Repli d’endpoint")),
    ],
    "advanced.ai-model-hierarchy": [
        ("mastery.manual-model", _l("Manual model selection", "Sélection manuelle du modèle")),
        ("mastery.task-routing", _l("Task-based routing", "Routage selon la tâche")),
        ("mastery.model-fallback", _l("Model fallback", "Repli de modèle")),
        ("mastery.vision-local", _l("Vision and local models", "Vision et modèles locaux")),
    ],
    "mastery.reasoning": [
        ("mastery.reasoning", _l("Thinking and reasoning", "Réflexion et raisonnement")),
    ],
    "mastery.keys-quotas-security": [
        ("mastery.key-security", _l("Keys, quotas and security", "Clés, quotas et sécurité")),
    ],
    "mastery.files-images": [
        ("mastery.attachments-vision", _l("Files and images", "Fichiers et images")),
    ],
    "advanced.personality-skills-automation": [
        ("mastery.personality", _l("Personality", "Personnalité")),
        ("mastery.skills", _l("Skills", "Compétences")),
        ("mastery.tools", _l("Tools", "Outils")),
        ("mastery.schedules", _l("Scheduled tasks", "Tâches planifiées")),
        ("mastery.heartbeat", _l("Heartbeat monitoring", "Surveillance Heartbeat")),
    ],
    "mastery.connectors": [
        ("mastery.connector-auth", _l("Connectors and authentication", "Connecteurs et authentification")),
        ("mastery.connector-safety", _l("Connector write safety", "Sécurité des écritures connecteur")),
    ],
    "advanced.memory-conversations": [
        ("mastery.history-vs-memory", _l("History is not memory", "L’historique n’est pas la mémoire")),
        ("mastery.memory-control", _l("Control persistent memory", "Contrôler la mémoire durable")),
        ("mastery.memory-privacy", _l("Memory and privacy", "Mémoire et confidentialité")),
    ],
    "mastery.computer-use": [
        ("mastery.control-hierarchy", _l("Computer-control hierarchy", "Hiérarchie de contrôle du PC")),
        ("mastery.verify-control", _l("Verify the result", "Vérifier le résultat")),
    ],
    "advanced.voice-tts-stt": [
        ("mastery.voice-tts", _l("TTS speaks", "La TTS parle")),
        ("mastery.voice-stt", _l("STT listens", "La STT écoute")),
        ("mastery.voice-recovery", _l("Recover from voice errors", "Corriger les erreurs vocales")),
        ("mastery.voice-privacy", _l("Voice privacy", "Confidentialité vocale")),
    ],
    "advanced.pc-mobile-connection": [
        ("mastery.mobile-pairing", _l("Pairing establishes trust", "L’association établit la confiance")),
        ("mastery.mobile-transport", _l("Direct-first transport", "Transport direct d’abord")),
        ("mastery.single-transport", _l("One committed transport", "Un seul transport engagé")),
        ("mastery.mobile-offline", _l("What offline means", "Ce que signifie hors ligne")),
    ],
    "mastery.notifications-background": [
        ("mastery.notifications", _l("Notifications and background work", "Notifications et arrière-plan")),
    ],
    "mastery.settings-tour": [
        ("mastery.settings", _l("Settings tour", "Visite des Réglages")),
    ],
    "advanced.updates-safety": [
        ("mastery.update-flow", _l("Update flow", "Parcours de mise à jour")),
        ("mastery.update-trust", _l("Trust the exact build", "Faire confiance au build exact")),
        ("mastery.secret-safety", _l("Keep secrets out of evidence", "Écarter les secrets des preuves")),
    ],
    "mastery.troubleshooting": [
        ("mastery.diagnostic-layers", _l("Diagnose one layer", "Diagnostiquer une couche")),
    ],
    "advanced.usage-examples": [
        ("mastery.workflow-pc-mobile", _l("PC and Mobile workflow", "Parcours PC et Mobile")),
        ("mastery.workflow-voice", _l("Voice workflow", "Parcours vocal")),
        ("mastery.workflow-models", _l("Model workflow", "Parcours modèles")),
        ("mastery.workflow-troubleshoot", _l("Troubleshooting workflow", "Parcours de dépannage")),
    ],
}

ADVANCED_SPLITS = {
    "advanced.takeover-workflow": [
        ("advanced.takeover-orient", _l("Takeover: orient", "Reprise : s’orienter")),
        ("advanced.takeover-verify", _l("Takeover: verify", "Reprise : vérifier")),
        ("advanced.takeover-handoff", _l("Takeover: hand off", "Reprise : transmettre")),
    ],
    "advanced.glossary": [
        ("advanced.glossary-ai", _l("Glossary: AI and tools", "Glossaire : IA et outils")),
        ("advanced.glossary-transport", _l("Glossary: transport", "Glossaire : transport")),
        ("advanced.glossary-delivery", _l("Glossary: delivery", "Glossaire : livraison")),
        ("advanced.glossary-release", _l("Glossary: release", "Glossaire : publication")),
    ],
}


def _sentences(text: str) -> list[str]:
    chunks = re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-ÖØ-Ý0-9“«])", text.strip())
    return [chunk.strip() for chunk in chunks if chunk.strip()]


def _partition(values: list[Localized], count: int) -> list[list[Localized]]:
    if count == 1:
        return [values]
    per_language: dict[str, list[str]] = {"en": [], "fr": []}
    for corrected in values:
        for language in per_language:
            per_language[language].extend(_sentences(corrected[language]))
    buckets: dict[str, list[list[str]]] = {
        language: [[] for _ in range(count)] for language in per_language
    }
    for language, parts in per_language.items():
        for index, part in enumerate(parts):
            bucket = min(count - 1, index * count // max(1, len(parts)))
            buckets[language][bucket].append(part)
    return [[{
        "en": " ".join(buckets["en"][index]),
        "fr": " ".join(buckets["fr"][index]),
    }] for index in range(count)]


def _visual(slide_id: str, title: Localized) -> dict:
    if slide_id == "essential.pairing-token":
        return {
            "kind": "screenshot",
            "key": "pairing-token-locator",
            "alt": _l(
                "Sanitized OSIA Connection / Mobile settings with the pairing token fully masked.",
                "Réglages Connexion / Mobile OSIA assainis avec le jeton entièrement masqué.",
            ),
            "asset": "onboarding/settings-mobile-pairing.png",
        }
    if any(word in slide_id for word in ("transport", "hierarchy", "flow", "architecture", "correlation", "handshake")):
        kind = "diagram"
    elif any(word in slide_id for word in ("safety", "security", "privacy", "verify", "ready")):
        kind = "callout"
    else:
        kind = "native"
    return {
        "kind": kind,
        "key": slide_id,
        "alt": _l(
            f"OSIA visual explaining {title['en'].lower()}.",
            f"Visuel OSIA expliquant {title['fr'].lower()}.",
        ),
    }


def _slide_parts(lesson: GuideLesson, children: list[tuple[str, Localized]]) -> list[dict]:
    source = [lesson.intro, *lesson.paragraphs]
    groups = _partition(source, len(children))
    slides: list[dict] = []
    for index, ((slide_id, title), group) in enumerate(zip(children, groups, strict=True)):
        subtitle = group[0] if group else title
        body = group[1:] if len(group) > 1 else []
        callouts: list[dict] = []
        if len(children) == 1 or index == max(0, len(children) - 2):
            callouts.append({
                "kind": "example",
                "title": lesson.example_title,
                "body": lesson.example,
            })
        if lesson.remember and (len(children) == 1 or index == len(children) - 1):
            callouts.append({
                "kind": "remember",
                "title": _l("Remember", "À retenir"),
                "body": lesson.remember,
            })
        slides.append({
            "slide_id": slide_id,
            "track_id": lesson.category,
            "order": 0,
            "title": title,
            "subtitle": subtitle,
            "body_blocks": body,
            "callouts": callouts,
            "visual": _visual(slide_id, title),
            "action": {"type": "none", "target": ""},
            "legacy_ids": [lesson.id] if lesson.id != slide_id else [],
        })
    return slides


def _track_slides(category_id: str, split_map: dict) -> list[dict]:
    slides: list[dict] = []
    lessons = sorted(
        (lesson for lesson in LESSONS_BY_ID.values() if lesson.category == category_id),
        key=lambda lesson: lesson.order,
    )
    for lesson in lessons:
        children = split_map.get(lesson.id)
        if children is None:
            children = [(lesson.id, lesson.title)]
        slides.extend(_slide_parts(lesson, children))
    for order, slide in enumerate(slides, 1):
        slide["order"] = order
    return slides


def build_catalog() -> dict:
    maps = {
        CATEGORY_ESSENTIAL: ESSENTIAL_SPLITS,
        CATEGORY_MASTERY: MASTERY_SPLITS,
        CATEGORY_ADVANCED: ADVANCED_SPLITS,
    }
    tracks = []
    for category in sorted(CATEGORIES, key=lambda item: item.order):
        tracks.append({
            "track_id": category.id,
            "semantic_id": category.semantic_id,
            "order": category.order,
            "title": category.title,
            "summary": category.summary,
            "slides": _track_slides(category.id, maps[category.id]),
        })
    catalog = {
        "schema_version": SCHEMA_VERSION,
        "content_version": CONTENT_VERSION,
        "desktop_slides": {
            language: [{"title": title, "caption": caption} for title, caption in slides]
            for language, slides in SLIDES.items()
        },
        "tracks": tracks,
    }
    validate_catalog(catalog)
    return catalog


def validate_catalog(catalog: dict) -> None:
    if catalog.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("guide_schema_version")
    slides = catalog.get("desktop_slides", {})
    if set(slides) != {"en", "fr", "es", "de", "ja", "zh"} or any(
        len(items) != 14 or not all(item["title"] and item["caption"] for item in items)
        for items in slides.values()
    ):
        raise ValueError("desktop_slides")
    tracks = catalog.get("tracks")
    if not isinstance(tracks, list) or [t.get("semantic_id") for t in tracks] != ["essential", "mastery", "advanced"]:
        raise ValueError("guide_tracks")
    ids: set[str] = set()
    for expected_track_order, track in enumerate(tracks, 1):
        if track.get("order") != expected_track_order:
            raise ValueError("guide_track_order")
        slides = track.get("slides")
        if not isinstance(slides, list) or not slides:
            raise ValueError("guide_slides")
        for expected_slide_order, slide in enumerate(slides, 1):
            slide_id = slide.get("slide_id")
            if not isinstance(slide_id, str) or slide_id in ids:
                raise ValueError("guide_slide_id")
            ids.add(slide_id)
            if slide.get("track_id") != track["track_id"] or slide.get("order") != expected_slide_order:
                raise ValueError("guide_slide_order")
            for field in ("title", "subtitle"):
                value = slide.get(field)
                if not isinstance(value, dict) or not all(isinstance(value.get(lang), str) and value[lang].strip() for lang in ("en", "fr")):
                    raise ValueError(f"guide_localized_{field}")
            visual = slide.get("visual")
            if not isinstance(visual, dict) or not all(visual.get(key) for key in ("kind", "key", "alt")):
                raise ValueError("guide_visual")
            alt = visual["alt"]
            if not all(isinstance(alt.get(lang), str) and alt[lang].strip() for lang in ("en", "fr")):
                raise ValueError("guide_visual_alt")
            for alias in slide.get("legacy_ids", []):
                if not isinstance(alias, str) or not alias:
                    raise ValueError("guide_alias")
    counts = [len(track["slides"]) for track in tracks]
    if counts != [17, 46, 43]:
        raise ValueError(f"guide_slide_counts:{counts}")


def _render_json(catalog: dict) -> bytes:
    return (json.dumps(catalog, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _write_if_changed(path: Path, payload: bytes) -> bool:
    if path.is_file() and path.read_bytes() == payload:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    catalog = build_catalog()
    rendered = _render_json(catalog)
    if args.check:
        if not CATALOG_PATH.is_file() or CATALOG_PATH.read_bytes() != rendered:
            raise SystemExit("guide_catalog_out_of_date")
    else:
        _write_if_changed(CATALOG_PATH, rendered)
    digest = hashlib.sha256(rendered).hexdigest()
    counts = ",".join(str(len(track["slides"])) for track in catalog["tracks"])
    print(f"guide_catalog_sha256={digest} counts={counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
