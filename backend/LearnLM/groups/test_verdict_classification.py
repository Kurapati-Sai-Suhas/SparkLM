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

U2a follow-up (section 4): SparkLM now submits with `wait=false` — the
official host rejects `wait=true` with `400 {"error":"wait not allowed"}` —
polls the returned token, and every Judge0 call of one grading request shares
ONE wall-clock deadline instead of each hidden case getting its own.
"""

import json
import logging

import pytest
import requests as requests_lib
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups import execution_status as es
from groups import grading_deadline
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


@pytest.mark.parametrize("stdout", ["1", "definitely wrong", ""])
def test_status_4_is_an_unrequested_anomaly_never_a_verdict(stdout):
    # Owner decision D2 (2026-11-30), adopting D-core's policy: Judge0 reports
    # 4 only when a submission carries `expected_output`, and SparkLM never
    # sends one. A 4 is the provider describing a comparison it was never asked
    # to make — an anomaly, whatever the output looks like.
    run = es.classify_judge0(verdict(4, stdout=stdout))
    assert run.outcome == es.INVALID_PROVIDER_RESPONSE
    assert run.provider_status_id == 4
    assert not run.attributable
    for matches in (True, False):
        with pytest.raises(ValueError):
            es.case_outcome(run, output_matches=matches)


def test_status_4_is_not_in_the_learner_status_map():
    assert 4 not in es.JUDGE0_STATUS
    assert 4 not in es.JUDGE0_PENDING_IDS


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
    # 4 is excluded since owner decision D2 (an unrequested anomaly).
    assert attributable == {3, 5, 6, 7, 8, 9, 10, 11, 12}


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


class FakeClock:
    """Simulated time: advances only when the code sleeps or HTTP 'takes' time."""

    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class FakeProvider:
    """Scripted POST/GET responses; records every request and its timeout."""

    def __init__(self, post, gets=(), latency=0.1):
        self.post_script = post if isinstance(post, list) else [post]
        self.get_script = list(gets)
        self.latency = latency
        self.clock = None
        self.posts = []
        self.post_payloads = []
        self.post_timeouts = []
        self.gets = []
        self.get_timeouts = []
        self.headers_seen = []

    def _tick(self):
        if self.clock is not None:
            self.clock.sleep(self.latency)

    def post(self, url, json=None, headers=None, timeout=None, **kwargs):
        self.posts.append(url)
        self.post_payloads.append(json)
        self.post_timeouts.append(timeout)
        self.headers_seen.append(dict(headers or {}))
        self._tick()
        item = self.post_script[min(len(self.posts) - 1, len(self.post_script) - 1)]
        if callable(item) and not isinstance(item, FakeHTTPResponse):
            item = item(url, json)
        if isinstance(item, Exception):
            raise item
        return item

    def get(self, url, headers=None, timeout=None, **kwargs):
        self.gets.append(url)
        self.get_timeouts.append(timeout)
        self.headers_seen.append(dict(headers or {}))
        self._tick()
        if not self.get_script:
            raise AssertionError("unexpected extra poll")
        item = self.get_script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def provider(monkeypatch):
    """Install a FakeProvider, an instant sleep and a simulated clock."""
    clock = FakeClock()
    monkeypatch.setattr(coding_views, "_poll_sleep", clock.sleep)
    monkeypatch.setattr(grading_deadline, "_clock", clock.now)

    def install(fake):
        fake.clock = clock
        monkeypatch.setattr(coding_views.requests, "post", fake.post)
        monkeypatch.setattr(coding_views.requests, "get", fake.get)
        return fake
    install.clock = clock
    return install


@pytest.fixture
def budget(settings):
    """Set the provider budget directly: request budget = N, reserve = 0."""
    def _set(seconds, reserve=0.0):
        settings.GRADING_REQUEST_BUDGET_SECONDS = seconds + reserve
        settings.GRADING_RESPONSE_RESERVE_SECONDS = reserve
    return _set


def set_suite(question, cases):
    """
    Replace a trusted fixture's hidden tests the way D-core's trigger allows
    (QP-G89): demote, change the suite, restore the trust. Editing the suite
    of an ORACLE_VERIFIED question in place is refused by the database
    (`groups_question_trusted_content_trg`, D-core audit F1).
    """
    trust, language = question.trust_state, question.verified_language
    rows = Question.objects.filter(pk=question.pk)
    rows.update(trust_state=Question.TRUST_UNVERIFIED, verified_language=None)
    rows.update(hidden_test_cases=cases)
    rows.update(trust_state=trust, verified_language=language)
    question.refresh_from_db()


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


def test_token_only_post_polled_1_2_then_4_is_an_anomaly(provider):
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, judge0_body(1)),
              FakeHTTPResponse(200, judge0_body(2)),
              FakeHTTPResponse(200, judge0_body(4))]))
    result = run_once()
    # 4 is terminal for the poller (it stops), and anomalous for the grader.
    assert result["status_id"] == 4
    assert es.classify_judge0(result).outcome == es.INVALID_PROVIDER_RESPONSE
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


def test_wall_clock_deadline_bounds_polling(provider, budget):
    budget(4.0)
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, judge0_body(1)) for _ in range(50)]))
    result = run_once()
    assert result["judge0_category"] == es.CATEGORY_POLLING_DEADLINE
    assert es.classify_judge0(result).outcome == es.PROVIDER_UNAVAILABLE
    # The shared deadline (4 s), not the attempt cap (20), stopped it — and
    # simulated time never ran past it.
    assert 1 <= len(fake.gets) < coding_views.POLL_MAX_ATTEMPTS
    assert provider.clock.t <= 4.0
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
    # Status 4 is always an anomaly (owner decision D2), whatever the output.
    "status_4_matching_output": verdict(4, stdout=HIDDEN_EXPECTED),
    "status_4_mismatching_output": verdict(4, stdout="definitely wrong"),
    "deadline": {"error": "Judge0 polling deadline", "judge0_category": "polling_deadline",
                 "judge0_detail": "", "judge0_retryable": True},
    "auth_403": {"error": "Judge0 not_subscribed", "judge0_category": "not_subscribed",
                 "judge0_detail": "", "judge0_retryable": False},
    # U2a follow-up: the shared grading deadline, and the official host's
    # refusal of `wait=true`, are provider conditions like any other.
    "grading_deadline": {"error": "Judge0 grading deadline", "judge0_category": "grading_deadline",
                         "judge0_detail": "", "judge0_retryable": True},
    "wait_not_allowed_400": {"error": "Judge0 bad request", "judge0_category": "bad_request",
                             "judge0_detail": "wait not allowed", "judge0_retryable": False},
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
def test_status_4_with_a_mismatch_is_not_a_learner_wrong_answer(user, question, mastery,
                                                                router_log, monkeypatch):
    # Before D2 this was the learner's Wrong Answer. It is now an anomaly:
    # 503, no row, no learner state — even though the output is wrong.
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        runner_returning(verdict(4, stdout="definitely wrong")))
    before = snapshot(user, question)

    response = submit(user)

    assert response.status_code == 503
    assert not CodeSubmission.objects.filter(user=user).exists()
    assert snapshot(user, question) == before
    router_log.refresh_from_db()
    assert router_log.actual_result_correct is None


@pytest.mark.django_db
def test_a_provider_failure_on_a_later_case_discards_the_whole_grade(
        user, question, mastery, router_log, monkeypatch):
    set_suite(question, [{"stdin": "1", "expected_output": "1"},
                         {"stdin": "2", "expected_output": "2"}])
    replies = iter([verdict(3, stdout="1"), verdict(13)])
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        lambda s, l, stdin="": next(replies))
    before = snapshot(user, question)

    response = submit(user)

    assert response.status_code == 503
    assert not CodeSubmission.objects.filter(user=user).exists()
    assert snapshot(user, question) == before


# ═════════════════════════════════════════════════════════════
# 4. U2a follow-up — asynchronous submission and ONE shared deadline
# ═════════════════════════════════════════════════════════════
#
# The official Judge0 CE host answers `wait=true` with
# `400 {"error":"wait not allowed"}`, so every submission SparkLM made with
# it was refused before any code ran. The documented flow is: POST with
# `wait=false`, receive `201 {"token": ...}`, GET that token until its status
# is terminal. And every hidden case of one request now draws on a single
# wall-clock budget, so N cases can no longer take N full deadlines.

SENTINEL_KEY = "SENTINEL-JUDGE0-KEY-u2a-followup"


def test_default_settings_leave_room_to_grade():
    """Shipped defaults must be able to submit at all (budget > minimum)."""
    assert grading_deadline.provider_budget_seconds() >= coding_views.MIN_SUBMIT_SECONDS


def test_provider_budget_is_request_budget_minus_reserve(settings):
    settings.GRADING_REQUEST_BUDGET_SECONDS = 40.0
    settings.GRADING_RESPONSE_RESERVE_SECONDS = 15.0
    assert grading_deadline.provider_budget_seconds() == 25.0


@pytest.mark.parametrize("request_budget,reserve", [(10.0, 10.0), (5.0, 9.0), (0.0, 0.0)])
def test_a_misconfigured_budget_fails_closed_never_unbounded(settings, request_budget, reserve):
    settings.GRADING_REQUEST_BUDGET_SECONDS = request_budget
    settings.GRADING_RESPONSE_RESERVE_SECONDS = reserve
    assert grading_deadline.provider_budget_seconds() == 0.0


def test_nested_scopes_share_one_deadline_and_are_released():
    assert grading_deadline.current() is None
    with grading_deadline.shared() as outer:
        with grading_deadline.shared() as inner:
            assert inner is outer, "a nested runner call must not get a fresh budget"
        assert grading_deadline.current() is outer
    assert grading_deadline.current() is None, "no deadline leaks past the request"


def test_submission_uses_wait_false(provider):
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, judge0_body(3))]))
    run_once()
    assert len(fake.posts) == 1
    assert "wait=false" in fake.posts[0]
    assert "wait=true" not in fake.posts[0]
    assert fake.post_payloads[0].get("wait") in (None, False)


def test_a_201_token_only_response_is_normal_not_an_error(provider, caplog):
    caplog.set_level(logging.WARNING)
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, judge0_body(3, stdout="7"))]))
    result = run_once()
    assert "error" not in result
    assert result["status_id"] == 3 and result["stdout"] == "7"
    assert fake.gets and all(TOKEN in url for url in fake.gets)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def _strict_official_host(url, payload):
    """Behaves like the official host: `wait=true` is refused outright."""
    if "wait=true" in url or (payload or {}).get("wait") is True:
        return FakeHTTPResponse(400, payload={"error": "wait not allowed"})
    return FakeHTTPResponse(201, {"token": TOKEN})


def test_a_host_that_forbids_wait_accepts_sparklm_submissions(provider):
    fake = provider(FakeProvider(
        _strict_official_host, gets=[FakeHTTPResponse(200, judge0_body(3))]))
    result = run_once()
    assert "error" not in result, "SparkLM must not provoke `wait not allowed`"
    assert result["status_id"] == 3
    assert len(fake.posts) == 1


def test_wait_not_allowed_is_a_provider_failure_never_a_verdict(provider):
    fake = provider(FakeProvider(
        FakeHTTPResponse(400, payload={"error": "wait not allowed"})))
    result = run_once()
    assert "error" in result
    assert es.classify_judge0(result).outcome == es.PROVIDER_UNAVAILABLE
    assert len(fake.posts) == 1 and fake.gets == []


def test_no_submission_is_created_when_the_budget_cannot_fit_one(provider, budget):
    budget(coding_views.MIN_SUBMIT_SECONDS - 1.0)
    fake = provider(FakeProvider(FakeHTTPResponse(201, {"token": TOKEN})))
    result = run_once()
    assert fake.posts == [], "no credit is spent on a submission that cannot finish"
    assert result["judge0_category"] == es.CATEGORY_GRADING_DEADLINE
    assert es.classify_judge0(result).outcome == es.PROVIDER_UNAVAILABLE


def test_http_timeouts_never_exceed_the_remaining_budget(provider, budget):
    budget(4.0)
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, judge0_body(2)) for _ in range(50)]))
    run_once()
    assert fake.post_timeouts[0] <= 4.0, "the POST may not outlive the budget"
    assert fake.get_timeouts and all(0 < t <= 4.0 for t in fake.get_timeouts)
    assert provider.clock.t <= 4.0


def test_an_overrunning_sleep_never_issues_a_zero_timeout_poll(provider, budget, monkeypatch):
    """A real sleep can overrun; `requests` rejects timeout=0 with ValueError,
    which must not be misread as a malformed body and retried."""
    budget(4.0)
    monkeypatch.setattr(coding_views, "_poll_sleep", lambda s: provider.clock.sleep(10.0))
    fake = provider(FakeProvider(FakeHTTPResponse(201, {"token": TOKEN}),
                                 gets=[FakeHTTPResponse(200, judge0_body(3))]))
    result = run_once()
    assert fake.gets == [], "no poll once the deadline has passed"
    assert result["judge0_category"] == es.CATEGORY_POLLING_DEADLINE
    assert es.classify_judge0(result).outcome == es.PROVIDER_UNAVAILABLE


@pytest.mark.parametrize("bad_poll", [
    FakeHTTPResponse(500, text="boom"),
    FakeHTTPResponse(429, payload={"message": "Too many requests"}),
    FakeHTTPResponse(200, bad_json=True),
    requests_lib.exceptions.Timeout("t"),
    requests_lib.exceptions.ConnectionError("c"),
], ids=["5xx", "429", "bad_json", "timeout", "connection"])
def test_transient_poll_failures_retry_the_same_token_never_resubmit(provider, bad_poll):
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[bad_poll, bad_poll, FakeHTTPResponse(200, judge0_body(3))]))
    result = run_once()
    assert result["status_id"] == 3
    assert len(fake.posts) == 1, "exactly one submission per execution"
    assert len(fake.gets) == 3 and all(TOKEN in url for url in fake.gets)


@pytest.mark.django_db
def test_the_deadline_is_shared_across_hidden_cases(
        provider, budget, user, question, mastery, router_log):
    """
    Three hidden cases, an 8 s budget, ~3 s per case: cases 1 and 2 spend it,
    so case 3 is never submitted and the whole request fails closed.
    """
    budget(8.0)
    set_suite(question, [{"stdin": str(n), "expected_output": "1"}
                         for n in (1, 2, 3)])

    def slow_case(token):
        return ([FakeHTTPResponse(200, judge0_body(1, token=token)) for _ in range(4)]
                + [FakeHTTPResponse(200, judge0_body(3, token=token))])

    fake = provider(FakeProvider(
        [FakeHTTPResponse(201, {"token": "tok-a"}), FakeHTTPResponse(201, {"token": "tok-b"}),
         FakeHTTPResponse(201, {"token": "tok-c"})],
        gets=slow_case("tok-a") + slow_case("tok-b") + slow_case("tok-c")))
    before = snapshot(user, question)

    response = submit(user)

    assert response.status_code == 503
    assert len(fake.posts) == 2, "case 3 must not be submitted once the budget is spent"
    assert provider.clock.t <= 8.0, "one budget for the request, not one per case"
    assert not CodeSubmission.objects.filter(user=user).exists()
    assert snapshot(user, question) == before
    router_log.refresh_from_db()
    assert router_log.actual_result_correct is None


@pytest.mark.django_db
def test_the_service_stops_calling_any_runner_after_the_deadline(
        provider, budget, question):
    """Defence in depth: even a runner that ignores deadlines is not called again."""
    from groups.services import GradingService, GradingUnavailable

    budget(8.0)
    question.hidden_test_cases = [{"stdin": str(n), "expected_output": "1"} for n in (1, 2, 3)]
    calls = []

    def slow_runner(source_code, language, stdin=""):
        calls.append(stdin)
        provider.clock.sleep(5.0)
        return verdict(3, stdout="1")

    with pytest.raises(GradingUnavailable) as info:
        GradingService(runner=slow_runner).grade(question, "python", "print(1)")
    assert len(calls) == 2
    assert info.value.category == es.CATEGORY_GRADING_DEADLINE
    assert info.value.case_index == 3
    assert info.value.outcome == es.PROVIDER_UNAVAILABLE
    assert grading_deadline.current() is None


@pytest.mark.django_db
def test_a_fast_multi_case_suite_still_grades_within_the_budget(
        provider, budget, user, question, mastery, router_log):
    budget(8.0)
    set_suite(question, [{"stdin": str(n), "expected_output": "1"}
                         for n in (1, 2, 3)])
    fake = provider(FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, judge0_body(3)) for _ in range(3)]))

    response = submit(user)

    assert response.status_code == 200
    assert response.data["status"] == "accepted"
    assert len(fake.posts) == 3 and len(fake.gets) == 3


_KEY_SCENARIOS = {
    "post_403": lambda: FakeProvider(FakeHTTPResponse(
        403, payload={"message": "You are not subscribed to this API."})),
    "post_connection": lambda: FakeProvider(
        requests_lib.exceptions.ConnectionError("unreachable")),
    "poll_401": lambda: FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(401, payload={"message": "no"})] * 2),
    "poll_exhausted": lambda: FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(200, judge0_body(2)) for _ in range(50)]),
}


@pytest.mark.django_db
@pytest.mark.parametrize("name", sorted(_KEY_SCENARIOS))
def test_the_api_key_never_reaches_logs_errors_or_responses(
        name, provider, user, question, mastery, monkeypatch, caplog):
    monkeypatch.setattr(coding_views, "JUDGE0_KEY", SENTINEL_KEY)
    # Since QP-G89 the key goes only to a RapidAPI host (D-core rule), and
    # the test-isolation plugin points JUDGE0_URL at a local address: aim
    # the runner at a RapidAPI host so the authenticated path is exercised.
    monkeypatch.setattr(coding_views, "JUDGE0_BASE",
                        "https://judge0-ce.p.rapidapi.com")
    caplog.set_level(logging.DEBUG)
    fake = provider(_KEY_SCENARIOS[name]())

    direct = run_once()
    response = submit(user)

    # The key WAS used — the scenario really exercised the authenticated path.
    assert any(h.get("X-RapidAPI-Key") == SENTINEL_KEY for h in fake.headers_seen)
    assert SENTINEL_KEY not in json.dumps(direct)
    assert response.status_code == 503
    assert SENTINEL_KEY not in json.dumps(response.data)
    for record in caplog.records:
        assert SENTINEL_KEY not in record.getMessage()
        assert SENTINEL_KEY not in repr(record.args)
        assert SENTINEL_KEY not in (record.exc_text or "")


# ═════════════════════════════════════════════════════════════
# 5. GR-75 — provider diagnostics never reach a learner (release candidate)
# ═════════════════════════════════════════════════════════════
#
# Before: the Submit 503 body carried `exc.details` and the Run error body
# carried the runner's whole error dict — the provider's response body (up to
# 300 chars) or the text of a `requests` exception, which names the Judge0
# host and URL path. Learners now get a generic message; operators keep a
# sanitized diagnostic line in the logs.

SENT_HOST = "sentinel-judge0-host.example.invalid"
SENT_PATH = "/sentinel-path/submissions"
SENT_BODY = "SENTINEL-PROVIDER-BODY-subscription-text"
SENT_EXC = "SENTINEL-CONNECTION-EXCEPTION-TEXT"
SENT_CRED = "SENTINELCRED0123456789abcdefABCDEF"
_DIAGNOSTIC_SENTINELS = (SENT_HOST, SENT_PATH, SENT_BODY, SENT_EXC, SENT_CRED)

_EXC_TEXT = (f"HTTPSConnectionPool(host='{SENT_HOST}', port=443): Max retries "
             f"exceeded with url: {SENT_PATH}?key={SENT_CRED} ({SENT_EXC})")

_DISCLOSURE_SCENARIOS = {
    "post_403_body": lambda: FakeProvider(FakeHTTPResponse(
        403, text=f"{SENT_BODY} https://{SENT_HOST}{SENT_PATH}?key={SENT_CRED}")),
    "post_503_queue_full": lambda: FakeProvider(FakeHTTPResponse(
        503, text=f'{{"error": "queue is full", "detail": "{SENT_BODY} {SENT_CRED}"}}')),
    "post_connection_error": lambda: FakeProvider(
        requests_lib.exceptions.ConnectionError(_EXC_TEXT)),
    "post_timeout": lambda: FakeProvider(requests_lib.exceptions.Timeout(_EXC_TEXT)),
    "poll_401_body": lambda: FakeProvider(
        FakeHTTPResponse(201, {"token": TOKEN}),
        gets=[FakeHTTPResponse(401, text=f"{SENT_BODY} {SENT_CRED}")] * 2),
}


def _assert_no_sentinel(blob):
    for s in _DIAGNOSTIC_SENTINELS:
        assert s not in blob, f"learner-visible text leaked {s!r}"


def _run(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client.post(reverse("code-run"), {
        "problem_id": 7171, "code": "print(1)", "language": "python",
        "stdin": "1"}, format="json")


@pytest.mark.django_db
@pytest.mark.parametrize("name", sorted(_DISCLOSURE_SCENARIOS))
def test_submit_503_never_shows_provider_diagnostics(
        name, provider, user, question, mastery, monkeypatch, caplog):
    monkeypatch.setattr(coding_views, "JUDGE0_BASE", f"https://{SENT_HOST}")
    caplog.set_level(logging.DEBUG)
    provider(_DISCLOSURE_SCENARIOS[name]())

    response = submit(user)

    assert response.status_code == 503
    body = json.dumps(response.data)
    _assert_no_sentinel(body)
    assert response.data["error"] == coding_views.GRADING_UNAVAILABLE_MESSAGE["error"]
    assert "wrong_answer" not in body
    assert not CodeSubmission.objects.filter(user=user).exists()
    # Operators keep a sanitized, categorised line — but never the credential.
    ops = [r.getMessage() for r in caplog.records
           if "grading unavailable" in r.getMessage().lower()]
    assert ops and all("category=" in m for m in ops)
    for record in caplog.records:
        assert SENT_CRED not in record.getMessage()


@pytest.mark.django_db
@pytest.mark.parametrize("name", sorted(_DISCLOSURE_SCENARIOS))
def test_run_failure_never_shows_provider_diagnostics(
        name, provider, user, question, monkeypatch, caplog):
    monkeypatch.setattr(coding_views, "JUDGE0_BASE", f"https://{SENT_HOST}")
    caplog.set_level(logging.DEBUG)
    provider(_DISCLOSURE_SCENARIOS[name]())

    response = _run(user)

    assert response.status_code == 503
    _assert_no_sentinel(json.dumps(response.data))
    assert response.data == coding_views.EXECUTION_UNAVAILABLE_MESSAGE
    for record in caplog.records:
        assert SENT_CRED not in record.getMessage()


@pytest.mark.django_db
def test_run_with_unsupported_language_is_still_a_client_error(user, question):
    client = APIClient()
    client.force_authenticate(user=user)
    response = client.post(reverse("code-run"), {
        "problem_id": 7171, "code": "x", "language": "cobol"}, format="json")
    assert response.status_code == 400
    assert "Unsupported language" in response.data["error"]


def test_diagnostic_sanitizer_redacts_urls_and_token_like_strings():
    from groups import judge0_diagnostics as diag

    clean = diag.sanitize(_EXC_TEXT + " " + SENT_BODY)
    assert SENT_CRED not in clean and SENT_PATH not in clean
    assert "<url>" in clean or "<redacted>" in clean
    assert len(diag.sanitize("x" * 5000)) <= diag.SANITIZED_MAX_CHARS


# ═════════════════════════════════════════════════════════════
# 6. GR-79 — the Glicko-2 shadow does not move on non-evidence
# ═════════════════════════════════════════════════════════════
#
# The shadow (groups/shadow.py) writes LearnerTopicSkill, QuestionSkill and a
# GlickoSnapshot row per evidence submission, AFTER the main transaction. Its
# gate is `is_shadow_evidence` (eligible + accepted/wrong_answer). These tests
# drive the real submit path and pin every shadow column.

def _shadow_state(user, question):
    from groups.models import GlickoSnapshot, LearnerTopicSkill, QuestionSkill
    learner = LearnerTopicSkill.objects.filter(user=user, topic=question.topic).values(
        "rating", "rating_deviation", "volatility", "evidence_count",
        "last_evidence_at").first()
    q_skill = QuestionSkill.objects.filter(question=question).values(
        "rating", "rating_deviation", "volatility", "evidence_count",
        "last_evidence_at").first()
    return {
        "learner": learner, "question": q_skill,
        "learner_rows": LearnerTopicSkill.objects.count(),
        "question_rows": QuestionSkill.objects.count(),
        "snapshots": GlickoSnapshot.objects.count(),
    }


@pytest.fixture
def shadow_rows(user, question):
    from groups import shadow
    shadow.get_or_create_learner_skill(user, question.topic)
    shadow.get_or_create_question_skill(question)
    return _shadow_state(user, question)


_SHADOW_NON_EVIDENCE = {
    "compile_error": (verdict(6, stdout=""), 200),
    "runtime_error": (verdict(11, stdout=""), 200),
    "time_limit": (verdict(5, stdout=""), 200),
    "provider_failure": ({"error": "Judge0 unavailable", "judge0_category": "unavailable",
                          "judge0_detail": "", "judge0_retryable": True}, 503),
    "pending": (verdict(1), 503),
    "malformed": ({"status_id": "3", "stdout": HIDDEN_EXPECTED}, 503),
    "status_4": (verdict(4, stdout="definitely wrong"), 503),
}


@pytest.mark.django_db
@pytest.mark.parametrize("name", sorted(_SHADOW_NON_EVIDENCE))
def test_non_evidence_never_changes_the_glicko_shadow(
        name, user, question, mastery, shadow_rows, monkeypatch):
    result, expected_http = _SHADOW_NON_EVIDENCE[name]
    monkeypatch.setattr(coding_views, "_run_on_judge0", runner_returning(result))

    response = submit(user)

    assert response.status_code == expected_http
    assert _shadow_state(user, question) == shadow_rows


@pytest.mark.django_db
def test_glicko_shadow_positive_control_evidence_does_move_it(
        user, question, mastery, shadow_rows, monkeypatch):
    """Without this, the tests above could pass because the shadow never runs."""
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        runner_returning(verdict(3, stdout=HIDDEN_EXPECTED)))

    assert submit(user).status_code == 200

    after = _shadow_state(user, question)
    assert after["snapshots"] == shadow_rows["snapshots"] + 1
    assert after["learner"]["evidence_count"] == shadow_rows["learner"]["evidence_count"] + 1
    assert after["learner"]["rating"] != shadow_rows["learner"]["rating"]
