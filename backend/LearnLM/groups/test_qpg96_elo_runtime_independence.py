"""
QP-G96 GR-190: the production Elo update depends on correctness only.

Before QP-G96, `EloEngine.calculate_new_rating` multiplied a correct answer's
gain by the FIRST case's Judge0 execution time (x1.5 under 60 ms, x0.5 over
250 ms) and memory (x1.2 under 30000 KB, x0.8 over 55000 KB), and
`ProgressionService.apply_submission` passed those numbers in. That put a
runtime / language / provider-queue-load term into the learner's rating, which
contradicts `kt_features`' own ruling that `execution_time_ms` is UNSAFE as a
learner signal. Owner instruction (QP-G96): separate production Elo from
Judge0 runtime and memory measurements.

What must hold now:

* Two otherwise identical submissions that differ only in execution time and
  memory produce the same Elo delta, at the engine AND through the service.
* The Elo delta still depends on correctness and on the expected-score term
  (rating vs difficulty) -- positive controls, so the assertions above cannot
  pass vacuously.
* Execution time and memory are still STORED on the submission as provenance.
* The keyword arguments stay accepted (backward-compatible signature), and
  the service no longer passes them.
"""
import ast
import inspect
import itertools

import pytest
from django.contrib.auth import get_user_model

from groups import kt_features, services
from groups.engines.elo_engine import EloEngine
from groups.models import CodingPortal, Question, Topic, UserCodingProfile
from groups.services import GradeResult, ProgressionService

User = get_user_model()

# Every band the old multipliers distinguished, plus "not measured".
TIMES_MS = [None, 0, 5, 59, 60, 150, 250, 251, 2000]
MEMORY_KB = [None, 0, 1000, 29999, 30000, 45000, 55000, 55001, 250000]


# ─────────────────────────────────────────────────────────────
# Engine level
# ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("is_correct", [True, False])
@pytest.mark.parametrize("rating,difficulty",
                         [(1200.0, 1200.0), (1000.0, 1600.0), (1600.0, 1000.0),
                          (800.0, 2400.0)])
def test_engine_delta_is_identical_for_every_runtime_and_memory(
        is_correct, rating, difficulty):
    baseline = EloEngine.calculate_new_rating(rating, difficulty, is_correct)
    for time_ms, memory_kb in itertools.product(TIMES_MS, MEMORY_KB):
        result = EloEngine.calculate_new_rating(
            rating, difficulty, is_correct,
            execution_time_ms=time_ms, memory_used_kb=memory_kb)
        assert result == baseline, (
            f"time={time_ms} memory={memory_kb} changed the Elo update: "
            f"{result} != {baseline}")


def test_engine_fast_and_slow_correct_answers_earn_the_same_gain():
    """The exact pair the old code separated by a factor of 4.5."""
    fast_small = EloEngine.calculate_new_rating(
        1200.0, 1200.0, True, execution_time_ms=10, memory_used_kb=1000)
    slow_large = EloEngine.calculate_new_rating(
        1200.0, 1200.0, True, execution_time_ms=900, memory_used_kb=90000)
    assert fast_small["rating_change"] == slow_large["rating_change"]
    assert fast_small["new_rating"] == slow_large["new_rating"]
    # K=32, expected score 0.5 at equal rating and difficulty -> +16.
    assert fast_small["rating_change"] == 16.0


def test_engine_insight_does_not_interpret_runtime():
    """The learner-facing text must not call a solution fast, slow, O(n^2)
    or memory-heavy on the strength of one Judge0 timing."""
    texts = {
        EloEngine.calculate_new_rating(
            1200.0, 1200.0, True, execution_time_ms=t, memory_used_kb=m)["insight"]
        for t, m in itertools.product(TIMES_MS, MEMORY_KB)
    }
    assert len(texts) == 1
    (text,) = texts
    for word in ("fast", "slow", "memory", "complexity", "O(n", "brute"):
        assert word.lower() not in text.lower(), text


def test_engine_delta_still_depends_on_correctness_and_expected_score():
    """Positive controls: the remaining terms still move the rating."""
    right = EloEngine.calculate_new_rating(1200.0, 1200.0, True)
    wrong = EloEngine.calculate_new_rating(1200.0, 1200.0, False)
    assert right["rating_change"] > 0 > wrong["rating_change"]

    easy = EloEngine.calculate_new_rating(1200.0, 900.0, True)
    hard = EloEngine.calculate_new_rating(1200.0, 1500.0, True)
    assert 0 < easy["rating_change"] < hard["rating_change"]


def test_engine_gain_clamp_is_unchanged():
    """[0, 50] clamp on gains is kept; with K=32 a gain can never exceed 32
    now that no multiplier can push it above K."""
    for difficulty in (400.0, 1200.0, 4000.0):
        change = EloEngine.calculate_new_rating(1200.0, difficulty, True)[
            "rating_change"]
        assert 0.0 <= change <= EloEngine.K_FACTOR


def test_engine_signature_stays_backward_compatible():
    params = inspect.signature(EloEngine.calculate_new_rating).parameters
    assert list(params)[:3] == ["user_rating", "question_difficulty",
                                "is_correct"]
    assert params["execution_time_ms"].default is None
    assert params["memory_used_kb"].default is None


def test_kt_features_still_rules_execution_time_unsafe():
    """The ruling the production Elo now agrees with."""
    by_name = {f.name: f for f in kt_features.FEATURES}
    assert "UNSAFE" in by_name["execution_time_ms"].verdict


def test_service_does_not_pass_runtime_to_elo():
    """Static guard on the one production call site that used to pass them."""
    tree = ast.parse(inspect.getsource(services))
    calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "calculate_new_rating"
    ]
    assert calls, "the Elo call site moved; update this guard"
    for call in calls:
        names = {kw.arg for kw in call.keywords}
        assert not names & {"execution_time_ms", "memory_used_kb"}, names
        assert len(call.args) + len(call.keywords) == 3


# ─────────────────────────────────────────────────────────────
# Service level
# ─────────────────────────────────────────────────────────────

@pytest.fixture
def verified_question(db):
    portal = CodingPortal.objects.create(name="G96 Elo Portal")
    topic, _ = Topic.objects.get_or_create(
        name="G96EloTopic", defaults={"structure_type": "flat",
                                      "portal": portal})
    return Question.objects.create(
        title="G96 Elo", content="c", topic=topic, base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        boilerplate_code={"python": "class Solution: pass"},
        hidden_wrapper_code={}, status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")


def learner(name):
    user = User.objects.create_user(username=name, password="G96#elo-pw",
                                    email=f"{name}@example.test")
    UserCodingProfile.objects.create(user=user, elo_rating=1200.0)
    return user


def graded(passed, time_s, memory_kb):
    return GradeResult(
        stored_code="print(1)",
        final_status="accepted" if passed else "wrong_answer",
        passed=1 if passed else 0, total=1,
        results=[{"time": time_s, "memory": memory_kb,
                  "status": "Accepted" if passed else "Wrong Answer"}])


@pytest.mark.django_db
@pytest.mark.parametrize("passed", [True, False])
def test_service_identical_submissions_differing_only_in_runtime(
        verified_question, passed):
    fast_user = learner(f"g96-fast-{passed}")
    slow_user = learner(f"g96-slow-{passed}")

    fast_sub, fast_elo, fast_profile = ProgressionService.apply_submission(
        fast_user, verified_question, "python", 1200.0,
        graded(passed, "0.005", 1000))
    slow_sub, slow_elo, slow_profile = ProgressionService.apply_submission(
        slow_user, verified_question, "python", 1200.0,
        graded(passed, "2.000", 250000))

    assert fast_sub.adaptive_eligible is True and slow_sub.adaptive_eligible
    assert fast_elo["rating_change"] == slow_elo["rating_change"]
    assert fast_elo["insight"] == slow_elo["insight"]
    assert fast_profile.elo_rating == slow_profile.elo_rating
    assert fast_elo["rating_change"] == (16.0 if passed else -16.0)

    # Provenance is still recorded -- it is just not learner evidence.
    assert (fast_sub.execution_time_ms, fast_sub.memory_used_kb) == (5, 1000)
    assert (slow_sub.execution_time_ms, slow_sub.memory_used_kb) == (
        2000, 250000)
