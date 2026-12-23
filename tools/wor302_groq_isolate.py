"""WOR-302 Groq contract isolation probe (not production code).

Replays the exact OSIA wire messages against Groq with controlled request
variants to determine the causal contract mismatch behind:

    HTTP 400 tool_use_failed: "Tool choice is none, but model called a tool"

Run: python tools/wor302_groq_isolate.py --live
"""

from __future__ import annotations

import argparse
import json
import sys

from osia.agent import OSIAAgent


TASK = (
    "Crée un dossier WOR302_TEST sur mon Bureau, crée dedans deux petits "
    "fichiers texte alpha.txt et beta.txt avec un contenu précis "
    "(alpha.txt contient bonjour-302, beta.txt contient victoire-302), "
    "puis vérifie-les."
)


def _call(client, model: str, messages, **extra) -> dict:
    payload = {"model": model, "messages": messages, "max_tokens": 2048}
    payload.update(extra)
    try:
        response = client.chat.completions.create(**payload)
        message = response.choices[0].message
        return {
            "ok": True,
            "finish_reason": response.choices[0].finish_reason,
            "content_len": len(message.content or ""),
            "content_prefix": (message.content or "")[:300],
            "native_tool_calls": len(getattr(message, "tool_calls", None) or []),
        }
    except Exception as exc:
        body = getattr(exc, "body", None)
        return {
            "ok": False,
            "error_type": type(exc).__name__,
            "status": getattr(exc, "status_code", None),
            "error": str(exc)[:300],
            "error_code": (body or {}).get("code") if isinstance(body, dict) else None,
            "failed_generation": (
                str((body or {}).get("failed_generation") or "")[:600]
                if isinstance(body, dict) else ""
            ),
        }


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--model", default="openai/gpt-oss-120b")
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    agent = OSIAAgent(model=args.model, lang="fr")
    agent.set_model(args.model, provider="groq")
    agent.messages.append({"role": "user", "content": TASK})
    wire = agent._wire_messages()
    client = agent.client

    results = {}

    results["v0_osia_wire"] = _call(client, args.model, wire)

    system = wire[0]
    extra_rule = (
        "\n\n## Native function calling\n"
        "You have NO native function-calling tools in this request. Do not "
        "emit native function-call or tool-call channel output. To act, "
        "write OSIA textual JSON inside <tool_call> tags as instructed above."
    )
    system_with_rule = dict(system)
    system_with_rule["content"] = str(system.get("content") or "") + extra_rule
    results["v1_osia_wire_plus_textual_rule"] = _call(
        client, args.model, [system_with_rule] + list(wire[1:]),
    )

    native_tools = [{
        "type": "function",
        "function": {
            "name": "create_directory",
            "description": "Create a directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    }]
    results["v2_osia_wire_native_tools_auto"] = _call(
        client, args.model, wire, tools=native_tools, tool_choice="auto",
    )

    results["v3_osia_wire_native_tools_none"] = _call(
        client, args.model, wire, tools=native_tools, tool_choice="none",
    )

    bridge = [{
        "type": "function",
        "function": {
            "name": "osia_tool_call",
            "description": (
                "Execute one OSIA capability. Pass the exact OSIA tool name "
                "in `tool` and its exact arguments as additional top-level "
                "fields of the arguments object."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tool": {"type": "string"},
                },
                "required": ["tool"],
                "additionalProperties": True,
            },
        },
    }]
    results["v4_osia_wire_bridge_tool_auto"] = _call(
        client, args.model, wire, tools=bridge, tool_choice="auto",
    )
    results["v5_osia_wire_bridge_tool_default"] = _call(
        client, args.model, wire, tools=bridge,
    )

    output = args.output or ""
    text = json.dumps(results, indent=2, ensure_ascii=False)
    if output:
        open(output, "w", encoding="utf-8").write(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
