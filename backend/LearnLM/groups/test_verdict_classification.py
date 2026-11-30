"""
Judge0 verdict classification and learner-state integrity (U2a).

Before U2a, `GradingService` reduced a submission like this:

    final_status = "accepted" if passed == total else "wrong_answer"
    for v in results: 5 -> time_limit, 6 -> compile_error, 7..12 -> runtime_error

so every status it did not name — a missing status, In Queue (1),
Processing (2), Internal Error (13), Exec Format Error (14), an unknown id —
became the LEARNER's Wrong Answer. `LEARNER_EVIDENCE_STATUSES` contains
`wrong_answer`, so on an adaptive-eligible question a provider fault moved
Elo, labelled the routing log, and entered mastery and SM-2. Separately,
legacy Elo and the routing log moved on compile/runtime/time-limit verdicts
that mastery and Glicko already excluded.

And `_run_on_judge0` read `status` straight off the POST response. Judge0's
documented create response is `201 {"token": ...}` — "On an official Judge0
[wait] is not enabled" — so a provider that ignores `wait=true` produced a
status-less verdict that became a Wrong Answer instead of being polled.

These tests pin the fixed behaviour. Judge0 is never contacted: HTTP is
replaced by fakes and the poller's sleep/clock are injected.
"""

import itertools
import json
import logging

import pytest
import requests as requests_lib
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups import execution_status as es
from groups.models import (
    CodeSubmission, CodingPortal, Question, RecommendationLog, Topic,
    UserCodingProfile, UserTopicMastery,
)

User = get_user_model()

HIDDEN_EXPECTED = "SENTINEL-HIDDEN-EXPECTED-u2a"


# ═════════════════════════════════════════════════════════════
# 1. The pure classifier — every status individually
# ═════════════════════════════════════════════════════════════

def verdict(status_id, stdout="1", description="x"):
    return {"status": description, "status_id": status_id, "stdout": stdout,
            "stderr": "", "compile_output": "", "time": "0.01", "memory": 64}


@pytest.mark.parametrize("status_id,outcome", [
    (1, es.QUEUED),
    (2, es.PROCESSING),
    (3, es.ACCEPTED),
    (5, es.TIME_LIMIT),
    (6, es.COMPILE_ERROR),
    (7, es.RUNTIME_ERROR), (8, es.RUNTIME_ERROR), (9, es.RUNTIME_ERROR),
    (10, es.RUNTIME_ERROR), (11, es.RUNTIME_ERROR), (12, es.RUNTIME_ERROR),
    (13, es.SYSTEM_ERROR),
    (14, es.EXEC_FORMAT_ERROR),
])
def test_each_judge0_status_maps_to_its_outcome(status_id, outcome):
    assert es.classify_judge0(verdict(status_id)).outcome == outcome


def test_status_4_is_wrong_answer_when_sparklm_also_sees_a_mismatch():
    # Documented Judge0 semantics: 4 = Wrong Answer, i.e. the program ran to
    # completion. SparkLM still compares the output itself.
    run = es.classify_judge0(verdict(4))
    assert run.outcome == es.WRONG_ANSWER
    assert run.attributable
    assert es.case_outcome(run, output_matches=False) == es.WRONG_ANSWER


def test_status_4_with_matching_output_is_a_provider_contradiction():
    # SparkLM never sends expected_output, so a 4 whose output SparkLM finds
    # CORRECT is the provider contradicting the grader: fail closed.
    run = es.classify_judge0(verdict(4))
    with pytest.raises(es.ProviderContradiction):
        es.case_outcome(run, output_matches=True)


@pytest.mark.parametrize("bad", [
    {},                                        # no status at all
    {"stdout": "1"},                           # no status at all
    {"status_id": None, "stdout": "1"},
    {"status_id": "3", "stdout": "1"},         # not an int
    {"status_id": True, "stdout": "1"},        # bool is an int subclass
    {"status_id": 3.0, "stdout": "1"},
    None, "3", 3, [],
])
def test_missing_or_malformed_status_fails_closed(bad):
    run = es.classify_judge0(bad)
    assert run.outcome == es.INVALID_PROVIDER_RESPONSE
    assert not run.attributable and not run.pending


@pytest.mark.parametrize("unknown_id", [0, 15, 99, -1])
def test_unknown_status_id_fails_closed(unknown_id):
    run = es.classify_judge0(verdict(unknown_id))
    assert run.outcome == es.UNKNOWN_PROVIDER_STATUS
    assert not run.attributable


def test_runner_error_dict_is_provider_unavailable():
    run = es.classify_judge0({"error": "Judge0 quota: ...", "judge0_category": "quota"})
    assert run.outcome == es.PROVIDER_UNAVAILABLE
    assert run.category == "quota"
    assert not run.attributable


@pytest.mark.parametrize("status_id", [1, 2])
def test_pending_statuses_are_not_terminal_and_not_attributable(status_id):
    run = es.classify_judge0(verdict(status_id))
    assert run.pending
    assert not run.attributable


def test_only_completed_or_program_failures_are_attributable():
    attributable = {s for s in range(0, 20)
                    if es.classify_judge0(verdict(s)).attributable}
    assert attributable == {3, 4, 5, 6, 7, 8, 9, 10, 11, 12}


@pytest.mark.parametrize("outcomes,expected", [
    ([es.ACCEPTED, es.ACCEPTED], "accepted"),
    ([es.ACCEPTED, es.WRONG_ANSWER], "wrong_answer"),
    ([es.WRONG_ANSWER, es.TIME_LIMIT], "time_limit"),
    ([es.COMPILE_ERROR], "compile_error"),
    ([es.ACCEPTED, es.RUNTIME_ERROR, es.TIME_LIMIT], "runtime_error"),  # first decides
])
def test_final_status_reduction_preserves_existing_order(outcomes, expected):
    assert es.final_status(outcomes) == expected


def test_final_status_refuses_non_attributable_outcomes():
    with pytest.raises(ValueError):
        es.final_status([es.ACCEPTED, es.SYSTEM_ERROR])


def test_case_outcome_requires_a_completed_run_for_accepted():
    assert es.case_outcome(es.classify_judge0(verdict(3)), True) == es.ACCEPTED
    assert es.case_outcome(es.classify_judge0(verdict(3)), False) == es.WRONG_ANSWER
    assert es.case_outcome(es.classify_judge0(verdict(6)), True) == es.COMPILE_ERROR
    with pytest.raises(ValueError):
        es.case_outcome(es.classify_judge0(verdict(13)), True)


def test_knowledge_evidence_is_exactly_accepted_and_wrong_answer():
    assert es.KNOWLEDGE_EVIDENCE_STATUSES == frozenset({"accepted", "wrong_answer"})
    from groups.services import LEARNER_EVIDENCE_STATUSES
    # One definition, re-exported — not a second list that can drift.
    assert LEARNER_EVIDENCE_STATUSES is es.KNOWLEDGE_EVIDENCE_STATUSES


# ═════════════════════════════════════════════════════════════
# 2. The runner — token polling state machine (HTTP faked)
# ═════════════════════════════════════════════════════════════

TOKEN = "tok-1234-u2a"


class FakeHTTPResponse:
    def __init__(self, status_code=200, payload=None, bad_json=False, text=""):
        self.status_code = status_code
        self._payload = payload
        self._bad_json = bad_json
        self.text = text or (json.dumps(payload) if payload is not None else "")

    def raise_for_status(self):
        if self.status_code >= 400:
            err = requests_lib.exceptions.HTTPError(f"{self.status_code}")
            err.response = self
            raise err

    def json(self):
        if self._bad_json:
            raise ValueError("not json")
        return self._payload


def b64(text):
    import base64
    return base64.b64encode(text.encode()).decode()


def judge0_body(status_id, stdout="1", token=TOKEN):
    return {"token": token, "status": {"id": status_id, "description": f"s{status_id}"},
            "stdout": b64(stdout), "stderr": None, "compile_output": None,
            "time": "0.01", "memory": 64}


class FakeProvider:
    """Scripted POST/GET responses; records every request."""

    def __init__(self, post, gets=()):
        self.post_script = post if isinstance(post, list) else [post]
        self.get_script = list(gets)
        self.posts = []
        self.gets = []

    def post(self, url, json=None, headers=None, timeout=None, **kwargs):
        self.posts.append(url)
        item = self.post_script[min(len(self.posts) - 1, len(self.post_script) - 1)]
        if isinstance(item, Exception):
            raise item
        return item

    def get(self, url, headers=None, timeout=None, **kwargs):
        self.gets.append(url)
        if not self.get_script:
            raise AssertionError("unexpected extra poll")
        item = self.get_script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def provider(monkeypatch):
    """Install a FakeProvider, an instant sleep and a fake clock."""
    clock = itertools.count(0.0, 0.5)
    monkeypatch.setattr(coding_views, "_poll_sleep", lambda s: None)
    monkeypatch.setattr(coding_views, "_poll_clock", lambda: next(clock))

    def install(fake):
        monkeypatch.setattr(coding_views.requests, "post", fake.post)
        monkeypatch.setattr(coding_views.requests, "get", fake.get)
        return fake
    return install


def run_once():
    return coding_views._run_on_judge0("print(1)", "python", "")


def test_terminal_post_response_needs_no_poll(provider):
    fake = provider(FakeProvider(FakeHTTPResponse(201, judge0_body(3))))
    result = run_once()
    assert result["status_id"] == 3 and result["stdout"] == "1"
    assert len(fake.posts) == 1 and fake.gets == []


def test_token_only_post_is_pending_and_polled_1_2_3(provider):
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, judge0_body(1)),
              FakeHTTPResponse(200, judge0_body(2)),
              FakeHTTPResponse(200, judge0_body(3, stdout="42"))]))
    result = run_once()
    assert result["status_id"] == 3 and result["stdout"] == "42"
    assert len(fake.posts) == 1, "never resubmit"
    assert len(fake.gets) == 3
    assert all(TOKEN in url for url in fake.gets), "poll the SAME token"
    assert es.classify_judge0(result).outcome == es.ACCEPTED


def test_token_only_post_polled_1_2_then_4(provider):
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, judge0_body(1)),
              FakeHTTPResponse(200, judge0_body(2)),
              FakeHTTPResponse(200, judge0_body(4))]))
    result = run_once()
    assert result["status_id"] == 4
    assert es.classify_judge0(result).outcome == es.WRONG_ANSWER
    assert len(fake.posts) == 1 and len(fake.gets) == 3


def test_post_returning_in_queue_with_token_is_polled(provider):
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, judge0_body(1)),
        gets=[FakeHTTPResponse(200, judge0_body(3))]))
    assert run_once()["status_id"] == 3
    assert len(fake.posts) == 1 and len(fake.gets) == 1


def test_missing_status_in_poll_is_retried_with_the_same_token(provider):
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, {"token": TOKEN}),          # no status
              FakeHTTPResponse(200, {"token": TOKEN, "status": "weird"}),  # malformed
              FakeHTTPResponse(200, judge0_body(3))]))
    assert run_once()["status_id"] == 3
    assert len(fake.posts) == 1 and len(fake.gets) == 3


def test_malformed_poll_json_is_retried_not_misgraded(provider):
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, bad_json=True),
              FakeHTTPResponse(200, judge0_body(5))]))
    assert run_once()["status_id"] == 5
    assert len(fake.posts) == 1


def test_polling_deadline_is_a_provider_failure_never_wrong_answer(provider, monkeypatch):
    monkeypatch.setattr(coding_views, "POLL_MAX_ATTEMPTS", 4)
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, judge0_body(2)) for _ in range(4)]))
    result = run_once()
    assert "error" in result
    assert result["judge0_category"] == es.CATEGORY_POLLING_DEADLINE
    assert es.classify_judge0(result).outcome == es.PROVIDER_UNAVAILABLE
    assert len(fake.posts) == 1, "a deadline must not trigger a resubmission"
    assert len(fake.gets) == 4, "bounded: exactly POLL_MAX_ATTEMPTS polls"


def test_wall_clock_deadline_bounds_polling(provider, monkeypatch):
    monkeypatch.setattr(coding_views, "POLL_DEADLINE_SECONDS", 1.0)  # clock steps 0.5
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, judge0_body(1)) for _ in range(50)]))
    result = run_once()
    assert result["judge0_category"] == es.CATEGORY_POLLING_DEADLINE
    # The clock advances 0.5 per reading and the deadline is 1.0, so the
    # wall-clock bound (not the attempt cap of 20) must stop it within 3 polls.
    assert len(fake.gets) <= 3
    assert len(fake.posts) == 1


def test_poll_timeouts_are_retried_then_deadline(provider, monkeypatch):
    monkeypatch.setattr(coding_views, "POLL_MAX_ATTEMPTS", 3)
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[requests_lib.exceptions.Timeout("t")] * 3))
    result = run_once()
    assert result["judge0_category"] == es.CATEGORY_POLLING_DEADLINE
    assert len(fake.posts) == 1 and len(fake.gets) == 3


@pytest.mark.parametrize("code", [401, 403])
def test_poll_auth_failure_stops_immediately(provider, code):
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(code, payload={"message": "no"})]))
    result = run_once()
    assert "error" in result
    assert es.classify_judge0(result).outcome == es.PROVIDER_UNAVAILABLE
    assert len(fake.gets) == 1, "an authorization failure is not retried"
    assert len(fake.posts) == 1


def test_successful_post_without_token_or_status_is_a_protocol_failure(provider):
    fake = provider(FakeProvider(FakeHTTPResponse(201, {"something": "else"})))
    result = run_once()
    assert result["judge0_category"] == es.CATEGORY_PROTOCOL_FAILURE
    assert es.classify_judge0(result).outcome == es.PROVIDER_UNAVAILABLE
    assert fake.gets == []


def test_malformed_post_json_is_a_provider_failure_not_a_crash(provider):
    provider(FakeProvider(FakeHTTPResponse(201, bad_json=True)))
    result = run_once()
    assert "error" in result
    assert es.classify_judge0(result).outcome == es.PROVIDER_UNAVAILABLE


@pytest.mark.parametrize("post", [
    FakeHTTPResponse(401, payload={"message": "Invalid API key"}),
    FakeHTTPResponse(403, payload={"message": "You are not subscribed to this API."}),
    FakeHTTPResponse(503, payload={"error": "queue is full"}),
    FakeHTTPResponse(502, text="bad gateway"),
    requests_lib.exceptions.Timeout("slow"),
    requests_lib.exceptions.ConnectionError("unreachable"),
], ids=["auth401", "auth403", "queue_full", "unavailable", "timeout", "connection"])
def test_post_failures_are_provider_unavailable(provider, post):
    fake = provider(FakeProvider(post))
    result = run_once()
    assert "error" in result
    assert es.classify_judge0(result).outcome == es.PROVIDER_UNAVAILABLE
    assert len(fake.posts) == 1 and fake.gets == []


# ═════════════════════════════════════════════════════════════
# 3. Learner state — through the real submit view
# ═════════════════════════════════════════════════════════════

@pytest.fixture
def user(db):
    u = User.objects.create_user(username="u2a_user", password="pw",
                                 email="u2a@example.invalid")
    UserCodingProfile.objects.create(user=u, elo_rating=1200)
    return u


@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name="U2a Portal")
    topic, _ = Topic.objects.get_or_create(
        name="U2aTopic", defaults={"structure_type": "flat", "portal": portal})
    return Question.objects.create(
        id=7171, title="Echo", content="Return the input.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": HIDDEN_EXPECTED}],
        hidden_wrapper_code={},
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python",
    )


@pytest.fixture
def mastery(user, question):
    return UserTopicMastery.objects.create(user=user, topic=question.topic,
                                           accuracy=0.5, reviews=4)


@pytest.fixture
def router_log(user, question):
    return RecommendationLog.objects.create(
        user=user, recommended_topic=question.topic, engine_used="flat",
        problem_id=str(question.id))


def snapshot(user, question):
    profile = UserCodingProfile.objects.get(user=user)
    m = UserTopicMastery.objects.get(user=user, topic=question.topic)
    return {"elo": profile.elo_rating, "accuracy": m.accuracy, "reviews": m.reviews,
            "halflife": m.hlr_halflife, "last_practiced": m.last_practiced}


def submit(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client.post(reverse("code-submit"), {
        "problem_id": 7171, "code": "print(1)", "language": "python"}, format="json")


def runner_returning(result):
    def _runner(source_code, language, stdin=""):
        return dict(result) if isinstance(result, dict) else result
    return _runner


PROVIDER_FAILURES = {
    "internal_error_13": verdict(13),
    "exec_format_14": verdict(14),
    "unknown_99": verdict(99),
    "missing_status": {"stdout": "1"},
    "malformed_status": {"status_id": "3", "stdout": HIDDEN_EXPECTED},
    "pending_1": verdict(1),
    "processing_2": verdict(2),
    # 4 "Wrong Answer" whose output SparkLM finds CORRECT: a contradiction.
    "status_4_contradiction": verdict(4, stdout=HIDDEN_EXPECTED),
    "deadline": {"error": "Judge0 polling deadline", "judge0_category": "polling_deadline",
                 "judge0_detail": "", "judge0_retryable": True},
    "auth_403": {"error": "Judge0 not_subscribed", "judge0_category": "not_subscribed",
                 "judge0_detail": "", "judge0_retryable": False},
}


@pytest.mark.django_db
@pytest.mark.parametrize("name", sorted(PROVIDER_FAILURES))
def test_provider_failures_never_create_a_verdict_or_move_learner_state(
        name, user, question, mastery, router_log, monkeypatch, caplog):
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        runner_returning(PROVIDER_FAILURES[name]))
    caplog.set_level(logging.WARNING)
    before = snapshot(user, question)

    response = submit(user)

    assert response.status_code == 503
    assert "wrong_answer" not in json.dumps(response.data)
    assert HIDDEN_EXPECTED not in json.dumps(response.data)
    assert not CodeSubmission.objects.filter(user=user).exists()
    assert snapshot(user, question) == before
    router_log.refresh_from_db()
    assert router_log.actual_result_correct is None
    ops = [r for r in caplog.records if "grading unavailable" in r.getMessage().lower()]
    assert ops, "a provider failure must be logged for operators"
    assert all(HIDDEN_EXPECTED not in r.getMessage() for r in caplog.records)


TECHNICAL_FAILURES = {5: "time_limit", 6: "compile_error",
                      7: "runtime_error", 8: "runtime_error", 9: "runtime_error",
                      10: "runtime_error", 11: "runtime_error", 12: "runtime_error"}


@pytest.mark.django_db
@pytest.mark.parametrize("status_id", sorted(TECHNICAL_FAILURES))
def test_technical_failures_are_reported_but_never_move_learner_state(
        status_id, user, question, mastery, router_log, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        runner_returning(verdict(status_id, stdout="")))
    before = snapshot(user, question)

    response = submit(user)

    assert response.status_code == 200
    assert response.data["status"] == TECHNICAL_FAILURES[status_id]
    assert response.data["elo_update"]["rating_change"] == 0.0
    sub = CodeSubmission.objects.get(user=user)
    assert sub.status == TECHNICAL_FAILURES[status_id]
    assert snapshot(user, question) == before, "Elo/mastery/SM-2/last_practiced unchanged"
    router_log.refresh_from_db()
    assert router_log.actual_result_correct is None, "no knowledge label for a technical failure"


@pytest.mark.django_db
def test_accepted_updates_the_eligible_outcome_path(user, question, mastery,
                                                    router_log, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        runner_returning(verdict(3, stdout=HIDDEN_EXPECTED)))
    before = snapshot(user, question)

    response = submit(user)

    assert response.data["status"] == "accepted"
    after = snapshot(user, question)
    assert after["elo"] > before["elo"]
    assert after["reviews"] == before["reviews"] + 1
    router_log.refresh_from_db()
    assert router_log.actual_result_correct is True


@pytest.mark.django_db
def test_wrong_answer_updates_the_eligible_outcome_path(user, question, mastery,
                                                        router_log, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        runner_returning(verdict(3, stdout="definitely wrong")))
    before = snapshot(user, question)

    response = submit(user)

    assert response.data["status"] == "wrong_answer"
    after = snapshot(user, question)
    assert after["elo"] < before["elo"]
    assert after["reviews"] == before["reviews"] + 1
    router_log.refresh_from_db()
    assert router_log.actual_result_correct is False


@pytest.mark.django_db
def test_status_4_with_a_mismatch_is_a_learner_wrong_answer(user, question, mastery,
                                                            router_log, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        runner_returning(verdict(4, stdout="definitely wrong")))
    before = snapshot(user, question)

    response = submit(user)

    assert response.status_code == 200
    assert response.data["status"] == "wrong_answer"
    assert snapshot(user, question)["reviews"] == before["reviews"] + 1
    router_log.refresh_from_db()
    assert router_log.actual_result_correct is False


@pytest.mark.django_db
def test_a_provider_failure_on_a_later_case_discards_the_whole_grade(
        user, question, mastery, router_log, monkeypatch):
    question.hidden_test_cases = [{"stdin": "1", "expected_output": "1"},
                                  {"stdin": "2", "expected_output": "2"}]
    question.save(update_fields=["hidden_test_cases"])
    replies = iter([verdict(3, stdout="1"), verdict(13)])
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        lambda s, l, stdin="": next(replies))
    before = snapshot(user, question)

    response = submit(user)

    assert response.status_code == 503
    assert not CodeSubmission.objects.filter(user=user).exists()
    assert snapshot(user, question) == before
