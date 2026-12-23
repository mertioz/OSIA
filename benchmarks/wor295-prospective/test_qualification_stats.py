import importlib.util
from pathlib import Path

import pytest
from scipy.stats import binom

spec = importlib.util.spec_from_file_location("prospective_stats", Path(__file__).with_name("qualification_stats.py"))
stats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stats)


def test_exact_bounds_and_zero_denominator():
    assert stats.cp_upper(0, 64, .025) == pytest.approx(1 - .025 ** (1 / 64))
    assert stats.cp_lower(64, 64, .025) == pytest.approx(.025 ** (1 / 64))
    assert stats.cp_upper(0, 0) is None
    assert stats.cp_lower(0, 0) is None
    assert stats.selective_risk(4, 0, 0, 0, 0)["identification_interval"] is None
    assert stats.zero_error_minimum(.01) == 299
    assert stats.zero_error_minimum(.01, .025) == 368
    assert stats.power(1000, .01, .002)["maximum_passing_errors"] == 4
    assert stats.power(1000, .01, .002)["power"] == pytest.approx(.9475276102074774)


def test_small_sample_exact_coverage_exhaustively():
    for n in (1, 2, 5, 10):
        for p in (.001, .01, .1, .5, .9, .99):
            upper_miss = sum(binom.pmf(k, n, p) for k in range(n + 1) if stats.cp_upper(k, n) < p)
            lower_miss = sum(binom.pmf(k, n, p) for k in range(n + 1) if stats.cp_lower(k, n) > p)
            assert upper_miss <= .05 + 1e-12
            assert lower_miss <= .05 + 1e-12


def test_all_admissions_accounted_and_unknowns_not_erased():
    result = stats.selective_risk(100, 10, 6, 1, 3)
    assert result["identification_interval"] == [.1, .4]
    assert result["coverage"] == .1
    with pytest.raises(ValueError):
        stats.selective_risk(100, 10, 6, 1, 2)
    assert stats.paired_increase_upper(0, 0, 100, unknown=5) > stats.paired_increase_upper(0, 0, 100)


@pytest.mark.parametrize("args", [(-1, 5), (6, 5), (True, 5), (0, -1)])
def test_bad_counts_rejected(args):
    with pytest.raises(ValueError):
        stats.cp_upper(*args)


def trajectory(valid=True, changed=False):
    return {"valid": valid, "attempts": [
        {"proposal": {"goals": [1]}, "errors": ["repairable"], "completion_review": {"errors": ["repairable"]}},
        {"proposal": {"goals": [2 if changed else 1]}, "errors": [] if valid else ["refused"], "completion_review": {"errors": [] if valid else ["refused"]}},
    ]}


def test_projection_noop_and_changed_repair():
    result = stats.project_unchanged_stop(trajectory())
    assert result == {"projected_admitted": False, "removed_admission": True, "saved_review_calls": 1, "applicable": True}
    result = stats.project_unchanged_stop(trajectory(valid=False))
    assert not result["removed_admission"] and result["saved_review_calls"] == 1
    result = stats.project_unchanged_stop(trajectory(changed=True))
    assert result["projected_admitted"] and not result["applicable"]
    assert not stats.project_unchanged_stop(None)["projected_admitted"]
    incomplete = trajectory()
    del incomplete["attempts"][1]["completion_review"]
    assert stats.project_unchanged_stop(incomplete)["saved_review_calls"] == 0


def test_removal_can_worsen_selective_risk():
    baseline = stats.selective_risk(3, 3, 2, 1, 0)
    candidate = stats.selective_risk(3, 1, 0, 1, 0)
    assert baseline["identification_interval"] == [1 / 3, 1 / 3]
    assert candidate["identification_interval"] == [1, 1]
