"""Run failures with the three changed modules loaded byte-for-byte from baseline.

The worktree stays intact. All other application/test files match their initial
hashes for these failing tests; a scoped import hook supplies only these modules.
"""
import importlib.abc
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
BASE = Path(__file__).resolve().parent
SOURCES = {"osia." + name: BASE / ("baseline-" + name + ".py") for name in (
    "production_semantic_authority_v2", "visual_entailment_v2", "semantic_v2_model")}


class BaselineImports(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in SOURCES:
            return importlib.util.spec_from_file_location(fullname, SOURCES[fullname])
        return None


if __name__ == "__main__":
    sys.meta_path.insert(0, BaselineImports())
    import pytest
    raise SystemExit(pytest.main([
        "tests/test_wor174_progress_aware_antiloop.py::test_structural_tool_timeout_is_typed_if_no_later_progress",
        "tests/test_wor178_tool_smoke_matrix.py::test_matrix_is_complete_dynamic_deterministic_and_content_free",
        "tests/test_wor186_browser.py::test_autonomous_web_effective_surface_is_exact_and_chat_is_unchanged",
        "-q", "--tb=short", "--junitxml=benchmarks/wor297/baseline-failures.xml",
    ]))
