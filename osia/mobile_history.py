"""Local read model of authenticated Mobile sessions. Only the server writes it."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import threading

from osia import config
from osia.utils.atomic_json import publish_json, staged_json


FILENAME = "mobile_connections.json"
TRANSPORTS = ("lan", "webrtc", "relay")
_PLATFORMS = ("android", "ios")
_ID = re.compile(r"[a-f0-9]{64}")


def history_path() -> Path:
    return Path(config.CONFIG_DIR) / FILENAME


def _token_revision(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _model(value) -> str:
    # Never render an account name, address, link, markup or long identifier.
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ()+_-]{0,39}", value):
        return ""
    if re.search(r"[0-9]{7}|[A-Fa-f0-9]{12}|[A-Za-z0-9_-]{18}", value):
        return ""
    return value.strip()


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("devices"), dict):
        raise ValueError("invalid connection history")
    return data


def _is_live(data: dict, token_path: Path) -> bool:
    if not data.get("active") or data.get("revision") != _token_revision(token_path):
        return False
    pid = data.get("pid")
    if type(pid) is not int or not 0 < pid < 2**31:
        return False
    from osia.turn_terminality import live_process_identity
    alive, identity = live_process_identity(pid)
    return bool(alive and identity and identity == data.get("owner"))


def snapshot(path: Path | None = None, token_path: Path | None = None) -> list[dict]:
    """Never infer presence from the last successful login or a recycled PID."""
    data = _read(path or history_path())
    current = _is_live(data, token_path or Path(config.MOBILE_TOKEN_FILE))
    active = data.get("active", {}) if current else {}
    rows = []
    for key, entry in data.get("devices", {}).items():
        if not _ID.fullmatch(key) or not isinstance(entry, dict):
            continue
        first, last = entry.get("first"), entry.get("last")
        if not all(type(t) is int and 0 < t < 253402300800 for t in (first, last)):
            continue
        sessions = active.get(key, [])
        rows.append({
            "model": _model(entry.get("model")),
            "platform": entry.get("platform") if entry.get("platform") in _PLATFORMS else "",
            "first": first, "last": last,
            "sessions": [(s["since"], s["via"] if s["via"] in TRANSPORTS else "")
                         for s in sessions if isinstance(s, dict) and type(s.get("since")) is int
                         and first <= s["since"] <= last and "via" in s],
        })
    return sorted(rows, key=lambda row: (bool(row["sessions"]), row["last"]), reverse=True)


class ConnectionHistory:
    """One writer per server. Distinct sockets can share an installation identity."""

    def __init__(self, path: Path | None = None, token_path: Path | None = None):
        self.path = path or history_path()
        self.token_path = token_path or Path(config.MOBILE_TOKEN_FILE)
        self.revision = _token_revision(self.token_path)
        self._lock = threading.Lock()
        self._sessions: dict[object, tuple[str, int, str]] = {}
        self._devices: dict | None = None

    def connected(self, socket, device_id: str, profile, via: str, since: int) -> None:
        """Bind once. A provisional legacy session may acquire an ID during sync."""
        profile = profile if isinstance(profile, dict) else {}
        install_id = profile.get("id")
        stable = isinstance(install_id, str) and _ID.fullmatch(install_id)
        material = "app:" + install_id if stable else "session:" + device_id
        anonymous = not stable and not device_id
        key = os.urandom(32).hex() if anonymous else hashlib.sha256(material.encode()).hexdigest()
        with self._lock:
            if self._devices is None:
                self._devices = _read(self.path).get("devices", {})
            old = self._sessions.get(socket)
            if old:
                if old[0] == key:
                    return
                # Only a one-use anonymous bridge key may be replaced.
                if not self._devices[old[0]].get("anonymous"):
                    return
                self._devices.pop(old[0])
            entry = self._devices.setdefault(key, {"first": since, "last": since})
            if not isinstance(entry, dict) or any(type(entry.get(k)) is not int for k in ("first", "last")):
                raise ValueError("invalid connection record")
            entry["first"] = min(entry["first"], since)
            entry["last"] = max(entry["last"], since)
            if anonymous:
                entry["anonymous"] = True
            if profile.get("platform") in _PLATFORMS:
                if entry.get("platform") != profile["platform"]:
                    entry.pop("model", None)
                entry["platform"] = profile["platform"]
                if profile["platform"] == "android" and (model := _model(profile.get("model"))):
                    entry["model"] = model
            self._sessions[socket] = key, since, via if via in TRANSPORTS else ""
            self._save()

    def disconnected(self, socket) -> None:
        with self._lock:
            if self._sessions.pop(socket, None) is not None:
                self._save()

    def _save(self) -> None:
        if self.revision != _token_revision(self.token_path):
            return  # A replacement server now owns this profile.
        active = {}
        for key, since, via in self._sessions.values():
            active.setdefault(key, []).append({"since": since, "via": via})
        from osia.turn_terminality import live_process_identity
        pid = os.getpid()
        data = {"devices": self._devices, "active": active, "revision": self.revision,
                "pid": pid, "owner": live_process_identity(pid)[1]}
        with staged_json(self.path, data, compact=True) as staged:
            publish_json(staged, self.path)
