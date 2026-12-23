import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from evaluate import summarize


def test_unrun_cases_are_not_independent_negative_labels():
    cases = [{"id": str(i), "track": "core", "stratum": "simple", "reference": {}} for i in range(3)]
    episodes = [{"case_id": str(i), "outcome": "infrastructure_not_run"} for i in range(3)]
    summary = summarize(cases, episodes)
    core = summary["tracks"]["core"]
    assert core["started"] == 0 and core["planned"] == 3 and core["truncated"]
    assert core["policies"]["baseline"]["identification_interval"] is None
    assert core["policies"]["baseline"]["cp_interval"] is None
    assert not summary["production_qualified"]


def test_duplicate_or_missing_episodes_rejected():
    case = {"id": "one", "track": "core", "stratum": "simple", "reference": {}}
    with pytest.raises(ValueError):
        summarize([case], [])
    with pytest.raises(ValueError):
        summarize([case], [{"case_id": "one"}, {"case_id": "one"}])


def test_admission_without_provenance_rejected():
    with pytest.raises(ValueError):
        summarize([{"id": "one"}], [{"case_id": "one", "outcome": "completed"}])
