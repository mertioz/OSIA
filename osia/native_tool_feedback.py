"""Correlate executed results once, keeping the textual fallback off native wires."""
from __future__ import annotations

from collections.abc import Iterable
import json
import re
from types import SimpleNamespace


_RECEIPT_SUFFIX = re.compile(r"\n\[OSIA receipt: [0-9a-f]{24}\]\Z")


def project_repeated_outputs(messages: list[dict]) -> tuple[list[dict], int]:
    """Share exact large outputs only within the actual provider window.

    Keep the first copy verbatim. Later executions have their own distinct
    call IDs and receipt suffixes. The forward-only projection never edits
    earlier input, the canonical history, or any result in the action ledger.
    """
    originals = {}
    projected = list(messages)
    ordinal = saved = 0
    for index, frame in enumerate(messages):
        parts = frame.get("content")
        if frame.get("role") != "user" or not isinstance(parts, list):
            continue
        replacements = None
        for position, part in enumerate(parts):
            if part.get("type") != "function_call_output":
                continue
            ordinal += 1
            output = part.get("output")
            if not isinstance(output, str) or len(output) < 1024:
                continue
            match = _RECEIPT_SUFFIX.search(output)
            body = output[:match.start()] if match else output
            first = originals.setdefault(body, ordinal)
            if first == ordinal:
                continue
            if replacements is None:
                replacements = list(parts)
            reference = (
                f"[OSIA: This separate execution returned an identical result to function "
                f"output #{first} above ({len(body)} characters, excluding receipt IDs). "
                "Reuse that text. Assess this attempt from its own receipt.]"
            )
            replacements[position] = {**part, "output": reference + (match.group() if match else "")}
            saved += 1
        if replacements is not None:
            projected[index] = {**frame, "content": replacements}
    return (projected if saved else messages), saved


def correlate_results(
    proposals: Iterable[dict | None], calls: list[dict], results: list[str],
) -> tuple[list[str], list[dict]]:
    """Consume each matching occurrence separately, including identical calls.

    A skipped proposal still needs a protocol reply. A result from a textual
    call mixed into a native batch still needs to reach the model. Never put
    the entire batch in a second user message after the native replies.
    """
    available = list(enumerate(calls))
    assigned = set()
    outputs = []
    for proposal in proposals:
        value = "No canonical execution receipt is correlated with this call."
        for position, (index, call) in enumerate(available):
            if proposal == call:
                available.pop(position)
                if index < len(results):
                    assigned.add(index)
                    value = results[index]
                break
        outputs.append(value)
    remaining = [value for index, value in enumerate(results) if index not in assigned]
    extra = []
    if remaining:
        extra.append({"type": "text", "text": "<tool_result>\n" + "\n\n".join(remaining) + "\n</tool_result>"})
    return outputs, extra


_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_TOOL_REQUEST = "chat_completion_request"
_TOOL_RESULT = "chat_completion_result"


def completion_tools(provider: str) -> list[dict]:
    """The same OpenAI function schema is accepted by compatible Chat clients."""
    from osia.mcp_client.registry import native_tool_descriptions
    from osia.tool_contracts import dynamic_tool_specs, effective_static_tool_specs

    descriptions = native_tool_descriptions()
    return [
        {"type": "function", "function": {
            "name": spec.name,
            "description": descriptions.get(spec.name) or spec.capability,
            "parameters": spec.input_schema,
        }}
        for spec in (*effective_static_tool_specs(), *dynamic_tool_specs())
        if _TOOL_NAME.fullmatch(spec.name) and (not spec.providers or provider in spec.providers)
    ]


def request_tools(provider: str, model: str, client) -> list[dict] | None:
    """Prepare a single actual schema snapshot for both accounting and dispatch."""
    from osia.models import LOCAL_PROVIDERS, model_metadata
    from osia.responses_api import ResponsesClient, native_tools, uses_responses
    from osia.claude_messages import ClaudeMessagesClient, native_tools as claude_tools
    from osia.openrouter import OpenRouterClient

    if isinstance(client, ResponsesClient) and uses_responses(provider, model):
        return native_tools()
    if isinstance(client, ClaudeMessagesClient):
        return claude_tools()
    if not isinstance(client, OpenRouterClient) and provider not in LOCAL_PROVIDERS:
        return None
    facts = model_metadata(provider, model) or {}
    if facts.get("tool_calls") is not True:
        return None
    if provider in LOCAL_PROVIDERS:
        # Text signatures fit small windows. Prefer native correlation when
        # the runtime supports it and its complete schemas fit comfortably.
        limit = facts.get("context_window")
        if type(limit) is not int or limit < 32_768:
            return None
        tools = completion_tools(provider)
        return tools if schema_tokens(tools) <= limit // 3 else None
    return completion_tools(provider)


def schema_tokens(tools: list[dict]) -> int:
    schemas = json.dumps(tools, ensure_ascii=False, separators=(",", ":"))
    return (len(schemas.encode("utf-8")) + 1) // 2


def complete_catalogue(tools: list[dict]) -> bool:
    """An unrepresentable function name still needs the textual inventory."""
    from osia.tool_contracts import dynamic_tool_specs, effective_static_tool_specs

    names = {tool.get("function", tool).get("name") for tool in tools}
    return all(spec.name in names for spec in (*effective_static_tool_specs(), *dynamic_tool_specs()))


def completion_message(message, *, details=None, reasoning=None):
    content = getattr(message, "content", None)
    tool_calls = getattr(message, "tool_calls", None) or []
    if not tool_calls:
        return message

    wire_calls, parsed, ids = [], [], set()
    for call in tool_calls:
        call_id = getattr(call, "id", None)
        function = getattr(call, "function", None)
        name = getattr(function, "name", None)
        arguments = getattr(function, "arguments", None)
        if (
            not isinstance(call_id, str) or not call_id or call_id in ids
            or not isinstance(name, str) or not name
        ):
            raise ValueError("Provider returned an uncorrelated tool call")
        try:
            kwargs = json.loads(arguments)
        except (TypeError, ValueError):
            kwargs = None
        if not isinstance(kwargs, dict) or "tool" in kwargs:
            raise ValueError("Provider returned invalid tool arguments")
        ids.add(call_id)
        wire_calls.append({
            "type": "function", "id": call_id,
            "function": {"name": name, "arguments": arguments},
        })
        parsed.append({"tool": name, **kwargs})

    wire = {"role": "assistant", "content": content, "tool_calls": wire_calls}
    if details:
        wire["reasoning_details"] = details
    elif reasoning:
        wire["reasoning"] = reasoning
    fallback = "\n".join(f"<tool_call>{json.dumps(call, ensure_ascii=False)}</tool_call>" for call in parsed)
    return SimpleNamespace(
        content=content, tool_calls=tool_calls, completion_calls=list(zip(wire_calls, parsed)),
        native_content=[{"type": _TOOL_REQUEST, "message": wire, "fallback": fallback}],
        route_bound_tool_content=True,
    )


def completion_feedback(message, canonical_calls, results):
    proposals = (expected for _, expected in message.completion_calls)
    values, extra = correlate_results(proposals, canonical_calls, results)
    return [
        {"type": _TOOL_RESULT, "tool_call_id": wire["id"], "content": value}
        for (wire, _), value in zip(message.completion_calls, values)
    ] + extra


def _parts(message: dict) -> list[dict]:
    content = message.get("content")
    return content if isinstance(content, list) else []


def completion_input(messages: list[dict]) -> list[dict]:
    """Project complete native pairs. A suspended turn can use its text receipt."""
    output = []
    for index, message in enumerate(messages):
        parts = _parts(message)
        request = next((part for part in parts if part.get("type") in (_TOOL_REQUEST, "openrouter_tool_request")), None)
        if request and message["role"] == "assistant":
            following = messages[index + 1] if index + 1 < len(messages) else {}
            receipts = [part for part in _parts(following) if part.get("type") in (_TOOL_RESULT, "openrouter_tool_result")]
            wire = request["message"]
            receipt_ids = [part["tool_call_id"] for part in receipts]
            call_ids = [call["id"] for call in wire["tool_calls"]]
            if following.get("role") == "user" and receipt_ids == call_ids:
                output.append(wire)
                output.extend({
                    "role": "tool", "tool_call_id": part["tool_call_id"], "content": part["content"],
                } for part in receipts)
            else:
                # Compaction or a durable suspend can remove the matching tool
                # response. Keep the proposal as text and let the real receipt
                # inform the next request rather than inventing a tool result.
                output.append({"role": "assistant", "content": request["fallback"]})
        elif parts:
            # Other providers also use internal chunk types. Only the public
            # text and actual image content belong in this transport.
            content = [part for part in parts if part.get("type") in {"text", "image_url"}]
            if content:
                output.append({**message, "content": content})
        else:
            output.append(message)
    return output
