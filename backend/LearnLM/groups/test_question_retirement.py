"""
Questions are retired, never deleted (D-core Phase 0).

Every route that could remove a question row is closed, and each closure is
tested on its own, because they are independent locks on one door:

  * `Question.delete()`                      model refuses
  * `Question.objects.…delete()`             queryset refuses
  * deleting the topic                       PROTECT refuses
  * raw `DELETE FROM groups_question`        database trigger refuses
  * the admin                                has no Delete (or Add, or Change)

and RETIRED — the replacement — leaves every serving path.
"""

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.test import RequestFactory
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups.admin import CodeSubmissionAdmin, QuestionAdmin
from groups.models import (
    CodeSubmission, CodingPortal, Question, QuestionDeletionRefused, Topic,
    UserCodingProfile,
)

User = get_user_model()


@pytest.fixture
def topic(db):
    portal = CodingPortal.objects.create(name="Retire Portal")
    row, _ = Topic.objects.get_or_create(
        name="RetireTopic", defaults={"structure_type": "flat",
                                      "portal": portal})
    return row


@pytest.fixture
def question(topic):
    return Question.objects.create(
        id=8701, title="Keep me", content="Return it.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={}, status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")


@pytest.fixture
def history(question):
    user = User.objects.create_user(username="hist", password="pw",
                                    email="h@example.com")
    UserCodingProfile.objects.create(user=user)
    CodeSubmission.objects.create(user=user, question=question,
                                  language="python", code="x",
                                  status="accepted")
    return user


# ═════════════════════════════════════════════════════════════
# Deletion is refused by every route
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_model_refuses_delete(question, history):
    with pytest.raises(QuestionDeletionRefused, match="RETIRED"):
        question.delete()
    assert Question.objects.filter(pk=question.pk).exists()
    assert CodeSubmission.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("queryset", [
    lambda: Question.objects.all(),
    lambda: Question.objects.filter(pk=8701),
    lambda: Question.objects.exclude(pk=-1),
])
def test_the_queryset_refuses_delete(question, history, queryset):
    with pytest.raises(QuestionDeletionRefused):
        queryset().delete()
    assert Question.objects.count() == 1
    assert CodeSubmission.objects.count() == 1


@pytest.mark.django_db
def test_deleting_the_topic_is_refused(question, history):
    """`cleanup_question_bank` deleted topics and let the cascade do the
    rest; Question.topic is PROTECT now."""
    with pytest.raises(ProtectedError):
        question.topic.delete()
    assert Question.objects.count() == 1
    assert CodeSubmission.objects.count() == 1


@pytest.mark.django_db
def test_an_empty_topic_can_still_be_deleted(topic):
    """PROTECT guards questions, not topics: an empty topic is removable."""
    topic.delete()
    assert not Topic.objects.filter(pk=topic.pk).exists()


@pytest.mark.django_db
def test_raw_sql_delete_is_refused_by_the_database(question, history):
    with pytest.raises(IntegrityError, match="never deleted"):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("DELETE FROM groups_question WHERE id = %s",
                           [question.pk])
    assert Question.objects.filter(pk=question.pk).exists()
    assert CodeSubmission.objects.count() == 1


@pytest.mark.django_db
def test_every_foreign_key_to_question_is_protect():
    """
    A future CASCADE would silently re-open the hole: a deletion that gets
    past the model would take learner history with it.
    """
    from django.apps import apps
    from django.db import models as dj

    cascading = [
        f"{model.__name__}.{field.name}"
        for model in apps.get_models()
        for field in model._meta.fields
        if isinstance(field, dj.ForeignKey)          # incl. OneToOneField
        and field.related_model is Question
        and field.remote_field.on_delete is not dj.PROTECT
    ]
    assert cascading == []


@pytest.mark.django_db
def test_question_topic_is_protect():
    from django.db import models as dj

    assert Question._meta.get_field("topic").remote_field.on_delete is \
        dj.PROTECT


# ═════════════════════════════════════════════════════════════
# RETIRED leaves every serving path
# ═════════════════════════════════════════════════════════════

@pytest.fixture
def retired(question):
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_RETIRED)
    question.refresh_from_db()
    return question


@pytest.mark.django_db
def test_a_retired_question_is_not_servable(retired):
    assert not coding_views._servable_questions().filter(
        pk=retired.pk).exists()
    assert coding_views._servable_question(retired.pk) is None


@pytest.mark.django_db
def test_a_retired_question_cannot_be_submitted(retired, history,
                                                monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        lambda *a, **k: {"status_id": 3, "stdout": "1"})
    client = APIClient()
    client.force_authenticate(user=history)

    response = client.post(reverse("code-submit"), {
        "problem_id": retired.pk, "code": "x", "language": "python",
    }, format="json")

    assert response.status_code == 409
    assert CodeSubmission.objects.count() == 1          # only the fixture's


@pytest.mark.django_db
def test_a_retired_question_is_never_adaptive_eligible(retired):
    assert retired.trust_state == Question.TRUST_ORACLE_VERIFIED
    assert retired.is_adaptive_eligible is False
    assert retired.adaptive_eligible_for("python") is False
    assert not Question.objects.filter(
        Question.adaptive_eligible_q(), pk=retired.pk).exists()


@pytest.mark.django_db
def test_the_agent_never_offers_a_retired_question(retired, history):
    from groups.agent import tools as toolkit

    offered = toolkit.get_candidate_problems(toolkit.Session(user=history))
    assert retired.pk not in {row["question_id"]
                              for row in offered["candidates"]}


# ═════════════════════════════════════════════════════════════
# The admin is view-only for questions and submissions
# ═════════════════════════════════════════════════════════════

@pytest.fixture
def staff_request(db):
    admin_user = User.objects.create_superuser(
        username="root", password="pw", email="root@example.com")
    request = RequestFactory().get("/admin/")
    request.user = admin_user
    return request


@pytest.mark.django_db
def test_the_question_admin_cannot_add_change_or_delete(staff_request,
                                                        question):
    admin = QuestionAdmin(Question, AdminSite())
    assert admin.has_add_permission(staff_request) is False
    assert admin.has_change_permission(staff_request, question) is False
    assert admin.has_delete_permission(staff_request, question) is False
    assert admin.has_view_permission(staff_request, question) is True


@pytest.mark.django_db
def test_verified_language_and_every_field_are_read_only_in_the_admin():
    admin = QuestionAdmin(Question, AdminSite())
    editable = {f.name for f in Question._meta.concrete_fields
                if f.editable and not f.primary_key}
    assert "verified_language" in admin.readonly_fields
    assert editable <= set(admin.readonly_fields)


@pytest.mark.django_db
def test_the_submission_admin_is_view_only(staff_request):
    admin = CodeSubmissionAdmin(CodeSubmission, AdminSite())
    assert admin.has_add_permission(staff_request) is False
    assert admin.has_change_permission(staff_request) is False
    assert admin.has_delete_permission(staff_request) is False
