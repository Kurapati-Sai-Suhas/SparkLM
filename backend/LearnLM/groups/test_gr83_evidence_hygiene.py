"""
GR-83 — one evidence definition for every learner-model input.

`execution_status.KNOWLEDGE_EVIDENCE_STATUSES` = {accepted, wrong_answer} is
the evidence definition: Elo, the routing-log label, mastery, SM-2/HLR, the
Glicko shadow, `recompute_mastery` and `kt_readiness` already use it. Two
pre-existing inputs did not:

  * Traffic Cop telemetry (`hybrid_router.compute_routing_telemetry`) read
    EVERY adaptive-eligible stored status, so a compile error, runtime error
    or time-limit entered the recent accuracy and the runs test as a failure.
  * The SM-2 quality look-back (`ProgressionService._apply_sm2_update`)
    counted EVERY prior non-accepted row on the question — technical
    failures, and attempts the trust gate excluded (unverified practice, or a
    language the question is not verified in) — as a failed recall.

Both now read only adaptive-eligible rows whose status is knowledge evidence.
History is built through the real `ProgressionService.apply_submission`, and
read back through the real telemetry function and SM-2 writer.
"""

import pytest
from django.contrib.auth import get_user_model

from groups.execution_status import KNOWLEDGE_EVIDENCE_STATUSES
from groups.hybrid_router import ROUTING_POLICY_VERSION, compute_routing_telemetry
from groups.models import (
    CodeSubmission, CodingPortal, Question, Topic, UserTopicMastery,
)
from groups.services import GradeResult, ProgressionService
from learning.router import outcome_stats

User = get_user_model()

TECHNICAL = ["compile_error", "runtime_error", "time_limit"]
COLD_START = (0.7, 0.0, 0)
START_HALFLIFE = 2.0


@pytest.fixture
def topic(db):
    portal = CodingPortal.objects.create(name="GR83 Portal")
    return Topic.objects.create(name="GR83Topic", structure_type="flat", portal=portal)


@pytest.fixture
def learner(db):
    return User.objects.create_user(username="gr83-learner", password="Gr83#pass!x",
                                    email="gr83@example.invalid")


def _question(topic, title, verified):
    q = Question.objects.create(
        title=title, content="c", topic=topic, base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        boilerplate_code={"python": "x"}, hidden_wrapper_code={})
    if verified:
        Question.objects.filter(pk=q.pk).update(
            status=Question.STATUS_PUBLISHED,
            trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")
        q.refresh_from_db()
    return q


@pytest.fixture
def trusted(topic):
    """Adaptive-eligible for Python submissions only."""
    return _question(topic, "GR83 trusted", verified=True)


@pytest.fixture
def unverified(topic):
    """Servable practice: never adaptive-eligible."""
    return _question(topic, "GR83 unverified", verified=False)


def submit(learner, question, status, language="python"):
    passed = 3 if status == "accepted" else 1
    return ProgressionService.apply_submission(
        user=learner, question=question, language=language,
        difficulty=question.base_difficulty,
        grade=GradeResult(stored_code="pass", final_status=status,
                          passed=passed, total=3))


def halflife(learner, topic):
    return UserTopicMastery.objects.get(user=learner, topic=topic).hlr_halflife


@pytest.fixture
def mastery(learner, topic):
    return UserTopicMastery.objects.create(user=learner, topic=topic,
                                           hlr_halflife=START_HALFLIFE)


def test_the_evidence_definition_is_the_shared_one():
    assert KNOWLEDGE_EVIDENCE_STATUSES == frozenset({"accepted", "wrong_answer"})


def test_the_routing_policy_version_records_the_change():
    # The hybrid_router rule: bump whenever the inputs to routing change for a
    # fixed learner state. Excluding technical failures from the window does.
    assert ROUTING_POLICY_VERSION == "v3-evidence-telemetry"


# ═════════════════════════════════════════════════════════════
# 1. Traffic Cop telemetry
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_an_accepted_outcome_enters_routing_telemetry(learner, trusted):
    submit(learner, trusted, "accepted")
    assert compute_routing_telemetry(learner) == (1.0, 0.0, 1)


@pytest.mark.django_db
def test_a_wrong_answer_enters_routing_telemetry(learner, trusted):
    submit(learner, trusted, "wrong_answer")
    assert compute_routing_telemetry(learner) == (0.0, 0.0, 1)


@pytest.mark.django_db
@pytest.mark.parametrize("status", TECHNICAL)
def test_a_technical_failure_does_not_enter_routing_telemetry(learner, trusted, status):
    submit(learner, trusted, "accepted")
    submit(learner, trusted, status)
    submit(learner, trusted, "accepted")
    avg_acc, _runs_z, n = compute_routing_telemetry(learner)
    assert n == 2, f"{status} must not occupy a telemetry slot"
    assert avg_acc == 1.0, f"{status} must not count as a failed attempt"


@pytest.mark.django_db
@pytest.mark.parametrize("status", TECHNICAL)
def test_only_technical_failures_is_still_a_cold_start(learner, trusted, status):
    for _ in range(5):
        submit(learner, trusted, status)
    assert compute_routing_telemetry(learner) == COLD_START


@pytest.mark.django_db
def test_unverified_submissions_do_not_enter_the_trusted_routing_history(
        learner, trusted, unverified):
    for _ in range(4):
        submit(learner, unverified, "wrong_answer")                       # practice
        submit(learner, trusted, "wrong_answer", language="javascript")   # wrong language
    assert not CodeSubmission.objects.filter(user=learner, adaptive_eligible=True).exists()
    assert compute_routing_telemetry(learner) == COLD_START


@pytest.mark.django_db
def test_technical_failures_do_not_displace_evidence_from_the_window(learner, trusted):
    pattern = ["accepted", "wrong_answer"] * 10            # 20 evidence rows
    for status in pattern:
        submit(learner, trusted, status)
    for _ in range(6):                                      # newest rows: technical
        submit(learner, trusted, "compile_error")
    avg_acc, runs_z, n = compute_routing_telemetry(learner)
    assert n == 20
    expected = outcome_stats([1.0 if s == "accepted" else 0.0 for s in pattern])
    assert (avg_acc, runs_z) == pytest.approx(expected[:2])


@pytest.mark.django_db
def test_valid_mixed_evidence_still_drives_routing(learner, trusted):
    sequence = ["accepted", "wrong_answer", "compile_error", "accepted",
                "runtime_error", "wrong_answer", "time_limit", "accepted"]
    for status in sequence:
        submit(learner, trusted, status)
    evidence = [1.0 if s == "accepted" else 0.0
                for s in sequence if s in KNOWLEDGE_EVIDENCE_STATUSES]
    assert compute_routing_telemetry(learner) == pytest.approx(outcome_stats(evidence))


@pytest.mark.django_db
def test_empty_history_is_a_cold_start(learner):
    assert compute_routing_telemetry(learner) == COLD_START


@pytest.mark.django_db
def test_short_history_gives_a_neutral_runs_statistic(learner, trusted):
    for status in ["accepted", "wrong_answer", "accepted"]:     # < MIN_RUNS_TEST_N
        submit(learner, trusted, status)
    avg_acc, runs_z, n = compute_routing_telemetry(learner)
    assert (n, runs_z) == (3, 0.0)
    assert avg_acc == pytest.approx(2 / 3)


# ═════════════════════════════════════════════════════════════
# 2. SM-2 quality look-back
# ═════════════════════════════════════════════════════════════
#
# On acceptance: quality 5 (0 recent fails) or 4 (1) multiplies the
# half-life by 2.5; quality 3 (>= 2 recent fails) multiplies it by 1.2.

@pytest.mark.django_db
@pytest.mark.parametrize("status", TECHNICAL)
def test_technical_failures_do_not_reduce_sm2_quality(learner, topic, trusted,
                                                      mastery, status):
    submit(learner, trusted, status)
    submit(learner, trusted, status)
    assert halflife(learner, topic) == START_HALFLIFE, "non-evidence moves nothing"
    submit(learner, trusted, "accepted")
    assert halflife(learner, topic) == pytest.approx(START_HALFLIFE * 2.5), (
        f"two prior {status} rows must not read as two failed recalls")


@pytest.mark.django_db
def test_unverified_attempts_do_not_reduce_sm2_quality(learner, topic, trusted, mastery):
    # Same question, but in a language it is not verified in: ineligible.
    submit(learner, trusted, "wrong_answer", language="javascript")
    submit(learner, trusted, "wrong_answer", language="javascript")
    assert not CodeSubmission.objects.filter(
        user=learner, question=trusted, adaptive_eligible=True).exists()
    submit(learner, trusted, "accepted")
    assert halflife(learner, topic) == pytest.approx(START_HALFLIFE * 2.5)


@pytest.mark.django_db
def test_two_eligible_wrong_answers_still_lower_sm2_quality(learner, topic, trusted, mastery):
    submit(learner, trusted, "wrong_answer")      # failure itself: quality 0
    submit(learner, trusted, "wrong_answer")
    after_failures = halflife(learner, topic)
    assert after_failures == pytest.approx(1.0), "0.3x twice, floored at 1.0"
    submit(learner, trusted, "accepted")
    assert halflife(learner, topic) == pytest.approx(after_failures * 1.2)


@pytest.mark.django_db
def test_one_eligible_wrong_answer_still_multiplies_the_halflife_by_2_5(
        learner, topic, trusted, mastery):
    submit(learner, trusted, "wrong_answer")
    before = halflife(learner, topic)
    submit(learner, trusted, "accepted")
    assert halflife(learner, topic) == pytest.approx(before * 2.5)


@pytest.mark.django_db
def test_evidence_is_counted_back_to_the_last_acceptance_only(learner, topic, trusted,
                                                             mastery):
    # wrong, wrong, ACCEPTED, compile_error, runtime_error -> accepted:
    # the look-back stops at the previous acceptance and skips the
    # technical rows, so this is a clean (quality 5) recall.
    for status in ["wrong_answer", "wrong_answer", "accepted",
                   "compile_error", "runtime_error"]:
        submit(learner, trusted, status)
    before = halflife(learner, topic)
    submit(learner, trusted, "accepted")
    assert halflife(learner, topic) == pytest.approx(before * 2.5)


@pytest.mark.django_db
def test_first_ever_acceptance_multiplies_the_halflife_by_2_5(
        learner, topic, trusted, mastery):
    submit(learner, trusted, "accepted")
    assert halflife(learner, topic) == pytest.approx(START_HALFLIFE * 2.5)


@pytest.mark.django_db
def test_mixed_noise_with_two_real_failures_still_reads_as_quality_three(
        learner, topic, trusted, mastery):
    # Real failures interleaved with technical and ineligible noise: only
    # the two eligible wrong answers count.
    submit(learner, trusted, "wrong_answer")
    submit(learner, trusted, "compile_error")
    submit(learner, trusted, "wrong_answer", language="javascript")
    submit(learner, trusted, "wrong_answer")
    submit(learner, trusted, "time_limit")
    before = halflife(learner, topic)
    submit(learner, trusted, "accepted")
    assert halflife(learner, topic) == pytest.approx(before * 1.2)
