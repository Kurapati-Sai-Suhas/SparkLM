"""
QP-G94 Agent C, task 3 (GR-150 / review E-12): with the flag ON,
`canonical_serving.restrict` re-added canonical questions WITHOUT the
deliverability quarantines every served question passes. A canonical
question that fails one — a placeholder statement, or a declared structure
its contract cannot build (`deliverability.undeliverable_ids`, M17) — or is
BLOCKED/RETIRED (GR-124) is now withheld on EVERY path, flag OFF and ON:
list / next-problem (Traffic Cop, detail), Run, Submit, onboarding, agent
candidates, problem context, tutor context, grade_submission and
recommendation validation. Hidden tests, references and the harness never
leak. A deliverable control proves the tests are not vacuous.

The eligibility predicate is replaced by a fake (the WIRING is tested);
`SPARKLM_CANONICAL_SERVING` is set per test only (D6: default OFF).
"""
import pytest

import groups.coding_views as coding_views
from groups import canonical_serving, deliverability
from groups.agent import tools as toolkit
from groups.models import (
    CodeSubmission, Question, RecommendationLog, UserCodingProfile,
)
from groups.services import ProgressionService
from groups import test_qpg91_serving_paths as paths
from groups.test_qpg90_canonical_lifecycle import REFERENCES

people = paths.people
question = paths.question
canonical = paths.canonical
learner = paths.learner
client = paths.client

TREE_STARTER = ("class Solution:\n"
                "    def isSameTree(self, p: TreeNode | None, "
                "q: TreeNode | None) -> bool:\n        pass\n")


def make_undeliverable(question, how):
    if how == "placeholder":
        Question.objects.filter(pk=question.pk).update(
            content=f"<p>{Question.PLACEHOLDER_MARKER} problem.</p>")
    elif how == "structural":
        Question.objects.filter(pk=question.pk).update(
            boilerplate_code={"python": TREE_STARTER},
            execution_contract_version="v1")
    elif how in (Question.STATUS_BLOCKED, Question.STATUS_RETIRED):
        Question.objects.filter(pk=question.pk).update(status=how)
    question.refresh_from_db()


HOW = ["placeholder", "structural", Question.STATUS_BLOCKED,
       Question.STATUS_RETIRED]


def expected_code(how, flag_value):
    if flag_value is None:
        return canonical_serving.WITHHELD_FLAG_OFF
    if how in (Question.STATUS_BLOCKED, Question.STATUS_RETIRED):
        return canonical_serving.STATUS_NOT_SERVABLE
    return canonical_serving.NOT_DELIVERABLE


def trusted(question):
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED,
        verified_language="python")
    question.refresh_from_db()


@pytest.mark.django_db
def test_the_structural_fixture_is_really_undeliverable(canonical):
    question, _version = canonical
    make_undeliverable(question, "structural")
    assert deliverability.undeliverable_ids(
        Question.objects.filter(pk=question.pk)) == [question.pk]


# ═════════════════════════════════════════════════════════════
# The predicate: restrict / _servable_questions / serving_for
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("flag_value", [None, "on"])
def test_restrict_never_re_adds_an_undeliverable_canonical_question(
        canonical, monkeypatch, how, flag_value):
    question, _version = canonical
    paths.flag(monkeypatch, flag_value)
    calls = paths.eligible_in(monkeypatch, "python", "javascript")
    make_undeliverable(question, how)
    assert not coding_views._servable_questions().filter(
        pk=question.pk).exists()
    assert coding_views._servable_question(question.pk) is None
    assert canonical_serving.withheld_code(question.pk) == \
        expected_code(how, flag_value)
    # A quarantine is decided before any eligibility is evaluated.
    assert calls == []


@pytest.mark.django_db
def test_control_a_deliverable_canonical_question_is_served(canonical,
                                                            monkeypatch):
    question, _version = canonical
    paths.flag(monkeypatch)
    paths.eligible_in(monkeypatch, "python")
    assert coding_views._servable_question(question.pk) is not None
    assert canonical_serving.withheld_code(question.pk) is None


@pytest.mark.django_db
def test_only_the_undeliverable_question_leaves_the_set(
        canonical, monkeypatch, people, tmp_path, django_user_model):
    """Two canonical-current questions; one fails deliverability."""
    from groups.models import Topic, VersionActivation
    from groups.test_qpg90_canonical_lifecycle import record

    question, _version = canonical
    other = Question.objects.create(
        title="Other", content="<p>Other.</p>", topic=question.topic,
        base_difficulty=1200.0, boilerplate_code={}, hidden_test_cases=[],
        hidden_wrapper_code={}, status=Question.STATUS_DRAFT)
    version = record(other, people, tmp_path, name="other",
                     spec=paths.sample_spec())
    VersionActivation.objects.create(question=other, version=version,
                                     activated_by=people["approver"],
                                     reason="g94 C second")
    paths.flag(monkeypatch)
    paths.eligible_in(monkeypatch, "python")
    served = set(coding_views._servable_questions().filter(
        pk__in=[question.pk, other.pk]).values_list("pk", flat=True))
    assert served == {question.pk, other.pk}
    make_undeliverable(question, "placeholder")
    served = set(coding_views._servable_questions().filter(
        pk__in=[question.pk, other.pk]).values_list("pk", flat=True))
    assert served == {other.pk}
    assert Topic.objects.filter(pk=question.topic_id).exists()


# ═════════════════════════════════════════════════════════════
# Every learner path
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("flag_value", [None, "on"])
def test_next_run_submit_never_serve_it(canonical, client, monkeypatch,
                                        how, flag_value):
    question, version = canonical
    paths.flag(monkeypatch, flag_value)
    paths.eligible_in(monkeypatch, "python")
    make_undeliverable(question, how)
    sent = []
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        paths.recording_runner(sent))

    nxt = paths.next_problem(client, question)
    assert nxt.status_code == 200
    assert nxt.data.get("id") != str(question.pk)
    assert paths.leaked(nxt.data, version) == []
    assert not RecommendationLog.objects.filter(
        problem_id=str(question.pk)).exists()

    ran = paths.run(client, question, code=REFERENCES["python"])
    assert ran.status_code == 200
    # Degrades to the unknown-id scratchpad: the learner's source as
    # written, never the version's harness or the legacy wrapper.
    assert sent == [(REFERENCES["python"].strip(), "python", "1")] or \
        sent == [(REFERENCES["python"], "python", "1")]
    assert "run_mode" not in ran.data
    assert paths.leaked(ran.data, version) == []

    monkeypatch.setattr(coding_views, "_run_on_judge0", paths.never_called)
    sub = paths.submit(client, question)
    assert sub.status_code == 409
    assert sub.data["detail"] == "question_not_gradable"
    assert sub.data["reason"] == expected_code(how, flag_value)
    assert paths.leaked(sub.data, version) == []
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("how", HOW)
def test_onboarding_never_marks_it(canonical, learner, monkeypatch, how):
    question, _version = canonical
    paths.flag(monkeypatch)
    paths.eligible_in(monkeypatch, "python")
    make_undeliverable(question, how)
    ProgressionService.apply_onboarding(learner, [question.topic.name])
    assert not CodeSubmission.objects.filter(question=question).exists()


@pytest.mark.django_db
def test_onboarding_control_marks_a_deliverable_one(canonical, learner,
                                                    monkeypatch):
    question, _version = canonical
    paths.flag(monkeypatch)
    paths.eligible_in(monkeypatch, "python")
    ProgressionService.apply_onboarding(learner, [question.topic.name])
    assert CodeSubmission.objects.filter(question=question).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("how", ["placeholder", "structural"])
@pytest.mark.parametrize("flag_value", [None, "on"])
def test_agent_paths_never_offer_show_or_grade_it(canonical, learner,
                                                  monkeypatch, how,
                                                  flag_value):
    question, version = canonical
    # Content first: the F1 guard freezes a trusted question's content.
    make_undeliverable(question, how)
    trusted(question)
    paths.flag(monkeypatch, flag_value)
    paths.eligible_in(monkeypatch, "python")
    session = toolkit.Session(user=learner)
    offered = toolkit.get_candidate_problems(session)
    assert question.pk not in {c["question_id"]
                               for c in offered["candidates"]}
    session.offered_question_ids.add(question.pk)
    code = expected_code(how, flag_value)
    for tool in (toolkit.get_problem_context, toolkit.get_tutor_context):
        with pytest.raises(toolkit.ToolError) as err:
            tool(session, question.pk)
        assert code in str(err.value)
        assert paths.leaked(str(err.value), version) == []
    with pytest.raises(toolkit.ToolError) as err:
        toolkit.grade_submission(session, question.pk, "python",
                                 REFERENCES["python"], commit=True,
                                 runner=paths.never_called)
    assert code in str(err.value)
    with pytest.raises(toolkit.RecommendationRejected):
        toolkit.validate_recommendation(session, question.pk)
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
def test_agent_control_serves_a_deliverable_one(canonical, learner,
                                                monkeypatch):
    question, version = canonical
    trusted(question)
    paths.flag(monkeypatch)
    paths.eligible_in(monkeypatch, "python")
    session = toolkit.Session(user=learner)
    offered = toolkit.get_candidate_problems(session)
    assert question.pk in {c["question_id"] for c in offered["candidates"]}
    context = toolkit.get_problem_context(session, question.pk)
    assert paths.leaked(context, version) == []
    assert toolkit.validate_recommendation(session, question.pk)[
        "question_id"] == question.pk


@pytest.mark.django_db
def test_learner_profile_untouched_by_refusals(canonical, client, learner,
                                               monkeypatch):
    question, _version = canonical
    paths.flag(monkeypatch)
    paths.eligible_in(monkeypatch, "python")
    make_undeliverable(question, "placeholder")
    before = UserCodingProfile.objects.get(user=learner).elo_rating
    monkeypatch.setattr(coding_views, "_run_on_judge0", paths.never_called)
    assert paths.submit(client, question).status_code == 409
    assert UserCodingProfile.objects.get(user=learner).elo_rating == before
