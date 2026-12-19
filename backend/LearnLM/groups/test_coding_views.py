"""
Offline tests for the coding hub submit/next endpoints.

Judge0 is mocked at the module boundary (groups.coding_views._run_on_judge0),
so this suite needs no network access and no JUDGE0_API_KEY. The previous
version of this file hit the live Judge0 API on every run and asserted a
response key ('agentic_coach') that the view never returned.
"""

import logging

import pytest
from django.urls import reverse
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model

import groups.coding_views as coding_views
from groups.models import (
    CodingPortal, Topic, Question, CodeSubmission, UserCodingProfile,
    UserTopicMastery, AgenticCoachLog,
)

User = get_user_model()


def judge0_mock(stdout="1", status_id=3, status="Accepted", error=None):
    """Build a fake _run_on_judge0 with a fixed verdict."""
    def _mock(source_code, language, stdin=""):
        if error:
            return {"error": error}
        return {
            "status": status,
            "status_id": status_id,
            "stdout": stdout,
            "stderr": "",
            "compile_output": "",
            "time": "0.05",
            "memory": 25000,
        }
    return _mock


SOLUTION_CODE = """class Solution:
    def solve(self, input_val):
        return input_val
"""


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def user(db):
    u = User.objects.create_user(username="testuser", password="password", email="test@example.com")
    UserCodingProfile.objects.create(user=u, elo_rating=1200)
    return u


@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name="Test Portal")
    topic, _ = Topic.objects.get_or_create(name="Array", defaults={"structure_type": "flat", "portal": portal})
    return Question.objects.create(
        id=999,
        title="Echo Problem",
        content="Return the input.",
        topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={},
        # Adaptive-eligible EXPLICITLY (M2 P2.7c). These tests exercise the
        # learner-model path — Elo, mastery, the farming guard — and under the
        # trust boundary that path only runs for a PUBLISHED + ORACLE_VERIFIED
        # question. The default is DRAFT + UNVERIFIED, which is the point.
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python",
    )


def reshape(question, **fields):
    """
    Change a TRUSTED fixture question's graded content the only way the
    database allows (audit F1): demote, edit, re-promote. These tests reshape
    the fixture to reach other paths; none of them is about trust.
    """
    trust = (question.trust_state, question.verified_language)
    Question.objects.filter(pk=question.pk).update(
        trust_state=Question.TRUST_UNVERIFIED, verified_language=None)
    Question.objects.filter(pk=question.pk).update(**fields)
    Question.objects.filter(pk=question.pk).update(
        trust_state=trust[0], verified_language=trust[1])
    question.refresh_from_db()
    return question


def submit(api_client, question, code=SOLUTION_CODE, language="python"):
    return api_client.post(reverse("code-submit"), {
        "problem_id": question.id,
        "code": code,
        "language": language,
    }, format="json")


# ─────────────────────────────────────────────────────────────
# Submission flow (Judge0 mocked)
# ─────────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_accepted_submission_updates_elo_and_mastery(api_client, user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="1"))
    api_client.force_authenticate(user=user)

    response = submit(api_client, question)

    assert response.status_code == 200
    assert response.data["status"] == "accepted"
    assert response.data["passed"] == 1
    assert response.data["all_passed"] is True
    assert response.data["elo_update"]["rating_change"] > 0

    mastery = UserTopicMastery.objects.get(user=user, topic=question.topic)
    assert mastery.accuracy == 1.0
    assert mastery.reviews == 1
    # record_real_submission must reset the decay checkpoint
    assert mastery.last_decay_applied_at is not None


@pytest.mark.django_db
def test_wrong_answer_reported_honestly(api_client, user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="wrong"))
    api_client.force_authenticate(user=user)

    response = submit(api_client, question)

    assert response.status_code == 200
    assert response.data["status"] == "wrong_answer"
    assert response.data["all_passed"] is False
    assert response.data["elo_update"]["rating_change"] < 0


@pytest.mark.django_db
def test_time_limit_status_is_reported(api_client, user, question, monkeypatch):
    # status_id 5 = Time Limit Exceeded. Before the status_id fix, this
    # collapsed to wrong_answer because results[] never stored status_id.
    monkeypatch.setattr(
        coding_views, "_run_on_judge0",
        judge0_mock(stdout="", status_id=5, status="Time Limit Exceeded"),
    )
    api_client.force_authenticate(user=user)

    response = submit(api_client, question)

    assert response.status_code == 200
    assert response.data["status"] == "time_limit"


@pytest.mark.django_db
def test_judge0_unavailable_returns_503(api_client, user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(error="Judge0 timed out. Try again."))
    api_client.force_authenticate(user=user)

    response = submit(api_client, question)

    assert response.status_code == 503


# ─────────────────────────────────────────────────────────────
# Execution-contract failures (M2 P2.7 follow-up)
#
# 48 production questions store a LIST where `stdin` or `expected_output` must
# be text. `GradingService.grade` used to call `.strip()` on them and raise
# AttributeError; it now raises `ExecutionContractError`. Either way the
# learner receives no verdict — the question's data is broken, not their code.
#
# These drive the REAL view, so they measure the HTTP status a learner would
# actually get rather than the exception a unit test can see.
# ─────────────────────────────────────────────────────────────

@pytest.fixture
def question_with_broken_test_data(db, question):
    """A question whose stored expected_output is a list, as 48 real ones are."""
    return reshape(question,
                   hidden_test_cases=[{"stdin": "1", "expected_output": ["1"]}])


@pytest.mark.django_db
def test_broken_test_data_is_a_409_not_a_500(
        api_client, user, question_with_broken_test_data, monkeypatch):
    """
    Same category as the `question_not_gradable` 409 twenty lines above it in
    the view: a data-integrity condition, not a server fault. The comment there
    gives the reason — reporting content problems as 500 pollutes error metrics
    and buries real faults.
    """
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="1"))
    api_client.force_authenticate(user=user)

    # raise_request_exception=False so an unhandled exception becomes the 500 a
    # learner would really see, instead of blowing up inside the test client.
    api_client.raise_request_exception = False
    response = submit(api_client, question_with_broken_test_data)

    assert response.status_code == 409
    assert response.data["detail"] == "question_not_gradable"


@pytest.mark.django_db
def test_a_broken_question_records_no_submission(
        api_client, user, question_with_broken_test_data, monkeypatch):
    """
    Refusing must not leave learner state behind. A submission row here would
    become evidence about a learner drawn from a question nobody can grade.
    """
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="1"))
    api_client.force_authenticate(user=user)
    api_client.raise_request_exception = False

    submit(api_client, question_with_broken_test_data)

    assert not CodeSubmission.objects.filter(user=user).exists()
    assert not UserTopicMastery.objects.filter(user=user).exists()


@pytest.mark.django_db
def test_judge0_outage_is_still_503_not_409(
        api_client, user, question, monkeypatch):
    """
    The boundary that matters. A Judge0 outage is a SERVER fault and must stay
    retryable — collapsing it into 409 would tell the client the question is
    broken and stop them retrying something that would work in a minute.
    """
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        judge0_mock(error="Judge0 timed out. Try again."))
    api_client.force_authenticate(user=user)

    response = submit(api_client, question)

    assert response.status_code == 503


@pytest.mark.django_db
def test_an_unexpected_error_is_still_a_500(
        api_client, user, question, monkeypatch):
    """
    The other boundary. A genuine programming fault must NOT be laundered into
    a 409 — that would hide real bugs behind a content-problem label, which is
    the exact failure mode the 409 mapping exists to prevent in reverse.
    """
    def exploding_runner(*args, **kwargs):
        raise RuntimeError("unexpected programming fault")

    monkeypatch.setattr(coding_views, "_run_on_judge0", exploding_runner)
    api_client.force_authenticate(user=user)
    api_client.raise_request_exception = False

    response = submit(api_client, question)

    assert response.status_code == 500


@pytest.mark.django_db
def test_the_409_body_leaks_no_hidden_test_detail(
        api_client, user, question_with_broken_test_data, monkeypatch):
    """
    `exc.details` names the failing case and describes the stored test data.
    It is logged, never returned — grading data never leaves the server
    (M2 P2.5), and "expected_output is a list" is a fact about the answer key.
    """
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="1"))
    api_client.force_authenticate(user=user)
    api_client.raise_request_exception = False

    response = submit(api_client, question_with_broken_test_data)

    body = str(response.data).lower()
    for leaked in ("expected_output", "stdin", "test case 1", "list, not text"):
        assert leaked not in body, f"response leaked {leaked!r}"


@pytest.mark.django_db
def test_the_409_is_logged_for_diagnosis(
        api_client, user, question_with_broken_test_data, monkeypatch, caplog):
    """
    A 409 that says nothing is worse than the 500 it replaced: the 500 at least
    produced a traceback. The question id and the failing case must reach the
    log or the defect becomes invisible to operators.
    """
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="1"))
    api_client.force_authenticate(user=user)
    api_client.raise_request_exception = False

    with caplog.at_level(logging.ERROR, logger="groups.coding_views"):
        submit(api_client, question_with_broken_test_data)

    logged = " ".join(record.getMessage() for record in caplog.records)
    assert str(question_with_broken_test_data.pk) in logged
    assert "expected_output" in logged


def test_the_submit_view_catches_only_the_two_intended_exceptions():
    """
    Structural, by AST. `except Exception` here would launder every programming
    fault into a content-problem 409 — and it would do so INVISIBLY, because
    the handler happens to crash on `exc.details` for anything lacking that
    attribute, which produces a 500 by accident and makes a behavioural test
    pass for the wrong reason. Only the shape of the code rules it out.
    """
    import ast
    import inspect
    import textwrap

    # The whole view class: D-core Phase 0 moved grading into
    # `_grade_and_persist` (so `submission_idempotency.held` can free the
    # claim without a broad `except` in the view).
    tree = ast.parse(textwrap.dedent(
        inspect.getsource(coding_views.CodeSubmitView)))
    caught = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if node.type is None:
            caught.append("BARE_EXCEPT")
        elif isinstance(node.type, ast.Name):
            caught.append(node.type.id)
        elif isinstance(node.type, ast.Tuple):
            caught.extend(e.id for e in node.type.elts if isinstance(e, ast.Name))

    # The lookup handler above catches (Question.DoesNotExist, ValueError) and
    # is legitimate. What must never appear is an over-broad catch.
    over_broad = {"BARE_EXCEPT", "Exception", "BaseException"} & set(caught)
    assert not over_broad, f"over-broad exception handling: {over_broad}"
    assert "GradingUnavailable" in caught
    assert "ExecutionContractError" in caught


@pytest.mark.django_db
def test_a_healthy_question_still_grades_normally(
        api_client, user, question, monkeypatch):
    """The mapping must not touch the path that works."""
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="1"))
    api_client.force_authenticate(user=user)

    response = submit(api_client, question)

    assert response.status_code == 200
    assert response.data["status"] == "accepted"


@pytest.mark.django_db
def test_javascript_submission_smoke(api_client, user, question, monkeypatch):
    # JS goes through the new generic Node wrapper; with Judge0 mocked this
    # verifies the plumbing (language mapping + wrapper injection).
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="1"))
    api_client.force_authenticate(user=user)

    code = """class Solution {
    solve(input) { return input; }
}"""
    response = submit(api_client, question, code=code, language="javascript")

    assert response.status_code == 200
    assert response.data["status"] == "accepted"


@pytest.mark.django_db
def test_java_submission_smoke(api_client, user, question, monkeypatch):
    # Java goes through import-stripping + the reflection wrapper; with
    # Judge0 mocked this is a plumbing smoke test, not an execution test.
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="1"))
    api_client.force_authenticate(user=user)

    code = """import java.util.*;
class Solution {
    public int solve(int input) { return input; }
}"""
    response = submit(api_client, question, code=code, language="java")

    assert response.status_code == 200
    assert response.data["status"] == "accepted"


@pytest.mark.django_db
def test_repeat_solve_does_not_farm_elo(api_client, user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="1"))
    api_client.force_authenticate(user=user)

    first = submit(api_client, question)
    assert first.data["elo_update"]["rating_change"] > 0
    rating_after_first = UserCodingProfile.objects.get(user=user).elo_rating

    second = submit(api_client, question)
    assert second.data["status"] == "accepted"
    assert second.data["elo_update"]["rating_change"] == 0.0
    assert UserCodingProfile.objects.get(user=user).elo_rating == rating_after_first

    # Repeats still count as spaced repetition — only the rating is guarded.
    mastery = UserTopicMastery.objects.get(user=user, topic=question.topic)
    assert mastery.reviews == 2


# ─────────────────────────────────────────────────────────────
# Agentic coach trigger + escalation
# ─────────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_agentic_hint_appears_on_third_consecutive_failure(api_client, user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="wrong"))
    monkeypatch.delenv("N8N_WEBHOOK_URL", raising=False)
    api_client.force_authenticate(user=user)

    for i in range(3):
        response = submit(api_client, question)
        assert response.status_code == 200
        assert response.data["status"] == "wrong_answer"
        if i < 2:
            assert response.data.get("agentic_hint") is None
        else:
            assert response.data.get("agentic_hint") is not None


@pytest.mark.django_db
def test_agentic_coach_escalates_past_three_failures(api_client, user, question, monkeypatch):
    # Before the Phase 1 window fix, failed_attempts was mathematically
    # capped at 3, so the 5-fail (pseudocode) tier could never fire.
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="wrong"))
    monkeypatch.delenv("N8N_WEBHOOK_URL", raising=False)
    api_client.force_authenticate(user=user)

    last = None
    for _ in range(5):
        last = submit(api_client, question)

    log = AgenticCoachLog.objects.filter(user=user).order_by("-timestamp").first()
    assert log is not None
    assert log.failed_attempts_count == 5
    assert log.hint_source == "fallback"
    assert "Pseudocode" in last.data["agentic_hint"]


@pytest.mark.django_db
def test_coach_survives_webhook_timeout(api_client, user, question, monkeypatch):
    # n8n being down must never break the submission response.
    import requests as requests_lib

    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_mock(stdout="wrong"))
    monkeypatch.setenv("N8N_WEBHOOK_URL", "http://localhost:9/dead")

    def dead_post(*args, **kwargs):
        raise requests_lib.exceptions.Timeout("Webhook offline")
    monkeypatch.setattr("groups.engines.agentic_coach.requests.post", dead_post)

    api_client.force_authenticate(user=user)
    for _ in range(3):
        response = submit(api_client, question)
        assert response.status_code == 200

    assert response.data["agentic_hint"] is not None  # fallback hint served


# ─────────────────────────────────────────────────────────────
# NextProblemView (recommendation endpoint)
# ─────────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_next_problem_returns_frontend_schema(api_client, user, question, monkeypatch):
    from groups.hybrid_router import RoutingClassifier
    monkeypatch.setattr(RoutingClassifier, "predict_route", lambda self, *a, **k: "flat")
    api_client.force_authenticate(user=user)

    response = api_client.get(reverse("code-next-problem"), {"topic": "Array"})

    assert response.status_code == 200
    data = response.data
    assert data["id"] == str(question.pk)
    assert data["difficulty"] in ("Easy", "Medium", "Hard")
    # Grading data never leaves the server: only the first case's INPUT is
    # exposed, for the Run button. Expected output would be the answer key
    # on single-case questions.
    assert "hiddenTestCases" not in data
    assert data["sample_case"] == {"stdin": question.hidden_test_cases[0]["stdin"]}
    assert "expected_output" not in data["sample_case"]
    xai = data["advanced_xai"]["xai"]
    assert set(v["subject"] for v in xai["shap_values"]) == {
        "Time Complexity", "Space Complexity", "Logic Accuracy", "Topic Recency",
    }
    assert "decay_percent" in data["advanced_xai"]["decay_info"]


@pytest.mark.django_db
def test_boilerplate_code_is_always_a_language_keyed_object(api_client, user, question, monkeypatch):
    """
    M2 contract: the editor derives BOTH the starter template and the list of
    languages offering one by indexing boilerplate_code by language key.

    If this ever came back as a JSON string, null, or a list, the frontend's
    lookup would silently yield undefined for every language -- an empty
    editor with no error anywhere, which is precisely the failure M2 fixes.
    A question with no templates must still serialize as {} so the UI can
    report "no template" rather than crash on a null index.
    """
    from groups.hybrid_router import RoutingClassifier
    monkeypatch.setattr(RoutingClassifier, "predict_route", lambda self, *a, **k: "flat")
    api_client.force_authenticate(user=user)

    # The fixture question deliberately carries no boilerplate at all.
    response = api_client.get(reverse("code-next-problem"), {"topic": "Array"})
    assert response.status_code == 200
    assert isinstance(response.data["boilerplate_code"], dict)

    reshape(question, boilerplate_code={
        "python": "class Solution:\n    def solve(self):\n        pass",
        "javascript": "class Solution {\n    solve() {}\n}",
    })

    response = api_client.get(reverse("code-next-problem"), {"topic": "Array"})
    payload = response.data["boilerplate_code"]
    assert isinstance(payload, dict)
    # Canonical key spelling matters: the selector's "js" option maps onto
    # "javascript" in the client. Renaming this key server-side would blank
    # the editor for every JavaScript user while submissions kept working,
    # because LANGUAGE_IDS accepts both spellings.
    assert "javascript" in payload
    assert payload["python"].startswith("class Solution")


@pytest.mark.django_db
def test_placeholder_questions_are_never_served(api_client, user, question, monkeypatch):
    from groups.hybrid_router import RoutingClassifier
    monkeypatch.setattr(RoutingClassifier, "predict_route", lambda self, *a, **k: "flat")

    # An unseeded placeholder sits at a closer Elo distance than the real
    # question — it must still never be recommended.
    Question.objects.create(
        title="Unseeded Placeholder",
        topic=question.topic,
        content=f"{Question.PLACEHOLDER_MARKER} Unseeded Placeholder problem.",
        base_difficulty=1200.0,
        hidden_test_cases=[],
    )
    api_client.force_authenticate(user=user)

    response = api_client.get(reverse("code-next-problem"), {"topic": "Array"})

    assert response.status_code == 200
    assert response.data["id"] == str(question.pk)  # the real question, not the placeholder

    # With ONLY placeholders left, the endpoint reports completion instead
    # of serving boilerplate content to a student. Retired, not deleted:
    # questions are never deleted (D-core Phase 0), and RETIRED leaves every
    # serving path exactly as a deleted row would have.
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_RETIRED)
    response = api_client.get(reverse("code-next-problem"), {"topic": "Array"})
    assert response.status_code == 200
    assert response.data.get("status") == "completed"


@pytest.mark.django_db
def test_caseless_questions_are_never_served(api_client, user, question, monkeypatch):
    """
    M6-smoke regression: ~1,100 CSV-imported rows carry real descriptions
    (no placeholder marker) but ZERO judge test cases — reseed skips them
    because they look seeded, and serving one guarantees an empty sample
    case and a failed submit. They must be quarantined like placeholders.
    """
    from groups.hybrid_router import RoutingClassifier
    monkeypatch.setattr(RoutingClassifier, "predict_route", lambda self, *a, **k: "flat")

    # Sits at a closer Elo distance than the armed question — must still
    # never be recommended.
    Question.objects.create(
        title="Caseless CSV Import",
        topic=question.topic,
        content="A real-looking imported description. Example: input 1, output 1.",
        base_difficulty=1200.0,
        hidden_test_cases=[],
    )
    api_client.force_authenticate(user=user)

    response = api_client.get(reverse("code-next-problem"), {"topic": "Array"})
    assert response.status_code == 200
    assert response.data["id"] == str(question.pk)  # the armed question wins

    # With only caseless rows left, report completion — never a dud problem.
    # (Retired, not deleted — D-core Phase 0.)
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_RETIRED)
    response = api_client.get(reverse("code-next-problem"), {"topic": "Array"})
    assert response.status_code == 200
    assert response.data.get("status") == "completed"


@pytest.mark.django_db
def test_serving_a_caseless_question_generates_no_grading_data(
    api_client, user, question, monkeypatch
):
    """
    Strengthened in M2 P2.5. This used to assert that a FAILED generation was
    not persisted, which conceded that a successful one would be. Generation
    inside a learner request is now gone entirely, so the invariant is the
    stronger one: serving a question with no hidden tests calls no AI service
    and writes nothing.

    The old behaviour let a user's request invent the answer key it was about
    to be graded against — LLM-guessed expected outputs, never verified by
    executing a trusted solution, saved as permanent grading truth.
    """
    from groups import ai_services
    from groups.hybrid_router import RoutingClassifier
    monkeypatch.setattr(RoutingClassifier, "predict_route", lambda self, *a, **k: "flat")

    calls = []
    monkeypatch.setattr(
        ai_services, "generate_test_cases",
        lambda *a, **k: calls.append(a) or [{"stdin": "1", "expected_output": "1"}],
    )

    reshape(question, hidden_test_cases=[])
    api_client.force_authenticate(user=user)

    response = api_client.get(reverse("code-next-problem"), {"topic": "Array"})

    assert response.status_code == 200
    assert calls == [], "a learner request called the test-case generator"
    question.refresh_from_db()
    assert question.hidden_test_cases == [], "grading data was written by a user request"


@pytest.mark.django_db
def test_the_view_module_cannot_reach_the_test_case_generator(user):
    """
    Structural guard. Re-importing `generate_test_cases` into coding_views is
    exactly how the request-time fallback would come back, and it would be a
    one-line change that no behavioural test necessarily covers.
    """
    assert not hasattr(coding_views, "generate_test_cases"), (
        "coding_views imported the test-case generator again — grading data "
        "must not be creatable from a learner request"
    )


@pytest.mark.django_db
def test_xai_payload_matches_frontend_schema(user):
    """
    The XAI response is a frontend CONTRACT, pinned key by key.

    AdaptiveCodingPortal.tsx reads advanced_xai.xai.{dominant_factor,
    success_probability, shap_values, recommendation} and
    advanced_xai.decay_info.decay_percent. Any of those going missing
    blanks a panel in production, and no other test would notice.

    M1/P1.1 removed the SHAP-over-GCN branch this test used to force on
    with `monkeypatch.setattr(coding_views, "USE_REAL_SHAP", True)`. That
    branch could never execute in production — the web tier installs
    requirements.txt only, so torch/shap were absent, and the flag shipped
    false. The assertions below are deliberately UNCHANGED: the whole
    point of the removal was that the payload the frontend receives does
    not move. `shap_values` keeps its name for the same reason.
    """
    view = coding_views.NextProblemView()
    payload = view._compute_xai(user, "Array", hlr_state=1.0)

    assert {"source", "dominant_factor", "success_probability", "shap_values"} <= set(payload)
    assert payload["source"] == "heuristic"
    assert 0 <= payload["success_probability"] <= 100
    assert {v["subject"] for v in payload["shap_values"]} == {
        "Time Complexity", "Space Complexity", "Logic Accuracy", "Topic Recency",
    }
    # Every radar entry carries the keys Recharts indexes on.
    for entry in payload["shap_values"]:
        assert set(entry) == {"subject", "A", "fullMark"}
        assert entry["fullMark"] == 100
    # Actionable layer: always present.
    assert isinstance(payload["weak_topics"], list)
    assert payload["recommendation"]


@pytest.mark.django_db
def test_xai_has_no_torch_dependency(user):
    """
    The XAI path must stay importable and correct without the ML extras.

    Production has never had torch installed (render.yaml installs
    requirements.txt only), so this pins the property the deployment
    already relied on rather than introducing a new one.
    """
    import sys

    blocked = {name for name in sys.modules if name == "torch" or name.startswith("torch.")}
    for name in blocked:
        sys.modules[name] = None  # any import inside the call now raises

    try:
        payload = coding_views.NextProblemView()._compute_xai(user, "Array", hlr_state=1.0)
        assert payload["source"] == "heuristic"
        assert payload["shap_values"]
    finally:
        for name in blocked:
            del sys.modules[name]


# ─────────────────────────────────────────────────────────────
# MLOps telemetry authorization
# ─────────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_telemetry_forbidden_for_students(api_client, user):
    # Rows contain other users' usernames and outcomes — staff only.
    api_client.force_authenticate(user=user)
    response = api_client.get(reverse("mlops-telemetry"))
    assert response.status_code == 403


@pytest.mark.django_db
def test_telemetry_allowed_for_staff(api_client, user):
    user.is_staff = True
    user.save(update_fields=["is_staff"])
    api_client.force_authenticate(user=user)
    response = api_client.get(reverse("mlops-telemetry"))
    assert response.status_code == 200
    assert "stats" in response.data


# ─────────────────────────────────────────────────────────────
# Onboarding (Phase 0 repair regression test)
# ─────────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_onboarding_calibrates_profile_and_skips_topics(api_client, user, question):
    api_client.force_authenticate(user=user)

    response = api_client.post(reverse("code-onboard"), {
        "known_topics": ["Array"],
    }, format="json")

    assert response.status_code == 200
    profile = UserCodingProfile.objects.get(user=user)
    # Onboarding no longer touches elo_rating (M2 P2.8a). It used to write
    # 1200 + 50*known, so a self-reported claim set the routing engine's
    # ability estimate directly. The claim is still recorded as theta below —
    # stored, but not treated as a measurement.
    assert profile.elo_rating == 1200.0
    assert profile.irt_latent_logic == pytest.approx(-1.6)

    sub = CodeSubmission.objects.get(user=user, question=question)
    assert sub.status == "accepted"
    assert sub.code == "# Skipped via Onboarding"

    # Re-onboarding must not duplicate the synthetic submission
    api_client.post(reverse("code-onboard"), {"known_topics": ["Array"]}, format="json")
    assert CodeSubmission.objects.filter(user=user, question=question).count() == 1


# ── Run/Submit executable parity (M1/P1.2-A) ─────────────────────────────
#
# CodeRunView used to apply ONLY a per-question hidden_wrapper_code entry and
# fall through to the raw source otherwise. Question.hidden_wrapper_code
# defaults to {}, so for most questions Run executed a bare `class Solution`:
# it defined a class, called nothing, and printed nothing. The learner saw a
# green status with empty output while Submit — which falls back to the
# generic harness — graded the identical source correctly.
#
# These tests pin the fix at the strongest available point: the exact source
# string handed to Judge0. Asserting "Run produced some output" would pass
# against the old behaviour too.


def _capturing_judge0(sink, stdout="1", status_id=3, status="Accepted",
                      stderr="", compile_output="", error=None):
    """A _run_on_judge0 stand-in that records the source it was given."""
    def _mock(source_code, language, stdin=""):
        sink["source_code"] = source_code
        sink["language"] = language
        sink["stdin"] = stdin
        if error:
            return {"error": error}
        return {
            "status": status,
            "status_id": status_id,
            "stdout": stdout,
            "stderr": stderr,
            "compile_output": compile_output,
            "time": "0.05",
            "memory": 25000,
        }
    return _mock


def run_code(api_client, question=None, code=SOLUTION_CODE, language="python",
             stdin="1", include_problem_id=True):
    payload = {"code": code, "language": language, "stdin": stdin}
    if include_problem_id and question is not None:
        payload["problem_id"] = question.id
    return api_client.post(reverse("code-run"), payload, format="json")


@pytest.mark.django_db
def test_run_requires_authentication(api_client, question):
    # No force_authenticate: an anonymous caller must not reach Judge0 at all.
    response = run_code(api_client, question)
    assert response.status_code in (401, 403)


@pytest.mark.django_db
def test_run_rejects_an_unsupported_language(api_client, user, question):
    api_client.force_authenticate(user=user)
    # Real runner: the language whitelist lives in _run_on_judge0 via
    # LANGUAGE_IDS, and this asserts it is still consulted.
    response = run_code(api_client, question, language="brainfuck")
    assert response.status_code == 400
    assert "Unsupported language" in response.data.get("error", "")


@pytest.mark.django_db
def test_run_builds_the_same_executable_as_submit(api_client, user, question, monkeypatch):
    """
    THE parity assertion, made by comparing the two endpoints directly.

    Deliberately NOT written as "Run equals GradingService._build_executable(...)"
    — the first draft was, and it failed on a trailing newline because Run
    strips the body while Submit's CharField trims it via DRF. That test was
    encoding MY assumption about whitespace rather than the property that
    matters. Capturing both endpoints' output for identical input asserts the
    real invariant and cannot drift with either one's input handling.
    """
    api_client.force_authenticate(user=user)

    submit_sink = {}
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(submit_sink))
    submit(api_client, question, code=SOLUTION_CODE, language="python")

    run_sink = {}
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(run_sink))
    response = run_code(api_client, question, code=SOLUTION_CODE, language="python")
    assert response.status_code == 200

    assert run_sink["source_code"] == submit_sink["source_code"], (
        "Run and Submit executed different source for identical input — the "
        "exact divergence P1.2-A exists to close."
    )


@pytest.mark.django_db
def test_run_applies_the_generic_harness_when_no_per_question_wrapper(
    api_client, user, question, monkeypatch
):
    # The fixture has hidden_wrapper_code={} — the common case, and precisely
    # where the old behaviour silently produced nothing.
    assert question.hidden_wrapper_code == {}

    sink = {}
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(sink))
    api_client.force_authenticate(user=user)
    run_code(api_client, question, code=SOLUTION_CODE, language="python")

    # The harness is what actually invokes the learner's method and prints.
    assert "class Solution" in sink["source_code"]
    assert "sys.stdin" in sink["source_code"], (
        "Run sent bare source: a class definition that calls nothing and "
        "prints nothing. This is the P1.2-A defect."
    )


@pytest.mark.django_db
def test_run_refuses_a_per_question_wrapper_that_is_not_generated(
    api_client, user, question, monkeypatch
):
    # GR-160 (QP-G95): Run used to prefer ANY per-question wrapper over the
    # generic harness. A wrapper a person wrote can carry hidden data and a
    # learner's program can print its own file, so only a wrapper identical
    # to a generated template is executed for a learner; this one is refused
    # before the provider is called.
    reshape(question,
            hidden_wrapper_code={"python": "# CUSTOM\n{user_code}\nprint(1)"})

    sink = {}
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(sink))
    api_client.force_authenticate(user=user)
    response = run_code(api_client, question, code=SOLUTION_CODE,
                        language="python")

    assert response.status_code == 409
    assert response.data["detail"] == "language_not_available"
    assert sink == {}
    assert "# CUSTOM" not in str(response.data)


@pytest.mark.django_db
def test_run_strips_java_imports_exactly_as_submit_does(
    api_client, user, question, monkeypatch
):
    java = "import java.util.*;\nclass Solution { public int solve(int n){return n;} }"
    api_client.force_authenticate(user=user)

    submit_sink = {}
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(submit_sink))
    submit(api_client, question, code=java, language="java")

    sink = {}
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(sink))
    run_code(api_client, question, code=java, language="java")

    assert sink["source_code"] == submit_sink["source_code"]
    # The learner's import must be gone, but GENERIC_JAVA_WRAPPER opens with
    # its OWN `import java.util.*;` — so "not in" is the wrong assertion and a
    # first draft of this test failed on it. Exactly one occurrence means the
    # wrapper's survived and the duplicate was stripped; two would be the
    # compile error this strip exists to prevent.
    assert sink["source_code"].count("import java.util.*;") == 1


@pytest.mark.django_db
def test_run_without_a_problem_id_still_executes_raw_source(
    api_client, user, question, monkeypatch
):
    # Backward compatibility: a caller that omits the id gets the previous
    # behaviour rather than a 404. Run is a scratchpad.
    sink = {}
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(sink))
    api_client.force_authenticate(user=user)
    response = run_code(api_client, question, include_problem_id=False)

    assert response.status_code == 200
    # CodeRunView strips the body; Submit trims via DRF's CharField. Same net
    # effect, asserted explicitly rather than assumed.
    assert sink["source_code"] == SOLUTION_CODE.strip()


@pytest.mark.django_db
def test_run_with_an_unknown_problem_id_does_not_500(api_client, user, monkeypatch):
    sink = {}
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(sink))
    api_client.force_authenticate(user=user)
    response = api_client.post(reverse("code-run"), {
        "code": SOLUTION_CODE, "language": "python", "stdin": "1",
        "problem_id": 10000001,
    }, format="json")
    assert response.status_code == 200


@pytest.mark.django_db
def test_run_forwards_the_sample_stdin_unchanged(api_client, user, question, monkeypatch):
    sink = {}
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(sink))
    api_client.force_authenticate(user=user)
    run_code(api_client, question, stdin="7\n8")
    assert sink["stdin"] == "7\n8"


@pytest.mark.django_db
def test_run_returns_the_documented_response_contract(api_client, user, question, monkeypatch):
    sink = {}
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(sink, stdout="42"))
    api_client.force_authenticate(user=user)
    response = run_code(api_client, question)

    assert response.status_code == 200
    # The exact key set the SPA reads. Losing one blanks a panel in production.
    for field in ("status", "status_id", "stdout", "stderr", "compile_output", "time", "memory"):
        assert field in response.data, "Run response lost the %r field" % field
    assert response.data["stdout"] == "42"


@pytest.mark.django_db
def test_run_surfaces_a_compile_error(api_client, user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(
        {}, stdout="", status_id=6, status="Compilation Error",
        compile_output="SyntaxError: bad",
    ))
    api_client.force_authenticate(user=user)
    response = run_code(api_client, question)
    assert response.status_code == 200
    assert response.data["compile_output"] == "SyntaxError: bad"


@pytest.mark.django_db
def test_run_surfaces_a_runtime_error(api_client, user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(
        {}, stdout="", status_id=11, status="Runtime Error",
        stderr="IndexError: list index out of range",
    ))
    api_client.force_authenticate(user=user)
    response = run_code(api_client, question)
    assert response.status_code == 200
    assert "IndexError" in response.data["stderr"]


@pytest.mark.django_db
def test_run_reports_judge0_unavailability_as_an_error(api_client, user, question, monkeypatch):
    """
    503, not 400 (D-core Phase 0). A provider outage is the provider's fault,
    not the client's, and is classified like Submit's: recorded, and never
    shown as the program's result.

    QP-G89: the body is the GENERIC message (GR-75). D-core's version asserted
    that the provider's own text ("timed out") reached the learner; provider
    text can name hosts, paths and tokens, so it goes only to the sanitized
    operator log and the sanitized ExecutionFailure row.
    """
    import json

    from groups.models import ExecutionFailure

    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        _capturing_judge0({}, error="Judge0 timed out. Try again."))
    api_client.force_authenticate(user=user)
    response = run_code(api_client, question)
    assert response.status_code == 503
    assert response.data == coding_views.EXECUTION_UNAVAILABLE_MESSAGE
    assert "timed out" not in json.dumps(response.data)
    failure = ExecutionFailure.objects.get()
    assert failure.context == ExecutionFailure.CONTEXT_RUN
    assert failure.outcome == "PROVIDER_UNAVAILABLE"


@pytest.mark.django_db
def test_run_requires_a_code_body(api_client, user, question):
    api_client.force_authenticate(user=user)
    response = run_code(api_client, question, code="   ")
    assert response.status_code == 400
    assert response.data["error"] == "code is required"


def test_run_keeps_its_judge0_rate_limit():
    # The execution budget is shared with Submit. Losing the scope here would
    # let Run spend it without limit.
    assert coding_views.CodeRunView.throttle_scope == "judge0"
    assert coding_views.CodeRunView.throttle_scope == coding_views.CodeSubmitView.throttle_scope
