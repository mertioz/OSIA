"""Small opt-in DeepSeek image smoke; records only sanitized wire evidence.

Run from the repository: python -m tools.wor298_deepseek_probe --live
No user images, prompts, headers, keys or reasoning content are recorded.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlparse

import httpx
from PIL import Image
from openai import OpenAI

from osia.agent import OSIAAgent
from osia.attachments import CommittedAttachment, build_agent_input
from osia.deepseek import MODEL_ID
from osia.desktop_attachments import prepare_desktop_turn, stage_attachment
from osia.image_inputs import ensure_image_input_supported, release_media_owner
from osia.models import endpoint_for_provider
from osia.utils.key_chain import iter_keys, with_key_rotation


def synthetic_image() -> bytes:
    picture = Image.new("RGB", (96, 64), "red")
    picture.paste("blue", (48, 0, 96, 64))
    output = io.BytesIO()
    picture.save(output, format="PNG")
    return output.getvalue()


def staged_input(path: Path, prompt: str, surface: str, owner: str):
    if surface == "desktop":
        return prepare_desktop_turn(
            prompt, [stage_attachment(path, 0)], provider="deepseek",
            model=MODEL_ID, owner_id=owner,
        ).provider_content
    data = path.read_bytes()
    return build_agent_input(prompt, [CommittedAttachment(
        attachment_id="att_wor298", file_id="file_wor298", logical_order=0,
        display_name=path.name, path=path, byte_size=len(data),
        sha256=hashlib.sha256(data).hexdigest(), detected_category="image",
        detected_mime="image/png",
    )], owner_id=owner)


def probe_agent(content, client, mode="auto", owner="wor298"):
    # Use the production message/reasoning builders and streaming transport;
    # avoid starting desktop tools or the user's active conversation.
    agent = OSIAAgent.__new__(OSIAAgent)
    agent.provider, agent.model = "deepseek", MODEL_ID
    agent.messages = [{"role": "user", "content": content}]
    agent.turn_context, agent.lang = None, "en"
    agent._chatgpt_conversation_id = owner
    agent._execution_generation_local = threading.local()
    agent._trace_reasoning_binding = mode
    agent.client = client
    return agent


def wire_evidence(request: httpx.Request, *, mode: str, surface: str) -> dict:
    body = json.loads(request.content)
    parts = [part for message in body["messages"]
             if isinstance(message.get("content"), list) for part in message["content"]]
    images = [part for part in parts if part.get("type") == "image_url"]
    has_text = any(part.get("type") == "text" and part.get("text") for part in parts)
    has_text = has_text or any(isinstance(m.get("content"), str) and m["content"] for m in body["messages"])
    image_hashes = [hashlib.sha256(base64.b64decode(part["image_url"]["url"].split(",", 1)[1])).hexdigest() for part in images]
    return {
        "requested_provider": "deepseek", "requested_model": MODEL_ID,
        "effective_provider": "deepseek" if request.url.host == "api.deepseek.com" else "unverified_endpoint",
        "effective_model": body["model"], "endpoint_host": request.url.host,
        "endpoint_path": request.url.path, "surface": surface,
        "image_parts_present": bool(images), "image_part_count": len(images),
        "text_present": bool(has_text), "text_and_image": bool(has_text and images),
        "image_sha256": image_hashes,
        "reasoning_requested": mode,
        "reasoning_effective": "high (native default)" if mode == "auto" else mode,
        "thinking": body.get("thinking"), "reasoning_effort": body.get("reasoning_effort"),
        "compatibility_transformations": (
            (["image_ref -> image_url data URL"] if images else [])
            + (["SDK extra_body -> top-level JSON"] if "thinking" in body else [])
        ),
        "sanitized_request": {
            "model": body["model"], "stream": body.get("stream", False),
            "messages": [{"role": m["role"], "content": [
                {"type": p.get("type"), **({"image_url": {"url": "data:image/png;base64,<redacted>"}} if p.get("type") == "image_url" else {"text": "<redacted>"})}
                for p in m["content"]] if isinstance(m.get("content"), list) else "<redacted>"}
                for m in body["messages"]],
            **({"thinking": body["thinking"]} if "thinking" in body else {}),
            **({"reasoning_effort": body["reasoning_effort"]} if "reasoning_effort" in body else {}),
        },
    }


class ResponseMetadataStream(httpx.SyncByteStream):
    """Observe only HTTP status/model/usage, never retain response text."""

    def __init__(self, source, evidence):
        self.source, self.evidence = source, evidence

    def __iter__(self):
        pending = b""
        for chunk in self.source:
            pending += chunk
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                if line.startswith(b"data: ") and line.strip() != b"data: [DONE]":
                    payload = json.loads(line[6:])
                    if payload.get("model"):
                        self.evidence["response_model"] = payload["model"]
                    if isinstance(payload.get("usage"), dict):
                        self.evidence["total_tokens"] = payload["usage"].get("total_tokens")
            yield chunk

    def close(self):
        self.source.close()


def live_smoke(output: Path) -> list[dict]:
    if not list(iter_keys("deepseek")):
        results = [{"status": "REAL_DEEPSEEK_IMAGE_SMOKE_NOT_RUN", "reason": "no_configured_key"}]
    elif urlparse(endpoint_for_provider("deepseek")).hostname != "api.deepseek.com":
        results = [{"status": "REAL_DEEPSEEK_IMAGE_SMOKE_NOT_RUN", "reason": "non_official_configured_endpoint"}]
    else:
        results = []
        cases = [
            ("A_text", "auto", None, "Reply with just OK."),
            ("B_image_tiny_prompt", "auto", "desktop", "Colors? Two words."),
            ("C_text_image", "auto", "mobile", "Name the left and right colors, in order. Two words only."),
            ("D_non_thinking", "off", "desktop", "Name the left and right colors, in order. Two words only."),
            ("E_low", "low", "mobile", "Name the left and right colors, in order. Two words only."),
        ]
        with tempfile.TemporaryDirectory(prefix="osia-wor298-") as scratch:
            path = Path(scratch) / "sample.png"
            path.write_bytes(synthetic_image())
            for case, mode, surface, prompt in cases:
                owner = "wor298-" + case
                evidence = []
                content = staged_input(path, prompt, surface, owner) if surface else prompt
                ensure_image_input_supported("deepseek", MODEL_ID, content, owner_id=owner)

                def call(key):
                    def capture(request):
                        evidence.append(wire_evidence(request, mode=mode, surface=surface or "text"))
                    def capture_response(response):
                        evidence[-1]["http_status"] = response.status_code
                        if response.status_code == 200:
                            response.stream = ResponseMetadataStream(response.stream, evidence[-1])
                    with httpx.Client(timeout=60, event_hooks={"request": [capture], "response": [capture_response]}) as http:
                        with OpenAI(api_key=key, base_url=endpoint_for_provider("deepseek"), http_client=http, max_retries=0) as client:
                            return "".join(probe_agent(content, client, mode, owner)._stream_deltas())

                try:
                    answer = with_key_rotation("deepseek", call, label="WOR-298 synthetic image smoke")
                    correct = all(word in answer.lower() for word in ("red", "blue")) if surface else "ok" in answer.lower()
                    result = {"case": case, "status": "accepted", "nonempty_response": bool(answer.strip()), "synthetic_answer_correct": correct, "requests": evidence}
                except Exception as exc:
                    result = {"case": case, "status": "failed", "error_type": type(exc).__name__, "http_status": getattr(exc, "status_code", None), "requests": evidence}
                finally:
                    release_media_owner(owner)
                results.append(result)
                print(json.dumps({k: v for k, v in result.items() if k != "requests"}), flush=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--output", type=Path, default=Path(tempfile.gettempdir()) / "osia-validation" / "wor298-live-evidence.json")
    args = parser.parse_args()
    live_smoke(args.output)
