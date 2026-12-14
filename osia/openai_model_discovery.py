"""Supplement OpenAI's authenticated /models list with public capability data.

Only the public index supplies URL components. Never send a key, a private
model ID or any conversation data to the documentation service.
"""
from __future__ import annotations

from functools import lru_cache
import re
import time

import requests


_ROOT = "https://developers.openai.com/api/docs/models/"
_SLUG = r"[a-z0-9][a-z0-9._-]{0,119}"
_INDEX_LINK = re.compile(r"\]\((?:https://developers\.openai\.com)?/api/docs/models/(" + _SLUG + r")\.md\)")
_MAX_BYTES = 128 * 1024
_PUBLIC_TTL = 600


@lru_cache(maxsize=128)
def _public_page(slug: str, bucket: int, timeout: float) -> str:
    """Cache only anonymous public documents for one refresh interval."""
    if not re.fullmatch(_SLUG, slug):
        raise ValueError("invalid public model slug")
    with requests.get(_ROOT + slug + ".md", timeout=timeout, allow_redirects=False,
                      stream=True, headers={"Accept": "text/markdown"}) as response:
        if response.status_code != 200:
            raise ValueError("model document unavailable")
        body = bytearray()
        for chunk in response.iter_content(16384):
            if len(body) + len(chunk) > _MAX_BYTES:
                raise ValueError("oversized model document")
            body.extend(chunk)
        return body.decode("utf-8").replace("\r\n", "\n")


def _catalogue(index: str) -> set[str]:
    """Skip media, embeddings and shut-down entries before requesting details."""
    result = set()
    skip = False
    for line in index.splitlines():
        if line.startswith("## "):
            skip = line[3:].strip().lower() in {
                "image", "realtime & audio", "open-weight models", "embedding models",
                "deprecated models",
            }
        if not skip and line.startswith("- ["):
            match = _INDEX_LINK.search(line)
            if match:
                result.add(match[1])
    return result


def _contract(slug: str, card: str) -> dict | None:
    """Require an exact identity, text I/O, native functions and a supported API."""
    if not re.search(r"^(?:- )?Model ID: `?" + re.escape(slug) + r"`? *$", card, re.M):
        return None

    def values(field: str) -> set[str]:
        match = re.search(r"^- " + field + r": (.+)$", card, re.M)
        return {v.strip() for v in match[1].split(",")} if match else set()

    inputs = values("Input modalities")
    if "text" not in inputs or "text" not in values("Output modalities"):
        return None
    features = values("Supported features")
    if not features:
        section = card.partition("## Supported features\n")[2].split("\n## ", 1)[0]
        features = set(re.findall(r"^- ([a-z_]+) *$", section, re.M))
    if "function_calling" not in features:
        return None
    endpoints = values("Supported endpoints")
    for protocol, route in (("responses", "responses"), ("chat_completions", "chat/completions")):
        if protocol in endpoints or re.search(
            r"^\|[^|\n]+\| *`/?v1/" + route + r"` *\| *Supported *\| *$", card, re.M
        ):
            break
    else:
        return None
    label = re.match(r"# ([A-Za-z0-9 ._()-]{1,90})\n", card)
    result = {
        "id": slug, "provider": "openai", "label": label[1] if label else slug,
        "api_protocol": protocol, "vision": "image" in inputs,
        "tool_calls": True, "streaming": "streaming" in features,
        "request_reasoning_summary": False,
    }
    limit = re.search(r"^- (?:Context window: ([\d,]+) tokens|([\d,]+) context window) *$", card, re.M)
    if limit:
        digits = (limit[1] or limit[2]).replace(",", "")
        if digits and len(digits) <= 10 and int(digits) > 0:
            result["context_window"] = int(digits)
    return result


def public_contracts(unmapped: set[str], timeout: float) -> dict[str, dict]:
    """Look up only unknown, publicly indexed IDs within a shared time budget."""
    if not unmapped:
        return {}
    now = time.monotonic()
    bucket = int(now // _PUBLIC_TTL)
    deadline = now + min(timeout, 5.0)
    try:
        index = _catalogue(_public_page("all", bucket, min(timeout, 3.0)))
    except (requests.RequestException, ValueError):
        return {}
    found = {}
    for slug in sorted(index & unmapped):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            card = _public_page(slug, bucket, min(remaining, 2.0))
        except (requests.RequestException, ValueError):
            continue
        model = _contract(slug, card)
        if model:
            found[slug] = model
    return found
