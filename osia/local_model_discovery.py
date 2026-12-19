"""Read local model inventories without launching or modifying a runtime."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import requests


def _read_runtime(session, url: str, *, headers=None, model=None) -> dict | None:
    try:
        timeout = (0.4 if _is_loopback(url) else 1.0, 1.5)
        if model is None:
            response = session.get(url, headers=headers, timeout=timeout, allow_redirects=False)
        else:
            # Ollama's read-only show endpoint takes a POST. Never send a prompt.
            response = session.post(url, json={"model": model}, timeout=timeout, allow_redirects=False)
        if response.status_code != 200:
            if headers and url.endswith("/models") and not url.endswith("/api/v1/models"):
                # Only the OpenAI-compatible listing determines callability.
                # Failure of the optional metadata probe cannot reject a key.
                from osia.models import ModelDiscoveryError
                from osia.utils.key_chain import is_technical_error

                failure = ModelDiscoveryError(response.status_code)
                if is_technical_error(failure):
                    raise failure
            return None
        payload = response.json()
    except (requests.ConnectionError, requests.Timeout):
        raise
    except (requests.RequestException, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _json_list(session, url: str, field: str, *, headers=None) -> list | None:
    value = (_read_runtime(session, url, headers=headers) or {}).get(field)
    return value if isinstance(value, list) else None


def _positive(value):
    return value if type(value) is int and value > 0 else None


def _effort_levels(values, rejected=()) -> list[str]:
    """Only public, distinct Chat effort values, in the runtime's order."""
    if not isinstance(values, list) or not isinstance(rejected, (list, tuple)):
        return []
    return list(dict.fromkeys(level for level in values if isinstance(level, str)
                              and re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", level)
                              and level not in rejected and level not in {"auto", "default", "persistent"}))


def _compatible_metadata(row, props=None) -> dict | None:
    """Keep only explicit chat, image, tool and *runtime* context facts."""
    meta = row.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    architecture = row.get("architecture")
    architecture = architecture if isinstance(architecture, dict) else {}
    inputs = architecture.get("input_modalities", row.get("input_modalities"))
    outputs = architecture.get("output_modalities", row.get("output_modalities"))
    if (row.get("type") in ("embedding", "embeddings", "reranker", "decision")
            or any(isinstance(v, list) and "text" not in v for v in (inputs, outputs))):
        return None
    result = {}
    if isinstance(inputs, list):
        result["vision"] = "image" in inputs
    context = _positive(meta.get("n_ctx")) or _positive(row.get("context_length"))
    if props and props.get("model_alias") == row.get("id"):
        result.update(loaded=True, runtime="llamacpp")
        settings = props.get("default_generation_settings")
        if isinstance(settings, dict):
            context = _positive(settings.get("n_ctx")) or context
        caps = props.get("chat_template_caps")
        if isinstance(caps, dict) and type(caps.get("supports_tools")) is bool:
            result["tool_calls"] = caps["supports_tools"] and caps.get("supports_tool_calls") is not False
        if isinstance(caps, dict) and caps.get("supports_reasoning_effort") is True:
            levels = _effort_levels(caps.get("reasoning_effort_levels"), caps.get("reasoning_effort_rejected", ()))
            if levels:
                result["supportedReasoningEfforts"] = levels
        modalities = props.get("modalities")
        if isinstance(modalities, dict) and type(modalities.get("vision")) is bool:
            result["vision"] = modalities["vision"]
    if context:
        result["context_window"] = context
    return result


def _compatible_rows(session, base_url, headers=None):
    rows = _json_list(session, base_url.rstrip("/") + "/models", "data", headers=headers)
    if rows is None:
        return None
    props = None
    if any(isinstance(row, dict) and row.get("owned_by") == "llamacpp" for row in rows):
        try:
            props = _read_runtime(session, _server_root(base_url) + "/props", headers=headers)
        except (requests.ConnectionError, requests.Timeout):
            pass
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        mid = _identifier(row.get("id"))
        facts = _compatible_metadata(row, props if row.get("owned_by") == "llamacpp" else None)
        if mid and facts is not None and not mid.startswith("text-embedding-"):
            result.append((mid, facts))
    return result


def _is_loopback(url: str) -> bool:
    try:
        host = urlsplit(url).hostname or ""
        if host.casefold() == "localhost":
            return True
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _server_root(base_url: str) -> str:
    return base_url.rstrip("/").removesuffix("/v1")


def ollama_loopback_endpoint(default: str) -> str:
    """Use Ollama's configured loopback port for both discovery and inference."""
    host = os.environ.get("OLLAMA_HOST", "").strip()
    if not host:
        return default
    if "://" not in host:
        host = "http://" + host
    try:
        parsed = urlsplit(host)
        port = parsed.port or 11434
    except ValueError:
        return default
    if (
        parsed.scheme not in {"http", "https"} or parsed.username is not None
        or parsed.query or parsed.fragment or parsed.path.strip("/")
    ):
        return default
    if parsed.hostname in {"0.0.0.0", "::"}:
        netloc = "127.0.0.1" if parsed.hostname == "0.0.0.0" else "[::1]"
    elif _is_loopback(host):
        netloc = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    else:
        return default
    return f"{parsed.scheme}://{netloc}:{port}/v1"


def _identifier(value) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        return ""
    if any(ord(char) < 32 for char in value):
        return ""
    return value.strip()


def _model(provider: str, identity: str, *, available: bool, label: str = "", **metadata) -> dict:
    return {
        "id": identity, "label": label or identity, "provider": provider, "tier": "light",
        "available": available, "availability": "listed" if available else "installed",
        **metadata,
    }


def _read_local_json(path: Path, limit: int):
    try:
        with path.open(encoding="utf-8") as stream:
            text = stream.read(limit + 1)
        return json.loads(text) if len(text) <= limit else None
    except (OSError, ValueError):
        return None


def _ollama_disk_models() -> list[dict]:
    configured = os.environ.get("OLLAMA_MODELS", "").strip()
    directory = Path(configured).expanduser() if configured else Path.home() / ".ollama" / "models"
    manifests = directory / "manifests"
    models = []
    try:
        for entry in manifests.glob("*/*/*/*"):
            if not entry.is_file():
                continue
            host, namespace, name, tag = entry.relative_to(manifests).parts
            if any(part.startswith(".") or any(char.isspace() for char in part)
                   for part in (host, namespace, name, tag)):
                continue
            manifest = _read_local_json(entry, 2 * 1024 * 1024)
            if not isinstance(manifest, dict) or not any(
                manifest.get(field) for field in ("layers", "manifests", "digest")
            ):
                continue
            prefix = f"{host}/{namespace}/" if host != "registry.ollama.ai" else (
                "" if namespace == "library" else f"{namespace}/"
            )
            models.append(_model("ollama", f"{prefix}{name}:{tag}", available=False))
    except OSError:
        pass
    return models


def _ollama_metadata(row: dict) -> dict | None:
    if row.get("remote_host") or row.get("remote_model"):
        return None
    caps = row.get("capabilities")
    facts = {}
    if isinstance(caps, list) and caps:
        if "completion" not in caps:
            return None
        facts.update(vision="vision" in caps, tool_calls="tools" in caps)
    thinking = row.get("thinking")
    if isinstance(thinking, dict) and isinstance(thinking.get("values"), list):
        values = thinking["values"]
        levels = _effort_levels(values)
        if any(value is True for value in values) and not levels:
            levels = ["on"]
            facts["boolean_thinking"] = True
        if levels and any(value is False for value in values) and "none" not in levels:
            levels.insert(0, "none")
        if levels:
            facts["supportedReasoningEfforts"] = levels
            default = thinking.get("default")
            default = "none" if default is False else "on" if default is True else default
            if default in levels:
                facts["defaultReasoningEffort"] = default
    parameters = row.get("parameters")
    if isinstance(parameters, str):
        context = re.search(r"(?m)^[ \t]*num_ctx[ \t]+([1-9][0-9]{0,8})[ \t]*$", parameters)
        if context:
            facts["context_window"] = int(context[1])
    # Training capacity is a ceiling, not the size of the active allocator.
    info = row.get("model_info")
    if isinstance(info, dict):
        maximum = _positive(info.get(str(info.get("general.architecture")) + ".context_length"))
        if maximum:
            facts["max_context_length"] = maximum
    return facts


@lru_cache(maxsize=256)
def _ollama_show(root: str, mid: str, digest: str) -> dict | None:
    """Cache sanitized, immutable manifest facts by exact server, tag and digest."""
    with requests.Session() as session:
        session.trust_env = not _is_loopback(root)
        data = _read_runtime(session, root + "/api/show", model=mid)
    if data is None or data.get("error"):
        raise ValueError("unavailable model metadata")
    return _ollama_metadata(data)


def _ollama_inventory(session, root, rows):
    tags = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        mid = _identifier(row.get("model") or row.get("name") or row.get("id"))
        if mid and _ollama_metadata(row) is not None:
            tags.setdefault(mid, row)
    running = {}
    if any(row.get("digest") for row in tags.values()):
        try:
            loaded = _json_list(session, root + "/api/ps", "models") or []
        except (requests.ConnectionError, requests.Timeout):
            loaded = []
        for row in loaded:
            if isinstance(row, dict):
                running[_identifier(row.get("model") or row.get("name"))] = row

    deadline = time.monotonic() + 2.5

    def describe(mid):
        row = tags[mid]
        facts = _ollama_metadata(row)
        digest = _identifier(row.get("digest"))
        if digest and time.monotonic() < deadline:
            try:
                details = _ollama_show(root, mid, digest)
                if details is None:
                    return None
                facts.update(details)
            except (requests.RequestException, ValueError):
                pass  # A failed optional lookup must not hide a listed model.
        active = running.get(mid, {})
        if digest and active and active.get("digest", digest) == digest:
            facts["loaded"] = True
            if _positive(active.get("context_length")):
                facts["context_window"] = active["context_length"]
        if "max_context_length" in facts:
            # Training capacity does not establish an active runtime window.
            if "context_window" in facts:
                facts["context_window"] = min(facts["context_window"], facts["max_context_length"])
        return _model("ollama", mid, available=True, runtime="ollama", **facts)

    if len(tags) < 2:
        return list(filter(None, map(describe, tags)))
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="ollama-show") as pool:
        return list(filter(None, pool.map(describe, tags)))


def query_ollama_models(base_url: str) -> list[dict]:
    root = _server_root(base_url)
    with requests.Session() as session:
        # Never send discovery requests for loopback runtimes through a proxy.
        session.trust_env = not _is_loopback(root)
        try:
            rows = _json_list(session, root + "/api/tags", "models")
            if rows is not None:
                return _ollama_inventory(session, root, rows)
            compatible = _compatible_rows(session, base_url)
            if compatible is not None:
                return [_model("ollama", mid, available=True, **facts)
                        for mid, facts in dict(compatible).items()]
        except (requests.ConnectionError, requests.Timeout):
            pass
    return _ollama_disk_models() if _is_loopback(root) else []


def _lmstudio_disk_models() -> tuple[dict[str, dict], dict[str, str]]:
    """Project verified files from LM Studio's optional on-disk model index."""
    home = Path(os.environ.get("LMSTUDIO_HOME") or (Path.home() / ".lmstudio"))
    path = home / ".internal" / "model-index-cache.json"
    data = _read_local_json(path, 16 * 1024 * 1024)
    rows = data.get("models") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return {}, {}
    models, aliases = {}, {}
    for row in rows:
        if not isinstance(row, dict) or row.get("domain") != "llm":
            continue
        mid = _identifier(row.get("indexedModelIdentifier"))
        entry = row.get("entryPoint")
        filename = entry.get("absPath") if isinstance(entry, dict) else None
        if not filename and row.get("format") == "mlx":
            filename = row.get("concreteModelDirAbsolutePath")
        if not mid or not isinstance(filename, str) or not Path(filename).is_absolute():
            continue
        try:
            if not Path(filename).exists():
                continue
        except OSError:
            continue
        models[mid] = _model("lmstudio", mid, available=False,
                              label=_identifier(row.get("displayName")))
        alias = _identifier(row.get("defaultIdentifier"))
        if alias:
            aliases[alias] = mid if alias not in aliases else ""
    return models, aliases


def _lmstudio_metadata(row: dict, instance=None) -> dict:
    caps = row.get("capabilities")
    result = {"runtime": "lmstudio"}
    if isinstance(caps, dict):
        if isinstance(caps.get("vision"), bool):
            result["vision"] = caps["vision"]
        if isinstance(caps.get("trained_for_tool_use"), bool):
            result["tool_calls"] = caps["trained_for_tool_use"]
    config = instance.get("config") if isinstance(instance, dict) else None
    context = config.get("context_length") if isinstance(config, dict) else None
    if instance is not None:
        result["loaded"] = True
    if _positive(row.get("max_context_length")):
        result["max_context_length"] = row["max_context_length"]
    if _positive(context):
        result["context_window"] = min(context, result.get("max_context_length", context))
    return result


def query_lmstudio_models(base_url: str, headers=None) -> list[dict]:
    root = _server_root(base_url)
    native = compatible = None
    with requests.Session() as session:
        session.trust_env = not _is_loopback(root)
        reachable = True
        try:
            native = _json_list(session, root + "/api/v1/models", "models", headers=headers)
        except requests.ConnectionError:
            reachable = False
        except requests.Timeout:
            pass
        if reachable:
            try:
                compatible = _compatible_rows(session, base_url, headers)
            except (requests.ConnectionError, requests.Timeout):
                pass

    inventory, disk_aliases = _lmstudio_disk_models() if native is None and _is_loopback(root) else ({}, {})
    instance_metadata, excluded = {}, set()
    for row in native or []:
        if not isinstance(row, dict):
            continue
        mid = _identifier(row.get("key"))
        instances = row.get("loaded_instances")
        instances = [entry for entry in instances if isinstance(entry, dict)] if isinstance(instances, list) else []
        if row.get("type") != "llm":
            excluded.update([mid, *(_identifier(entry.get("id")) for entry in instances)])
            continue
        label = _identifier(row.get("display_name")) or mid
        if mid:
            inventory[mid] = _model("lmstudio", mid, available=False, label=label, **_lmstudio_metadata(row))
        for instance in instances:
            alias = _identifier(instance.get("id"))
            if alias:
                instance_metadata[alias] = (label, _lmstudio_metadata(row, instance))

    for mid, facts in compatible or []:
        if mid in excluded:
            continue
        label, metadata = instance_metadata.get(mid, ("", {}))
        previous = inventory.get(mid)
        if previous is None and disk_aliases.get(mid):
            previous = inventory.pop(disk_aliases[mid], None)
        if previous is not None and not label:
            inventory[mid] = {**previous, **facts, "id": mid, "available": True, "availability": "listed"}
        else:
            inventory[mid] = _model("lmstudio", mid, available=True, label=label, **{**facts, **metadata})
    return list(inventory.values())
