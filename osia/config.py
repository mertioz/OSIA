#!/usr/bin/env python3
"""OSIA configuration — API keys and settings persistence.

API keys are stored at ``~/.osia/api_keys.json`` with file mode 0600 (owner
read/write only). Settings are stored at ``~/.osia/settings.json``. The mobile
pairing token lives at ``~/.osia/mobile_token.txt``.

The config directory is resolved by ``_resolve_config_dir`` below: in dev/repo
mode — a cloned repo whose ``<repo>/config/settings.json`` exists — it is the
in-repo ``<repo>/config/`` dir; otherwise (installed app / Windows) it is the
per-user ``Path.home() / ".osia"`` dir, which works identically on Windows
(``C:\\Users\\<user>\\.osia``), Mac and Linux. See WOR-11 (Windows port).
"""

import copy
import json
import os
import secrets
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path
from collections.abc import Callable
from contextlib import contextmanager

# <repo>/osia/config.py → <repo>. Dynamic so the package works from any
# install location / drive (no hardcoded /home/OSIA/code/... path).
PROJECT_ROOT = Path(__file__).resolve().parent.parent

TRANSPORT_DEFAULTS_SCHEMA_VERSION = 1
PRODUCTION_STUN_URL = "stun:stun.cloudflare.com:3478"

# Local keyword spotting is opt-in. The detector additionally checks its bundled
# model and audio backend; missing assets never disable manual voice activation.
ACOUSTIC_WAKE_AVAILABLE = True
ACOUSTIC_WAKE_UNAVAILABLE_REASON = "local_wake_model_or_audio_unavailable"


def _resolve_config_dir() -> str:
    """Resolve the config/data dir.

    Dev/repo mode: when the in-repo ``<repo>/config/settings.json`` exists
    (i.e. you cloned the repo and have a populated ``config/`` folder), use
    ``<repo>/config`` — even on Linux, where ``~/.osia`` may also exist to hold
    conversations/profiles. Otherwise (installed app / Windows) use the
    cross-platform per-user dir ``Path.home() / ".osia"`` (WOR-11).
    """
    repo_config = PROJECT_ROOT / "config"
    if (repo_config / "settings.json").exists():
        return str(repo_config)
    return str(Path.home() / ".osia")


# Config/data dir: <repo>/config in dev/repo mode, else ~/.osia (see above).
CONFIG_DIR = _resolve_config_dir()
# Private runtime payloads must never be written into a source checkout, even
# when CONFIG_DIR intentionally resolves to <repo>/config in development mode.
# Keep this second, centralized path owner-only and cross-platform.  Modules
# storing sensitive local payloads import it from here rather than recomputing
# Path.home() themselves.
PRIVATE_DATA_DIR = str(Path.home() / ".osia")
API_KEYS_FILE = os.path.join(CONFIG_DIR, "api_keys.json")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")
MOBILE_TOKEN_FILE = os.path.join(CONFIG_DIR, "mobile_token.txt")

_API_KEY_CHANGE_LOCK = threading.Lock()
_API_KEY_CHANGE_LISTENERS: set[Callable[[str], None]] = set()
_SETTING_CHANGE_LOCK = threading.Lock()
_SETTING_CHANGE_LISTENERS: set[Callable[[str], None]] = set()

_DEFAULT_REASONING_SETTINGS = {
    "default": "auto",
    "providers": {},
    "models": {},
}


DEFAULT_SETTINGS = {
    "selected_model": None,
    "selected_model_provider": None,
    "autonomous_model": None,
    "autonomous_model_provider": None,
    # Official managed ChatGPT account provider (WOR-113). The capability gate
    # fails closed when Codex is missing/incompatible; this model selection is
    # deliberately separate from the OpenAI API selection above.
    "chatgpt_account_feature_enabled": True,
    "chatgpt_account_model": None,
    # Non-secret Console workspace selection for multi-workspace Claude API
    # keys. Single-workspace keys can leave this empty. PC owns execution.
    "anthropic_workspace_id": "",
    "tts_provider": "local",   # one of: "local", "openai", "google"
    "tts_voice": None,         # provider-specific voice id; None = provider default
    # Speech-to-text (Whisper). The active switching logic lands in Bloc 2;
    # for now the GUI only persists the user's choice.
    "stt_provider": "local",   # one of: "local" (faster-whisper), "groq"
    # Provider OSIA falls back to when the primary STT fails (error/no key/timeout).
    "stt_fallback_provider": "local",  # one of: "local", "groq", "none" (no fallback)
    "stt_local_model": "small",                 # faster-whisper size: "small", "medium"
    "stt_groq_model": "whisper-large-v3-turbo", # "whisper-large-v3", "whisper-large-v3-turbo"
    "language": "en",          # UI language; one of osia.i18n.LANGUAGES
    # Local desktop visual palette (WOR-129). Additive PC-only preference;
    # absent/unknown values resolve to the established OSIA violet palette.
    "ui_theme": "osia",
    # Floating Dynamic Island capsule (WOR-22): when False the capsule window
    # is hidden entirely. The capsule's adaptive shape (capsule/circle/docked)
    # is driven by its on-screen position, persisted in island_shape /
    # island_dock_side / island_x / island_y. See osia.gui.dynamic_island.
    "show_capsule": True,
    # Clock display format for the wall-clock times OSIA shows (conversation
    # timestamps, cron daily schedules, heartbeat alert logs): "24h" → 14:30,
    # "12h" → 2:30 PM. See osia.timefmt.
    "time_format": "24h",      # one of: "24h", "12h"
    # AI task hierarchy (Bloc 3): ordered "provider:model" fallback chains per
    # task category. Empty chains = no hierarchy → the manually selected model
    # is used unchanged. See osia.task_router and OSIAAgent.run().
    "ai_hierarchy": {"heavy": [], "medium": []},
    # Master switch for the hierarchy: when False, OSIA never classifies/routes
    # and always uses the manually selected model (the chains above are kept so
    # they can still be configured). See OSIAAgent.run().
    "ai_hierarchy_enabled": False,
    # Shared per-provider/per-model reasoning level. "auto" deliberately sends
    # no provider-specific parameter, so old configs and unsupported models keep
    # their provider-native behaviour.
    "reasoning": copy.deepcopy(_DEFAULT_REASONING_SETTINGS),
    # Live API voice-to-voice (Bloc 4): when enabled, OSIA streams audio to a
    # provider's realtime/live endpoint and bypasses the local STT (Whisper)
    # and TTS pipelines — the live endpoint handles both natively. The API key
    # is reused from the matching AI provider (no duplicate storage). See
    # osia.voice.live_api and osia.main.wake_mode.
    "liveapi_enabled": False,                  # master switch
    "liveapi_provider": "google",              # "google", "openai", "claude"
    "liveapi_model": "gemini-3.1-flash-live",  # provider-specific live model id
    # First installation never starts an always-listening microphone.
    # Existing profiles retain their explicit opt-in across updates.
    "wake_word_enabled": False,
    # Physical desktop output preference; microphone input and client audio
    # projections keep their independent controls.
    "desktop_speech_enabled": False,
    # Scheduled tasks (Bloc 5): list of cron entries. Each entry is
    # ``{"task": <description>, "schedule": <spec>, "enabled": <bool>}``.
    # ``schedule`` is one of "every <N> minutes|hours|days" or "at HH:MM"
    # (daily). When a job fires, OSIA runs ``task`` through the agent exactly
    # like a spoken command. See osia.cron.CronManager.
    "cron_jobs": [],
    # Heartbeat system monitoring (Bloc 5): when enabled, a background thread
    # samples the machine every ``heartbeat_interval_minutes`` and speaks a
    # TTS alert when a monitored metric crosses its threshold. See
    # osia.heartbeat.HeartbeatMonitor.
    "heartbeat_enabled": False,
    "heartbeat_interval_minutes": 5,
    "heartbeat_interval_seconds": 30,
    "heartbeat_checks": {
        # cpu/ram thresholds are "alert when usage % > threshold"; disk is
        # "alert when free % < threshold"; network has no threshold (a failed
        # connectivity probe is the alert).
        "cpu": {"enabled": True, "threshold": 80},
        "ram": {"enabled": True, "threshold": 90},
        "disk": {"enabled": True, "threshold": 10},
        "network": {"enabled": True},
    },
    # API endpoint fallback (Bloc 5): per-provider base_url overrides. This is
    # distinct from the AI Task Hierarchy (which swaps *models*) — it only
    # changes which API endpoint/base_url a provider talks to. Shape:
    # ``{<provider>: {"primary": <url>, "fallback": <url>}}``. When the primary
    # endpoint fails with a connection/timeout error, OSIA retries the same
    # request against the fallback URL. See osia.models.endpoint_for_provider.
    "api_fallbacks": {},
    # API key fallback hierarchy: per-provider ordered list of API keys. The
    # first key is the primary; the rest are tried in order when a request
    # fails with a rate-limit (429) or auth (401/403) error, BEFORE the AI Task
    # Hierarchy advances to a different model. Shape:
    # ``{<provider>: ["key1", "key2", ...]}``. Empty/absent = use the single
    # saved key (api_keys.json) unchanged. See OSIAAgent.set_model/run().
    "api_key_fallbacks": {},
    # Direct-first production transport policy. The schema marker makes the
    # one-time upgrade from the pre-activation defaults explicit and idempotent.
    "transport_defaults_schema": TRANSPORT_DEFAULTS_SCHEMA_VERSION,
    "lan_direct_v1": True,
    "webrtc_direct_v1": True,
    "webrtc_stun_urls": [PRODUCTION_STUN_URL],
    # Skills (Bloc 6): enabled/disabled flag per skill file. The skill prose
    # itself lives as Markdown under ``~/.osia/skills/*.md``; only the on/off
    # state is stored here. Shape: ``{"<name>.md": true}``. A skill with no
    # recorded flag defaults to enabled. Enabled skills are appended to the
    # system prompt — see osia.personality and osia.agent.get_system_prompt.
    "skills_enabled": {},
    # Monotonic ordering for canonical skill snapshots. Mobile uses this only
    # to reject an older config frame after a confirmed skill mutation; the PC
    # remains the sole authority for the requested/effective enabled state.
    "skills_state_revision": 0,
    # MCP / Connectors (WOR-44): list of Model-Context-Protocol servers OSIA can
    # use as ADDITIONAL agent tools. Each entry is non-secret config only —
    # ``{"id", "name", "transport", "url", "command", "args", "env",
    # "auth_type", "enabled"}``. ``transport`` is one of "stdio" |
    # "streamable_http" | "sse" (Phase 1 wires stdio). ``auth_type`` is "none" |
    # "token" | "oauth". Any token/secret lives in the gitignored api_keys.json
    # under an ``mcp:<id>`` key (see get_mcp_token/set_mcp_token) — NEVER here,
    # because settings.json is git-tracked. See osia.mcp.MCPManager.
    "mcp_servers": [],
    "island_shape": "capsule",  # adaptive shape: "capsule", "circle", "docked"
    "island_dock_side": "right",  # docked screen edge: "left", "right"
    "island_x": None,          # last dragged capsule position; None = top-centre
    "island_y": None,
}

def normalize_reasoning_level(value) -> str:
    """Normalize one canonical id without imposing a universal model list.

    Exact acceptance is owned by :mod:`osia.reasoning` for the selected
    provider/model pair.  Keeping this layer syntax-only lets authoritative
    runtime metadata add an option (for example ``ultra``) without a second
    allow-list silently rewriting it.
    """
    if isinstance(value, str):
        level = value.strip().lower()
        if level == "default":
            return "auto"
        if level == "none":
            return "off"
        if (
            1 <= len(level) <= 32
            and level[0].isalpha()
            and all(char.isalnum() or char in {"_", "-"} for char in level)
        ):
            return level
    return "auto"


def _normalize_reasoning_map(value, *, lowercase_keys: bool = False) -> dict:
    if not isinstance(value, dict):
        return {}
    out: dict = {}
    for raw_key, raw_level in value.items():
        if not isinstance(raw_key, str):
            continue
        key = raw_key.strip()
        if lowercase_keys:
            key = key.lower()
        if not key:
            continue
        out[key] = normalize_reasoning_level(raw_level)
    return out


def normalize_reasoning_settings(value) -> dict:
    """Normalize persisted reasoning settings into the stable WOR-77 schema."""
    raw = value if isinstance(value, dict) else {}
    return {
        "default": normalize_reasoning_level(raw.get("default", "auto")),
        "providers": _normalize_reasoning_map(
            raw.get("providers"), lowercase_keys=True,
        ),
        "models": _normalize_reasoning_map(raw.get("models")),
    }


def _ensure_config_dir():
    os.makedirs(CONFIG_DIR, exist_ok=True)


class ProfileReadError(OSError):
    """The existing local store could not be read safely for an update."""


def _read_profile_object(path: str) -> dict:
    """Only a genuinely missing store is empty. Never include values in errors."""
    try:
        with open(path, "r", encoding="utf-8-sig") as file:
            data = json.load(file)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as exc:
        raise ProfileReadError(f"Local profile unreadable ({type(exc).__name__})") from None
    if not isinstance(data, dict):
        raise ProfileReadError("Invalid local profile format")
    return data


def load_api_keys() -> dict:
    """Return saved keys, or an empty view outside a write transaction on error."""
    try:
        return _read_profile_object(API_KEYS_FILE)
    except ProfileReadError:
        if getattr(_settings_write_state, "held", False):
            raise
        return {}


def add_api_key_change_listener(callback: Callable[[str], None]) -> Callable[[], None]:
    """Subscribe to provider-key changes without exposing credential values."""
    with _API_KEY_CHANGE_LOCK:
        _API_KEY_CHANGE_LISTENERS.add(callback)

    def unsubscribe() -> None:
        with _API_KEY_CHANGE_LOCK:
            _API_KEY_CHANGE_LISTENERS.discard(callback)

    return unsubscribe


def _notify_api_key_changed(provider: str) -> None:
    with _API_KEY_CHANGE_LOCK:
        callbacks = tuple(_API_KEY_CHANGE_LISTENERS)
    for callback in callbacks:
        try:
            callback(provider)
        except Exception:
            pass


def add_setting_change_listener(callback: Callable[[str], None]) -> Callable[[], None]:
    """Subscribe to canonical settings changes without exposing their values."""
    with _SETTING_CHANGE_LOCK:
        _SETTING_CHANGE_LISTENERS.add(callback)

    def unsubscribe() -> None:
        with _SETTING_CHANGE_LOCK:
            _SETTING_CHANGE_LISTENERS.discard(callback)

    return unsubscribe


def _notify_setting_changed(key: str) -> None:
    if getattr(_settings_write_state, "held", False):
        after_settings_transaction(lambda: _notify_setting_changed(key))
        return
    with _SETTING_CHANGE_LOCK:
        callbacks = tuple(_SETTING_CHANGE_LISTENERS)
    for callback in callbacks:
        try:
            callback(key)
        except Exception:
            pass


def notify_config_changed(key: str) -> None:
    """Notify observers after a canonical config file outside settings.json changes."""
    _notify_setting_changed(str(key))


def save_api_keys(keys: dict) -> None:
    """Persist API and MCP keys without truncating the working store."""
    with settings_transaction():
        _read_profile_object(API_KEYS_FILE)
        _write_profile_object(API_KEYS_FILE, keys)


def get_api_key(provider: str) -> str:
    """Return the API key for a provider, or '' if unset."""
    return load_api_keys().get(provider, "") or ""


def set_api_key(provider: str, key: str) -> None:
    """Set or clear a provider's API key (empty string clears it)."""
    with settings_transaction():
        keys = load_api_keys()
        if key:
            keys[provider] = key
        else:
            keys.pop(provider, None)
        save_api_keys(keys)
        after_settings_transaction(lambda: _notify_api_key_changed(provider))


# ── MCP / Connectors secret storage (WOR-44) ───────────────────────────────
# MCP server tokens are secrets, so they live in the gitignored api_keys.json
# (0600 on Unix) — NEVER in settings.json (git-tracked). They are namespaced
# under ``mcp:<server_id>`` so they share the existing api-keys plumbing and
# masking discipline (callers must never log the token itself). The MCPManager
# stays secret-free: the caller fetches a token here and injects it into the
# server config's ``env`` (stdio) or auth header (HTTP) at connect time.
_MCP_TOKEN_PREFIX = "mcp:"


def get_mcp_token(server_id: str) -> str:
    """Return the stored token for an MCP server id, or '' if unset."""
    if not server_id:
        return ""
    return load_api_keys().get(f"{_MCP_TOKEN_PREFIX}{server_id}", "") or ""


def set_mcp_token(server_id: str, token: str) -> None:
    """Set or clear an MCP server's token (empty string clears it)."""
    if not server_id:
        return
    with settings_transaction():
        keys = load_api_keys()
        name = f"{_MCP_TOKEN_PREFIX}{server_id}"
        if token:
            keys[name] = token
        else:
            keys.pop(name, None)
        save_api_keys(keys)


def delete_mcp_token(server_id: str) -> None:
    """Remove an MCP server's stored token, if any."""
    set_mcp_token(server_id, "")


# ── MCP / Connectors OAuth token storage (WOR-44 Phase 5, 5-oauth-a) ─────────
# OAuth 2.1 tokens for MCP connectors (e.g. Linear) live in their OWN gitignored
# file ``oauth_tokens.json`` (already listed in .gitignore as
# ``config/oauth_tokens.json``) — NEVER in settings.json (git-tracked) and NEVER
# routed through api_keys.json / key_chain (these are SDK-managed OAuth blobs,
# not OSIA-rotated API keys). Each entry is a per-server blob
# ``{"token": {access_token, refresh_token, expires_in, scope, token_type},
# "expires_at": <unix>, "client": {client_id, client_secret?, redirect_uris, …}}``
# written by ``osia.mcp.oauth.OsiaTokenStorage`` (the MCP SDK's TokenStorage).
#
# CRITICAL: writes are IMMEDIATE and ATOMIC. Linear rotates the refresh token
# (~24h) and invalidates the old one, so a stale or half-written on-disk token
# after a restart/crash forces a full re-auth. ``_save_oauth_store`` writes to a
# private temporary file and atomically replaces the old store. The desktop
# and server serialize read-modify-write operations with settings_transaction.
OAUTH_TOKENS_FILE = os.path.join(CONFIG_DIR, "oauth_tokens.json")
_oauth_lock = threading.Lock()


def _load_oauth_store() -> dict:
    try:
        return _read_profile_object(OAUTH_TOKENS_FILE)
    except ProfileReadError:
        if getattr(_settings_write_state, "held", False):
            raise
        return {}


def _save_oauth_store(store: dict) -> None:
    """Commit a complete token store while the profile transaction is held."""
    _write_profile_object(OAUTH_TOKENS_FILE, store)


def get_mcp_oauth(server_id: str) -> dict:
    """Return the stored OAuth blob for an MCP server id, or {} if unset."""
    if not server_id:
        return {}
    with _oauth_lock:
        blob = _load_oauth_store().get(server_id)
    return dict(blob) if isinstance(blob, dict) else {}


def set_mcp_oauth(server_id: str, blob: dict) -> None:
    """Set (or clear, when ``blob`` is falsy) an MCP server's OAuth blob.

    The profile transaction also includes updates made by the other process."""
    if not server_id:
        return
    with settings_transaction(), _oauth_lock:
        store = _load_oauth_store()
        if blob:
            store[server_id] = blob
        else:
            store.pop(server_id, None)
        _save_oauth_store(store)


def delete_mcp_oauth(server_id: str) -> None:
    """Remove an MCP server's stored OAuth blob, if any."""
    set_mcp_oauth(server_id, {})


def get_oauth_token(key: str) -> dict:
    """Return a generic OAuth blob by key, or {} if unset.

    This is the same local, gitignored, atomically-written store used by MCP
    OAuth, exposed under a neutral name for native integrations such as Gmail
    REST. Values are secrets; callers must never log them or route them through
    settings.json / WebSocket frames.
    """
    return get_mcp_oauth(key)


def set_oauth_token(key: str, blob: dict) -> None:
    """Set or clear a generic OAuth blob by key."""
    set_mcp_oauth(key, blob)


@contextmanager
def edit_oauth_entry(key: str):
    """Edit a connector's fields without replacing a concurrent token or client."""
    if not key:
        raise ValueError("An OAuth integration ID is required")
    with settings_transaction():
        store = _load_oauth_store()
        blob = store.get(key, {})
        if not isinstance(blob, dict):
            raise ProfileReadError("Invalid OAuth entry")
        original = copy.deepcopy(blob)
        yield blob
        if blob != original:
            if blob:
                store[key] = blob
            else:
                store.pop(key, None)
            _save_oauth_store(store)


def delete_oauth_token(key: str) -> None:
    """Remove a generic OAuth blob by key, if any."""
    delete_mcp_oauth(key)


def get_oauth_client(key: str) -> dict:
    """Return stored OAuth client fields for ``key``, or {} if unset.

    Native REST integrations store their static Desktop OAuth client under the
    ``client`` sub-blob. Existing Google MCP cards store the same user-pasted
    client fields under ``static_client``; accepting both lets Phase 0 reuse the
    local setup without treating the legacy MCP token as a REST token.
    """
    blob = get_oauth_token(key)
    if not isinstance(blob, dict):
        return {}
    for field in ("static_client", "client"):
        client = blob.get(field)
        if isinstance(client, dict) and client.get("client_id"):
            return dict(client)
    return {}


def set_oauth_client(key: str, client: dict) -> None:
    """Persist generic OAuth client fields for ``key`` without touching tokens."""
    if not key:
        return
    with edit_oauth_entry(key) as blob:
        clean = dict(client) if isinstance(client, dict) else {}
        if clean:
            blob["client"] = clean
        else:
            blob.pop("client", None)


# Immutable-by-convention, normalized snapshot. The only public read paths
# copy either one requested value or the whole profile before returning it.
_settings_cache_lock = threading.Lock()
_settings_cache_signature: tuple | None = None
_settings_cache_data: dict = {}


def _read_settings_file() -> dict:
    """Read the raw settings object without treating an I/O failure as an empty file."""
    return _read_profile_object(SETTINGS_FILE)


def _settings_snapshot() -> dict:
    """Share a normalized file revision. Writers always read the locked file."""
    global _settings_cache_signature, _settings_cache_data
    writing = getattr(_settings_write_state, "held", False)
    signature = None
    if not writing:
        try:
            st = os.stat(SETTINGS_FILE)
        except OSError:
            pass  # Recheck on open. Do not retain or publish a stale revision.
        else:
            signature = (
                os.fspath(SETTINGS_FILE), st.st_dev, st.st_ino, st.st_mtime_ns,
                st.st_ctime_ns, st.st_size, ACOUSTIC_WAKE_AVAILABLE,
            )
            with _settings_cache_lock:
                if signature == _settings_cache_signature:
                    return _settings_cache_data

    try:
        persisted = _read_settings_file()
    except ProfileReadError:
        if writing:
            raise
        # The GUI can still open on a damaged profile. A later successful
        # read or external repair will be visible without restarting.
        signature = None
        persisted = {}
    base = dict(DEFAULT_SETTINGS)
    base.update(persisted)
    for legacy_key in (
        "personal_browser_enabled",
        "personal_browser_preference",
        "personal_browser_instance_hint",
    ):
        base.pop(legacy_key, None)
    base["wake_word_enabled"] = bool(base.get("wake_word_enabled")) and ACOUSTIC_WAKE_AVAILABLE
    base["reasoning"] = normalize_reasoning_settings(base.get("reasoning"))
    from osia.deepseek import migrate_settings

    normalized = migrate_settings(base)
    if not writing:
        with _settings_cache_lock:
            _settings_cache_signature = signature
            _settings_cache_data = normalized if signature else {}
    return normalized


def load_settings() -> dict:
    """Return an independent copy of the current PC settings, including defaults."""
    return copy.deepcopy(_settings_snapshot())


_settings_write_lock = threading.RLock()
_settings_write_state = threading.local()


@contextmanager
def profile_file_lock(path: str | os.PathLike):
    """Lock a stable sibling across processes, even when the file is replaced.

    The caller owns in-process reentrancy. Closing the handle releases the
    lock. Never remove the lock file while another process could be waiting.
    """
    with open(f"{path}.lock", "a+b") as lock:
        if sys.platform == "win32":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


@contextmanager
def settings_transaction():
    """Serialize profile updates across Desktop and the Mobile server."""
    notifications = []
    try:
        with _settings_write_lock:
            if getattr(_settings_write_state, "held", False):
                yield
                return
            _ensure_config_dir()
            with profile_file_lock(SETTINGS_FILE):
                _settings_write_state.held = True
                _settings_write_state.notifications = notifications
                try:
                    yield
                finally:
                    _settings_write_state.held = False
                    del _settings_write_state.notifications
    finally:
        for notify in notifications:
            notify()


def after_settings_transaction(notify: Callable[[], None]) -> None:
    """Run a notification after releasing the outer settings lock."""
    if getattr(_settings_write_state, "held", False):
        _settings_write_state.notifications.append(notify)
    else:
        notify()


@contextmanager
def edit_settings():
    """Read and commit a group of settings as one transaction."""
    with settings_transaction():
        settings = load_settings()
        yield settings
        save_settings(settings)


def save_settings(settings: dict) -> None:
    with settings_transaction():
        _read_profile_object(SETTINGS_FILE)
        _write_settings(settings)


def desktop_autostart_pending_file() -> Path:
    return Path(SETTINGS_FILE).with_name("desktop-autostart.pending")


def _write_profile_object(path: str, values: dict, *, settings_file: bool = False) -> None:
    """Write privately beside the destination, then publish the complete file."""
    if not isinstance(values, dict):
        raise ValueError("A local profile store must be a JSON object")
    descriptor, tmp = tempfile.mkstemp(
        prefix=f".{Path(path).name}.",
        suffix=".tmp",
        dir=str(Path(path).parent),
        text=True,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as f:
            descriptor = -1
            json.dump(values, f, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        if sys.platform != "win32":
            try:
                os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
            except Exception:
                pass
        # The server can create the first settings file before the GUI runs.
        # A separate one-shot marker cannot be rearmed by a stale settings
        # snapshot. Create it inside the same interprocess transaction.
        if settings_file and not os.path.exists(path):
            try:
                with desktop_autostart_pending_file().open("xb"):
                    pass
            except FileExistsError:
                pass
            except OSError as exc:
                print(f"[CONFIG] login setup marker unavailable: {type(exc).__name__}")
        for delay in (0.02, 0.05, 0.10, None):
            try:
                os.replace(tmp, path)
                break
            except PermissionError as exc:
                # Windows can temporarily deny replacement while another process reads.
                if (delay is None or sys.platform != "win32"
                        or getattr(exc, "winerror", None) not in (5, 32, 33)):
                    raise
                time.sleep(delay)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _write_settings(settings: dict) -> None:
    global _settings_cache_signature, _settings_cache_data
    from osia.deepseek import migrate_settings

    _write_profile_object(SETTINGS_FILE, migrate_settings(settings), settings_file=True)
    # Read the serialized form on the next access, including JSON conversions.
    with _settings_cache_lock:
        _settings_cache_signature = None
        _settings_cache_data = {}


def migrate_transport_defaults() -> bool:
    """Activate direct-first defaults once for pre-schema installations.

    A valid pre-schema file is migrated even when it materialized the former
    ``False`` defaults. Once the marker is present, later administrator opt-outs
    remain untouched. Missing or invalid files are never overwritten here;
    first-run bootstrap owns missing files, while corrupt files are preserved
    for recovery instead of risking unrelated local state.
    """

    with settings_transaction():
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8", errors="strict") as f:
                raw = json.load(f)
        except (OSError, UnicodeError, json.JSONDecodeError):
            return False
        if not isinstance(raw, dict):
            return False
        marker = raw.get("transport_defaults_schema")
        if (
            isinstance(marker, int)
            and not isinstance(marker, bool)
            and marker >= TRANSPORT_DEFAULTS_SCHEMA_VERSION
        ):
            return False
        migrated = dict(raw)
        migrated.update({
            "transport_defaults_schema": TRANSPORT_DEFAULTS_SCHEMA_VERSION,
            "lan_direct_v1": True,
            "webrtc_direct_v1": True,
            "webrtc_stun_urls": [PRODUCTION_STUN_URL],
        })
        save_settings(migrated)
        return True


def get_setting(key: str, default=None):
    snapshot = _settings_snapshot()
    return copy.deepcopy(snapshot[key]) if key in snapshot else default


def set_setting(key: str, value) -> None:
    if key == "wake_word_enabled":
        value = bool(value) and ACOUSTIC_WAKE_AVAILABLE
    if key == "reasoning":
        value = normalize_reasoning_settings(value)
    with edit_settings() as settings:
        settings[key] = value
        if key == "selected_model":
            # Callers that only know a model id must not inherit a stale provider.
            settings["selected_model_provider"] = None
    _notify_setting_changed(key)


def set_model_selection(model_id: str, provider_id: str | None) -> None:
    """Persist the selected model and its provider in one settings revision."""
    with edit_settings() as settings:
        settings["selected_model"] = model_id
        settings["selected_model_provider"] = provider_id
    _notify_setting_changed("selected_model")


def update_api_fallback_slot(provider: str, index: int, value: str | None) -> bool:
    """Edit a single ordered slot atomically. None deletes, index -1 appends."""
    if not provider or type(index) is not int:
        return False
    if value is not None and (not isinstance(value, str) or not value.strip()):
        return False
    with settings_transaction():
        chains = get_setting("api_key_fallbacks", {})
        if not isinstance(chains, dict):
            return False
        chain = chains.get(provider, [])
        if not isinstance(chain, list):
            return False
        if value is not None and index == -1:
            chain.append(value.strip())
        elif not 0 <= index < len(chain):
            return False
        elif value is None:
            chain.pop(index)
        else:
            chain[index] = value.strip()
        if chain:
            chains[provider] = chain
        else:
            chains.pop(provider, None)
        set_setting("api_key_fallbacks", chains)
        return True


def set_skill_enabled_state(name: str, enabled: bool) -> int:
    """Atomically persist one skill flag and its next snapshot revision."""

    with edit_settings() as settings:
        raw_enabled = settings.get("skills_enabled", {}) or {}
        skills_enabled = dict(raw_enabled) if isinstance(raw_enabled, dict) else {}
        skills_enabled[str(name)] = bool(enabled)
        raw_revision = settings.get("skills_state_revision", 0)
        revision = (
            raw_revision
            if isinstance(raw_revision, int) and not isinstance(raw_revision, bool)
            else 0
        )
        revision = max(0, revision) + 1
        settings["skills_enabled"] = skills_enabled
        settings["skills_state_revision"] = revision
    _notify_setting_changed("skills_enabled")
    return revision


def get_reasoning_settings() -> dict:
    return normalize_reasoning_settings(load_settings().get("reasoning"))


def set_reasoning_settings(value) -> None:
    set_setting("reasoning", normalize_reasoning_settings(value))


def set_model_reasoning_option(model_key: str, option_id: str) -> None:
    """Change one model's reasoning option without replacing concurrent edits."""
    with edit_settings() as settings:
        reasoning = normalize_reasoning_settings(settings.get("reasoning"))
        reasoning["models"][model_key] = option_id
        settings["reasoning"] = normalize_reasoning_settings(reasoning)
    _notify_setting_changed("reasoning")


# ── Mobile pairing token ───────────────────────────────────────────────────
# The mobile app authenticates against the token stored in
# ``config/mobile_token.txt`` (the same file the server reads on startup).
# The GUI can reveal it and regenerate it; regenerating invalidates the old
# token so the mobile app must re-pair.

def load_mobile_token() -> str:
    """Return the mobile pairing token, or '' if it hasn't been created yet."""
    try:
        with open(MOBILE_TOKEN_FILE, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:
        return ""


def rendezvous_proof(token: str) -> str:
    """HMAC-SHA256(key=token_utf8, msg='osia-rdv-v1') -> 64-hex (WOR-64).

    The PC publishes this ``proof`` (never the raw token) to the rendezvous
    Worker so the phone can locate the current Cloudflare quick-tunnel URL; the
    Worker derives the lookup key from the same HMAC itself. See
    :mod:`osia.rendezvous`.
    """
    import hmac
    import hashlib
    return hmac.new(token.encode("utf-8"), b"osia-rdv-v1", hashlib.sha256).hexdigest()


def rendezvous_key(token: str) -> str:
    """SHA-256 of the rendezvous ``proof`` HEX STRING -> 64-hex (WOR-98).

    The lookup key the rendezvous Worker stores under (``sha256Hex(proof)`` in the
    public ``mertioz/osia-worker``), derived here on the PC so the SERVER process
    can build a STABLE per-user OAuth redirect_uri
    (``<worker>/oauth/cb/<rendezvous_key>``) that the Worker forwards to this PC's
    current quick-tunnel ``/oauth/callback``. PC, phone, and Worker MUST agree
    byte-for-byte: the digest is over the UTF-8 bytes of the 64-char hex
    :func:`rendezvous_proof` STRING — NOT ``bytes.fromhex(proof)``. See WOR-98 and
    :mod:`osia.rendezvous`.
    """
    import hashlib
    return hashlib.sha256(rendezvous_proof(token).encode("utf-8")).hexdigest()


def ensure_mobile_token(*, upgrade_legacy: bool = False) -> str:
    """Create one pairing identity under the same lock for Desktop and server."""
    with settings_transaction():
        try:
            token = Path(MOBILE_TOKEN_FILE).read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            token = ""
        except (OSError, UnicodeError) as exc:
            raise ProfileReadError(f"Pairing file unreadable ({type(exc).__name__})") from None
        if token and not (upgrade_legacy and len(token) == 16):
            return token
        return regenerate_mobile_token()


def regenerate_mobile_token() -> str:
    """Generate a fresh 20-char mobile token, persist it (0600), and return it."""
    with settings_transaction():
        return _write_new_mobile_token()


def _write_new_mobile_token() -> str:
    token = secrets.token_hex(10)  # 20 hex chars
    descriptor, tmp = tempfile.mkstemp(
        prefix=f".{Path(MOBILE_TOKEN_FILE).name}.",
        suffix=".tmp",
        dir=str(Path(MOBILE_TOKEN_FILE).parent),
        text=True,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as f:
            descriptor = -1
            f.write(token)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        if sys.platform != "win32":
            try:
                os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
            except Exception:
                pass
        os.replace(tmp, MOBILE_TOKEN_FILE)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
    return token


# ── First-launch config bootstrap ──────────────────────────────────────────
# A fresh clone/install ships without the gitignored, security-sensitive config
# files (settings.json, mobile_token.txt) — only settings.example.json is in the
# repo. ``ensure_config_files`` creates whatever is missing on the very first
# launch, on every OS, so first-time setup (and the mobile pairing) works out of
# the box. It is idempotent and best-effort: it only writes files that don't yet
# exist, and never raises (a config-bootstrap failure must not block startup).

def ensure_config_files(create_token: bool = True) -> None:
    """Create any missing config files on first launch (idempotent, best-effort).

    Ensures ``settings.json`` (persisted from ``DEFAULT_SETTINGS``) and — when
    ``create_token`` is True — the mobile pairing token exist on disk, so a fresh
    install on Windows/Mac/Linux works immediately and the mobile WebSocket
    server authenticates against a *persisted* token rather than a memory-only
    one.

    ``create_token`` must be False for callers that do NOT own the mobile-server
    launch (the desktop GUI on Linux, where a separate ``run_server.py`` process
    is the single token creator) — otherwise two processes could race on a fresh
    boot and persist *divergent* tokens, leaving the phone unable to connect
    until the server is restarted. See the call sites in ``osia/main.py`` (GUI)
    and ``osia/server/run_server.py`` (server).
    """
    try:
        _ensure_config_dir()
    except Exception as e:
        print(f"[CONFIG] could not create config dir {CONFIG_DIR!r}: {e}")
        return
    # settings.json — persist the defaults so the file exists for the user to
    # find/edit and so every component reads the same on-disk config.
    if not os.path.exists(SETTINGS_FILE):
        try:
            with settings_transaction():
                if not os.path.exists(SETTINGS_FILE):
                    save_settings(dict(DEFAULT_SETTINGS))
                    print("[CONFIG] Created settings.json from defaults (saved to disk)")
        except Exception as e:
            print(f"[CONFIG] could not create settings.json: {e}")
    try:
        if migrate_transport_defaults():
            print("[CONFIG] Activated direct-first transport defaults")
    except Exception as e:
        print(f"[CONFIG] could not migrate transport defaults: {e}")
    # Use the same locked creation path as the GUI and WebSocket server.
    if create_token:
        try:
            ensure_mobile_token()
        except Exception as e:
            print(f"[CONFIG] could not prepare pairing: {type(e).__name__}")
