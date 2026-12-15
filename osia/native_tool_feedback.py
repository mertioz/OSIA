"""Correlate executed results once, keeping the textual fallback off native wires."""
from __future__ import annotations

from collections.abc import Iterable
import re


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
