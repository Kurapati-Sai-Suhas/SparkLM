"""
QP-G90 (Agent B) — GR-85: the agent's grade_submission must re-fetch the
question through the canonical servable predicate.

A question offered to the agent and then RETIRED, emptied or made
undeliverable must not be graded or persisted: the tool raises one safe
ToolError, no CodeSubmission row is written, the runner is never called, and
no learner estimator (Elo, mastery, SM-2/HLR) moves.

The runner is a stub; nothing here calls Judge0 or an LLM.
"""

import pytest
from django.contrib.auth import get_user_model

from groups.agent import tools as toolkit
from groups.models import (
    CodeSubmission, CodingPortal, Question, RecommendationLog, Topic,
    UserCodingProfile, UserTopicMastery,
)

User = get_user_model()

SOLUTION = "class Solution:\n    def solve(self, x):\n        return x\n"
ACCEPTED = {"status_id": 3, "status": "Accepted", "stdout": "1",
            "time": "0.01", "memory": 1000}


class CountingRunner:
    def __init__(self):
        self.calls = 0

    def __call__(self, source_code, language, stdin=""):
        self.calls += 1
        return dict(ACCEPTED)


@pytest.fixture
def user(db):
    u = User.objects.create_user(username="g90-agent", password="G90#pass!x",
                                 email="g90-agent@example.invalid")
    UserCodingProfile.objects.create(user=u, elo_rating=1200)
    return u


@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name="G90 Agent Portal")
    topic, _ = Topic.objects.get_or_create(
        name="G90AgentTopic", defaults={"structure_type": "flat",
                                        "portal": portal})
    return Question.objects.create(
        id=9085, title="Echo", content="Return the input.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"},
                           {"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={},
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")


@pytest.fixture
def mastery(user, question):
    return UserTopicMastery.objects.create(user=user, topic=question.topic)


def learner_state(user):
    profile = UserCodingProfile.objects.get(user=user)
    return {
        "profile": (profile.elo_rating, profile.total_submissions,
                    profile.successful_submissions),
        "submissions": CodeSubmission.objects.filter(user=user).count(),
        # Every mastery column: Elo-per-topic, HLR half-life, SM-2 fields,
        # last_practiced — whatever the model holds, none may move.
        "mastery": sorted(
            tuple(sorted((k, str(v)) for k, v in row.items()))
            for row in UserTopicMastery.objects.filter(user=user).values()),
        "flywheel": sorted(RecommendationLog.objects.filter(user=user)
                           .values_list("pk", "actual_result_correct")),
    }


def offered_session(user, question):
    session = toolkit.Session(user=user)
    toolkit.get_candidate_problems(session)
    assert question.pk in session.offered_question_ids
    return session


# ── the control: a servable offered question is still graded ──────────────

@pytest.mark.django_db
def test_a_servable_offered_question_is_still_graded_and_persisted(
        user, question, mastery):
    session = offered_session(user, question)
    runner = CountingRunner()

    result = toolkit.grade_submission(session, question_id=question.pk,
                                      language="python", source=SOLUTION,
                                      commit=True, runner=runner)

    assert result["persisted"] is True
    assert runner.calls == 2
    assert CodeSubmission.objects.filter(user=user).count() == 1


# ── the defect: demoted from servable after the offer ─────────────────────

def _retire(question):
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_RETIRED)


def _empty(question):
    # Demote and empty in one write (the trusted-content trigger refuses a
    # graded edit while the row stays trusted).
    Question.objects.filter(pk=question.pk).update(
        trust_state=Question.TRUST_UNVERIFIED, verified_language=None,
        hidden_test_cases=[])


def _placeholder(question):
    # Undeliverable: a placeholder statement is excluded by the predicate.
    Question.objects.filter(pk=question.pk).update(
        trust_state=Question.TRUST_UNVERIFIED, verified_language=None,
        content=f"{Question.PLACEHOLDER_MARKER} pending content")


@pytest.mark.django_db
@pytest.mark.parametrize("demote", [_retire, _empty, _placeholder],
                         ids=["retired", "emptied", "placeholder"])
@pytest.mark.parametrize("commit", [True, False])
def test_a_question_no_longer_servable_is_refused_before_execution(
        user, question, mastery, demote, commit):
    session = offered_session(user, question)
    demote(question)
    before = learner_state(user)
    runner = CountingRunner()

    with pytest.raises(toolkit.ToolError, match="cannot be graded") as raised:
        toolkit.grade_submission(session, question_id=question.pk,
                                 language="python", source=SOLUTION,
                                 commit=commit, runner=runner)

    assert runner.calls == 0, "graded a question the predicate excludes"
    assert not CodeSubmission.objects.filter(user=user).exists()
    assert learner_state(user) == before
    # Names nothing hidden: no test data, no wrapper, no status internals.
    message = str(raised.value)
    assert "expected_output" not in message and "stdin" not in message


@pytest.mark.django_db
def test_the_refusal_goes_through_the_canonical_predicate(
        user, question, mastery, monkeypatch):
    """Not a restated filter: the tool must ask coding_views' predicate."""
    import groups.coding_views as coding_views

    session = offered_session(user, question)
    asked = []

    def nothing_is_servable(problem_id):
        asked.append(problem_id)
        return None

    monkeypatch.setattr(coding_views, "_servable_question",
                        nothing_is_servable)

    with pytest.raises(toolkit.ToolError, match="cannot be graded"):
        toolkit.grade_submission(session, question_id=question.pk,
                                 language="python", source=SOLUTION,
                                 commit=True, runner=CountingRunner())
    assert asked == [question.pk]
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
def test_an_offered_question_that_no_longer_exists_keeps_its_error(
        user, question):
    session = offered_session(user, question)
    session.offered_question_ids.add(987654) \
        if isinstance(session.offered_question_ids, set) else None
    if 987654 not in session.offered_question_ids:
        pytest.skip("the offered set is not a mutable set")
    with pytest.raises(toolkit.ToolError, match="no such question"):
        toolkit.grade_submission(session, question_id=987654,
                                 language="python", source=SOLUTION,
                                 commit=True, runner=CountingRunner())


@pytest.mark.django_db
def test_an_unoffered_question_keeps_its_existing_refusal(user, question):
    session = toolkit.Session(user=user)
    with pytest.raises(toolkit.ToolError):
        toolkit.grade_submission(session, question_id=question.pk,
                                 language="python", source=SOLUTION,
                                 commit=True, runner=CountingRunner())
    assert not CodeSubmission.objects.exists()
