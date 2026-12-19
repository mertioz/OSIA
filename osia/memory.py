#!/usr/bin/env python3
"""Local persistent memory store for OSIA.

The desktop, Chat and paired server share one versioned file. Readers check
the current revision and writers serialize the entire read/modify/write.
"""

from __future__ import annotations

import copy
from heapq import nlargest
import json
import math
import os
import re
import threading
import unicodedata
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from functools import cached_property
from pathlib import Path
from typing import Any

from osia.config import CONFIG_DIR as _CONFIG_DIR, _write_profile_object, profile_file_lock


SCHEMA_VERSION = 1
MEMORY_FILE = Path(_CONFIG_DIR) / "memory.json"
_MEMORY_CHANGE_LOCK = threading.Lock()
_MEMORY_CHANGE_LISTENERS: set[tuple[Path | None, Callable[[dict[str, Any]], None]]] = set()


def add_memory_change_listener(
    callback: Callable[[dict[str, Any]], None],
    *,
    path: Path | None = None,
) -> Callable[[], None]:
    """Subscribe to canonical memory snapshots without adding another store."""
    subscription = (path, callback)
    with _MEMORY_CHANGE_LOCK:
        _MEMORY_CHANGE_LISTENERS.add(subscription)

    def unsubscribe() -> None:
        with _MEMORY_CHANGE_LOCK:
            _MEMORY_CHANGE_LISTENERS.discard(subscription)

    return unsubscribe


def _notify_memory_changed(path: Path, snapshot: dict[str, Any]) -> None:
    with _MEMORY_CHANGE_LOCK:
        callbacks = tuple(_MEMORY_CHANGE_LISTENERS)
    for selected_path, callback in callbacks:
        if selected_path is not None and selected_path != path:
            continue
        try:
            callback(copy.deepcopy(snapshot))
        except Exception:
            pass

ALLOWED_TYPES = frozenset({
    "route",
    "preference",
    "fact",
    "workflow",
    "contact",
    "shortcut",
})
ALLOWED_CATEGORIES = frozenset({
    "app",
    "site",
    "deep_link",
    "folder",
    "file",
    "game",
    "user",
    "workflow",
    "contact",
    "other",
})
ALLOWED_VALUE_KINDS = frozenset({
    "path",
    "url",
    "uri",
    "steam_appid",
    "text",
    "steps",
})

_ENTRY_ID_RE = re.compile(r"^mem_[A-Za-z0-9_-]{6,}$")
_OPENAI_KEY_RE = re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}")
_GITHUB_KEY_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:ghp_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})"
)
_SLACK_KEY_RE = re.compile(r"(?<![A-Za-z0-9_-])xox[abprs]-[A-Za-z0-9-]{20,}")
_JWT_RE = re.compile(
    r"(?<![A-Za-z0-9_-])"
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"(?![A-Za-z0-9_-])"
)
_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_LABEL_VALUE_SECRET_RE = re.compile(
    r"(?i)\b(?:access[_-]?token|refresh[_-]?token|oauth[_-]?token|"
    r"api[_-]?key|client[_-]?secret|password)\b\s*[:=]\s*"
    r"[\"']?[A-Za-z0-9._~+/=-]{12,}"
)
_SECRET_FIELD_RE = re.compile(
    r"(?i)^(?:access[_-]?token|accessToken|refresh[_-]?token|refreshToken|"
    r"oauth[_-]?token|oauthToken|api[_-]?key|apiKey|client[_-]?secret|"
    r"clientSecret|password|secret)$"
)
_ENTROPY_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_-]{48,}")


class MemoryError(Exception):
    """Base class for memory-store errors."""


class MemoryValidationError(MemoryError, ValueError):
    """Raised when a memory entry does not match the Phase A schema."""


class MemorySecretError(MemoryValidationError):
    """Raised when an entry appears to contain a secret or token."""


class MemoryConflictError(MemoryError):
    """The record changed after the editor loaded it."""


def _fold_search(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", text.casefold())
        if not unicodedata.combining(c)
    )


def _timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError):
        return None


@dataclass
class MemoryEntry:
    """Schema-version-1 memory entry."""

    id: str = ""
    type: str = "fact"
    category: str = "other"
    key: str = ""
    title: str = ""
    value: dict[str, Any] = field(default_factory=dict)
    confidence: float = 1.0
    source: str = "explicit_user"
    created_at: str = ""
    updated_at: str = ""
    last_used_at: str | None = None
    tags: list[str] = field(default_factory=list)
    device: dict[str, Any] = field(default_factory=dict)
    expires_at: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MemoryEntry":
        allowed = cls.__dataclass_fields__.keys()
        return cls(**{k: copy.deepcopy(v) for k, v in data.items() if k in allowed})

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @cached_property
    def search_fields(self) -> tuple[str, str, str]:
        # Only index actual content. JSON wrapper names such as "data" or
        # "kind" otherwise match every entry, including unrelated facts.
        data = self.value["data"]
        if not isinstance(data, str):
            data = json.dumps(data, ensure_ascii=False)
        return (
            _fold_search(self.key),
            _fold_search(self.title),
            _fold_search(" ".join([self.type, self.category, *self.tags, data])),
        )

    def active_at(self, now: datetime) -> bool:
        if not self.expires_at:
            return True
        expiry = _timestamp(self.expires_at)
        return expiry is not None and expiry > now

    @cached_property
    def short_terms(self) -> frozenset[str]:
        return frozenset(re.findall(r"\b\w{1,2}\b", " ".join(self.search_fields)))


def _now_utc(previous: str = "") -> str:
    now = datetime.now(timezone.utc)
    prior = _timestamp(previous) if previous else None
    if prior and now <= prior:
        now = prior.astimezone(timezone.utc) + timedelta(microseconds=1)
    return now.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _strip_text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _normalize_tags(value: Any) -> list[str]:
    if isinstance(value, str):
        raw_tags = [value]
    elif isinstance(value, (list, tuple, set)):
        raw_tags = list(value)
    else:
        raw_tags = []
    out: list[str] = []
    seen: set[str] = set()
    for tag in raw_tags:
        clean = _strip_text(tag)
        folded = clean.casefold()
        if clean and folded not in seen:
            out.append(clean)
            seen.add(folded)
    return out


def _clamp_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        confidence = 1.0
    if math.isnan(confidence) or math.isinf(confidence):
        return 1.0
    return max(0.0, min(1.0, confidence))


def _jsonable_copy(value: Any, field_name: str) -> Any:
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise MemoryValidationError(f"{field_name} must be JSON serializable") from exc
    return copy.deepcopy(value)


def _has_required_data(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return True


def _flatten_secret_text(value: Any) -> list[str]:
    if isinstance(value, dict):
        texts: list[str] = []
        for raw_key, raw_value in value.items():
            key = str(raw_key)
            if _SECRET_FIELD_RE.search(key) and _has_required_data(raw_value):
                raise MemorySecretError(
                    f"memory entry contains secret-like field: {key}"
                )
            texts.extend(_flatten_secret_text(raw_value))
        return texts
    if isinstance(value, (list, tuple, set)):
        texts = []
        for item in value:
            texts.extend(_flatten_secret_text(item))
        return texts
    if isinstance(value, str):
        return [value]
    if value is None:
        return []
    return [str(value)]


def _entropy(text: str) -> float:
    if not text:
        return 0.0
    counts: dict[str, int] = {}
    for char in text:
        counts[char] = counts.get(char, 0) + 1
    total = len(text)
    return -sum((count / total) * math.log2(count / total) for count in counts.values())


def _looks_high_entropy(token: str) -> bool:
    classes = 0
    classes += any(c.islower() for c in token)
    classes += any(c.isupper() for c in token)
    classes += any(c.isdigit() for c in token)
    classes += any(c in "+/=_-" for c in token)
    return len(token) >= 48 and classes >= 3 and _entropy(token) >= 4.3


def reject_secret_like_entry(entry: MemoryEntry | dict[str, Any]) -> None:
    """Raise when an entry appears to contain an API key, token, or password."""

    data = entry.to_dict() if isinstance(entry, MemoryEntry) else copy.deepcopy(entry)
    if not isinstance(data, dict):
        return
    texts = _flatten_secret_text(data)
    for text in texts:
        if _PRIVATE_KEY_RE.search(text):
            raise MemorySecretError("memory entry contains a private key block")
        if _OPENAI_KEY_RE.search(text):
            raise MemorySecretError("memory entry contains an OpenAI-style API key")
        if _GITHUB_KEY_RE.search(text):
            raise MemorySecretError("memory entry contains a GitHub token")
        if _SLACK_KEY_RE.search(text):
            raise MemorySecretError("memory entry contains a Slack token")
        if _JWT_RE.search(text):
            raise MemorySecretError("memory entry contains a JWT-like token")
        if _LABEL_VALUE_SECRET_RE.search(text):
            raise MemorySecretError("memory entry contains a secret-like assignment")
        for candidate in _ENTROPY_TOKEN_RE.findall(text):
            if _looks_high_entropy(candidate):
                raise MemorySecretError("memory entry contains a high-entropy token")


def validate_entry(
    entry: MemoryEntry | dict[str, Any],
    *,
    existing: MemoryEntry | dict[str, Any] | None = None,
    touch_updated: bool = True,
) -> MemoryEntry:
    """Normalize and validate one schema-version-1 memory entry."""

    raw = entry.to_dict() if isinstance(entry, MemoryEntry) else copy.deepcopy(entry)
    if not isinstance(raw, dict):
        raise MemoryValidationError("memory entry must be an object")

    existing_data = (
        existing.to_dict() if isinstance(existing, MemoryEntry) else copy.deepcopy(existing)
    )
    if existing_data is not None and not isinstance(existing_data, dict):
        existing_data = None

    now = _now_utc(_strip_text((existing_data or {}).get("updated_at")))
    entry_id = _strip_text(raw.get("id"))
    if not entry_id:
        entry_id = f"mem_{uuid.uuid4().hex}"
    if not _ENTRY_ID_RE.match(entry_id):
        raise MemoryValidationError("id must be empty or look like mem_<id>")

    memory_type = _strip_text(raw.get("type") or "fact").lower()
    if memory_type not in ALLOWED_TYPES:
        raise MemoryValidationError(f"type must be one of {sorted(ALLOWED_TYPES)}")

    category = _strip_text(raw.get("category") or "other").lower()
    if category not in ALLOWED_CATEGORIES:
        raise MemoryValidationError(
            f"category must be one of {sorted(ALLOWED_CATEGORIES)}"
        )

    key = _strip_text(raw.get("key")).lower()
    title = _strip_text(raw.get("title"))
    if not key:
        raise MemoryValidationError("key is required")
    if not title:
        raise MemoryValidationError("title is required")

    value = raw.get("value")
    if not isinstance(value, dict):
        raise MemoryValidationError("value must be an object")
    kind = _strip_text(value.get("kind")).lower()
    if kind not in ALLOWED_VALUE_KINDS:
        raise MemoryValidationError(
            f"value.kind must be one of {sorted(ALLOWED_VALUE_KINDS)}"
        )
    if "data" not in value or not _has_required_data(value.get("data")):
        raise MemoryValidationError("value.data is required")
    clean_value = {
        "kind": kind,
        "data": _jsonable_copy(value.get("data"), "value.data"),
    }

    created_at = _strip_text(raw.get("created_at"))
    if existing_data:
        created_at = _strip_text(existing_data.get("created_at")) or created_at
    created_at = created_at or now
    if touch_updated:
        updated_at = now
    else:
        updated_at = _strip_text(raw.get("updated_at")) or now

    last_used_at = _strip_text(raw.get("last_used_at")) or None
    expires_at = _strip_text(raw.get("expires_at")) or None
    device = raw.get("device") if isinstance(raw.get("device"), dict) else {}

    normalized = MemoryEntry(
        id=entry_id,
        type=memory_type,
        category=category,
        key=key,
        title=title,
        value=clean_value,
        confidence=_clamp_confidence(raw.get("confidence", 1.0)),
        source=_strip_text(raw.get("source")) or "explicit_user",
        created_at=created_at,
        updated_at=updated_at,
        last_used_at=last_used_at,
        tags=_normalize_tags(raw.get("tags")),
        device=_jsonable_copy(device, "device"),
        expires_at=expires_at,
    )
    reject_secret_like_entry(normalized)
    return normalized


class MemoryStore:
    """Schema-versioned local JSON memory store."""

    def __init__(self, path: str | os.PathLike[str] | None = None):
        self.path = Path(path) if path is not None else MEMORY_FILE
        self.backup_path = self.path.with_name(f"{self.path.name}.bak")
        self._lock = threading.RLock()
        self._entries: dict[str, MemoryEntry] = {}
        self._updated_at = _now_utc()
        self._loaded = False
        self._revision = None
        self._writing = False
        self._notification = None

    def _file_revision(self):
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return None
        return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size

    @contextmanager
    def transaction(self):
        """Keep lookups, policy checks and the corresponding write together."""
        notification = None
        try:
            with self._lock:
                if self._writing:
                    yield
                    return
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with profile_file_lock(self.path):
                    self._writing = True
                    try:
                        self._ensure_loaded()
                        yield
                    finally:
                        self._writing = False
                        notification, self._notification = self._notification, None
        finally:
            # A subscriber may open the store or start another transaction.
            if notification is not None:
                _notify_memory_changed(self.path, notification)

    def load(self) -> dict[str, Any]:
        """Read a fresh snapshot without treating access errors as corruption."""
        with self._lock:
            self._loaded = False
            return self.export_snapshot()

    def save(self) -> None:
        """Refresh the backup without overwriting another process's changes."""
        with self.transaction():
            self._commit(self._entries)

    def _commit(self, entries: dict[str, MemoryEntry]) -> None:
        snapshot = {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _now_utc(self._updated_at),
            "entries": [entry.to_dict() for entry in entries.values()],
        }
        self._write_json_atomic(self.path, snapshot)
        # Publish only after replacement succeeds. Failed writes leave the
        # previous revision untouched, including in the writer's own view.
        self._entries = entries
        self._updated_at = snapshot["updated_at"]
        self._notification = snapshot
        try:
            self._revision = self._file_revision()
        except OSError:
            self._loaded = False
        try:
            self._write_json_atomic(self.backup_path, snapshot)
        except OSError:
            # A stale backup could revive a removed memory during recovery.
            try:
                self.backup_path.unlink(missing_ok=True)
            except OSError:
                pass

    def list_entries(
        self,
        *,
        types: set[str] | list[str] | tuple[str, ...] | None = None,
        categories: set[str] | list[str] | tuple[str, ...] | None = None,
        active_only: bool = False,
    ) -> list[dict[str, Any]]:
        with self._lock:
            self._ensure_loaded()
            now = datetime.now(timezone.utc)
            type_filter = {str(t).strip().lower() for t in types or []}
            category_filter = {str(c).strip().lower() for c in categories or []}
            entries = []
            for entry in self._entries.values():
                if type_filter and entry.type not in type_filter:
                    continue
                if category_filter and entry.category not in category_filter:
                    continue
                if not active_only or entry.active_at(now):
                    entries.append(entry.to_dict())
            return entries

    def get_entry(self, entry_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._ensure_loaded()
            entry = self._entries.get(_strip_text(entry_id))
            return entry.to_dict() if entry else None

    @staticmethod
    def _check_revision(expected: str | None, current: str | None) -> None:
        if expected is None:
            return
        if current and (current == expected or (
            _timestamp(current) is not None and _timestamp(current) == _timestamp(expected)
        )):
            return
        raise MemoryConflictError("Memory changed. Refresh and retry.")

    def upsert_entry(
        self,
        entry: MemoryEntry | dict[str, Any] | None = None,
        *,
        expected_updated_at: str | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        with self.transaction():
            raw: dict[str, Any] = {}
            if entry is not None:
                raw = entry.to_dict() if isinstance(entry, MemoryEntry) else copy.deepcopy(entry)
                if not isinstance(raw, dict):
                    raise MemoryValidationError("memory entry must be an object")
            raw.update(fields)
            existing = self._entries.get(_strip_text(raw.get("id")))
            self._check_revision(expected_updated_at, existing.updated_at if existing else None)
            if existing and expected_updated_at is not None:
                raw["last_used_at"] = existing.last_used_at
            normalized = validate_entry(raw, existing=existing)
            self._commit({**self._entries, normalized.id: normalized})
            return normalized.to_dict()

    def delete_entry(self, entry_id: str, *, expected_updated_at: str | None = None) -> bool:
        with self.transaction():
            normalized_id = _strip_text(entry_id)
            existing = self._entries.get(normalized_id)
            if not existing:
                return False
            self._check_revision(expected_updated_at, existing.updated_at)
            entries = self._entries.copy()
            del entries[normalized_id]
            self._commit(entries)
            return True

    def clear(self, *, expected_updated_at: str | None = None) -> None:
        with self.transaction():
            self._check_revision(expected_updated_at, self._updated_at)
            self._commit({})

    def recent_entries(self, limit: int) -> list[dict[str, Any]]:
        """Copy only the active rows retained for a general recall request."""
        with self._lock:
            self._ensure_loaded()
            now = datetime.now(timezone.utc)
            recent = nlargest(
                limit, (entry for entry in self._entries.values() if entry.active_at(now)),
                key=lambda entry: (entry.last_used_at or "", entry.updated_at, entry.created_at),
            )
            return [entry.to_dict() for entry in recent]

    def search(
        self,
        query: str,
        limit: int = 10,
        *,
        ignore_terms: frozenset[str] = frozenset(),
        types: set[str] | list[str] | tuple[str, ...] | None = None,
        categories: set[str] | list[str] | tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            self._ensure_loaded()
            limit = max(0, int(limit or 0))
            if limit == 0:
                return []
            tokens = tuple(dict.fromkeys(
                term for term in re.findall(r"\w+", _fold_search(_strip_text(query)))
                if term not in ignore_terms
            ))
            if not tokens:
                if _strip_text(query):
                    return []
                return self.list_entries(types=types, categories=categories, active_only=True)[:limit]
            type_filter = {str(t).strip().lower() for t in types or []}
            category_filter = {str(c).strip().lower() for c in categories or []}
            now = datetime.now(timezone.utc)
            scored = []
            for entry in self._entries.values():
                if type_filter and entry.type not in type_filter:
                    continue
                if category_filter and entry.category not in category_filter:
                    continue
                if not entry.active_at(now):
                    continue
                key, title, body = entry.search_fields
                score = 0
                for token in tokens:
                    if len(token) <= 2 and token.isascii() and token not in entry.short_terms:
                        # Short terms must be whole words, not fragments
                        # such as "et" in "projets".
                        continue
                    if key == token:
                        score += 20
                    if token in key:
                        score += 10
                    if token in title:
                        score += 8
                    if token in body:
                        score += 2
                if score:
                    scored.append((score, entry.updated_at, entry))
            ranked = nlargest(limit, scored, key=lambda item: (item[0], item[1]))
            return [entry.to_dict() for _, _, entry in ranked]

    def mark_used(self, entry_id: str) -> bool:
        with self.transaction():
            entry = self._entries.get(_strip_text(entry_id))
            if not entry or not entry.active_at(datetime.now(timezone.utc)):
                return False
            updated = replace(entry, last_used_at=_now_utc())
            self._commit({**self._entries, entry.id: updated})
            return True

    def export_snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._ensure_loaded()
            return {
                "schema_version": SCHEMA_VERSION,
                "updated_at": self._updated_at,
                "entries": [entry.to_dict() for entry in self._entries.values()],
            }

    def _ensure_loaded(self) -> None:
        revision = self._file_revision()
        if self._loaded and revision == self._revision:
            return
        if revision is None:
            self._entries = {}
            self._updated_at = _now_utc()
        else:
            try:
                snapshot = self._read_snapshot(self.path)
            except (json.JSONDecodeError, UnicodeDecodeError):
                if not self._writing:
                    # Re-read after acquiring the lock: another process may
                    # already have repaired or replaced the broken revision.
                    with self.transaction():
                        return
                snapshot = self._recover_from_corruption()
                revision = self._file_revision()
            self._apply_snapshot(snapshot)
        self._revision = revision
        self._loaded = True

    def _apply_snapshot(self, snapshot: dict[str, Any]) -> None:
        entries: dict[str, MemoryEntry] = {}
        for raw_entry in snapshot["entries"]:
            normalized = validate_entry(raw_entry, touch_updated=False)
            if normalized.id in entries:
                raise MemoryValidationError("Duplicate memory entry id")
            entries[normalized.id] = normalized
        self._entries = entries
        self._updated_at = snapshot["updated_at"]

    def _read_snapshot(self, path: Path) -> dict[str, Any]:
        with path.open("r", encoding="utf-8-sig", errors="strict") as fh:
            data = json.load(fh)
        return self._normalize_snapshot(data)

    def _normalize_snapshot(self, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise MemoryValidationError("memory snapshot must be an object")
        if data.get("schema_version") != SCHEMA_VERSION:
            raise MemoryValidationError(
                f"unsupported memory schema_version: {data.get('schema_version')!r}"
            )
        entries = data.get("entries")
        if not isinstance(entries, list):
            raise MemoryValidationError("memory entries must be a list")
        return {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _strip_text(data.get("updated_at")) or _now_utc(),
            "entries": entries,
        }

    def _recover_from_corruption(self) -> dict[str, Any]:
        try:
            backup = self._read_snapshot(self.backup_path)
            self._apply_snapshot(backup)
        except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError, MemoryValidationError):
            self._move_corrupt_live()
            return {
                "schema_version": SCHEMA_VERSION,
                "updated_at": _now_utc(),
                "entries": [],
            }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._write_json_atomic(self.path, backup)
        return backup

    def _move_corrupt_live(self) -> None:
        if not self.path.exists():
            return
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = self.path.with_name(f"{self.path.stem}.corrupt.{stamp}{self.path.suffix}")
        while target.exists():
            target = self.path.with_name(
                f"{self.path.stem}.corrupt.{stamp}.{uuid.uuid4().hex[:8]}"
                f"{self.path.suffix}"
            )
        self.path.replace(target)

    def _write_json_atomic(self, path: Path, data: dict[str, Any]) -> None:
        _write_profile_object(os.fspath(path), data)


_default_store: MemoryStore | None = None


def default_store() -> MemoryStore:
    global _default_store
    if _default_store is None or _default_store.path != MEMORY_FILE:
        _default_store = MemoryStore()
    return _default_store


def load() -> dict[str, Any]:
    return default_store().load()


def save() -> None:
    default_store().save()


def list_entries(**kwargs: Any) -> list[dict[str, Any]]:
    return default_store().list_entries(**kwargs)


def get_entry(entry_id: str) -> dict[str, Any] | None:
    return default_store().get_entry(entry_id)


def upsert_entry(
    entry: MemoryEntry | dict[str, Any] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    return default_store().upsert_entry(entry, **fields)


def delete_entry(entry_id: str) -> bool:
    return default_store().delete_entry(entry_id)


def clear() -> None:
    default_store().clear()


def search(query: str, limit: int = 10, **kwargs: Any) -> list[dict[str, Any]]:
    return default_store().search(query, limit=limit, **kwargs)


def mark_used(entry_id: str) -> bool:
    return default_store().mark_used(entry_id)


def export_snapshot() -> dict[str, Any]:
    return default_store().export_snapshot()
