"""Verify independent visual failures using exact original source in memory."""
import hashlib
import json
from pathlib import Path
import sys
import types
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def main():
    import pytest
    with zipfile.ZipFile(OUT / "source-before.zip") as archive:
        original = archive.read("osia/production_semantic_authority_v2.py")
    expected = json.loads((OUT / "starting-state.json").read_text(encoding="utf-8"))["source_files"]["osia/production_semantic_authority_v2.py"]
    assert hashlib.sha256(original).hexdigest() == expected
    module = types.ModuleType("osia.production_semantic_authority_v2")
    module.__file__ = str(ROOT / "osia/production_semantic_authority_v2.py")
    module.__package__ = "osia"
    sys.modules[module.__name__] = module
    exec(compile(original, module.__file__, "exec"), module.__dict__)
    print("Original authority SHA256 verified:", expected, flush=True)
    return pytest.main([str(OUT / "test_visual_continuation_gate.py"), "-q",
                        "--junitxml=" + str(OUT / "visual-original-final.xml")])


if __name__ == "__main__":
    raise SystemExit(main())
