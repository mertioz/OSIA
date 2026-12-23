"""One harmless authenticated /ws smoke against the running production server."""
from __future__ import annotations
import asyncio
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from osia.config import CONFIG_DIR
from osia.durable_transport import DurableTransportStore
import websockets


async def main():
    evidence = Path(tempfile.gettempdir()) / "osia-validation" / "wor305-ws-claim-lifecycle"
    evidence.mkdir(parents=True, exist_ok=True)
    store = DurableTransportStore()
    request_id = "wor305-ws-smoke-" + uuid.uuid4().hex
    identity = {"type": "text", "identity": {
        "request_id": request_id, "conversation_id": "", "command_kind": "text"}}
    material = json.dumps(identity, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    command_id = "command_" + hashlib.sha256(material).hexdigest()[:48]
    proof = {"request_id": request_id, "command_id": command_id,
             "objective": "Reply exactly with: WOR305_WS_OK", "frames": [],
             "started_at": time.time()}
    # Standard reconnect cursors exclude historical unrelated conversations.
    cursors = {p.stem: max(0, int(json.loads(p.read_text(encoding="utf-8")).get("next_sequence", 1)) - 1)
               for p in store.streams_dir.glob("stream_*.json")}
    try:
        async with websockets.connect("ws://127.0.0.1:8765/ws", max_size=None,
                                      open_timeout=10, close_timeout=3) as ws:
            await ws.send(json.dumps({"type": "auth", "token":
                (Path(CONFIG_DIR) / "mobile_token.txt").read_text().strip(),
                "event_cursors": cursors}))
            async with asyncio.timeout(30):
                while True:
                    frame = json.loads(await ws.recv())
                    if frame.get("type") == "event_transport_context":
                        proof["authenticated"] = True
                        break
            await ws.send(json.dumps({"type": "text", "content": proof["objective"],
                                      "request_id": request_id, "tts_enabled": False}))
            async with asyncio.timeout(120):
                while True:
                    frame = json.loads(await ws.recv())
                    if frame.get("request_id") != request_id:
                        continue
                    proof["frames"].append(frame)
                    if frame.get("type") == "turn_accepted":
                        proof["turn_id"] = frame.get("turn_id")
                    if frame.get("type") == "response":
                        proof["final_text"] = frame.get("content")
                    if frame.get("type") == "turn_status" and frame.get("terminal"):
                        proof["terminal_frame"] = frame
                        break
            pong = await ws.ping()
            await asyncio.wait_for(pong, timeout=10)
            proof["socket_healthy_after_final"] = True
            proof["durable_record"] = store._read(store._inbox_path(command_id))
            assert proof["final_text"] == "WOR305_WS_OK", proof.get("final_text")
            assert proof["durable_record"]["state"] == "completed"
            assert proof["durable_record"]["completed_at"] > 0
        proof["socket_close_code"] = ws.close_code
        proof["socket_close_reason"] = ws.close_reason
    except Exception as exc:
        proof["error_type"] = type(exc).__name__
        proof["error"] = str(exc)[:512]
        proof["durable_record"] = store._read(store._inbox_path(command_id))
        raise
    finally:
        proof["finished_at"] = time.time()
        (evidence / "real-ws-smoke.json").write_text(json.dumps(proof, indent=2, ensure_ascii=True), encoding="utf-8")
        print(json.dumps({k:v for k,v in proof.items() if k not in {"frames", "durable_record", "terminal_frame"}}))


if __name__ == "__main__":
    asyncio.run(main())
