"""
QP-G91 S10: certified-language serving of canonical versions, behind
SPARKLM_CANONICAL_SERVING (default OFF; owner decision D6 deferred).

Every serving path is tested with the flag OFF (a canonical-current question
is withheld, and none of its version, legacy columns, harness, cases or
reference reaches the learner) and ON (only eligible languages are offered
and accepted). The eligibility decision is Agent A's predicate
`trust_derivation.canonical_language_eligibility`; most tests replace it with
a fake so the WIRING is what is tested, and one test runs the real predicate
on the local stand-in (never eligible, D3).

Grading with the flag ON executes the version's harness on the local
stand-in runner (`certification.LocalRunner`, local Python only): no
provider, no network.
"""
import json

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups import canonical_serving, certification
from groups import trust_derivation as td
from groups.agent import tools as toolkit
from groups.models import (
    CodeSubmission, Question, RecommendationLog, UserCodingProfile,
    VersionActivation,
)
from groups import test_qpg90_canonical_lifecycle as _canonical
from groups.test_qpg90_canonical_lifecycle import (
    REFERENCES, add_reference, certify, record, spec_json,
)
from groups.services import ProgressionService

people = _canonical.people
question = _canonical.question
User = get_user_model()

FLAG = canonical_serving.ENV_FLAG
SENTINEL_WRAPPER = "# G91-LEGACY-WRAPPER-SENTINEL {user_code}"
SENTINEL_STDIN = "G91-HIDDEN-STDIN-SENTINEL"
WRONG_PYTHON = ("class Solution:\n"
                "    def countMatches(self, nums, target):\n"
                "        return 0\n")


def sample_spec():
    spec = spec_json()
    spec["cases"][0]["visibility"] = "sample"
    spec["statement"]["examples"] = ["c01"]
    spec["statement"]["io_description"] = "Return the count."
    return spec


@pytest.fixture
def learner(db):
    user = User.objects.create_user(username="g91c-learner", password="pw",
                                    email="g91c@example.test")
    UserCodingProfile.objects.create(user=user)
    return user


@pytest.fixture
def client(learner):
    api = APIClient()
    api.force_authenticate(user=learner)
    return api


@pytest.fixture
def canonical(question, people, tmp_path):
    """
    A canonical-current question: a recorded PIPELINE version, ACTIVATED.
    Its legacy columns are then made deliverable with sentinels, so a path
    that fell back to them would be caught.
    """
    version = record(question, people, tmp_path, spec=sample_spec())
    VersionActivation.objects.create(question=question, version=version,
                                     activated_by=people["approver"],
                                     reason="g91 serving test")
    Question.objects.filter(pk=question.pk).update(
        hidden_test_cases=[{"stdin": SENTINEL_STDIN,
                            "expected_output": "1"}],
        hidden_wrapper_code={"python": SENTINEL_WRAPPER},
        boilerplate_code={"python": "class Solution:\n    def legacy(self): "
                                    "pass\n"})
    question.refresh_from_db()
    return question, version


def eligible_in(monkeypatch, *languages):
    calls = []

    def fake(version, language, *, runtime_identity=None, using="default"):
        calls.append((version.pk, language))
        if language in languages:
            return True, []
        return False, [f"{language} is NOT_CERTIFIED on runtime 7"]

    monkeypatch.setattr(td, "canonical_language_eligibility", fake,
                        raising=False)
    return calls


def flag(monkeypatch, value="on"):
    if value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, value)


def never_called(*args, **kwargs):
    raise AssertionError("the runner must not be called")


def leaked(body, version):
    """Any hidden material of the canonical question in a response body."""
    from groups import question_versions

    text = json.dumps(body, default=str)
    harness = question_versions.version_artifact(version, "harness", "python")
    marks = [SENTINEL_STDIN, "G91-LEGACY-WRAPPER-SENTINEL", "legacy(self)",
             REFERENCES["python"].splitlines()[2].strip()]
    if harness:
        marks += [line.strip() for line in harness.splitlines()
                  if len(line.strip()) > 25 and "{user_code}" not in line]
    return [mark for mark in marks if mark and mark in text]


# ═════════════════════════════════════════════════════════════
# The flag itself
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("value,expected", [
    (None, False), ("", False), ("off", False), ("true", False),
    ("1", False), ("yes", False), ("on", True), (" ON ", True)])
def test_only_the_explicit_value_enables_the_flag(monkeypatch, value,
                                                  expected):
    flag(monkeypatch, value)
    assert canonical_serving.enabled() is expected


# ═════════════════════════════════════════════════════════════
# The one predicate: _servable_questions / _servable_question
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("value", [None, "true"])
def test_flag_off_withholds_a_canonical_current_question(canonical,
                                                         monkeypatch, value):
    question, _version = canonical
    flag(monkeypatch, value)
    eligible_in(monkeypatch, "python")
    assert coding_views._servable_question(question.pk) is None
    assert not coding_views._servable_questions().filter(
        pk=question.pk).exists()
    assert canonical_serving.withheld_code(question.pk) == \
        canonical_serving.WITHHELD_FLAG_OFF


@pytest.mark.django_db
def test_flag_off_evaluates_no_eligibility(canonical, monkeypatch):
    question, _version = canonical
    flag(monkeypatch, None)
    calls = eligible_in(monkeypatch, "python")
    coding_views._servable_questions().count()
    canonical_serving.withheld_code(question.pk)
    assert calls == []


@pytest.mark.django_db
def test_flag_on_serves_only_with_an_eligible_language(canonical,
                                                       monkeypatch):
    question, version = canonical
    flag(monkeypatch)
    eligible_in(monkeypatch)
    assert coding_views._servable_question(question.pk) is None
    assert canonical_serving.withheld_code(question.pk) == \
        canonical_serving.NO_CERTIFIED_LANGUAGE
    eligible_in(monkeypatch, "python")
    assert coding_views._servable_question(question.pk) is not None
    serving = canonical_serving.serving_for(question)
    assert serving.eligible_languages == ["python"]
    assert serving.refusal("java") == canonical_serving.LANGUAGE_NOT_CERTIFIED
    assert serving.refusal("python") is None


@pytest.mark.django_db
@pytest.mark.parametrize("status", [Question.STATUS_BLOCKED,
                                    Question.STATUS_RETIRED])
def test_gr124_still_withholds_an_eligible_canonical_question(
        canonical, monkeypatch, status):
    question, _version = canonical
    flag(monkeypatch)
    eligible_in(monkeypatch, "python")
    Question.objects.filter(pk=question.pk).update(status=status)
    assert coding_views._servable_question(question.pk) is None
    assert canonical_serving.withheld_code(question.pk) == \
        canonical_serving.STATUS_NOT_SERVABLE


@pytest.mark.django_db
def test_refusal_codes_stale_unsupported_and_predicate_missing(
        canonical, monkeypatch):
    question, _version = canonical
    flag(monkeypatch)

    def stale(version, language, **_):
        if language == "python":
            return True, []
        # QP-G94: serving maps the reason's CODE, never its wording.
        return False, [td.Reason(td.STALE_CERTIFICATION,
                                 "certification 4 (version 2) is stale: "
                                 "harness_digest changed")]

    monkeypatch.setattr(td, "canonical_language_eligibility", stale,
                        raising=False)
    serving = canonical_serving.serving_for(question)
    assert serving.refusal("java") == canonical_serving.CERTIFICATION_STALE
    assert serving.refusal("cobol") == canonical_serving.LANGUAGE_UNSUPPORTED

    monkeypatch.delattr(td, "canonical_language_eligibility", raising=False)
    serving = canonical_serving.serving_for(question)
    assert serving.code == canonical_serving.NO_CERTIFIED_LANGUAGE
    assert {s.code for s in serving.languages.values()} <= {
        canonical_serving.PREDICATE_UNAVAILABLE,
        canonical_serving.LANGUAGE_UNSUPPORTED}

    def boom(*_args, **_kwargs):
        raise RuntimeError("postgres://user:secret@host/db")

    monkeypatch.setattr(td, "canonical_language_eligibility", boom,
                        raising=False)
    serving = canonical_serving.serving_for(question)
    assert serving.code == canonical_serving.NO_CERTIFIED_LANGUAGE
    assert "secret" not in json.dumps(
        [s.reasons for s in serving.languages.values()])


@pytest.mark.django_db
def test_the_real_predicate_never_serves_stand_in_certification(
        canonical, people, monkeypatch):
    """Integration with Agent A's predicate: a language certified on the
    LOCAL STAND-IN is CERTIFIED but not eligible (D3), so the flag ON still
    withholds the question."""
    question, version = canonical
    if getattr(td, "canonical_language_eligibility", None) is None:
        pytest.fail("trust_derivation.canonical_language_eligibility missing")
    add_reference(question, people, "python")
    certify(version, people, "python")
    flag(monkeypatch)
    serving = canonical_serving.serving_for(question)
    assert serving.code == canonical_serving.NO_CERTIFIED_LANGUAGE
    assert serving.languages["python"].code == \
        canonical_serving.LANGUAGE_NOT_CERTIFIED
    # CERTIFIED on the stand-in, yet serving reads the CONFIGURED provider's
    # runtime, on which nothing is certified (and the stand-in itself would
    # be refused with its label).
    assert td.certification_state(
        version, "python", _canonical.standin("python")).state == td.CERTIFIED
    reasons = serving.languages["python"].reasons
    assert any("configured provider" in reason or td.STANDIN_LABEL in reason
               for reason in reasons), reasons
    eligible, why = td.canonical_language_eligibility(
        version, "python", runtime_identity=_canonical.standin("python"))
    assert not eligible and any(td.STANDIN_LABEL in r for r in why)
    assert coding_views._servable_question(question.pk) is None


@pytest.mark.django_db
def test_an_activation_of_legacy_content_is_a_legacy_question(
        question, people, tmp_path, monkeypatch):
    version = record(question, people, tmp_path)
    VersionActivation.objects.create(question=question, version=version,
                                     activated_by=people["approver"],
                                     reason="canonical")
    VersionActivation.objects.create(question=question, version=None,
                                     activated_by=people["approver"],
                                     reason="back to legacy")
    assert canonical_serving.canonical_current_versions() == {}
    assert canonical_serving.serving_for(question) is None


@pytest.mark.django_db
def test_a_recorded_but_not_activated_version_leaves_legacy_serving(
        question, people, tmp_path, monkeypatch):
    record(question, people, tmp_path)
    Question.objects.filter(pk=question.pk).update(
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}])
    flag(monkeypatch, None)
    assert canonical_serving.serving_for(question) is None
    assert coding_views._servable_question(question.pk) is not None


# ═════════════════════════════════════════════════════════════
# Next problem (Traffic Cop / recommendation / detail)
# ═════════════════════════════════════════════════════════════

def next_problem(client, question):
    return client.get(reverse("code-next-problem"),
                      {"topic": question.topic.name})


@pytest.mark.django_db
def test_next_problem_flag_off_never_serves_it(canonical, client,
                                               monkeypatch):
    question, version = canonical
    flag(monkeypatch, None)
    eligible_in(monkeypatch, "python")
    response = next_problem(client, question)
    assert response.status_code == 200
    assert response.data.get("next_problem", "x") is None
    assert response.data.get("id") != str(question.pk)
    assert leaked(response.data, version) == []
    assert not RecommendationLog.objects.filter(
        problem_id=str(question.pk)).exists()


@pytest.mark.django_db
def test_next_problem_flag_on_serves_the_version_in_eligible_languages(
        canonical, client, monkeypatch):
    question, version = canonical
    flag(monkeypatch)
    eligible_in(monkeypatch, "python", "javascript")
    response = next_problem(client, question)
    assert response.status_code == 200, response.data
    body = response.data
    assert body["id"] == str(question.pk)
    assert body["canonical_version"] == version.number
    # Review E-06: practice-only, so the badge never claims it counts.
    assert body["trust"]["adaptive_eligible"] is False
    assert body["trust"]["practice_only"] is True
    assert "Count how many entries equal target." in body["description"]
    assert set(body["boilerplate_code"]) == {"python", "javascript"}
    assert body["languages"]["ready"] == ["python", "javascript"]
    assert set(body["languages"]["blocked"]) == {"java", "c", "cpp"}
    assert body["sample_case"]["stdin"].strip()
    assert SENTINEL_STDIN not in body["sample_case"]["stdin"]
    assert leaked(body, version) == []
    log = RecommendationLog.objects.get(problem_id=str(question.pk))
    assert log.served_adaptive_eligible is False


# ═════════════════════════════════════════════════════════════
# Run
# ═════════════════════════════════════════════════════════════

def run(client, question, language="python", code="print(input())",
        stdin="1"):
    return client.post(reverse("code-run"), {
        "problem_id": question.pk, "code": code, "language": language,
        "stdin": stdin}, format="json")


def recording_runner(sent):
    def runner(source, language, stdin=""):
        sent.append((source, language, stdin))
        return {"status": {"id": 3, "description": "Accepted"},
                "status_id": 3, "stdout": "1\n", "stderr": "",
                "compile_output": "", "time": "0.01", "memory": 900}
    return runner


@pytest.mark.django_db
def test_run_flag_off_is_a_raw_scratchpad_run(canonical, client,
                                              monkeypatch):
    question, version = canonical
    flag(monkeypatch, None)
    eligible_in(monkeypatch, "python")
    sent = []
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        recording_runner(sent))
    response = run(client, question)
    assert response.status_code == 200
    assert sent == [("print(input())", "python", "1")]
    assert "run_mode" not in response.data
    assert leaked(response.data, version) == []
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
def test_run_flag_on_uses_the_certified_harness_only_when_eligible(
        canonical, client, monkeypatch):
    question, version = canonical
    flag(monkeypatch)
    eligible_in(monkeypatch, "python")
    sent = []
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        recording_runner(sent))
    from groups import question_versions

    harness = question_versions.version_artifact(version, "harness", "python")
    ok = run(client, question, code=REFERENCES["python"])
    assert ok.status_code == 200
    assert ok.data["run_mode"] == canonical_serving.RUN_MODE_CANONICAL
    assert ok.data["graded"] is False
    # Run strips the learner's code before building, exactly as for legacy.
    assert sent[0][0] == harness.replace("{user_code}",
                                         REFERENCES["python"].strip())
    assert SENTINEL_WRAPPER.split()[1] not in sent[0][0]

    raw = run(client, question, language="java", code="class Main {}")
    assert raw.status_code == 200
    assert raw.data["run_mode"] == canonical_serving.RUN_MODE_SCRATCHPAD
    assert raw.data["reason"] == canonical_serving.LANGUAGE_NOT_CERTIFIED
    assert sent[1] == ("class Main {}", "java", "1")
    assert not CodeSubmission.objects.exists()


# ═════════════════════════════════════════════════════════════
# Submit (language gate + certified grading)
# ═════════════════════════════════════════════════════════════

def submit(client, question, language="python", code=None):
    return client.post(reverse("code-submit"), {
        "problem_id": question.pk, "code": code or REFERENCES["python"],
        "language": language}, format="json")


@pytest.mark.django_db
def test_submit_flag_off_refuses_with_a_reason(canonical, client,
                                               monkeypatch):
    question, version = canonical
    flag(monkeypatch, None)
    eligible_in(monkeypatch, "python")
    monkeypatch.setattr(coding_views, "_run_on_judge0", never_called)
    response = submit(client, question)
    assert response.status_code == 409
    assert response.data["detail"] == "question_not_gradable"
    assert response.data["reason"] == canonical_serving.WITHHELD_FLAG_OFF
    assert leaked(response.data, version) == []
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
def test_submit_flag_on_refuses_an_uncertified_language(canonical, client,
                                                        monkeypatch):
    question, version = canonical
    flag(monkeypatch)
    eligible_in(monkeypatch, "python")
    monkeypatch.setattr(coding_views, "_run_on_judge0", never_called)
    response = submit(client, question, language="java",
                      code=REFERENCES["java"])
    assert response.status_code == 409
    assert response.data["detail"] == "language_not_available"
    assert response.data["reason"] == canonical_serving.LANGUAGE_NOT_CERTIFIED
    assert response.data["available_languages"] == ["python"]
    assert leaked(response.data, version) == []
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
def test_submit_flag_on_grades_through_the_certified_binding(
        canonical, client, monkeypatch, learner):
    question, version = canonical
    flag(monkeypatch)
    eligible_in(monkeypatch, "python")
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        certification.LocalRunner())
    good = submit(client, question)
    assert good.status_code == 200, good.data
    assert good.data["status"] == "accepted"
    assert good.data["total"] == len(spec_json()["cases"])
    bad = submit(client, question, code=WRONG_PYTHON)
    assert bad.status_code == 200
    assert bad.data["status"] == "wrong_answer"
    assert leaked(good.data, version) == [] and leaked(bad.data, version) == []
    rows = list(CodeSubmission.objects.filter(question=question))
    assert len(rows) == 2
    assert all(row.question_version_id == version.pk for row in rows)
    assert all(row.adaptive_eligible is False for row in rows)
    profile = UserCodingProfile.objects.get(user=learner)
    assert good.data["elo_update"]["rating_change"] == 0.0
    assert profile.elo_rating == 1200.0


# ═════════════════════════════════════════════════════════════
# The agent: candidates, context tools, grade_submission, recommendation
# ═════════════════════════════════════════════════════════════

def trusted(question):
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED,
        verified_language="python")
    question.refresh_from_db()


@pytest.mark.django_db
def test_agent_flag_off_never_offers_or_shows_it(canonical, learner,
                                                 monkeypatch):
    question, version = canonical
    trusted(question)
    flag(monkeypatch, None)
    eligible_in(monkeypatch, "python")
    session = toolkit.Session(user=learner)
    offered = toolkit.get_candidate_problems(session)
    assert question.pk not in {c["question_id"]
                               for c in offered["candidates"]}
    # Even an id forced into the offered set resolves to nothing.
    session.offered_question_ids.add(question.pk)
    for tool in (toolkit.get_problem_context, toolkit.get_tutor_context):
        with pytest.raises(toolkit.ToolError) as err:
            tool(session, question.pk)
        assert canonical_serving.WITHHELD_FLAG_OFF in str(err.value)
        assert leaked(str(err.value), version) == []
    with pytest.raises(toolkit.ToolError) as err:
        toolkit.grade_submission(session, question.pk, "python",
                                 REFERENCES["python"], runner=never_called)
    assert canonical_serving.WITHHELD_FLAG_OFF in str(err.value)
    with pytest.raises(toolkit.RecommendationRejected):
        toolkit.validate_recommendation(session, question.pk)
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
def test_agent_flag_on_offers_shows_and_grades_eligible_only(
        canonical, learner, monkeypatch):
    question, version = canonical
    trusted(question)
    flag(monkeypatch)
    eligible_in(monkeypatch, "python")
    session = toolkit.Session(user=learner)
    offered = toolkit.get_candidate_problems(session)
    assert question.pk in {c["question_id"] for c in offered["candidates"]}
    context = toolkit.get_problem_context(session, question.pk)
    assert set(context["starter_code"]) == {"python"}
    assert context["languages"] == ["python"]
    assert "Count how many entries equal target." in context["statement_html"]
    assert leaked(context, version) == []
    tutor = toolkit.get_tutor_context(session, question.pk)
    assert leaked(tutor, version) == []
    assert "Count how many" in tutor["statement_html"]
    with pytest.raises(toolkit.ToolError,
                       match=canonical_serving.LANGUAGE_NOT_CERTIFIED):
        toolkit.grade_submission(session, question.pk, "java",
                                 REFERENCES["java"], runner=never_called)
    result = toolkit.grade_submission(session, question.pk, "python",
                                      REFERENCES["python"], commit=True,
                                      runner=certification.LocalRunner())
    assert result["status"] == "accepted" and result["persisted"] is True
    row = CodeSubmission.objects.get(pk=result["submission_id"])
    assert row.question_version_id == version.pk
    assert row.adaptive_eligible is False
    assert toolkit.validate_recommendation(session, question.pk)[
        "question_id"] == question.pk


# ═════════════════════════════════════════════════════════════
# Onboarding
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("value,languages,marked", [
    (None, ("python",), False),
    ("on", (), False),
    ("on", ("javascript",), False),
    ("on", ("python",), True)])
def test_onboarding_never_marks_a_withheld_canonical_question(
        canonical, learner, monkeypatch, value, languages, marked):
    question, _version = canonical
    flag(monkeypatch, value)
    eligible_in(monkeypatch, *languages)
    ProgressionService.apply_onboarding(learner, [question.topic.name])
    assert CodeSubmission.objects.filter(
        question=question).exists() is marked


@pytest.mark.django_db
def test_progression_provenance_is_unchanged_without_canonical(
        canonical, learner, monkeypatch):
    """`apply_submission(canonical=None)` (every legacy caller) records the
    legacy provenance exactly as before."""
    from groups.services import GradeResult

    question, _version = canonical
    grade = GradeResult(stored_code="x", final_status="accepted", passed=1,
                        total=1, results=[{"time": "0.01", "memory": 1}])
    submission, _elo, _profile = ProgressionService.apply_submission(
        learner, question, "python", question.base_difficulty, grade)
    assert submission.question_version_id != _version.pk
