"""
QP-G96 GR-192: a canonical submission never teaches the learner model.

S10 (QP-G91) forces `adaptive_eligible=False` for every submission graded
through a canonical version (`ProgressionService.apply_submission(...,
canonical=<Serving>)`), because derived eligibility for canonical items is
not yet decided (owner decision OD-E8). Existing tests prove the flag is
False on the view and agent paths; this file proves the CONSEQUENCE on every
learner-model writer and reader, on a question that is otherwise fully
eligible (ORACLE_VERIFIED in the submitted language), so the S10 override is
the only thing that differs from the positive control.

Paths covered (each with a positive control that uses `canonical=None`):

* Elo (profile.elo_rating, the response's rating_change)
* SM-2 / HLR half-life, topic accuracy, reviews, last_practiced
* SM-2 recall-quality look-back (prior wrong answers)
* RecommendationLog outcome closure (router training labels)
* routing telemetry (Traffic Cop features)
* the XAI feature tensor (TensorBuilder)
* the Glicko-2 shadow (LearnerTopicSkill)
* `recompute_mastery` (the second writer of topic accuracy)

IRT: submissions never write `irt_latent_*` (only onboarding does), so there
is no submission path to test. The design is NOT changed here.
"""
from datetime import timedelta
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.utils import timezone

from groups.engines.tensor_builder import TensorBuilder
from groups.hybrid_router import compute_routing_telemetry
from groups.models import (
    CodeSubmission, CodingPortal, LearnerTopicSkill, Question,
    RecommendationLog, Topic, UserCodingProfile, UserTopicMastery,
)
from groups.services import GradeResult, ProgressionService

User = get_user_model()


class StubServing:
    """Stands in for `canonical_serving.Serving`: apply_submission only reads
    `.provenance(language)`. Returning no fields keeps the row shape legacy,
    so the ONLY difference from the control is `canonical is not None`."""

    def provenance(self, language):
        return {}


CANONICAL = StubServing()


@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name="G96 Canonical Portal")
    topic, _ = Topic.objects.get_or_create(
        name="G96CanonicalTopic",
        defaults={"structure_type": "flat", "portal": portal})
    return Question.objects.create(
        title="G96 canonical", content="c", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        boilerplate_code={"python": "class Solution: pass"},
        hidden_wrapper_code={}, status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")


def make_learner(name):
    user = User.objects.create_user(username=name, password="G96#canon-pw",
                                    email=f"{name}@example.test")
    UserCodingProfile.objects.create(user=user, elo_rating=1200.0)
    return user


def grade(passed=True):
    return GradeResult(
        stored_code="print(1)",
        final_status="accepted" if passed else "wrong_answer",
        passed=1 if passed else 0, total=1,
        results=[{"time": "0.600", "memory": 70000,
                  "status": "Accepted" if passed else "Wrong Answer"}])


def submit(user, question, passed=True, canonical=None):
    return ProgressionService.apply_submission(
        user, question, "python", question.base_difficulty, grade(passed),
        canonical=canonical)


def open_log(user, question):
    return RecommendationLog.objects.create(
        user=user, recommended_topic=question.topic, engine_used="flat",
        problem_id=str(question.id))


@pytest.mark.django_db
@pytest.mark.parametrize("passed", [True, False])
def test_canonical_submission_is_ineligible_and_moves_no_estimator(
        question, passed):
    user = make_learner(f"g96-canon-{passed}")
    log = open_log(user, question)
    old_practiced = timezone.now() - timedelta(days=30)
    UserTopicMastery.objects.create(
        user=user, topic=question.topic, accuracy=0.5, reviews=2,
        hlr_halflife=4.0, last_practiced=old_practiced)

    submission, elo, profile = submit(user, question, passed, CANONICAL)

    assert submission.adaptive_eligible is False
    # Elo
    assert elo["rating_change"] == 0.0
    assert profile.elo_rating == 1200.0
    assert UserCodingProfile.objects.get(user=user).elo_rating == 1200.0
    # SM-2 / HLR / topic accuracy / schedule
    mastery = UserTopicMastery.objects.get(user=user, topic=question.topic)
    assert (mastery.accuracy, mastery.reviews, mastery.hlr_halflife) == (
        0.5, 2, 4.0)
    assert mastery.last_practiced == old_practiced
    # Router training label stays open
    log.refresh_from_db()
    assert log.actual_result_correct is None
    # Routing telemetry and the XAI tensor do not see it
    assert compute_routing_telemetry(user)[2] == 0
    assert TensorBuilder.build_user_feature_tensor(
        user, question.topic.name)[:2] == [0.5, 0.5]
    # Glicko shadow untouched
    assert not LearnerTopicSkill.objects.filter(user=user).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("passed", [True, False])
def test_positive_control_the_same_legacy_submission_moves_every_estimator(
        question, passed):
    """Without this, the test above could pass because the fixture is inert."""
    user = make_learner(f"g96-legacy-{passed}")
    log = open_log(user, question)
    old_practiced = timezone.now() - timedelta(days=30)
    UserTopicMastery.objects.create(
        user=user, topic=question.topic, accuracy=0.5, reviews=2,
        hlr_halflife=4.0, last_practiced=old_practiced)

    submission, elo, profile = submit(user, question, passed, None)

    assert submission.adaptive_eligible is True
    assert elo["rating_change"] != 0.0
    assert profile.elo_rating != 1200.0
    mastery = UserTopicMastery.objects.get(user=user, topic=question.topic)
    assert mastery.reviews == 3
    assert mastery.hlr_halflife != 4.0
    assert mastery.last_practiced > old_practiced
    log.refresh_from_db()
    assert log.actual_result_correct is passed
    assert compute_routing_telemetry(user)[2] == 1
    if passed:
        # 600 ms / 70000 KB is past the worst band: the feature collapses to 0.0.
        assert TensorBuilder.build_user_feature_tensor(
            user, question.topic.name)[:2] == [0.0, 0.0]
    assert LearnerTopicSkill.objects.filter(user=user).exists()


@pytest.mark.django_db
def test_canonical_wrong_answers_do_not_lower_a_later_recall_quality(question):
    """The SM-2 look-back counts eligible evidence only: two canonical wrong
    answers before an eligible solve must leave the half-life exactly where
    a clean first solve puts it."""
    clean = make_learner("g96-clean")
    noisy = make_learner("g96-noisy")
    for _ in range(2):
        submit(noisy, question, passed=False, canonical=CANONICAL)

    submit(clean, question, passed=True)
    submit(noisy, question, passed=True)

    clean_m = UserTopicMastery.objects.get(user=clean, topic=question.topic)
    noisy_m = UserTopicMastery.objects.get(user=noisy, topic=question.topic)
    assert noisy_m.hlr_halflife == clean_m.hlr_halflife
    assert (noisy_m.reviews, noisy_m.accuracy) == (1, 1.0)
    assert UserCodingProfile.objects.get(user=noisy).elo_rating == \
        UserCodingProfile.objects.get(user=clean).elo_rating


@pytest.mark.django_db
def test_recompute_mastery_ignores_canonical_submissions(question):
    """The second writer of topic accuracy agrees with the first."""
    user = make_learner("g96-recompute")
    for _ in range(3):
        submit(user, question, passed=False, canonical=CANONICAL)
    submit(user, question, passed=True)  # one eligible solve
    assert CodeSubmission.objects.filter(
        user=user, adaptive_eligible=False).count() == 3

    UserTopicMastery.objects.filter(user=user).update(accuracy=0.0, reviews=9)
    call_command("recompute_mastery", "--username", user.username,
                 stdout=StringIO())

    mastery = UserTopicMastery.objects.get(user=user, topic=question.topic)
    assert (mastery.accuracy, mastery.reviews) == (1.0, 1)
