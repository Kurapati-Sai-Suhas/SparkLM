"""
A provider failure never becomes a learner result (D-core Phase 0, bug 1).

Every non-attributable outcome — a missing status, In Queue, Processing,
Internal Error, Exec Format Error, an unknown status id, a bare token, no
usable response — must, on every path that executes code:

  * create no negative learner result (no CodeSubmission, no verdict);
  * leave adaptive state untouched (rating, counters, mastery, memory, the
    recommendation flywheel, the coach);
  * never count as evidence (Oracle, mutation gate, example check);
  * be observable (an ExecutionFailure row);
  * say whether a retry can help.

The runner is stubbed at the module boundary; nothing here calls Judge0.
"""

import types

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups import execution_status as es
from groups.models import (
    AgenticCoachLog, CodeSubmission, CodingPortal, ExecutionFailure,
    Question, RecommendationLog, Topic, UserCodingProfile, UserTopicMastery,
)
from groups.services import (
    ExecutionContractError, GradingService, GradingUnavailable,
)

User = get_user_model()

SOLUTION = "class Solution:\n    def solve(self, x):\n        return x\n"

#: Every shape of provider failure. The first five are the statuses the old
#: reduction turned into `wrong_answer`.
PROVIDER_FAILURES = {
    "in_queue": {"status_id": 1, "status": "In Queue", "stdout": None},
    "processing": {"status_id": 2, "status": "Processing", "stdout": None},
    "internal_error": {"status_id": 13, "status": "Internal Error",
                       "stdout": ""},
    "exec_format_error": {"status_id": 14, "status": "Exec Format Error",
                          "stdout": ""},
    "missing_status": {"stdout": "1"},
    "bare_token": {"token": "d85cd024-1548-4165-96c7-7bc88673f194"},
    "unknown_status": {"status_id": 99, "status": "?", "stdout": "1"},
    "transport_error": {"error": "Judge0 provider_unavailable: timed out",
                        "judge0_category": "provider_unavailable"},
}


def fixed(verdict):
    def runner(source_code, language, stdin=""):
        return dict(verdict)
    return runner


def sequence(*verdicts):
    """A runner returning each verdict in turn (one per test case)."""
    queue = list(verdicts)

    def runner(source_code, language, stdin=""):
        return dict(queue.pop(0))
    return runner


ACCEPTED = {"status_id": 3, "status": "Accepted", "stdout": "1",
            "time": "0.01", "memory": 1000}


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def user(db):
    u = User.objects.create_user(username="pf", password="pw",
                                 email="pf@example.com")
    UserCodingProfile.objects.create(user=u, elo_rating=1200)
    return u


@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name="PF Portal")
    topic, _ = Topic.objects.get_or_create(
        name="PFTopic", defaults={"structure_type": "flat", "portal": portal})
    # Adaptive-eligible on purpose: the strongest case, where a fabricated
    # verdict would have moved the learner's rating.
    return Question.objects.create(
        id=8801, title="Echo", content="Return the input.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"},
                           {"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={},
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")


def submit(client, question):
    return client.post(reverse("code-submit"), {
        "problem_id": question.id, "code": SOLUTION, "language": "python",
    }, format="json")


def learner_snapshot(user):
    profile = UserCodingProfile.objects.get(user=user)
    return {
        "elo": profile.elo_rating,
        "total": profile.total_submissions,
        "successful": profile.successful_submissions,
        "submissions": CodeSubmission.objects.filter(user=user).count(),
        "mastery": UserTopicMastery.objects.filter(user=user).count(),
        "coach": AgenticCoachLog.objects.filter(user=user).count(),
        "open_flywheel": RecommendationLog.objects.filter(
            user=user, actual_result_correct__isnull=True).count(),
    }


# ═════════════════════════════════════════════════════════════
# Submit
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("name", sorted(PROVIDER_FAILURES))
def test_a_provider_failure_on_submit_is_a_503_and_changes_nothing(
        api_client, user, question, monkeypatch, name):
    RecommendationLog.objects.create(
        user=user, problem_id=str(question.id),
        recommended_topic=question.topic)
    before = learner_snapshot(user)
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        fixed(PROVIDER_FAILURES[name]))
    api_client.force_authenticate(user=user)

    response = submit(api_client, question)

    assert response.status_code == 503, response.data
    assert response.data["outcome"] in es.NON_ATTRIBUTABLE
    assert isinstance(response.data["retryable"], bool)
    assert "status" not in response.data      # no verdict of any kind
    assert learner_snapshot(user) == before


@pytest.mark.django_db
@pytest.mark.parametrize("name", sorted(PROVIDER_FAILURES))
def test_a_provider_failure_on_submit_is_recorded(
        api_client, user, question, monkeypatch, name):
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        fixed(PROVIDER_FAILURES[name]))
    api_client.force_authenticate(user=user)

    submit(api_client, question)

    failure = ExecutionFailure.objects.get()
    assert failure.context == ExecutionFailure.CONTEXT_SUBMIT
    assert failure.question_id == question.id
    assert failure.language == "python"
    assert failure.outcome in es.NON_ATTRIBUTABLE
    assert failure.case_index == 1
    assert failure.user == user


@pytest.mark.django_db
def test_the_old_wrong_answer_statuses_map_to_named_outcomes(
        api_client, user, question, monkeypatch):
    api_client.force_authenticate(user=user)
    expected = {"internal_error": es.SYSTEM_ERROR,
                "exec_format_error": es.EXEC_FORMAT_ERROR,
                "in_queue": es.QUEUED, "processing": es.PROCESSING,
                "missing_status": es.INVALID_PROVIDER_RESPONSE,
                "bare_token": es.INVALID_PROVIDER_RESPONSE,
                "unknown_status": es.UNKNOWN_PROVIDER_STATUS,
                "transport_error": es.PROVIDER_UNAVAILABLE}
    for name, outcome in expected.items():
        monkeypatch.setattr(coding_views, "_run_on_judge0",
                            fixed(PROVIDER_FAILURES[name]))
        assert submit(api_client, question).data["outcome"] == outcome, name


@pytest.mark.django_db
def test_a_failure_on_a_later_case_still_yields_no_verdict(
        api_client, user, question, monkeypatch):
    """Case 1 passed, case 2 hit Internal Error: no partial grade."""
    before = learner_snapshot(user)
    monkeypatch.setattr(coding_views, "_run_on_judge0", sequence(
        ACCEPTED, PROVIDER_FAILURES["internal_error"]))
    api_client.force_authenticate(user=user)

    response = submit(api_client, question)

    assert response.status_code == 503
    assert learner_snapshot(user) == before
    assert ExecutionFailure.objects.get().case_index == 2


@pytest.mark.django_db
@pytest.mark.parametrize("status_id,stored", [
    (3, "accepted"), (5, "time_limit"), (6, "compile_error"),
    (11, "runtime_error"),
])
def test_attributable_outcomes_are_still_verdicts(
        api_client, user, question, monkeypatch, status_id, stored):
    monkeypatch.setattr(coding_views, "_run_on_judge0", fixed(
        {"status_id": status_id, "status": "x", "stdout": "1"}))
    api_client.force_authenticate(user=user)

    response = submit(api_client, question)

    assert response.status_code == 200
    assert response.data["status"] == stored
    assert CodeSubmission.objects.get(user=user).status == stored
    assert not ExecutionFailure.objects.exists()


@pytest.mark.django_db
def test_failure_recording_never_turns_a_503_into_a_500(
        api_client, user, question, monkeypatch):
    def broken_create(*args, **kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(ExecutionFailure.objects, "create", broken_create)
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        fixed(PROVIDER_FAILURES["internal_error"]))
    api_client.force_authenticate(user=user)

    assert submit(api_client, question).status_code == 503


# ═════════════════════════════════════════════════════════════
# Grading service
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_grader_raises_with_the_classified_outcome(question):
    grader = GradingService(runner=fixed(PROVIDER_FAILURES["exec_format_error"]))

    with pytest.raises(GradingUnavailable) as raised:
        grader.grade(question, "python", SOLUTION)

    assert raised.value.outcome == es.EXEC_FORMAT_ERROR
    assert raised.value.retryable is False
    assert raised.value.provider_status_id == 14
    assert raised.value.case_index == 1


@pytest.mark.django_db
def test_an_empty_suite_is_refused_not_accepted(question):
    """It used to be `passed == total == 0` -> accepted."""
    question.hidden_test_cases = []
    with pytest.raises(ExecutionContractError):
        GradingService(runner=fixed(ACCEPTED)).grade(question, "python",
                                                     SOLUTION)


@pytest.mark.django_db
def test_each_case_result_carries_its_outcome(question):
    grade = GradingService(runner=sequence(
        ACCEPTED, {"status_id": 3, "status": "Accepted", "stdout": "2"},
    )).grade(question, "python", SOLUTION)

    assert [r["outcome"] for r in grade.results] == [es.ACCEPTED,
                                                    es.WRONG_ANSWER]
    assert grade.final_status == "wrong_answer"


# ═════════════════════════════════════════════════════════════
# Run
# ═════════════════════════════════════════════════════════════

def run(client, problem_id=None):
    body = {"code": SOLUTION, "language": "python", "stdin": "1"}
    if problem_id is not None:
        body["problem_id"] = problem_id
    return client.post(reverse("code-run"), body, format="json")


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["internal_error", "bare_token",
                                  "missing_status", "transport_error"])
def test_a_provider_failure_on_run_is_a_503_not_a_result(
        api_client, user, question, monkeypatch, name):
    """Run used to answer 400 for a transport failure and 200 — shown to the
    learner as their program's output — for a bare token."""
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        fixed(PROVIDER_FAILURES[name]))
    api_client.force_authenticate(user=user)

    response = run(api_client, question.id)

    assert response.status_code == 503
    assert ExecutionFailure.objects.get().context == ExecutionFailure.CONTEXT_RUN
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
def test_a_completed_run_is_still_returned(api_client, user, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", fixed(ACCEPTED))
    api_client.force_authenticate(user=user)

    response = run(api_client)

    assert response.status_code == 200
    assert response.data["stdout"] == "1"


# ═════════════════════════════════════════════════════════════
# Agent
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_provider_failure_in_the_agent_is_a_tool_error_and_persists_nothing(
        user, question):
    from groups.agent import tools as toolkit

    session = toolkit.Session(user=user)
    toolkit.get_candidate_problems(session)        # offers the question

    with pytest.raises(toolkit.ToolError, match="execution unavailable"):
        toolkit.grade_submission(
            session, question_id=question.id, language="python",
            source=SOLUTION, commit=True,
            runner=fixed(PROVIDER_FAILURES["internal_error"]))

    assert not CodeSubmission.objects.exists()
    assert ExecutionFailure.objects.get().context == \
        ExecutionFailure.CONTEXT_AGENT


@pytest.mark.django_db
def test_an_ungradable_question_in_the_agent_is_one_tool_error(user, question):
    """QP-G89, Agent E M4: an empty suite raises ExecutionContractError, which
    used to escape the orchestrator loop and end the whole agent turn."""
    from groups.agent import tools as toolkit
    from groups.models import Question

    session = toolkit.Session(user=user)
    toolkit.get_candidate_problems(session)        # offers the question
    # Demote and empty it in one write (D-core's trusted-content trigger
    # refuses a graded edit while it stays trusted).
    Question.objects.filter(pk=question.pk).update(
        trust_state=Question.TRUST_UNVERIFIED, verified_language=None,
        hidden_test_cases=[])

    with pytest.raises(toolkit.ToolError, match="cannot be graded"):
        toolkit.grade_submission(
            session, question_id=question.id, language="python",
            source=SOLUTION, commit=True, runner=fixed(ACCEPTED))
    assert not CodeSubmission.objects.exists()


# ═════════════════════════════════════════════════════════════
# Evidence paths: Oracle, mutation gate, example check
# ═════════════════════════════════════════════════════════════

def _oracle_pair():
    question = Question(id=None, title="o", content="c",
                        hidden_test_cases=[{"stdin": "1",
                                            "expected_output": "1"}],
                        hidden_wrapper_code={}, boilerplate_code={},
                        execution_contract_version="v1")
    reference = types.SimpleNamespace(
        pk=1, question_id=None, is_canonical=True, language="python",
        source_code=SOLUTION, review_state="APPROVED", is_active=True,
        has_valid_approval_provenance=True)
    return question, reference


@pytest.mark.parametrize("name", sorted(PROVIDER_FAILURES))
def test_the_oracle_calls_a_provider_failure_unavailable_not_failed(name):
    """OracleFailed BLOCKS the problem as if its reference were broken."""
    from groups.oracle import OracleService, OracleUnavailable

    question, reference = _oracle_pair()
    with pytest.raises(OracleUnavailable):
        OracleService(fixed(PROVIDER_FAILURES[name])).run(
            question, reference, "1", verify_determinism=False)


def test_the_oracle_still_fails_a_crashing_reference():
    from groups.oracle import OracleFailed, OracleService

    question, reference = _oracle_pair()
    with pytest.raises(OracleFailed):
        OracleService(fixed({"status_id": 11, "status": "NZEC",
                             "stdout": ""})).run(
            question, reference, "1", verify_determinism=False)


@pytest.mark.parametrize("name", sorted(PROVIDER_FAILURES))
def test_a_provider_failure_is_never_a_mutant_kill(name):
    """It used to count Internal Error as the suite catching the mutant."""
    from groups import hidden_test_quality as q

    plan = q.ExecutionPlan(build_executable=lambda source, language: source,
                           prepare_stdin=lambda stdin, language: stdin)
    mutant = q.Mutant("t2-x", 2, "mutant", "source")

    killed, detail = q._run_case(fixed(PROVIDER_FAILURES[name]), plan, mutant,
                                 {"stdin": "1", "expected_output": "1"})

    assert killed is None, detail          # unmeasured, not killed


def test_a_crashing_mutant_is_still_a_kill():
    from groups import hidden_test_quality as q

    plan = q.ExecutionPlan(build_executable=lambda source, language: source,
                           prepare_stdin=lambda stdin, language: stdin)
    killed, _detail = q._run_case(
        fixed({"status_id": 11, "status": "NZEC", "stdout": ""}), plan,
        q.Mutant("t2-x", 2, "mutant", "source"),
        {"stdin": "1", "expected_output": "1"})

    assert killed is False


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["internal_error", "exec_format_error",
                                  "missing_status", "unknown_status"])
def test_the_example_check_does_not_blame_the_reference(question, name):
    from groups import reseed_example_check as ec

    question.boilerplate_code = {
        "python": "class Solution:\n    def solve(self, x: int) -> int:\n"
                  "        pass\n"}
    reference = ec.ReferenceCandidate(SOLUTION, "python", origin="llm",
                                      provider="test", prompt_version="v1")

    record = ec.check_example(question, reference, [1], 1,
                              fixed(PROVIDER_FAILURES[name]))

    assert record["verdict"] == ec.EXAMPLE_UNRESOLVED
