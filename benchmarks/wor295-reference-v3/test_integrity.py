import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("reference_v3_integrity_test", Path(__file__).with_name("integrity.py"))
integrity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(integrity)


def test_snapshot_excludes_generated_caches_and_new_bench(tmp_path, monkeypatch):
    monkeypatch.setattr(integrity, "ROOT", tmp_path)
    paths = ["osia/example.py", "tests/test_example.py", "benchmarks/wor295-reference-v2/REPORT.md",
             "benchmarks/wor295-reference-v2/__pycache__/cache.pyc",
             "benchmarks/wor295-reference-v3/result.json", "config/settings.json"]
    for name in paths:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("private contents", encoding="utf-8")
    result = integrity.snapshot()
    assert set(result) == set(paths[:3] + paths[-1:])
    assert all(len(digest) == 64 for digest in result.values())
    assert "private contents" not in json.dumps(result)


def test_verify_reports_changes_missing_and_added(monkeypatch):
    monkeypatch.setattr(integrity, "snapshot", lambda: {"a": "new", "b": "same", "d": "added"})
    result = integrity.verify({"a": "old", "b": "same", "c": "missing"})
    assert result == {"unchanged": False, "file_count": 3, "changed_or_missing": ["a", "c"], "added": ["d"]}


def test_verify_accepts_exact_inventory(monkeypatch):
    monkeypatch.setattr(integrity, "snapshot", lambda: {"a": "same"})
    assert integrity.verify({"a": "same"})["unchanged"] is True


def test_evidence_is_exclusive(tmp_path):
    path = tmp_path / "evidence.json"
    integrity.write_new(path, {"value": 1})
    with pytest.raises(FileExistsError):
        integrity.write_new(path, {"value": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"value": 1}


def test_development_archive_preserves_sources_and_is_not_a_vote(tmp_path, monkeypatch):
    monkeypatch.setattr(integrity, "HERE", tmp_path)
    fixture_source = ("def evaluation_cases(): return [{'id': 'case'}]\n"
                      "def calibration_records(): return [{'id': 'control'}]\n"
                      "def witness_manifest(): return {'control': 'authored'}\n")
    (tmp_path / "fixtures.py").write_text(fixture_source, encoding="utf-8")
    for name in ("test_fixtures.py", "RUBRIC.md", "PROTOCOL.md", "source-review.json"):
        (tmp_path / name).write_text("initial source", encoding="utf-8")
    assert integrity.archive_development()["archived_controls"] == 1
    result = json.loads((tmp_path / "development-initial.json").read_text(encoding="utf-8"))
    assert result["source_files"]["fixtures.py"] == fixture_source
    assert result["controls"] == [{"id": "control"}]
    assert "never blind calibration" in result["stage"]
    assert len(result["byte_hashes"]) == 5
    with pytest.raises(FileExistsError):
        integrity.archive_development()
    (tmp_path / "PROTOCOL.md").write_text("post-repair protocol", encoding="utf-8")
    integrity.archive_development(before_selection=True)
    selected = json.loads((tmp_path / "development-before-selection.json").read_text(encoding="utf-8"))
    assert selected["source_files"]["PROTOCOL.md"] == "post-repair protocol"
    assert json.loads((tmp_path / "development-initial.json").read_text(encoding="utf-8")) == result
    with pytest.raises(FileExistsError):
        integrity.archive_development(before_selection=True)
