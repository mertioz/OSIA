"""Numerical Responses receipts. No prompts, provider IDs or private payloads."""
from __future__ import annotations

import math
from typing import Mapping


_COUNTERS = ("input_tokens", "output_tokens", "cached_tokens", "cache_write_tokens", "reasoning_tokens")


def _count(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def usage_receipt(payload: dict) -> dict:
    """Extract only whitelisted numbers. Missing cache writes are not zero."""
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return {}
    inputs = usage.get("input_tokens_details")
    outputs = usage.get("output_tokens_details")
    inputs = inputs if isinstance(inputs, dict) else {}
    outputs = outputs if isinstance(outputs, dict) else {}
    result = {
        "input_tokens": _count(usage.get("input_tokens")),
        "output_tokens": _count(usage.get("output_tokens")),
        "cached_tokens": _count(inputs.get("cached_tokens")),
        "cache_write_tokens": _count(inputs.get("cache_write_tokens")),
        "reasoning_tokens": _count(outputs.get("reasoning_tokens")),
    }
    if result["input_tokens"] is None or result["output_tokens"] is None:
        return {}
    if (result["cached_tokens"] or 0) + (result["cache_write_tokens"] or 0) > result["input_tokens"]:
        result["cached_tokens"] = result["cache_write_tokens"] = None
    if (result["reasoning_tokens"] or 0) > result["output_tokens"]:
        result["reasoning_tokens"] = None
    tier = payload.get("service_tier")
    result["standard"] = tier in (None, "default", "standard", "auto")
    return result


def request_usage(model: str, receipt: dict) -> dict:
    """Price a *single* request before summing, including long-context rates."""
    from osia.chat_status import model_pricing

    price = model_pricing("openai", model)
    if not receipt:
        return {"reported_requests": 0, "unreported_requests": 1, "cost_usd": None}
    row = {key: receipt[key] for key in _COUNTERS}
    row.update(reported_requests=1, unreported_requests=0, cost_usd=None)
    if not price or not receipt["standard"]:
        return row
    inputs, outputs = row["input_tokens"], row["output_tokens"]
    read, write = row["cached_tokens"], row["cache_write_tokens"]
    write_rate = price.get("cache_write_per_million")
    if write_rate is None and model in {
        "gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano",
        "gpt-5.3-codex", "gpt-5.4", "gpt-5.4-mini", "gpt-5.5",
    }:
        if write is None:
            row["cache_write_tokens"] = write = 0
    if read is None or write is None or (write and write_rate is None):
        return row
    long = inputs > price.get("long_context_threshold", math.inf)
    input_rate = (
        (inputs - read - write) * price["input_per_million"]
        + read * price["cached_input_per_million"]
        + write * (write_rate or 0)
    )
    row["cost_usd"] = round((
        input_rate * (price.get("long_input_multiplier", 1) if long else 1)
        + outputs * price["output_per_million"] * (price.get("long_output_multiplier", 1) if long else 1)
    ) / 1e6, 10)
    return row


def read_usage(value: object) -> dict | None:
    """Validate persisted aggregate metadata without copying arbitrary fields."""
    if not isinstance(value, Mapping):
        return None
    reported, missing = (_count(value.get(k)) for k in ("reported_requests", "unreported_requests"))
    if reported is None or missing is None or reported + missing == 0:
        return None
    row = {"reported_requests": reported, "unreported_requests": missing, "cost_usd": None}
    if not reported:
        return row
    row.update({key: _count(value.get(key)) for key in _COUNTERS})
    if row["input_tokens"] is None or row["output_tokens"] is None:
        return None
    if ((row["cached_tokens"] or 0) + (row["cache_write_tokens"] or 0) > row["input_tokens"]
            or (row["reasoning_tokens"] or 0) > row["output_tokens"]):
        return None
    cost = value.get("cost_usd")
    if not missing and type(cost) in (float, int) and 0 <= cost < 2**63:
        row["cost_usd"] = cost
    return row


def add_usage(previous: dict | None, current: dict) -> dict:
    """Aggregate observed calls, preserving unknown fields and incomplete coverage."""
    if not previous:
        return dict(current)
    result = {k: previous[k] + current[k] for k in ("reported_requests", "unreported_requests")}
    for key in _COUNTERS:
        a = previous.get(key) if previous["reported_requests"] else 0
        b = current.get(key) if current["reported_requests"] else 0
        result[key] = None if a is None or b is None else a + b
    a, b = previous["cost_usd"], current["cost_usd"]
    result["cost_usd"] = None if a is None or b is None else round(a + b, 10)
    return result
