"""
Submission idempotency at the API boundary (D-core Phase 0).

One `Idempotency-Key` owns at most one submission: a retry replays, a
conflicting payload is refused, a provider failure frees the key, and two
concurrent requests with the same key cannot both grade and persist.
"""

import threading
import time
import uuid
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups import submission_idempotency as idem
from groups.models import (
    CodeSubmission, CodingPortal, Question, SubmissionIdempotencyKey, Topic,
    UserCodingProfile,
)
from groups.services import GradingService, ProgressionService

User = get_user_model()

CODE = "class Solution:\n    def solve(self, x):\n        return x\n"
OTHER = "class Solution:\n    def solve(self, x):\n        return 0\n"
ACCEPTED = {"status_id": 3, "status": "Accepted", "stdout": "1",
            "time": "0.01", "memory": 1000}
INTERNAL_ERROR = {"status_id": 13, "status": "Internal Error", "stdout": ""}


def runner_of(verdict, delay=0.0):
    def runner(source_code, language, stdin=""):
        if delay:
            time.sleep(delay)
        return dict(verdict)
    return runner


def make_user(name):
    user = User.objects.create_user(username=name, password="pw",
                                    email=f"{name}@example.com")
    UserCodingProfile.objects.create(user=user, elo_rating=1200)
    return user


def make_question():
    portal = CodingPortal.objects.create(name="Idem Portal")
    topic, _ = Topic.objects.get_or_create(
        name="IdemTopic", defaults={"structure_type": "flat", "portal": portal})
    return Question.objects.create(
        id=8901, title="Echo", content="Return it.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={}, status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")


@pytest.fixture
def user(db):
    return make_user("idem")


@pytest.fixture
def question(db):
    return make_question()


def post(client, question, key=None, code=CODE):
    headers = {} if key is None else {"HTTP_IDEMPOTENCY_KEY": key}
    return client.post(reverse("code-submit"), {
        "problem_id": question.id, "code": code, "language": "python",
    }, format="json", **headers)


def digest_for(question, code=CODE):
    """The digest the view computes — from the SERIALIZED payload, which
    DRF trims, not from the raw text."""
    from groups.serializers import CodeSubmitSerializer

    serializer = CodeSubmitSerializer(data={
        "problem_id": question.id, "code": code, "language": "python"})
    serializer.is_valid(raise_exception=True)
    clean = serializer.validated_data
    return idem.request_digest(clean["problem_id"], clean["language"],
                               clean["code"])


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


# ═════════════════════════════════════════════════════════════
# Without the header nothing changes
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_without_a_key_every_request_grades(user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", runner_of(ACCEPTED))
    client = client_for(user)

    assert post(client, question).status_code == 200
    assert post(client, question).status_code == 200
    assert CodeSubmission.objects.filter(user=user).count() == 2
    assert not SubmissionIdempotencyKey.objects.exists()


# ═════════════════════════════════════════════════════════════
# Replay
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_retry_with_the_same_key_replays_and_grades_once(
        user, question, monkeypatch):
    calls = []

    def counting(source_code, language, stdin=""):
        calls.append(1)
        return dict(ACCEPTED)

    monkeypatch.setattr(coding_views, "_run_on_judge0", counting)
    client = client_for(user)
    key = str(uuid.uuid4())

    first = post(client, question, key)
    elo_after_first = UserCodingProfile.objects.get(user=user).elo_rating
    second = post(client, question, key)

    assert first.status_code == second.status_code == 200
    assert second.data["idempotent_replay"] is True
    assert second.data["submission_id"] == first.data["submission_id"]
    assert second.data["status"] == first.data["status"] == "accepted"
    assert len(calls) == 1                       # graded once
    assert CodeSubmission.objects.filter(user=user).count() == 1
    assert UserCodingProfile.objects.get(user=user).elo_rating == \
        elo_after_first                          # rating moved once

    row = SubmissionIdempotencyKey.objects.get()
    assert row.state == SubmissionIdempotencyKey.STATE_COMPLETED
    assert row.submission_id == first.data["submission_id"]


@pytest.mark.django_db
def test_the_same_key_with_different_code_is_refused(user, question,
                                                     monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", runner_of(ACCEPTED))
    client = client_for(user)
    key = str(uuid.uuid4())

    post(client, question, key)
    response = post(client, question, key, code=OTHER)

    assert response.status_code == 422
    assert response.data["detail"] == "idempotency_key_reused"
    assert CodeSubmission.objects.filter(user=user).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("key", ["", "short", "has space here", "x" * 65,
                                 "semi;colon-key", "über-unicode-key"])
def test_a_malformed_key_is_refused_before_grading(user, question,
                                                   monkeypatch, key):
    monkeypatch.setattr(coding_views, "_run_on_judge0", runner_of(ACCEPTED))

    response = post(client_for(user), question, key)

    assert response.status_code == 400
    assert response.data["detail"] == "idempotency_key_invalid"
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
def test_keys_are_scoped_to_the_user(user, question, monkeypatch):
    other = make_user("other")
    monkeypatch.setattr(coding_views, "_run_on_judge0", runner_of(ACCEPTED))
    key = str(uuid.uuid4())

    a = post(client_for(user), question, key)
    b = post(client_for(other), question, key)

    assert a.status_code == b.status_code == 200
    assert "idempotent_replay" not in b.data
    assert a.data["submission_id"] != b.data["submission_id"]


@pytest.mark.django_db
def test_a_completed_key_without_a_stored_response_still_names_its_submission(
        user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", runner_of(ACCEPTED))
    client = client_for(user)
    key = str(uuid.uuid4())
    first = post(client, question, key)
    SubmissionIdempotencyKey.objects.update(response=None)

    replay = post(client, question, key)

    assert replay.status_code == 200
    assert replay.data == {"submission_id": first.data["submission_id"],
                           "idempotent_replay": True}


# ═════════════════════════════════════════════════════════════
# Provider failure frees the key
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_provider_failure_frees_the_key_for_a_retry(user, question,
                                                      monkeypatch):
    client = client_for(user)
    key = str(uuid.uuid4())

    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        runner_of(INTERNAL_ERROR))
    assert post(client, question, key).status_code == 503
    assert SubmissionIdempotencyKey.objects.get().state == \
        SubmissionIdempotencyKey.STATE_FAILED

    monkeypatch.setattr(coding_views, "_run_on_judge0", runner_of(ACCEPTED))
    retry = post(client, question, key)

    assert retry.status_code == 200
    assert "idempotent_replay" not in retry.data
    row = SubmissionIdempotencyKey.objects.get()
    assert row.state == SubmissionIdempotencyKey.STATE_COMPLETED
    assert row.attempts == 2
    assert CodeSubmission.objects.filter(user=user).count() == 1


@pytest.mark.django_db
def test_an_unexpected_error_frees_the_key(user, question, monkeypatch):
    def exploding(*args, **kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(coding_views, "_run_on_judge0", exploding)
    client = client_for(user)
    client.raise_request_exception = False

    assert post(client, question, str(uuid.uuid4())).status_code == 500
    assert SubmissionIdempotencyKey.objects.get().state == \
        SubmissionIdempotencyKey.STATE_FAILED


# ═════════════════════════════════════════════════════════════
# In progress, stale, and lost claims
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_fresh_in_progress_claim_is_a_409(user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", runner_of(ACCEPTED))
    key = str(uuid.uuid4())
    SubmissionIdempotencyKey.objects.create(
        user=user, key=key, request_digest=digest_for(question))

    response = post(client_for(user), question, key)

    assert response.status_code == 409
    assert response.data["detail"] == "submission_in_progress"
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
def test_a_stale_in_progress_claim_is_taken_over(user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", runner_of(ACCEPTED))
    key = str(uuid.uuid4())
    row = SubmissionIdempotencyKey.objects.create(
        user=user, key=key, request_digest=digest_for(question))
    old_token = row.claim_token
    SubmissionIdempotencyKey.objects.filter(pk=row.pk).update(
        updated_at=timezone.now() - idem.STALE_AFTER - timedelta(seconds=1))

    response = post(client_for(user), question, key)

    assert response.status_code == 200
    row.refresh_from_db()
    assert row.state == SubmissionIdempotencyKey.STATE_COMPLETED
    assert row.claim_token != old_token


@pytest.mark.django_db
def test_a_lost_claim_rolls_the_whole_submission_back(user, question):
    """
    The atomicity proof. A request whose claim was taken over cannot
    complete it, and the failure happens INSIDE the submission transaction —
    so the submission, the rating change and every counter roll back with it.
    """
    claim = idem.claim(user, str(uuid.uuid4()),
                       idem.request_digest(question.id, "python", CODE))
    # Someone else takes the claim over (rotates the token).
    SubmissionIdempotencyKey.objects.filter(pk=claim.row_id).update(
        claim_token=uuid.uuid4())
    grade = GradingService(runner=runner_of(ACCEPTED)).grade(
        question, "python", CODE)
    elo_before = UserCodingProfile.objects.get(user=user).elo_rating

    with pytest.raises(idem.IdempotencyLost):
        ProgressionService.apply_submission(
            user, question, "python", question.base_difficulty, grade,
            on_persisted=lambda s: idem.complete(claim, s, {}))

    assert not CodeSubmission.objects.exists()
    profile = UserCodingProfile.objects.get(user=user)
    assert profile.elo_rating == elo_before
    assert profile.total_submissions == 0


@pytest.mark.django_db
def test_a_completed_key_cannot_exist_without_a_submission(user):
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        SubmissionIdempotencyKey.objects.create(
            user=user, key="k" * 10, request_digest="d",
            state=SubmissionIdempotencyKey.STATE_COMPLETED)


@pytest.mark.django_db
def test_the_digest_binds_problem_language_and_code():
    base = idem.request_digest(1, "python", CODE)
    assert base == idem.request_digest("1", "python", CODE)
    assert base != idem.request_digest(2, "python", CODE)
    assert base != idem.request_digest(1, "java", CODE)
    assert base != idem.request_digest(1, "python", OTHER)


# ═════════════════════════════════════════════════════════════
# Concurrency: two requests, one key, one submission
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_concurrent_requests_with_one_key_create_one_submission(monkeypatch):
    user = make_user("racer")
    question = make_question()
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        runner_of(ACCEPTED, delay=0.5))
    key = str(uuid.uuid4())
    results = {}

    def worker(name):
        try:
            results[name] = post(client_for(user), question, key).status_code
        finally:
            connection.close()

    first = threading.Thread(target=worker, args=("first",))
    first.start()
    deadline = time.time() + 10
    while not SubmissionIdempotencyKey.objects.filter(key=key).exists():
        assert time.time() < deadline, "the first request never claimed"
        time.sleep(0.02)
    second = threading.Thread(target=worker, args=("second",))
    second.start()
    first.join(20)
    second.join(20)

    assert sorted(results.values()) == [200, 409], results
    assert CodeSubmission.objects.filter(user=user).count() == 1
