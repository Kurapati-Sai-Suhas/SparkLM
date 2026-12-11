"""
GR-124 (QP-G90, owner-approved 2026-12-10): a BLOCKED question is never
served, recommended, shown, run or graded, on any path. Before QP-G90 the one
serving predicate excluded only RETIRED, and several agent/onboarding paths
checked mere existence.

One shared rule (`coding_views.NOT_SERVABLE_STATUSES`, applied in
`_servable_questions()`); every path below is tested with a question that is
otherwise deliverable, so the status is the only reason for the refusal.
"""
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups.models import (
    CodeSubmission, CodingPortal, Question, Topic, UserCodingProfile,
)

User = get_user_model()
SERVED = (Question.STATUS_DRAFT, Question.STATUS_PENDING_REVIEW,
          Question.STATUS_PUBLISHED)
WITHHELD = (Question.STATUS_RETIRED, Question.STATUS_BLOCKED)


@pytest.fixture
def topic(db):
    portal = CodingPortal.objects.create(name="G90 Blocked Portal")
    row, _ = Topic.objects.get_or_create(
        name="G90BlockedTopic", defaults={"structure_type": "flat",
                                          "portal": portal})
    return row


@pytest.fixture
def question(topic):
    return Question.objects.create(
        title="Echo it", content="Print the input.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={}, status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")


@pytest.fixture
def learner(db):
    user = User.objects.create_user(username="g90-learner", password="pw",
                                    email="g90l@example.com")
    UserCodingProfile.objects.create(user=user)
    return user


def set_status(question, status):
    fields = {"status": status}
    if status == Question.STATUS_DRAFT:
        # The DRAFT/ORACLE_VERIFIED CHECK: a draft is never trusted.
        fields.update(trust_state=Question.TRUST_UNVERIFIED,
                      verified_language=None)
    Question.objects.filter(pk=question.pk).update(**fields)
    question.refresh_from_db()
    return question


def never_called(*args, **kwargs):
    raise AssertionError("the runner must not be called")


@pytest.mark.django_db
@pytest.mark.parametrize("status", SERVED + WITHHELD)
def test_the_one_serving_rule_withholds_only_retired_and_blocked(question,
                                                                 status):
    set_status(question, status)
    servable = coding_views._servable_question(question.pk) is not None
    assert servable is (status in SERVED), status
    assert coding_views._servable_questions().filter(
        pk=question.pk).exists() is (status in SERVED)


@pytest.mark.django_db
@pytest.mark.parametrize("status", WITHHELD)
def test_a_withheld_question_cannot_be_submitted(question, learner,
                                                 monkeypatch, status):
    set_status(question, status)
    monkeypatch.setattr(coding_views, "_run_on_judge0", never_called)
    client = APIClient()
    client.force_authenticate(user=learner)
    response = client.post(reverse("code-submit"), {
        "problem_id": question.pk, "code": "print(input())",
        "language": "python"}, format="json")
    assert response.status_code == 409
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("status", WITHHELD)
def test_run_on_a_withheld_question_uses_nothing_of_the_question(
        question, learner, monkeypatch, status):
    """Run is a scratchpad (M2 P2.7h-13): for an id that is not servable it
    executes the learner's own source exactly as written. None of the
    question's material (wrapper, starter, hidden cases) reaches the runner."""
    # Demote and edit in one write (D-core's trusted-content trigger).
    Question.objects.filter(pk=question.pk).update(
        hidden_wrapper_code={"python": "# G90-WRAPPER-SENTINEL"},
        trust_state=Question.TRUST_UNVERIFIED, verified_language=None)
    set_status(question, status)
    sent = []

    def runner(source, language, stdin=""):
        sent.append((source, stdin))
        return {"status": {"id": 3, "description": "Accepted"},
                "status_id": 3, "stdout": "1\n", "stderr": "",
                "compile_output": "", "time": "0.01", "memory": 900}

    monkeypatch.setattr(coding_views, "_run_on_judge0", runner)
    client = APIClient()
    client.force_authenticate(user=learner)
    raw = "print(input())"
    response = client.post(reverse("code-run"), {
        "problem_id": question.pk, "code": raw, "language": "python",
        "stdin": "1"}, format="json")
    assert response.status_code == 200
    assert sent == [(raw, "1")]
    assert "G90-WRAPPER-SENTINEL" not in str(response.data)
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("status", WITHHELD)
def test_the_agent_never_offers_a_withheld_question(question, learner,
                                                    status):
    from groups.agent import tools as toolkit

    set_status(question, status)
    offered = toolkit.get_candidate_problems(toolkit.Session(user=learner))
    assert question.pk not in {row["question_id"]
                               for row in offered["candidates"]}


@pytest.mark.django_db
@pytest.mark.parametrize("tool", ["get_problem_context", "get_tutor_context",
                                  "grade_submission"])
def test_blocking_after_the_offer_takes_effect_immediately(question, learner,
                                                           tool):
    """Offered while PUBLISHED, then BLOCKED: every agent tool refuses it."""
    from groups.agent import tools as toolkit

    session = toolkit.Session(user=learner)
    offered = toolkit.get_candidate_problems(session)
    assert question.pk in {row["question_id"]
                           for row in offered["candidates"]}
    set_status(question, Question.STATUS_BLOCKED)

    kwargs = {"question_id": question.pk}
    if tool == "grade_submission":
        kwargs.update(language="python", source="print(input())",
                      runner=never_called)
    with pytest.raises(toolkit.ToolError):
        getattr(toolkit, tool)(session, **kwargs)
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("status", WITHHELD)
def test_onboarding_never_marks_a_withheld_question(question, learner,
                                                    status):
    from groups.services import ProgressionService

    set_status(question, status)
    ProgressionService.apply_onboarding(learner, [question.topic.name])
    assert not CodeSubmission.objects.filter(user=learner).exists()


@pytest.mark.django_db
def test_onboarding_still_marks_a_servable_question(question, learner):
    from groups.services import ProgressionService

    ProgressionService.apply_onboarding(learner, [question.topic.name])
    assert CodeSubmission.objects.filter(user=learner,
                                         question=question).exists()
