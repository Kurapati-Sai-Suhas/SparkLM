"""
QP-G91 S10: with SPARKLM_CANONICAL_SERVING off — and with it on, while no
question is canonical-current — every legacy path is byte-identical to
QP-G90. Proven three ways: the serving queryset's SQL is the SQL of before,
the served set is the set of before, and the learner-facing responses of
next-problem, Run and Submit are equal with the flag unset, `off` and `on`.
"""
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups import canonical_serving, deliverability
from groups.models import (
    CodingPortal, Question, Topic, UserCodingProfile, VersionActivation,
)

User = get_user_model()
FLAG = canonical_serving.ENV_FLAG


def qpg90_servable_questions():
    """`_servable_questions()` exactly as QP-G90 shipped it (2f7efc9)."""
    deliverable = Question.objects.exclude(
        content__icontains=Question.PLACEHOLDER_MARKER
    ).exclude(hidden_test_cases=[]).exclude(hidden_test_cases__isnull=True)
    deliverable = deliverable.exclude(
        status__in=coding_views.NOT_SERVABLE_STATUSES)
    return deliverable.exclude(
        pk__in=deliverability.undeliverable_ids(deliverable))


@pytest.fixture
def bank(db):
    portal = CodingPortal.objects.create(name="G91 Equivalence Portal")
    topic, _ = Topic.objects.get_or_create(
        name="G91EqTopic", defaults={"structure_type": "flat",
                                     "portal": portal})
    suite = [{"stdin": "1", "expected_output": "1"}]
    rows = [
        Question.objects.create(title="ok draft", content="Echo.",
                                topic=topic, base_difficulty=1200.0,
                                hidden_test_cases=suite,
                                status=Question.STATUS_DRAFT),
        Question.objects.create(title="ok published", content="Echo.",
                                topic=topic, base_difficulty=1300.0,
                                hidden_test_cases=suite,
                                status=Question.STATUS_PUBLISHED),
        Question.objects.create(title="empty suite", content="Echo.",
                                topic=topic, base_difficulty=1200.0,
                                hidden_test_cases=[],
                                status=Question.STATUS_DRAFT),
        Question.objects.create(title="placeholder",
                                content=Question.PLACEHOLDER_MARKER,
                                topic=topic, base_difficulty=1200.0,
                                hidden_test_cases=suite,
                                status=Question.STATUS_DRAFT),
        Question.objects.create(title="blocked", content="Echo.",
                                topic=topic, base_difficulty=1200.0,
                                hidden_test_cases=suite,
                                status=Question.STATUS_BLOCKED),
    ]
    return topic, rows


@pytest.mark.django_db
@pytest.mark.parametrize("value", [None, "off", "true", "on"])
def test_the_serving_query_is_the_qpg90_query(bank, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, value)
    assert not VersionActivation.objects.exists()
    now, before = coding_views._servable_questions(), \
        qpg90_servable_questions()
    assert str(now.query) == str(before.query)
    assert sorted(now.values_list("pk", flat=True)) == \
        sorted(before.values_list("pk", flat=True))
    _topic, rows = bank
    assert sorted(now.values_list("pk", flat=True)) == \
        sorted([rows[0].pk, rows[1].pk])


@pytest.mark.django_db
def test_restrict_returns_the_same_object_when_nothing_is_canonical(bank):
    legacy = qpg90_servable_questions()
    assert canonical_serving.restrict(legacy) is legacy


def responses(monkeypatch, value, user_suffix):
    """Next problem, Run and Submit for a fresh learner, flag = value."""
    if value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, value)
    user = User.objects.create_user(username=f"g91eq-{user_suffix}",
                                    password="pw",
                                    email=f"g91eq-{user_suffix}@example.test")
    UserCodingProfile.objects.create(user=user)
    client = APIClient()
    client.force_authenticate(user=user)
    sent = []

    def runner(source, language, stdin=""):
        sent.append((source, language, stdin))
        return {"status": {"id": 3, "description": "Accepted"},
                "status_id": 3, "stdout": "1\n", "stderr": "",
                "compile_output": "", "time": "0.01", "memory": 900}

    monkeypatch.setattr(coding_views, "_run_on_judge0", runner)
    nxt = client.get(reverse("code-next-problem"), {"topic": "G91EqTopic"})
    qid = int(nxt.data["id"])
    ran = client.post(reverse("code-run"), {
        "problem_id": qid, "code": "print(input())", "language": "python",
        "stdin": "1"}, format="json")
    sub = client.post(reverse("code-submit"), {
        "problem_id": qid, "code": "print(input())",
        "language": "python"}, format="json")
    body = dict(sub.data)
    body.pop("submission_id")
    return (nxt.status_code, dict(nxt.data), ran.status_code,
            dict(ran.data), sub.status_code, body, sent)


@pytest.mark.django_db
def test_legacy_responses_are_identical_whatever_the_flag(bank, monkeypatch):
    unset = responses(monkeypatch, None, "a")
    off = responses(monkeypatch, "off", "b")
    on = responses(monkeypatch, "on", "c")
    assert unset == off == on
    assert unset[0] == unset[2] == unset[4] == 200
    assert "canonical_version" not in unset[1]
    assert "run_mode" not in unset[3]


@pytest.mark.django_db
def test_a_canonical_current_question_leaves_legacy_results_untouched(
        bank, monkeypatch, django_user_model):
    from groups.models import QuestionVersion

    monkeypatch.delenv(FLAG, raising=False)
    _topic, rows = bank
    before = sorted(qpg90_servable_questions().values_list("pk", flat=True))
    # A canonical version activated on the published row: only it leaves.
    staff = django_user_model.objects.create_user(
        username="g91eq-staff", password="pw", email="s@example.test",
        is_staff=True)
    version = QuestionVersion.objects.create(
        question=rows[1], number=1, digest="0" * 64, manifest={},
        origin=QuestionVersion.ORIGIN_PIPELINE, change_classes=[],
        change_detail={}, created_by_label="g91")
    VersionActivation.objects.create(question=rows[1], version=version,
                                     activated_by=staff, reason="g91")
    after = sorted(coding_views._servable_questions().values_list(
        "pk", flat=True))
    assert after == [pk for pk in before if pk != rows[1].pk]
