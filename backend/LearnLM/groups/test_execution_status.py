"""
The execution-status state machine (D-core Phase 0). Pure.

The defect: every Judge0 status the old reduction did not name — a missing
status, 1 In Queue, 2 Processing, 13 Internal Error, 14 Exec Format Error —
fell through to `wrong_answer`. These tests pin that NO input reaches an
attributable outcome unless it is one of the statuses that describe the
program.
"""

import pytest

from groups import execution_status as es


def verdict(status_id, **extra):
    return {"status_id": status_id, "status": "x", "stdout": "", **extra}


# ═════════════════════════════════════════════════════════════
# Every Judge0 status, mapped
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("status_id,outcome", [
    (1, es.QUEUED),
    (2, es.PROCESSING),
    (3, es.ACCEPTED),
    (4, es.INVALID_PROVIDER_RESPONSE),
    (5, es.TIME_LIMIT),
    (6, es.COMPILE_ERROR),
    (7, es.RUNTIME_ERROR), (8, es.RUNTIME_ERROR), (9, es.RUNTIME_ERROR),
    (10, es.RUNTIME_ERROR), (11, es.RUNTIME_ERROR), (12, es.RUNTIME_ERROR),
    (13, es.SYSTEM_ERROR),
    (14, es.EXEC_FORMAT_ERROR),
])
def test_every_judge0_status_has_exactly_one_outcome(status_id, outcome):
    assert es.classify_judge0(verdict(status_id)).outcome == outcome


@pytest.mark.parametrize("status_id", [1, 2, 13, 14])
def test_the_statuses_that_used_to_become_wrong_answer_are_not_attributable(
        status_id):
    run = es.classify_judge0(verdict(status_id))
    assert not run.attributable
    with pytest.raises(ValueError):
        es.case_outcome(run, output_matches=False)


@pytest.mark.parametrize("raw,outcome", [
    ({"stdout": "1"}, es.INVALID_PROVIDER_RESPONSE),               # no status
    ({"status_id": None}, es.INVALID_PROVIDER_RESPONSE),
    ({"token": "abc"}, es.INVALID_PROVIDER_RESPONSE),              # wait ignored
    ({"status_id": "3"}, es.INVALID_PROVIDER_RESPONSE),            # not an int
    ({"status_id": True}, es.INVALID_PROVIDER_RESPONSE),           # bool, not 1
    ({"status_id": 3.0}, es.INVALID_PROVIDER_RESPONSE),
    ({"status_id": 0}, es.UNKNOWN_PROVIDER_STATUS),
    ({"status_id": 15}, es.UNKNOWN_PROVIDER_STATUS),
    ({"status_id": -1}, es.UNKNOWN_PROVIDER_STATUS),
    ({"error": "timed out"}, es.PROVIDER_UNAVAILABLE),
    ("not a dict", es.INVALID_PROVIDER_RESPONSE),
    (None, es.INVALID_PROVIDER_RESPONSE),
    ([], es.INVALID_PROVIDER_RESPONSE),
])
def test_malformed_and_unknown_responses_are_never_attributable(raw, outcome):
    run = es.classify_judge0(raw)
    assert run.outcome == outcome
    assert not run.attributable


def test_a_bare_token_names_the_wait_mode_problem():
    """What a provider that ignores `wait=true` returns."""
    run = es.classify_judge0({"token": "d85cd024-1548-4165-96c7-7bc88673f194"})
    assert "did not wait" in run.detail


def test_the_classification_is_total_over_integer_ids():
    """No integer — known, unknown or negative — becomes attributable unless
    it is a status that describes the program. 4 is excluded since the audit
    (F3): this platform never asks the provider to compare."""
    attributable_ids = {3, 5, 6, 7, 8, 9, 10, 11, 12}
    for status_id in range(-5, 300):
        run = es.classify_judge0(verdict(status_id))
        assert run.attributable == (status_id in attributable_ids), status_id


def test_the_outcome_sets_partition_the_vocabulary():
    assert es.LEARNER_ATTRIBUTABLE | es.NON_ATTRIBUTABLE == set(es.OUTCOMES)
    assert not es.LEARNER_ATTRIBUTABLE & es.NON_ATTRIBUTABLE
    assert len(es.OUTCOMES) == len(set(es.OUTCOMES)) == 13


def test_only_attributable_outcomes_have_a_stored_submission_status():
    assert set(es.SUBMISSION_STATUS) == es.LEARNER_ATTRIBUTABLE


def test_every_stored_status_is_a_legal_codesubmission_status():
    from groups.models import CodeSubmission

    legal = {value for value, _label in CodeSubmission.STATUS_CHOICES}
    assert set(es.SUBMISSION_STATUS.values()) <= legal


def test_memory_limit_is_never_produced_by_the_judge0_adapter():
    """Judge0 has no MLE status; an MLE surfaces as a runtime error."""
    assert es.MEMORY_LIMIT not in es.JUDGE0_STATUS.values()


# ═════════════════════════════════════════════════════════════
# Retryability
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("raw,retryable", [
    (verdict(1), True),
    (verdict(2), True),
    (verdict(13), True),
    (verdict(14), False),
    ({"stdout": ""}, False),
    (verdict(99), False),
    ({"error": "x", "judge0_category": "provider_unavailable"}, True),
    ({"error": "x", "judge0_category": "rate_limited"}, True),
    ({"error": "x", "judge0_category": "not_subscribed"}, False),
    ({"error": "x", "judge0_category": "authentication"}, False),
    ({"error": "x", "judge0_category": "malformed_request"}, False),
    ({"error": "x"}, True),           # uncategorised transport failure
])
def test_retryable_says_whether_waiting_can_help(raw, retryable):
    assert es.classify_judge0(raw).retryable is retryable


@pytest.mark.parametrize("status_id", [3, 4, 5, 6, 11])
def test_an_attributable_outcome_is_never_retryable(status_id):
    assert es.classify_judge0(verdict(status_id)).retryable is False


# ═════════════════════════════════════════════════════════════
# Case and suite reduction
# ═════════════════════════════════════════════════════════════

def test_a_completed_run_is_accepted_only_when_the_output_matches():
    run = es.classify_judge0(verdict(3))
    assert es.case_outcome(run, True) == es.ACCEPTED
    assert es.case_outcome(run, False) == es.WRONG_ANSWER


@pytest.mark.parametrize("status_id,outcome", [
    (5, es.TIME_LIMIT), (6, es.COMPILE_ERROR), (11, es.RUNTIME_ERROR),
])
def test_a_failed_run_keeps_its_outcome_whatever_the_output(status_id,
                                                            outcome):
    run = es.classify_judge0(verdict(status_id))
    assert es.case_outcome(run, True) == outcome
    assert es.case_outcome(run, False) == outcome


@pytest.mark.parametrize("outcomes,final", [
    ([es.ACCEPTED], es.ACCEPTED),
    ([es.ACCEPTED, es.ACCEPTED], es.ACCEPTED),
    ([es.ACCEPTED, es.WRONG_ANSWER], es.WRONG_ANSWER),
    ([es.WRONG_ANSWER, es.TIME_LIMIT], es.TIME_LIMIT),
    ([es.TIME_LIMIT, es.COMPILE_ERROR], es.TIME_LIMIT),   # first one decides
    ([es.COMPILE_ERROR, es.TIME_LIMIT], es.COMPILE_ERROR),
    ([es.ACCEPTED, es.RUNTIME_ERROR], es.RUNTIME_ERROR),
    ([es.MEMORY_LIMIT], es.MEMORY_LIMIT),
])
def test_the_suite_verdict_preserves_the_previous_reduction(outcomes, final):
    assert es.final_outcome(outcomes) == final


def test_an_empty_suite_has_no_verdict():
    with pytest.raises(ValueError, match="empty suite"):
        es.final_outcome([])


@pytest.mark.parametrize("stray", sorted(es.NON_ATTRIBUTABLE))
def test_a_non_attributable_outcome_cannot_be_reduced(stray):
    with pytest.raises(ValueError, match="non-attributable"):
        es.final_outcome([es.ACCEPTED, stray])


def test_describe_never_carries_program_output():
    run = es.classify_judge0({"status_id": 13, "status": "Internal Error",
                              "stdout": "SECRET-EXPECTED-OUTPUT"})
    assert "SECRET" not in run.describe()
    assert run.describe().startswith(es.SYSTEM_ERROR)


# ═════════════════════════════════════════════════════════════
# Audit F3 / P2: provider anomalies that looked like verdicts
# ═════════════════════════════════════════════════════════════

def test_a_provider_wrong_answer_is_an_anomaly_not_a_learner_verdict():
    # No expected_output is ever sent, so the provider cannot have compared
    # anything: a 4 is the provider misbehaving (audit F3).
    run = es.classify_judge0(verdict(4))
    assert run.outcome == es.INVALID_PROVIDER_RESPONSE
    assert not run.attributable
    assert "expected_output" in run.detail


def test_an_accepted_run_without_its_stdout_field_is_not_gradable():
    run = es.classify_judge0(verdict(3, missing_fields=["stdout"]))
    assert run.outcome == es.INVALID_PROVIDER_RESPONSE


def test_a_missing_stderr_does_not_matter_to_an_accepted_run():
    # Only the compared field decides; stderr is never compared.
    assert es.classify_judge0(
        verdict(3, missing_fields=["stderr"])).outcome == es.ACCEPTED
