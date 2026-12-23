"""Reconstruct the explicit test renderer; never substitute a native capture."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT/"tests")]

def main():
    from test_wor292_visual_continuation import Canvas
    from osia.computer_use_v4 import _frame_png
    report = []
    for folder in (OUT/"six-before").iterdir():
        case = json.loads((folder/"recorded-case.json").read_text(encoding="utf-8"))
        world = Canvas(case["mode"], case["family"])
        world.entity, world.binding = case["entity"], case["binding"]
        world.stage = "records" if folder.name in {"en_scroll_visual", "en_required_search", "en_query_then_result"} else "home"
        if folder.name == "en_query_then_result": world.query = "Previous query"
        observations = {o["frame"]["frame_id"]: o for o in case["observations"]}
        index, frames = 0, []
        for event in case["result"]["trace"]:
            if event["event"] == "fresh_frame" and event["frame_id"] in observations:
                observed = observations[event["frame_id"]]
                png, width, height = _frame_png(world.capture()[0], 2048)
                digest = hashlib.sha256(png).hexdigest()
                assert digest == observed["frame"]["image_sha256"], (folder.name,event["frame_id"],digest)
                (folder/(event["frame_id"]+".png")).write_bytes(png)
                frames.append({"frame": observed["frame"], "exact_hash_match": True,
                    "reconstructed_test_state": {"stage": world.stage, "query": world.query, "focus": world.focus,
                        "condition": world.condition, "outcome": world.outcome, "scrolled": world.scrolled},
                    "method_count": index, "provenance": "Frozen deterministic renderer + recorded applied methods; not original native/UIA data."})
            elif event["event"] == "method_result" and event.get("dispatch_count") == 1:
                method = case["dispatches"][index]
                args = event["primitive_arguments"]
                element = world.elements().get(method["target"])
                bounds = element[0] if element else (0,0,2,2)
                action = SimpleNamespace(kind=method["kind"], text=method["text"], key=args.get("key", ""),
                    x=(bounds[0]+bounds[2])/2, y=(bounds[1]+bounds[3])/2)
                world.dispatch(action, None)
                assert world.dispatches[-1] == method, (folder.name,index,world.dispatches[-1],method)
                index += 1
        assert index == len(case["dispatches"])
        (folder/"reconstructed-frames.json").write_text(json.dumps(frames,indent=2),encoding="utf-8")
        report.append({"case": folder.name, "frames": len(frames), "methods": index, "all_hashes_match": True})
    (OUT/"frame-reconstruction.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report,indent=2))

if __name__ == "__main__": main()
