"""
QP-G90 (Agent B) — GR-119: train/serve parity for the routing classifier.

Serving (`hybrid_router.compute_routing_telemetry`) reads knowledge evidence
only: adaptive-eligible rows whose status is in
`execution_status.KNOWLEDGE_EVIDENCE_STATUSES` (accepted / wrong_answer).
Training (`retrain_ai.build_outcome_dataset`) must compute the SAME features
for the same history, as of the recommendation: a compile, runtime, time or
memory-limit verdict is not a knowledge failure and occupies no window slot.

Nothing stored is rewritten: the builder is read-only.
"""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from groups.hybrid_router import compute_routing_telemetry
from groups.management.commands.retrain_ai import (
    COLD_START_ACC, COLD_START_RUNS_Z, OUTCOME_WINDOW, build_outcome_dataset,
)
from groups.models import (
    CodeSubmission, CodingPortal, Question, RecommendationLog, Topic,
    UserCodingProfile,
)
from groups.services import GradeResult, ProgressionService

User = get_user_model()


@pytest.fixture
def topic(db):
    portal = CodingPortal.objects.create(name="G90 Parity Portal")
    return Topic.objects.create(name="G90ParityTopic", structure_type="flat",
                                portal=portal)


@pytest.fixture
def trusted(topic):
    q = Question.objects.create(
        title="G90 parity", content="c", topic=topic, base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        boilerplate_code={"python": "x"}, hidden_wrapper_code={})
    Question.objects.filter(pk=q.pk).update(
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")
    q.refresh_from_db()
    return q


@pytest.fixture
def learner(db):
    user = User.objects.create_user(username="g90-parity",
                                    password="G90#pass!x",
                                    email="g90-parity@example.invalid")
    UserCodingProfile.objects.get_or_create(user=user,
                                            defaults={"elo_rating": 1200})
    return user


def submit(learner, question, status):
    passed = 3 if status == "accepted" else 1
    return ProgressionService.apply_submission(
        user=learner, question=question, language="python",
        difficulty=question.base_difficulty,
        grade=GradeResult(stored_code="pass", final_status=status,
                          passed=passed, total=3))


def training_row(learner, topic):
    """The training features for a recommendation made AFTER the history."""
    log = RecommendationLog.objects.create(
        user=learner, recommended_topic=topic, engine_used="hierarchical",
        problem_id="1", actual_result_correct=True)
    RecommendationLog.objects.filter(pk=log.pk).update(
        created_at=timezone.now() + timedelta(minutes=5))
    log.refresh_from_db()
    X, y = build_outcome_dataset([log])
    assert len(X) == 1
    return X[0]


HISTORIES = {
    "mixed": ["accepted", "compile_error", "wrong_answer", "runtime_error",
              "accepted", "time_limit", "wrong_answer", "accepted",
              "memory_limit", "accepted"],
    "technical_only": ["compile_error", "runtime_error", "time_limit"],
    "technical_then_accepted": ["compile_error"] * 4 + ["accepted"],
    # More technical failures than the window holds, interleaved with
    # evidence: the window must be filled by evidence rows only.
    "long": (["wrong_answer", "compile_error", "accepted", "runtime_error"]
             * 9),
}


@pytest.mark.django_db
@pytest.mark.parametrize("name", sorted(HISTORIES))
def test_training_features_equal_serving_features(learner, topic, trusted,
                                                  name):
    for status in HISTORIES[name]:
        submit(learner, trusted, status)
    stored_before = list(CodeSubmission.objects.filter(user=learner)
                         .order_by("pk").values_list("pk", "status",
                                                     "adaptive_eligible"))

    avg_acc, runs_z, _n = compute_routing_telemetry(learner,
                                                    window=OUTCOME_WINDOW)
    row = training_row(learner, topic)

    assert row[0] == pytest.approx(avg_acc), (name, row, avg_acc)
    assert row[1] == pytest.approx(runs_z), (name, row, runs_z)
    # Read-only: nothing stored was rewritten.
    assert list(CodeSubmission.objects.filter(user=learner).order_by("pk")
                .values_list("pk", "status", "adaptive_eligible")) == \
        stored_before


@pytest.mark.django_db
def test_a_technical_only_history_is_the_cold_start_on_both_sides(
        learner, topic, trusted):
    for status in ("compile_error", "time_limit", "runtime_error"):
        submit(learner, trusted, status)

    assert compute_routing_telemetry(learner)[:2] == (0.7, 0.0)
    row = training_row(learner, topic)
    assert (row[0], row[1]) == (COLD_START_ACC, COLD_START_RUNS_Z)


@pytest.mark.django_db
def test_the_training_rule_is_the_shared_evidence_definition(
        learner, topic, trusted, monkeypatch):
    """Widening the ONE shared definition must move training with it."""
    from groups import execution_status

    submit(learner, trusted, "compile_error")
    submit(learner, trusted, "accepted")
    assert training_row(learner, topic)[0] == pytest.approx(1.0)

    import groups.management.commands.retrain_ai as retrain_ai
    widened = frozenset({"accepted", "wrong_answer", "compile_error"})
    monkeypatch.setattr(execution_status, "KNOWLEDGE_EVIDENCE_STATUSES",
                        widened)
    monkeypatch.setattr(retrain_ai, "KNOWLEDGE_EVIDENCE_STATUSES", widened,
                        raising=False)
    assert training_row(learner, topic)[0] == pytest.approx(0.5)
