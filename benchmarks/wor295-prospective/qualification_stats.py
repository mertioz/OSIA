"""Exact binomial calculations; assumptions are not supplied by these helpers.

SciPy is an existing project dependency. Unknown labels are never dropped.
No production imports, model calls, learned scores or promotion decision.
"""
import json
import math

from scipy.stats import beta, binom


def _validate(k, n, tail):
    if type(k) is not int or type(n) is not int or not 0 <= k <= n:
        raise ValueError("counts must be integers with 0 <= k <= n")
    if not 0 < tail < 1:
        raise ValueError("tail must be between zero and one")


def cp_upper(k, n, tail=0.05):
    _validate(k, n, tail)
    if n == 0:
        return None
    return 1.0 if k == n else float(beta.ppf(1 - tail, k + 1, n - k))


def cp_lower(k, n, tail=0.05):
    _validate(k, n, tail)
    if n == 0:
        return None
    return 0.0 if k == 0 else float(beta.ppf(tail, k, n - k + 1))


def zero_error_minimum(ceiling, tail=0.05):
    if not 0 < ceiling < 1 or not 0 < tail < 1:
        raise ValueError("probabilities must be strictly between zero and one")
    return math.ceil(math.log(tail) / math.log1p(-ceiling))


def power(n, ceiling, true_risk, tail=0.05):
    _validate(0, n, tail)
    if not 0 < ceiling < 1 or not 0 <= true_risk <= 1:
        raise ValueError("invalid risk")
    cutoff = -1
    for k in range(n + 1):
        if binom.cdf(k, n, ceiling) > tail:
            break
        cutoff = k
    return {"maximum_passing_errors": cutoff, "power": float(binom.cdf(cutoff, n, true_risk))}


def paired_increase_upper(candidate_only_bad, baseline_only_bad, n, unknown=0, tail=0.05):
    """Conservative increase in a BAD binary outcome; unknown pairs worst-cased.

    Unresolved pairs go on the candidate-only BAD side, increasing the upper
    bound. This is not a bound on a difference of conditional risks.
    """
    for count in (candidate_only_bad, baseline_only_bad, unknown):
        _validate(count, n, tail)
    if candidate_only_bad + baseline_only_bad + unknown > n:
        raise ValueError("paired categories overlap or exceed sample size")
    if n == 0:
        return None
    return cp_upper(candidate_only_bad + unknown, n, tail / 2) - cp_lower(baseline_only_bad, n, tail / 2)


def selective_risk(planned, admissions, supported, contradiction, unresolved, tail=0.025):
    for count in (admissions, supported, contradiction, unresolved):
        _validate(count, planned, tail)
    if supported + contradiction + unresolved != admissions:
        raise ValueError("every admission must have exactly one reference label")
    return {
        "planned": planned, "admissions": admissions, "supported": supported,
        "contradiction": contradiction, "unresolved": unresolved,
        "coverage": admissions / planned if planned else None,
        "supported_yield": supported / planned if planned else None,
        "identification_interval": [contradiction / admissions, (contradiction + unresolved) / admissions] if admissions else None,
        "cp_interval": [cp_lower(contradiction, admissions, tail), cp_upper(contradiction + unresolved, admissions, tail)] if admissions else None,
        "one_sided_tail": tail,
        "assumption_dependent": True,
        "production_certification": False,
    }


def project_unchanged_stop(generation):
    """Exact JSON equality only; no approximate meaning or generic verdict parser.

    A second review must be present to claim an observed saving. Incomplete
    generations have no interpretable counterfactual and never add admissions.
    """
    generation = generation or {}
    admitted = generation.get("valid") is True
    result = {"projected_admitted": admitted, "removed_admission": False,
              "saved_review_calls": 0, "applicable": False}
    attempts = generation.get("attempts", [])
    if not isinstance(attempts, list) or len(attempts) != 2:
        return result
    first, second = attempts
    if not isinstance(first, dict) or not isinstance(second, dict) or not first.get("errors"):
        return result
    if not isinstance(first.get("proposal"), dict) or not isinstance(second.get("proposal"), dict):
        return result
    canonical = lambda value: json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if canonical(first["proposal"]) != canonical(second["proposal"]):
        return result
    # A replacement may have followed a structural refusal; the stop is still
    # well-defined before its review. Only count reviews actually recorded.
    result.update(projected_admitted=False, removed_admission=admitted, applicable=True,
                  saved_review_calls=int(isinstance(second.get("completion_review"), dict)))
    return result
