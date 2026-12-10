"""
QP-G89 — the reconciled execution-status model (U2a × D-core Phase 0).

One classification table now derives every set both lines used. These tests
pin the gaps Agent B listed for the merged runner and views; the older
behaviour stays pinned by `test_verdict_classification` (U2a) and
`test_execution_status` / `test_provider_failure_handling` (D-core).
Local only: every HTTP call goes to a scripted fake, never a socket.
"""

import itertools

import pytest

from groups import coding_views, execution_identity, services
from groups import execution_status as es
from groups import test_verdict_classification as u2a
from groups.models import CodeSubmission, ExecutionFailure

# U2a's fixtures and helpers, reused unchanged.
user, question, mastery, provider, budget = (
    u2a.user, u2a.question, u2a.mastery, u2a.provider, u2a.budget)
FakeProvider, FakeHTTPResponse = u2a.FakeProvider, u2a.FakeHTTPResponse


# ═════════════════════════════════════════════════════════════
# One table, every set derived from it
# ═════════════════════════════════════════════════════════════

def test_one_table_defines_every_set_both_lines_use():
    assert es._table_problems() == []
    assert es.ATTRIBUTABLE is es.LEARNER_ATTRIBUTABLE
    assert es.TECHNICAL_FAILURES < es.LEARNER_ATTRIBUTABLE
    assert es.KNOWLEDGE_EVIDENCE_STATUSES == {"accepted", "wrong_answer"}
    stored = set(es.SUBMISSION_STATUS.values())
    assert stored == (es.KNOWLEDGE_EVIDENCE_STATUSES
                      | es.TECHNICAL_FAILURE_STATUSES)
    assert not es.KNOWLEDGE_EVIDENCE_STATUSES & es.TECHNICAL_FAILURE_STATUSES
    assert "memory_limit" in es.TECHNICAL_FAILURE_STATUSES
    assert not es.is_knowledge_evidence("memory_limit")
    assert es.JUDGE0_PENDING_IDS == {1, 2}
    assert services.LEARNER_EVIDENCE_STATUSES is \
        es.KNOWLEDGE_EVIDENCE_STATUSES
    choices = {value for value, _label in CodeSubmission.STATUS_CHOICES}
    assert stored <= choices


def test_the_two_suite_reducers_never_disagree():
    """U2a's `final_status` (stored string) and D-core's `final_outcome`
    (outcome) are one reduction, for every suite of one to three cases."""
    outcomes = sorted(es.LEARNER_ATTRIBUTABLE)
    for size in (1, 2, 3):
        for suite in itertools.product(outcomes, repeat=size):
            assert es.final_status(suite) == \
                es.SUBMISSION_STATUS[es.final_outcome(suite)], suite
    with pytest.raises(ValueError, match="empty suite"):
        es.final_status([])


@pytest.mark.parametrize("category,expected", [
    (es.CATEGORY_POLLING_DEADLINE, True),
    (es.CATEGORY_GRADING_DEADLINE, True),
    (es.CATEGORY_INVALID_RESPONSE, True),
    (es.CATEGORY_PROTOCOL_FAILURE, False),
])
def test_the_runners_own_categories_keep_their_retryability(category,
                                                            expected):
    """D-core's `retryable` asked `judge0_diagnostics.is_retryable`, which
    does not know U2a's runner categories and called a polling deadline
    permanent."""
    run = es.classify_judge0({"error": "x", "judge0_category": category})
    assert run.retryable is expected


def test_an_explicit_runner_flag_wins_over_the_category():
    run = es.classify_judge0({"error": "x", "judge0_retryable": False,
                              "judge0_category": es.CATEGORY_POLLING_DEADLINE})
    assert run.retryable is False


def test_an_accepted_run_without_its_stdout_field_is_not_graded():
    run = es.classify_judge0({"status_id": 3, "stdout": "",
                              "missing_fields": ["stdout"]})
    assert run.outcome == es.INVALID_PROVIDER_RESPONSE
    assert not run.attributable


# ═════════════════════════════════════════════════════════════
# The runner: wait=false, no expected output, key isolation, provenance
# ═════════════════════════════════════════════════════════════

def test_the_runner_never_asks_the_provider_to_wait_or_to_compare(provider):
    fake = provider(FakeProvider(FakeHTTPResponse(
        201, u2a.judge0_body(3))))
    u2a.run_once()
    assert "wait=false" in fake.posts[0] and "wait=true" not in fake.posts[0]
    payload = fake.post_payloads[0]
    assert "wait" not in payload and "expected_output" not in payload


def test_the_runners_verdict_carries_its_provenance(provider):
    provider(FakeProvider(FakeHTTPResponse(201, u2a.judge0_body(3))))
    result = u2a.run_once()
    assert result["token"] == u2a.TOKEN
    assert result["result_mode"] == "poll"
    assert "missing_fields" not in result


def test_a_cut_down_terminal_body_is_marked_and_never_graded(provider):
    body = {"token": u2a.TOKEN, "status": {"id": 3, "description": "ok"}}
    provider(FakeProvider(FakeHTTPResponse(201, body)))
    result = u2a.run_once()
    assert set(result["missing_fields"]) == {"stdout", "stderr",
                                             "compile_output"}
    assert es.classify_judge0(result).outcome == \
        es.INVALID_PROVIDER_RESPONSE


@pytest.mark.parametrize("base,sends_key", [
    ("https://judge0-ce.p.rapidapi.com", True),
    ("http://judge0.internal:2358", False),
], ids=["rapidapi", "self-hosted"])
def test_the_key_goes_only_to_a_rapidapi_host(provider, monkeypatch, base,
                                              sends_key):
    monkeypatch.setattr(coding_views, "JUDGE0_KEY", "k-qpg89")
    monkeypatch.setattr(coding_views, "JUDGE0_BASE", base)
    fake = provider(FakeProvider(FakeHTTPResponse(201, u2a.judge0_body(3))))
    u2a.run_once()
    assert ("X-RapidAPI-Key" in fake.headers_seen[0]) is sends_key


# ═════════════════════════════════════════════════════════════
# The learner-facing bodies and the operator record
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_submit_503_says_what_and_whether_but_never_why(
        user, question, mastery, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        u2a.runner_returning(u2a.verdict(13)))
    response = u2a.submit(user)
    assert response.status_code == 503
    assert set(response.data) == {"error", "details", "outcome", "retryable"}
    assert response.data["details"] == \
        coding_views.GRADING_UNAVAILABLE_MESSAGE["details"]
    assert response.data["outcome"] == es.SYSTEM_ERROR
    assert response.data["retryable"] is True
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
def test_the_stored_failure_detail_is_sanitized(user, question, mastery,
                                                monkeypatch):
    """D-core persisted the provider's text as-is; it can name hosts, paths,
    query strings and tokens (GR-75)."""
    secret = "qpg89SECRETtoken0123456789abcdef"
    monkeypatch.setattr(coding_views, "_run_on_judge0", u2a.runner_returning({
        "error": f"failed: https://judge0.example/submissions?key={secret}",
        "judge0_category": "provider_unavailable",
        "judge0_detail": f"GET /submissions/{secret} timed out"}))
    response = u2a.submit(user)
    assert response.status_code == 503
    failure = ExecutionFailure.objects.get()
    assert secret not in failure.detail
    assert secret not in str(response.data)


def test_the_provenance_digest_covers_the_comparison(monkeypatch):
    """Since U2a `grade` only opens the deadline; the comparison and the
    reduction live in `_grade_within`, which the digest now includes."""
    before = execution_identity.harness_generator_digest()

    def _grade_within(self, *args, **kwargs):     # a changed comparator
        return "changed"

    monkeypatch.setattr(services.GradingService, "_grade_within",
                        _grade_within)
    assert execution_identity.harness_generator_digest() != before


@pytest.mark.django_db
def test_a_run_shows_the_program_result_but_not_the_providers_bookkeeping(
        user, question, monkeypatch):
    from django.urls import reverse
    from rest_framework.test import APIClient

    monkeypatch.setattr(coding_views, "_run_on_judge0", u2a.runner_returning(
        dict(u2a.verdict(3, stdout="42"), token="tok-secret",
             result_mode="poll", missing_fields=["stderr"])))
    client = APIClient()
    client.force_authenticate(user=user)
    response = client.post(reverse("code-run"), {
        "problem_id": question.pk, "code": "print(42)",
        "language": "python"}, format="json")
    assert response.status_code == 200
    assert response.data["stdout"] == "42"
    for private in ("token", "result_mode", "missing_fields"):
        assert private not in response.data, private


def test_a_stored_execution_description_carries_no_provider_url_or_token():
    """Agent E, M2: `describe()` is stored in append-only evidence (QualityRun
    mutant results, the reseed example check); its provider detail is now
    sanitized, as the operator log already was."""
    token = "a" * 36
    run = es.RunStatus(
        outcome=es.PROVIDER_UNAVAILABLE, category="polling_deadline",
        detail=(f"HTTPSConnectionPool(host='judge0-ce.p.rapidapi.com'): "
                f"Read timed out. https://judge0-ce.p.rapidapi.com/"
                f"submissions/{token}?base64_encoded=true&fields=*"))
    line = run.describe()
    assert line.startswith(es.PROVIDER_UNAVAILABLE)
    for leak in ("https://", "/submissions/", token, "base64_encoded"):
        assert leak not in line, leak
