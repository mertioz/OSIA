"""Synthetic toy-model arithmetic for judge/admission policy questions.

Every number here is a closed-form illustration under explicitly stated toy
assumptions. NOT calibrated OSIA metrics, no production gate or algorithm is
implemented, and nothing here claims an empirical improvement. No provider,
network, or heavyweight dependency is involved: pytest + stdlib only.
"""
from fractions import Fraction
from itertools import product
from math import ceil, comb, log

import pytest


def _two_chance_risk(p, q):
    """False-admission probability with a second chance.

    p = P(first accept | invalid).
    q = P(second accept AND eligible unchanged replacement | first refusal, invalid).
    q is a joint conditional that includes replacement eligibility, not a bare
    second-judge acceptance rate, and it is not an OSIA risk estimate.
    """
    return p + (1 - p) * q


def _majority_error(judges, error):
    """P(majority wrong) for odd-count iid judges with error probability `error`."""
    if judges % 2 == 0:
        raise ValueError("toy majority model uses an odd number of judges")
    return sum(comb(judges, k) * error ** k * (1 - error) ** (judges - k)
               for k in range(judges // 2 + 1, judges + 1))


def _zero_error_upper(trials):
    """One-sided 95% Clopper-Pearson upper bound after zero errors in `trials` iid trials.

    Zero observations certify nothing: there is no denominator to bound.
    """
    if trials <= 0:
        raise ValueError("no observations, no certification")
    return 1 - 0.05 ** (1 / trials)


DECISIONS = list(product((False, True), repeat=2))


def _first_or_second(first, second):
    """Toy eligible/no-op path: accept when the first or the second look accepts."""
    return first or second


def _first_only(first, second):
    """Stop/no-op policy: stop at the first refusal; a repeated no-op look adds nothing."""
    return first


def _both_accept(first, second):
    """Stricter policy: accept only if both looks accept."""
    return first and second


@pytest.mark.parametrize("p", [0.01, 0.1, 0.3])
def test_two_chances_false_admission_is_p_plus_conditional_second(p):
    assert _two_chance_risk(p, p) == pytest.approx(2 * p - p * p)  # iid redraw: q = p
    assert _two_chance_risk(p, p) == pytest.approx(1 - (1 - p) ** 2)
    # Perfectly correlated verdicts repeat the refusal, so there is no second
    # chance for an invalid candidate: q = 0 and no risk is added.
    assert _two_chance_risk(p, 0.0) == pytest.approx(p)
    assert _two_chance_risk(p, 0.0) <= _two_chance_risk(p, p) <= 1.0


def test_two_chances_eligibility_keeps_q_below_the_judge_rate():
    # Eligibility includes unchanged replacement, conditional on first refusal
    # of an invalid contract; second_accept is conditional on that eligibility.
    p, second_accept, eligibility = 0.1, 0.1, 0.5
    q = second_accept * eligibility
    assert q < second_accept
    assert _two_chance_risk(p, q) == pytest.approx(0.145)
    assert _two_chance_risk(p, second_accept) == pytest.approx(0.19)


def test_two_chances_risk_is_monotone_in_q():
    p = 0.2
    risks = [_two_chance_risk(p, q) for q in (0.0, 0.05, 0.2, 0.6)]
    assert risks == sorted(risks)
    assert _two_chance_risk(p, 1.0) == pytest.approx(1.0)


@pytest.mark.parametrize("stricter,expected_suppressed", [
    (_first_only, {(False, True)}),
    (_both_accept, {(False, True), (True, False)}),
])
def test_finite_enumeration_stricter_accepts_are_a_pathwise_subset(stricter, expected_suppressed):
    # Fixed budget: at most two looks per candidate, enumerating all four
    # first/second verdict pairs for a fixed candidate validity.
    current = {pair for pair in DECISIONS if _first_or_second(*pair)}
    reduced = {pair for pair in DECISIONS if stricter(*pair)}
    assert reduced < current
    assert current - reduced == expected_suppressed
    assert sum(_first_or_second(*pair) for pair in DECISIONS) == 3
    assert sum(_first_only(*pair) for pair in DECISIONS) == 2
    assert sum(_both_accept(*pair) for pair in DECISIONS) == 1


def test_finite_enumeration_suppression_is_not_specific_to_errors():
    current = {pair for pair in DECISIONS if _first_or_second(*pair)}
    reduced = {pair for pair in DECISIONS if _first_only(*pair)}
    suppressed = current - reduced
    # (False, True) is a false admission when the candidate is invalid and a
    # true admission when it is valid. The identical accept event is removed in
    # both regimes, so the same-input subset argument cannot tell them apart.
    assert suppressed == {(False, True)}
    assert suppressed <= current and not (suppressed <= reduced)
    # Removing only valid admissions can worsen the retained error fraction.
    cases = [(True, False, True), (True, False, True), (False, True, True)]
    admitted_before = [valid for valid, first, second in cases if _first_or_second(first, second)]
    admitted_after = [valid for valid, first, second in cases if _first_only(first, second)]
    assert Fraction(admitted_before.count(False), len(admitted_before)) == Fraction(1, 3)
    assert Fraction(admitted_after.count(False), len(admitted_after)) == 1


def test_fixed_budget_reallocation_breaks_the_same_input_subset_argument():
    # Same-input pathwise, stricter accepts are a subset of current accepts
    # (asserted above). In dynamic deployment the evaluation saved on a first
    # refusal is spent on a fresh candidate, so the deployed admitted sets need
    # not be nested at all.
    verdicts = {("candidate-a", 1): False, ("candidate-a", 2): True, ("candidate-b", 1): True}
    current_schedule = [("candidate-a", 1), ("candidate-a", 2)]
    stricter_schedule = [("candidate-a", 1), ("candidate-b", 1)]
    assert len(current_schedule) == len(stricter_schedule) == 2
    current_deployed = {candidate for candidate, look in current_schedule if verdicts[candidate, look]}
    stricter_deployed = {candidate for candidate, look in stricter_schedule if verdicts[candidate, look]}
    assert not stricter_deployed <= current_deployed
    assert not current_deployed <= stricter_deployed


@pytest.mark.parametrize("latent_invalid", [False, True])
def test_majority_of_perfectly_shared_latent_verdicts_gains_nothing(latent_invalid):
    # Every judge replays the identical latent verdict; the majority is that
    # verdict, so the ensemble error equals the single-verdict error.
    votes = [latent_invalid] * 3
    assert (sum(votes) >= 2) is latent_invalid


def test_majority_independent_error_reduction_example():
    p = 0.1
    assert _majority_error(1, p) == pytest.approx(p)  # one judge: nothing to average
    assert _majority_error(3, p) == pytest.approx(3 * p ** 2 - 2 * p ** 3)
    assert _majority_error(3, p) == pytest.approx(0.028)
    assert _majority_error(3, p) < p  # reduction for this iid example, not all dependence structures
    with pytest.raises(ValueError):
        _majority_error(2, p)


def test_prevalence_changes_invalid_given_admit_for_the_same_rates():
    p_admit_invalid = Fraction(1, 100)  # P(admit | invalid) = 0.01
    p_admit_valid = Fraction(90, 100)   # P(admit | valid) = 0.90

    def invalid_given_admit(prevalence):
        prior = Fraction(prevalence)
        joint_invalid = prior * p_admit_invalid
        joint_valid = (1 - prior) * p_admit_valid
        return joint_invalid / (joint_invalid + joint_valid)

    rare = invalid_given_admit(Fraction(1, 100))
    balanced = invalid_given_admit(Fraction(1, 2))
    assert rare == Fraction(1, 8911)
    assert balanced == Fraction(1, 91)
    assert rare < Fraction(1, 1000)  # the 0.01 likelihood is not the posterior
    assert balanced > 90 * rare
    assert balanced != rare


def test_joint_unsafe_admission_loss_is_diluted_by_abstention():
    total_decisions, admissions, unsafe_admissions = 1000, 10, 1
    joint = Fraction(unsafe_admissions, total_decisions)      # 1/1000 = 0.1%
    conditional = Fraction(unsafe_admissions, admissions)     # 1/10 = 10%
    assert joint == Fraction(1, 1000)
    assert conditional == Fraction(1, 10)
    assert conditional == 100 * joint
    # Doubling total decisions by adding abstentions halves the joint
    # loss while the conditional risk among admitted candidates is unchanged.
    decisions = [False] + [True] * 9 + [None] * 990
    extended = decisions + [None] * total_decisions
    retained = [value for value in extended if value is not None]
    assert Fraction(extended.count(False), len(extended)) == joint / 2
    assert Fraction(retained.count(False), len(retained)) == conditional


@pytest.mark.parametrize("risk,minimum,too_few", [(0.01, 299, 298), (0.001, 2995, 2994)])
def test_zero_error_sample_size_certifies_a_fixed_upper_bound(risk, minimum, too_few):
    assert ceil(log(0.05) / log(1 - risk)) == minimum
    assert _zero_error_upper(minimum) <= risk
    assert _zero_error_upper(too_few) > risk


def test_zero_error_requires_trials_and_admissions_are_the_denominator():
    with pytest.raises(ValueError):
        _zero_error_upper(0)  # zero trials/selected admissions certify nothing
    # 1000 decisions but only 10 selected admissions: zero errors among
    # admissions must be bounded against the admissions denominator, not the
    # total; using the total would understate the bound.
    assert _zero_error_upper(10) == pytest.approx(0.2588655509, abs=1e-9)
    assert _zero_error_upper(1000) < _zero_error_upper(10) < _zero_error_upper(1)
