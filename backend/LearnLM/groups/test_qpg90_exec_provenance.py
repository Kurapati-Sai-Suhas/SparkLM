"""
QP-G90 (Agent B) — GR-126: `execution_identity.submission_provenance`
documents "never raises", so it must not raise when its identity read
(`current_identity`) or its limits computation (`effective_limits`) fails.

On failure the affected fields stay EMPTY (no fabricated identity), a safe
diagnostic is logged (the exception TYPE only — never its text, which may
carry a DSN or host), and a Submit still grades and persists normally.
"""

import logging
import types

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups import execution_identity
from groups.models import (
    CodeSubmission, CodingPortal, Question, Topic, UserCodingProfile,
)

User = get_user_model()

SECRET = "postgres://svc:hunter2-SECRET@db.internal:5432/learnlm"
SOLUTION = "class Solution:\n    def solve(self, x):\n        return x\n"
ACCEPTED = {"status_id": 3, "status": "Accepted", "stdout": "1",
            "time": "0.01", "memory": 1000}


def boom(*args, **kwargs):
    raise RuntimeError(f"connection failed: {SECRET}")


@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name="G90 Prov Portal")
    topic, _ = Topic.objects.get_or_create(
        name="G90ProvTopic", defaults={"structure_type": "flat",
                                       "portal": portal})
    return Question.objects.create(
        id=9126, title="Echo", content="Return the input.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={},
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")


GRADE = types.SimpleNamespace(case_records=[{"case": 1}])


@pytest.mark.django_db
def test_an_identity_read_failure_leaves_the_identity_empty(
        question, monkeypatch, caplog):
    monkeypatch.setattr(execution_identity, "current_identity", boom)

    with caplog.at_level(logging.DEBUG):
        record = execution_identity.submission_provenance(
            question, "python", GRADE, limits_sent={"cpu_time_limit": 2})

    assert record["runtime_identity"] is None
    assert record["execution_assurance"] == execution_identity.ASSURANCE_UNKNOWN
    # What SparkLM itself sent is still known; the provider default is not.
    assert record["limits"]["cpu_time_limit"] == {
        "value": 2, "source": execution_identity.LIMIT_EXPLICIT}
    assert record["limits"]["memory_limit"]["source"] == \
        execution_identity.LIMIT_UNKNOWN
    # The rest of the record is still computed.
    assert record["case_results"] == [{"case": 1}]
    assert record["harness_digest"]
    # A diagnostic was recorded, and it is safe.
    assert "provenance" in caplog.text and "RuntimeError" in caplog.text
    assert "hunter2" not in caplog.text and "db.internal" not in caplog.text


@pytest.mark.django_db
def test_a_limits_failure_leaves_the_limits_empty(question, monkeypatch,
                                                  caplog):
    monkeypatch.setattr(execution_identity, "effective_limits", boom)

    with caplog.at_level(logging.DEBUG):
        record = execution_identity.submission_provenance(
            question, "python", GRADE, limits_sent={"cpu_time_limit": 2})

    assert record["limits"] is None
    assert record["case_results"] == [{"case": 1}]
    assert "provenance" in caplog.text and "RuntimeError" in caplog.text
    assert "hunter2" not in caplog.text


@pytest.mark.django_db
def test_a_malformed_stored_identity_does_not_raise(question, monkeypatch):
    """A stored identity whose `limits` is not the expected mapping."""
    identity = types.SimpleNamespace(limits=["not", "a", "mapping"])
    monkeypatch.setattr(execution_identity, "current_identity",
                        lambda language: (identity, "MONITORED"))

    record = execution_identity.submission_provenance(question, "python",
                                                      GRADE)

    assert record["runtime_identity"] is identity
    assert record["limits"] is None


@pytest.mark.django_db
@pytest.mark.parametrize("broken", ["current_identity", "effective_limits"])
def test_a_submit_still_grades_and_persists(question, monkeypatch, broken):
    user = User.objects.create_user(username=f"g90-prov-{broken}",
                                    password="G90#pass!x",
                                    email=f"{broken}@example.invalid")
    UserCodingProfile.objects.create(user=user, elo_rating=1200)
    monkeypatch.setattr(execution_identity, broken, boom)
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        lambda source, language, stdin="": dict(ACCEPTED))
    client = APIClient()
    client.force_authenticate(user=user)

    response = client.post(reverse("code-submit"), {
        "problem_id": question.id, "code": SOLUTION, "language": "python",
    }, format="json")

    assert response.status_code == 200, response.data
    assert response.data["status"] == "accepted"
    submission = CodeSubmission.objects.get(user=user)
    assert submission.status == "accepted"
    if broken == "current_identity":
        assert submission.runtime_identity_id is None
    else:
        assert submission.limits is None
    assert "hunter2" not in str(response.data)
