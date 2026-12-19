"""Responses wire adapter for the single canonical Chat/tool loop.

No tools execute here. Native outputs remain private provider context; only
output text and provider-authored summary_text reach the public trace.
"""
from __future__ import annotations

from copy import deepcopy
import json
from types import SimpleNamespace as NS

import httpx
from openai import APIError, APIStatusError, BaseModel

from osia.reasoning import PERSISTENT_HOURS, PERSISTENT_MODEL, openai_persistent_reasoning
from osia.response_usage import usage_receipt


# This boundary requests inline compaction by the selected model, well
# before Astra's long-context pricing threshold. It never ends a turn.
ASTRA_COMPACT_THRESHOLD = 200_000


def uses_responses(provider, model):
    if provider not in {"openai", "xai"} or not model:
        return False
    from osia.models import model_metadata

    return (model_metadata(provider, model) or {}).get("api_protocol") == "responses"


def native_tools():
    from osia.mcp_client.registry import native_tool_descriptions
    from osia.tool_contracts import effective_static_tool_specs, dynamic_tool_specs

    # Availability and schema are live. Preserve the information that used
    # to be available only in the second, textual copy of the inventory.
    descriptions = native_tool_descriptions()
    tools = []
    for spec in (*effective_static_tool_specs(), *dynamic_tool_specs()):
        description = (descriptions.get(spec.name) if spec.dynamic else None) or spec.capability
        contract = f"effect={spec.side_effect.name}, out={spec.result_policy.value}"
        if spec.preconditions:
            contract += ", pre=" + ", ".join(spec.preconditions)
        tools.append({
            "type": "function", "name": spec.name,
            "description": f"{description} [{contract}]",
            "parameters": deepcopy(spec.input_schema),
        })
    return tools


def project_compacted_window(messages, provider, model):
    """Use only the latest *provider-issued* checkpoint on this exact route.

    An inline compaction replaces preceding work, never the canonical store.
    Keep the original instructions, current request, and the active deadline
    in the clear. Never split the calls and replies of an in-flight batch.
    """
    if provider != "openai" or model != PERSISTENT_MODEL:
        return messages
    for index in range(len(messages) - 1, -1, -1):
        frame = messages[index]
        parts = frame.get("content")
        if (frame.get("role") != "assistant" or not frame.get("_provisional")
                or frame.get("_response_route") != [provider, model] or not isinstance(parts, list)):
            continue
        point = next((i for i in reversed(range(len(parts)))
                      if parts[i].get("type") == "compaction" and parts[i].get("encrypted_content")), None)
        if point is None:
            continue
        if any(part.get("type") == "function_call" for part in parts[:point]):
            return messages
        prefix = []
        deadline = None
        for earlier in messages[:index]:
            content = earlier.get("content")
            if earlier.get("_response_route") == [provider, model]:
                if earlier.get("role") == "assistant" and isinstance(content, list):
                    for part in content:
                        if part.get("type") == "reasoning_deadline":
                            deadline = part
            elif (earlier.get("role") in {"system", "developer"}
                  or earlier.get("_scheduled_execution") or earlier.get("_completion_context")
                  or (earlier.get("role") == "user" and not earlier.get("_visual_history")
                      and not earlier.get("_internal"))):
                prefix.append(earlier)
        for part in parts[:point]:
            if part.get("type") == "reasoning_deadline":
                deadline = part
        suffix = parts[point:]
        if deadline and not any(part.get("type") == "reasoning_deadline" for part in suffix):
            suffix = [deadline, *suffix]
        return [*prefix, {**frame, "content": suffix}, *messages[index + 1:]]
    return messages


def input_items(messages):
    result = []
    for message in messages:
        role = message["role"]
        content = message.get("content", "")
        parts = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        ordinary = []

        def flush():
            if ordinary:
                result.append({"role": role, "content": list(ordinary)})
                ordinary.clear()

        for part in parts:
            kind = part.get("type")
            if role == "assistant" and kind in {
                "reasoning", "function_call", "message", "clock_call", "clock_call_output",
                "reasoning_deadline", "current_time_reminder", "compaction", "configuration_update",
            }:
                flush()
                result.append(deepcopy(part))
            elif role == "user" and kind == "function_call_output":
                flush()
                result.append(deepcopy(part))
            elif kind == "text":
                ordinary.append({"type": "output_text" if role == "assistant" else "input_text",
                                 "text": part.get("text", "")})
            elif kind == "image_url":
                image = part["image_url"]
                image = image if isinstance(image, dict) else {"url": image}
                ordinary.append({"type": "input_image", "image_url": image["url"],
                                 **({"detail": image["detail"]} if "detail" in image else {})})
        flush()
        if role == "tool":
            # Standard native Chat Completions history, if provided by a caller.
            if result and result[-1].get("role") == "tool":
                result.pop()
            result.append({"type": "function_call_output", "call_id": message["tool_call_id"],
                           "output": content})
    return result


def _classify_rejection(error, details):
    """Map explicit, non-retryable protocol errors to existing terminal facts.

    A fresh invocation with a rebuilt history cannot repair an unsupported
    field or an invalid replay. Never infer a blocker from frequency or prose.
    """
    if not isinstance(details, dict):
        return
    code = details.get("code")
    param = details.get("param")
    if code == "context_length_exceeded":
        error.reason_code = "provider_context_too_large"
    elif code == "invalid_encrypted_content":
        error.reason_code = "provider_context_invalid"
    elif details.get("type") == "invalid_request_error":
        field = param.split("[", 1)[0].split(".", 1)[0] if isinstance(param, str) else ""
        if field == "input":
            error.reason_code = "provider_context_invalid"
        elif field in {"tools", "reasoning", "include", "store", "context_management"}:
            error.reason_code = "provider_contract_incompatible"
        elif not field and code in (None, "invalid_request_error", "invalid_value", "invalid_type"):
            error.reason_code = "provider_contract_incompatible"


def _failed_response(payload, request=None):
    error = APIError("Responses request failed", request=request, body=None)
    _classify_rejection(error, payload.get("error") or payload)
    return error


def response_message(payload):
    output = deepcopy(payload.get("output") or [])
    public = "".join(part.get("text") or part.get("refusal", "") for item in output
                     if item.get("type") == "message" for part in item.get("content", [])
                     if part.get("type") in {"output_text", "refusal"})
    summary = "".join(part.get("text", "") for item in output
                      if item.get("type") == "reasoning" for part in item.get("summary", [])
                      if part.get("type") == "summary_text")
    return NS(
        content=public, id=payload.get("id", ""), public_thinking=summary,
        native_content=output, response_output=output, osia_usage=usage_receipt(payload),
        tool_calls=[NS(id=item["call_id"], type="function", function=NS(
            name=item["name"], arguments=item.get("arguments", "{}")))
            for item in output if item.get("type") == "function_call"],
    )


def _payload(value):
    if isinstance(value, BaseModel):
        # Older SDKs parse clock items as another union member. Only replay
        # fields actually sent by the API, without synthetic nulls or warnings
        # containing private output. The hosted clock needs no local dispatch.
        return value.to_dict(warnings=False)
    return value.model_dump() if hasattr(value, "model_dump") else value


class ResponsesStream:
    def __init__(self, raw, *, public_reasoning_text=False, persistent=False):
        self.raw, self.message = raw, None
        self.public_reasoning_text = public_reasoning_text
        self.persistent = persistent

    def close(self):
        self.raw.close()

    def __iter__(self):
        complete, summaries = False, {}
        try:
            for event in self.raw:
                data = _payload(event)
                kind = data.get("type")
                delta = NS(content=None, tool_calls=None)
                if kind in {"response.output_text.delta", "response.refusal.delta"}:
                    delta.content = data.get("delta", "")
                elif kind == "response.reasoning_summary_text.delta" or (
                    kind == "response.reasoning_text.delta" and self.public_reasoning_text
                ):
                    key = (data.get("item_id", ""), data.get("summary_index", 0))
                    summaries[key] = summaries.get(key, "") + data.get("delta", "")
                    delta.public_thinking = summaries[key]
                    delta.thinking_source = f"responses:{key[0]}:{key[1]}"
                elif kind in {"response.completed", "response.incomplete"}:
                    payload = data["response"]
                    self.message = response_message(payload)
                    complete = True
                    # Native calls are emitted only once, with complete arguments.
                    delta.tool_calls = [NS(index=i, id=call.id, function=call.function)
                                        for i, call in enumerate(self.message.tool_calls)]
                    yield NS(choices=[NS(delta=delta, finish_reason=(
                        "length" if kind == "response.incomplete" else "stop"))])
                    continue
                elif kind in {"error", "response.failed"}:
                    raise _failed_response(data.get("response") or data, self.raw.response.request)
                yield NS(choices=[NS(delta=delta, finish_reason=None)])
            if not complete:
                raise APIError("Responses stream ended before completion", request=self.raw.response.request, body=None)
        finally:
            self.close()


class ResponsesClient:
    def __init__(self, client, provider):
        self.http_client, self.provider = client, provider
        self.timeout = client.timeout
        self.chat = NS(completions=NS(create=self.create))
        self._unsupported_options = set()

    def close(self):
        self.http_client.close()

    def _remove_rejected_option(self, body, details):
        """A compatible endpoint may explicitly reject optional optimizations.

        Retry only when an actual field was removed following a typed 4xx.
        No receipt, model, clock, tool or reasoning setting may change here.
        """
        if not isinstance(details, dict) or details.get("code") not in {
            "unknown_parameter", "unsupported_parameter", "unsupported_value",
        }:
            return False
        param = details.get("param")
        if not isinstance(param, str):
            return False
        if param.startswith("context_management") and "context_management" in body:
            del body["context_management"]
            self._unsupported_options.add("context_management")
            return True
        if "prompt_cache_breakpoint" in param and body["input"]:
            for block in body["input"][0].get("content") or []:
                if isinstance(block, dict) and "prompt_cache_breakpoint" in block:
                    del block["prompt_cache_breakpoint"]
                    self._unsupported_options.add("prompt_cache_breakpoint")
                    return True
        return False

    def create(self, *, model, messages, stream=False, timeout=None, reasoning_effort=None, **kwargs):
        from osia.models import model_metadata

        metadata = model_metadata(self.provider, model) or {}
        requested = kwargs.get("reasoning")
        experimental = requested.get("experimental") if isinstance(requested, dict) else None
        persistent = isinstance(experimental, dict) and "persistent" in experimental
        if reasoning_effort == "persistent":
            raise ValueError("Persistent is not a fixed reasoning effort in the Responses API.")
        if persistent and (
            self.provider != "openai" or model != PERSISTENT_MODEL
            or metadata.get("api_protocol") != "responses"
            or reasoning_effort is not None or requested != openai_persistent_reasoning()
        ):
            raise ValueError("Persistent requires GPT-6.3 Astra on OpenAI Responses without a fixed effort.")
        if metadata.get("api_protocol") != "responses":
            if reasoning_effort is not None:
                kwargs["reasoning_effort"] = reasoning_effort
            return self.http_client.chat.completions.create(
                model=model, messages=messages, stream=stream,
                **({"timeout": timeout} if timeout is not None else {}), **kwargs)
        native_stream = stream and metadata.get("streaming", True)
        body = {"model": model, "input": input_items(messages), "stream": native_stream,
                "store": False, "tools": kwargs.pop("tools", None) or native_tools(),
                "include": ["reasoning.encrypted_content"]}
        if self.provider == "openai" and model == PERSISTENT_MODEL:
            if "context_management" not in self._unsupported_options:
                body["context_management"] = [
                    {"type": "compaction", "compact_threshold": ASTRA_COMPACT_THRESHOLD},
                ]
            # Keep implicit caching of the growing tool chain. This additional
            # breakpoint also allows reuse when the first user message changes.
            # Leave the default 30-minute lifetime unchanged.
            first = body["input"][0] if body["input"] else {}
            if (first.get("role") == "system" and len(first["content"]) == 1
                    and first["content"][0]["type"] == "input_text"):
                first["role"] = "developer"
                if "prompt_cache_breakpoint" not in self._unsupported_options:
                    first["content"][0]["prompt_cache_breakpoint"] = {"mode": "explicit"}
        # Grok returns its public summary by default; OpenAI requests it.
        reasoning = {"summary": "auto"} if (
            self.provider == "openai" and metadata.get("request_reasoning_summary", True)
        ) else {}
        if persistent:
            reasoning.update(requested)
            body["tools"].append({"type": "clock"})
            # Keep the connection, pool and write limits. One inference can
            # legitimately be silent for the provider's entire deadline.
            timeout = httpx.Timeout(self.timeout if timeout is None else timeout)
            if timeout.read is not None:
                timeout.read += PERSISTENT_HOURS * 3600
        elif reasoning_effort is not None:
            reasoning["effort"] = reasoning_effort
        if reasoning:
            body["reasoning"] = reasoning
        if timeout is not None:
            body["timeout"] = timeout
        while True:
            try:
                response = self.http_client.responses.create(**body)
                break
            except APIStatusError as error:
                if error.status_code in (400, 422):
                    if self._remove_rejected_option(body, error.body):
                        continue
                    _classify_rejection(error, error.body)
                raise
        if native_stream:
            return ResponsesStream(response, persistent=persistent, public_reasoning_text=bool(
                self.provider == "xai" and metadata.get("public_reasoning_text")))
        payload = _payload(response)
        if payload.get("status") == "failed":
            raise _failed_response(payload)
        message = response_message(payload)
        finish = "length" if payload.get("status") == "incomplete" else "stop"
        if stream:
            return CompletedResponseStream(message, finish)
        return NS(choices=[NS(message=message, finish_reason=finish)])


class CompletedResponseStream:
    """Project one completed reply when the provider does not support SSE."""
    def __init__(self, message, finish):
        self.message, self.finish = message, finish

    def close(self):
        pass

    def __iter__(self):
        delta = NS(content=self.message.content,
                   tool_calls=[NS(index=i, id=call.id, function=call.function)
                               for i, call in enumerate(self.message.tool_calls)])
        if self.message.public_thinking:
            delta.public_thinking = self.message.public_thinking
            delta.thinking_source = "responses:" + self.message.id
        yield NS(choices=[NS(delta=delta, finish_reason=self.finish)])


def tool_feedback(message, canonical_calls, results):
    from osia.native_tool_feedback import correlate_results

    calls = [item for item in getattr(message, "response_output", []) or []
             if item.get("type") == "function_call"]
    if not calls:
        return []  # The response used the textual tool protocol.
    proposals = []
    for call in calls:
        try:
            arguments = json.loads(call.get("arguments", "{}"))
        except (ValueError, TypeError, RecursionError):
            arguments = None
        proposals.append({"tool": call["name"], **arguments}
                         if isinstance(arguments, dict) and "tool" not in arguments else None)
    values, extra = correlate_results(proposals, canonical_calls, results)
    return [
        {"type": "function_call_output", "call_id": call["call_id"], "output": value}
        for call, value in zip(calls, values)
    ] + extra
