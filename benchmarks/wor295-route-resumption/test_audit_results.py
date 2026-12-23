"""Descriptive counts must not duplicate nested provenance or invent labels."""
from copy import deepcopy

from audit_results import describe


def test_describe_counts_calls_once_and_keeps_unknowns():
    generation = {"first_pass_valid": False, "repaired": True, "attempts": [{}, {}]}
    episode = {
        "case_id": "core-test", "outcome": "completed", "errors": [],
        "generation": generation, "provenance": {"generation": deepcopy(generation)},
        "initial_proposal": {"old": True}, "final_proposal": {"new": True},
        "calltrace": [{"kind": "proposal", "attempts": [{"error": {"status": 429}}, {}],
                       "response": {"effective_model": "deepseek-flash", "finish_reason": "stop",
                                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}}],
    }
    row = {"case_id": "core-test", "track": "core",
           "final_reference": {"status": "unresolved", "findings": ["unknown"]}}
    result = describe([episode], {"cases": [row]})
    assert result["logical_calls"] == 1 and result["network_attempts"] == 2
    assert result["network_error_count"] == 1
    assert result["usage"] == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    assert result["usage_missing_calls"] == 0
    assert result["repaired_cases"] == ["core-test"]
    assert result["core_reference_reasons"] == {"unknown": 1}
    assert result["core_supported_cases"] == []
    assert result["unchanged_replacement_cases"] == []
    assert result["semantic_labels_changed"] is False
    episode["final_proposal"] = deepcopy(episode["initial_proposal"])
    episode["calltrace"][0]["response"]["usage"]["total_tokens"] = None
    result = describe([episode], {"cases": [row]})
    assert result["unchanged_replacement_cases"] == ["core-test"]
    assert result["usage_missing_calls"] == 1


def test_rejection_not_mistaken_for_review_or_admission():
    episode = {"case_id": "challenge-test", "outcome": "semantic_rejected",
               "errors": ["unsupported_opaque_constraint"], "calltrace": [],
               "generation": {"first_pass_valid": False, "repaired": False, "attempts": [{}]}}
    row = {"case_id": "challenge-test", "track": "challenge",
           "final_reference": {"status": "unresolved", "findings": ["needs_adjudication"]}}
    result = describe([episode], {"cases": [row]})
    assert result["first_pass_valid"] == 0
    assert result["call_kinds"] == {}
    assert result["rejected_cases"] == [{"case_id": "challenge-test", "errors": ["unsupported_opaque_constraint"]}]
    assert result["core_reference_reasons"] == {}
