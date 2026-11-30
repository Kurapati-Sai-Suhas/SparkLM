"""
The coach webhook must not carry hidden grading data or the username (U1).

`ProgressionService.coach_hint` used to call

    trigger_agentic_coach(..., error_logs=str(grade.results), ...)

and `trigger_agentic_coach` posted `username` plus that string to n8n.
`grade.results` holds, for EVERY hidden case, `expected_output` (the answer
key) and `your_output` (the program's output on the hidden input, which a
`print(input())` submission turns into the hidden input itself). Both left
the server on every third consecutive failure — the leak
`test_judge_secrecy.py` closed for the API response, still open on the
outbound webhook.

The fix builds the payload from an explicit allowlist:

    problem_id, failed_attempts, context, code_snippet,
    verdict_class, visible_case_diffs

`visible_case_diffs` contains only cases the grader explicitly marked
`visible: True`. The hidden suite has none today, so it is empty in practice.

Every test plants SENTINEL strings in the fields that must not escape and
searches the WHOLE serialised request and the captured coach logs for them,
so a regression through any field name, nesting or log line is caught.
"""

import json
import logging

import pytest
import requests as requests_lib
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups.engines import agentic_coach
from groups.models import (
    AgenticCoachLog, CodeSubmission, CodingPortal, Question, Topic,
    UserCodingProfile,
)

User = get_user_model()

SECRET_EXPECTED = "SENTINEL-HIDDEN-EXPECTED-7f3a"
SECRET_OUTPUT = "SENTINEL-HIDDEN-OUTPUT-9c21"
SECRET_INPUT = "SENTINEL-HIDDEN-INPUT-4b88"
SECRET_USERNAME = "sentinel_username_5d0e"
WEBHOOK_SECRET = "SENTINEL-WEBHOOK-TOKEN-a1b2"
WEBHOOK_URL = f"https://n8n.example.invalid/webhook/{WEBHOOK_SECRET}"

ALLOWED_KEYS = {
    "problem_id", "failed_attempts", "context", "code_snippet",
    "verdict_class", "visible_case_diffs",
}
HIDDEN_SENTINELS = (SECRET_EXPECTED, SECRET_OUTPUT, SECRET_INPUT)


def hidden_result(i):
    """A per-case grading record exactly as GradingService produces it."""
    return {
        "test_case": i,
        "passed": False,
        "status": "Accepted",
        "status_id": 3,
        "your_output": f"{SECRET_OUTPUT}-{i}",
        "expected_output": f"{SECRET_EXPECTED}-{i}",
        "time": "0.01",
        "memory": 1024,
    }


def visible_result():
    """A case the grader explicitly marks as learner-visible."""
    return {
        "test_case": 99,
        "visible": True,
        "passed": False,
        "input": "1 2",
        "expected_output": "3",
        "your_output": "4",
        "status_id": 3,
    }


class Capture:
    """Records every outbound webhook request."""

    def __init__(self, response=None, raises=None):
        self.calls = []
        self._response = response
        self._raises = raises

    def __call__(self, url, json=None, timeout=None, **kwargs):
        self.calls.append({"url": url, "json": json, "kwargs": kwargs})
        if self._raises is not None:
            raise self._raises
        return self._response

    def serialised(self):
        return json.dumps([c["json"] for c in self.calls], default=str)


class FakeResponse:
    def __init__(self, payload=None, status=200, bad_json=False):
        self._payload = payload if payload is not None else {"hint": "think about it"}
        self.status_code = status
        self._bad_json = bad_json

    def raise_for_status(self):
        if self.status_code >= 400:
            err = requests_lib.exceptions.HTTPError(
                f"{self.status_code} for url: {WEBHOOK_URL}")
            err.response = self
            raise err

    def json(self):
        if self._bad_json:
            raise ValueError(f"bad json near {SECRET_EXPECTED}")
        return self._payload


@pytest.fixture
def user(db):
    u = User.objects.create_user(username=SECRET_USERNAME, password="pw",
                                 email="coach@example.invalid")
    UserCodingProfile.objects.create(user=u, elo_rating=1200)
    return u


@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name="Coach Privacy Portal")
    topic, _ = Topic.objects.get_or_create(
        name="CoachPrivacyTopic",
        defaults={"structure_type": "flat", "portal": portal})
    return Question.objects.create(
        id=4242,
        title="Echo",
        content="Return the input.",
        topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[
            {"stdin": SECRET_INPUT, "expected_output": SECRET_EXPECTED},
            {"stdin": f"{SECRET_INPUT}-2", "expected_output": f"{SECRET_EXPECTED}-2"},
        ],
        hidden_wrapper_code={},
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python",
    )


# ─────────────────────────────────────────────────────────────
# Payload construction (pure)
# ─────────────────────────────────────────────────────────────

def test_visible_case_diffs_keep_only_explicitly_visible_cases():
    results = [hidden_result(1), visible_result(), hidden_result(2)]

    diffs = agentic_coach.visible_case_diffs(results)

    assert diffs == [{"case": 99, "input": "1 2", "expected": "3", "actual": "4"}]
    blob = json.dumps(diffs)
    for sentinel in HIDDEN_SENTINELS:
        assert sentinel not in blob


def test_visible_case_diffs_ignore_truthy_non_boolean_visibility_flags():
    # Only `visible is True` counts: a string "true" or 1 is not an opt-in.
    sneaky = dict(hidden_result(1), visible="true")
    sneaky_int = dict(hidden_result(2), visible=1)

    assert agentic_coach.visible_case_diffs([sneaky, sneaky_int]) == []


def test_visible_case_diffs_tolerate_malformed_results():
    assert agentic_coach.visible_case_diffs(None) == []
    assert agentic_coach.visible_case_diffs("not a list") == []
    assert agentic_coach.visible_case_diffs([None, 3, "x"]) == []


def test_payload_contains_exactly_the_allowlisted_keys():
    payload = agentic_coach.build_coach_payload(
        problem_id=4242, failed_attempts=3, code_snippet="print(1)",
        verdict_class="wrong_answer", visible_case_diffs=[])

    assert set(payload) == ALLOWED_KEYS
    assert payload["verdict_class"] == "wrong_answer"
    assert payload["visible_case_diffs"] == []
    assert "username" not in payload
    assert "user_id" not in payload
    assert "error_logs" not in payload


def test_trigger_no_longer_accepts_raw_error_logs():
    # The raw grading object cannot be passed in by accident: the parameter
    # that carried it does not exist any more.
    with pytest.raises(TypeError):
        agentic_coach.trigger_agentic_coach(  # noqa
            user=None, problem_id=1, code_snippet="", failed_attempts=3,
            error_logs="anything")


# ─────────────────────────────────────────────────────────────
# Outbound request (n8n mocked; no live request is ever made)
# ─────────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_outbound_request_carries_no_username_or_hidden_data(user, question, monkeypatch):
    capture = Capture(response=FakeResponse())
    monkeypatch.setenv("N8N_WEBHOOK_URL", WEBHOOK_URL)
    monkeypatch.setattr("groups.engines.agentic_coach.requests.post", capture)

    hint = agentic_coach.trigger_agentic_coach(
        user=user, problem_id=question.id, code_snippet="print(input())",
        verdict_class="wrong_answer",
        visible_case_diffs=agentic_coach.visible_case_diffs(
            [hidden_result(1), visible_result()]),
        failed_attempts=3)

    assert hint == "think about it"
    assert len(capture.calls) == 1
    sent = capture.calls[0]["json"]
    assert set(sent) == ALLOWED_KEYS
    blob = capture.serialised()
    assert SECRET_USERNAME not in blob
    for sentinel in HIDDEN_SENTINELS:
        assert sentinel not in blob
    assert sent["verdict_class"] == "wrong_answer"
    assert sent["visible_case_diffs"] == [
        {"case": 99, "input": "1 2", "expected": "3", "actual": "4"}]
    # The local audit row is unchanged in shape.
    assert AgenticCoachLog.objects.filter(user=user, hint_source="llm").count() == 1


@pytest.mark.django_db
def test_coach_hint_path_never_forwards_grade_results(user, question, monkeypatch):
    from groups.services import GradeResult, ProgressionService

    capture = Capture(response=FakeResponse())
    monkeypatch.setenv("N8N_WEBHOOK_URL", WEBHOOK_URL)
    monkeypatch.setattr("groups.engines.agentic_coach.requests.post", capture)

    for _ in range(3):
        CodeSubmission.objects.create(user=user, question=question,
                                      language="python", code="x",
                                      status="wrong_answer")
    grade = GradeResult(stored_code="print(input())", final_status="wrong_answer",
                        passed=0, total=2,
                        results=[hidden_result(1), hidden_result(2)])

    hint = ProgressionService.coach_hint(user=user, problem_id=question.id,
                                         question=question, grade=grade)

    assert hint is not None
    assert len(capture.calls) == 1
    sent = capture.calls[0]["json"]
    assert set(sent) == ALLOWED_KEYS
    assert sent["verdict_class"] == "wrong_answer"
    assert sent["visible_case_diffs"] == []
    blob = capture.serialised()
    assert SECRET_USERNAME not in blob
    for sentinel in HIDDEN_SENTINELS:
        assert sentinel not in blob


@pytest.mark.django_db
def test_end_to_end_submit_does_not_leak_through_the_webhook(user, question, monkeypatch, caplog):
    """Three failing submissions through the real view: the 3rd fires the coach."""

    def judge0_echo(source_code, language, stdin=""):
        # The program "echoes" the hidden input and prints a hidden sentinel:
        # exactly the `print(input())` attack on `your_output`.
        return {"status": "Accepted", "status_id": 3,
                "stdout": f"{stdin} {SECRET_OUTPUT}", "stderr": "",
                "compile_output": "", "time": "0.01", "memory": 1024}

    capture = Capture(response=FakeResponse())
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_echo)
    monkeypatch.setenv("N8N_WEBHOOK_URL", WEBHOOK_URL)
    monkeypatch.setattr("groups.engines.agentic_coach.requests.post", capture)
    caplog.set_level(logging.DEBUG, logger="groups.engines.agentic_coach")

    client = APIClient()
    client.force_authenticate(user=user)
    for _ in range(3):
        response = client.post(reverse("code-submit"), {
            "problem_id": question.id, "code": "print(input())",
            "language": "python"}, format="json")
        assert response.status_code == 200
        assert response.data["status"] == "wrong_answer"

    # Existing learner-facing behaviour is intact: the hint still appears.
    assert response.data["agentic_hint"] == "think about it"
    assert len(capture.calls) == 1
    blob = capture.serialised()
    assert SECRET_USERNAME not in blob
    for sentinel in HIDDEN_SENTINELS:
        assert sentinel not in blob
    coach_logs = "\n".join(r.getMessage() for r in caplog.records
                           if r.name == "groups.engines.agentic_coach")
    for sentinel in HIDDEN_SENTINELS + (SECRET_USERNAME, WEBHOOK_SECRET):
        assert sentinel not in coach_logs


# ─────────────────────────────────────────────────────────────
# Exception and logging paths
# ─────────────────────────────────────────────────────────────

FAILURES = [
    ("timeout", Capture(raises=requests_lib.exceptions.Timeout(
        f"timed out {WEBHOOK_URL} {SECRET_EXPECTED}"))),
    ("connection", Capture(raises=requests_lib.exceptions.ConnectionError(
        f"cannot reach {WEBHOOK_URL} {SECRET_EXPECTED}"))),
    ("http", Capture(response=FakeResponse(status=502))),
    ("bad_json", Capture(response=FakeResponse(bad_json=True))),
    ("unexpected", Capture(raises=RuntimeError(
        f"boom {WEBHOOK_URL} {SECRET_OUTPUT} {SECRET_USERNAME}"))),
]


@pytest.mark.django_db
@pytest.mark.parametrize("name,capture", FAILURES, ids=[f[0] for f in FAILURES])
def test_failure_paths_log_nothing_sensitive_and_fall_back(name, capture, user, question,
                                                           monkeypatch, caplog):
    capture.calls.clear()
    monkeypatch.setenv("N8N_WEBHOOK_URL", WEBHOOK_URL)
    monkeypatch.setattr("groups.engines.agentic_coach.requests.post", capture)
    caplog.set_level(logging.DEBUG, logger="groups.engines.agentic_coach")

    hint = agentic_coach.trigger_agentic_coach(
        user=user, problem_id=question.id, code_snippet="print(1)",
        verdict_class="wrong_answer", visible_case_diffs=[], failed_attempts=3)

    assert hint  # the fallback hint is served
    assert AgenticCoachLog.objects.filter(user=user, hint_source="fallback").count() == 1
    records = [r for r in caplog.records if r.name == "groups.engines.agentic_coach"]
    assert records, "each failure mode must still be logged (FIX-06)"
    text = "\n".join(r.getMessage() for r in records)
    text += "\n".join(str(r.exc_text or "") for r in records)
    for sentinel in HIDDEN_SENTINELS + (SECRET_USERNAME, WEBHOOK_SECRET):
        assert sentinel not in text, f"{name}: {sentinel} leaked into the coach log"
    assert all(r.exc_info is None for r in records), \
        "tracebacks can carry the webhook URL; log the exception class only"
