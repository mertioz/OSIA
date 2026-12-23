"""Read-only in-memory reconstruction of the exact starting agent for old tests."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
path = root / "osia/agent.py"
current = path.read_bytes()
start = current.index(b"        from osia.semantic_v2_chat import select_local_runtime, run_admitted_v2_turn")
end = current.index(b"        from osia import chat_routing as _chat_routing", start)
original = current[:start] + current[end:]
expected = json.loads((Path(__file__).parent / "starting-state.json").read_text())["sha256"]["osia/agent.py"]
assert hashlib.sha256(original).hexdigest() == expected, "Reconstruction must equal initial dirty source exactly"
print("Exact initial dirty agent SHA256 verified:", expected, flush=True)
import osia
spec = importlib.util.spec_from_file_location("osia.agent", path)
module = importlib.util.module_from_spec(spec)
sys.modules["osia.agent"] = module
setattr(osia, "agent", module)
exec(compile(original, str(path), "exec"), module.__dict__)
import pytest
raise SystemExit(pytest.main(["tests/test_wor266_unified_chat_vision_seam.py", "-q", "--tb=short", "--disable-warnings"]))
