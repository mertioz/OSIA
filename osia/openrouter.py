"""OpenRouter Chat Completions transport for OSIA's canonical tool loop."""

from copy import deepcopy
import re
from types import SimpleNamespace

from osia.deepseek import LEGACY_API_IDS
from osia.native_tool_feedback import (
    completion_input as _input_messages, completion_message as _assistant_message, completion_tools,
)


_MODEL_ID = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?::[A-Za-z0-9_.-]+)?")
_CHAT_ENDPOINT = "/api/v1/chat/completions"
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")


def _concrete_model(model: str) -> bool:
    if (
        not _MODEL_ID.fullmatch(model)
        or model.startswith("openrouter/")
        or model.endswith(":batch")
    ):
        return False
    author, slug = model.split("/", 1)
    return author != "deepseek" or slug.split(":", 1)[0] not in LEGACY_API_IDS


def model_capabilities(model: str, item: dict) -> dict | None:
    """Read capabilities from this exact OpenRouter listing, not its author."""
    architecture = item.get("architecture")
    if not _concrete_model(model) or not isinstance(architecture, dict):
        return None
    inputs, outputs = architecture.get("input_modalities"), architecture.get("output_modalities")
    if not all(isinstance(value, list) and "text" in value for value in (inputs, outputs)):
        return None
    endpoints = item.get("endpoints")
    if endpoints is not None and (not isinstance(endpoints, list) or _CHAT_ENDPOINT not in endpoints):
        return None
    parameters = item.get("supported_parameters")
    parameters = parameters if isinstance(parameters, list) else []
    metadata = {
        "label": item.get("name") if isinstance(item.get("name"), str) else model,
        "inputModalities": [value for value in ("text", "image") if value in inputs],
        "vision": "image" in inputs,
        "tool_calls": "tools" in parameters,
        "api_protocol": "chat_completions",
    }
    reasoning = item.get("reasoning")
    if isinstance(reasoning, dict) and ("reasoning" in parameters or "reasoning_effort" in parameters):
        supported = reasoning.get("supported_efforts")
        if isinstance(supported, list):
            metadata["supportedReasoningEfforts"] = [
                effort for effort in REASONING_EFFORTS if effort in supported
                and (effort != "none" or reasoning.get("mandatory") is not True)
            ]
            metadata["defaultReasoningEffort"] = reasoning.get("default_effort")
    return metadata


class OpenRouterStream:
    def __init__(self, raw):
        self.raw = raw
        self._details = []
        self._indexed_details = {}
        self._reasoning = []

    def close(self):
        self.raw.close()

    def _add_detail(self, fragment: dict) -> None:
        index = fragment.get("index")
        key = (index, fragment.get("type")) if isinstance(index, int) else None
        detail = self._indexed_details.get(key) if key is not None else None
        if detail is None:
            detail = deepcopy(fragment)
            self._details.append(detail)
            if key is not None:
                self._indexed_details[key] = detail
            return
        for field, value in fragment.items():
            if value is None:
                continue
            if field in {"text", "summary", "data"} and isinstance(value, str):
                detail[field] = (detail.get(field) or "") + value
            else:
                detail[field] = value

    def __iter__(self):
        finish = None
        try:
            for chunk in self.raw:
                if chunk.choices:
                    choice = chunk.choices[0]
                    finish = choice.finish_reason or finish
                    if finish == "error":
                        raise ConnectionError("OpenRouter stream failed before completion")
                    if finish == "content_filter":
                        raise RuntimeError("OpenRouter returned a failed completion")
                    delta = choice.delta
                    for detail in getattr(delta, "reasoning_details", None) or []:
                        if isinstance(detail, dict):
                            self._add_detail(detail)
                    reasoning = getattr(delta, "reasoning", None)
                    if isinstance(reasoning, str):
                        self._reasoning.append(reasoning)
                yield chunk
            if finish is None:
                raise ConnectionError("OpenRouter stream ended before completion")
        finally:
            self.close()

    def finalize_message(self, message):
        return _assistant_message(message, details=self._details, reasoning="".join(self._reasoning))


class OpenRouterClient:
    def __init__(self, http_client):
        self.http_client = http_client
        self.timeout = http_client.timeout
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def close(self):
        self.http_client.close()

    def create(self, *, model, messages, stream=False, timeout=None, **kwargs):
        from osia.models import model_metadata

        if not _concrete_model(model):
            raise ValueError("ERROR: Select an exact OpenRouter chat model.")
        metadata = model_metadata("openrouter", model) or {}
        if metadata.get("tool_calls") is True and "tools" not in kwargs:
            kwargs["tools"] = completion_tools("openrouter")
        if kwargs.get("tools") or kwargs.get("reasoning_effort"):
            kwargs["extra_body"] = {
                **(kwargs.get("extra_body") or {}), "provider": {"require_parameters": True},
            }
        if timeout is not None:
            kwargs["timeout"] = timeout
        response = self.http_client.chat.completions.create(
            model=model, messages=_input_messages(messages), stream=stream, **kwargs,
        )
        if stream:
            return OpenRouterStream(response)
        choice = response.choices[0]
        if choice.finish_reason in {"error", "content_filter"}:
            raise RuntimeError("OpenRouter returned a failed completion")
        message = choice.message
        if choice.finish_reason != "length":
            message = _assistant_message(
                message, details=getattr(message, "reasoning_details", None),
                reasoning=getattr(message, "reasoning", None),
            )
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=choice.finish_reason)])
