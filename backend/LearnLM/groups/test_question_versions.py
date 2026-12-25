"""
Question versions and content-addressed artifacts (D-core Phase 3).

A version is a photograph: it never writes the question, never changes once
recorded, and a submission is linked to it only when it IS what was graded.
"""

import hashlib
import threading
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups import change_impact
from groups import question_versions as qv
from groups.management.commands import _preimage_ops as ops
from groups.models import (
    Artifact, CodeSubmission, CodingPortal, OracleExecution, Question,
    QuestionVersion, QuestionVersionArtifact, ReferenceSolution, Topic,
    UserCodingProfile,
)

User = get_user_model()


def make_question(**fields):
    portal = CodingPortal.objects.create(name=f"V Portal {uuid.uuid4().hex[:6]}")
    topic, _ = Topic.objects.get_or_create(
        name="VersionTopic", defaults={"structure_type": "flat",
                                       "portal": portal})
    defaults = dict(
        title="Echo", content="Return the input.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        boilerplate_code={"python": "class Solution:\n    def solve(self, x):"
                                    "\n        pass\n"},
        hidden_wrapper_code={})
    defaults.update(fields)
    return Question.objects.create(**defaults)


@pytest.fixture
def question(db):
    return make_question()


def snapshot(question):
    return qv.snapshot_legacy(question, label="test")


# ═════════════════════════════════════════════════════════════
# Recording
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_first_snapshot_records_every_legacy_part(question):
    version, created = snapshot(question)

    assert created and version.number == 1 and version.parent is None
    assert version.origin == QuestionVersion.ORIGIN_LEGACY_SNAPSHOT
    roles = {(link.role, link.language) for link in
             QuestionVersionArtifact.objects.filter(version=version)}
    assert {("legacy_content", ""), ("legacy_cases", ""),
            ("legacy_contract", ""), ("legacy_boilerplate", "python"),
            ("educational_metadata", "")} <= roles
    assert {lang for role, lang in roles if role == "harness"} == \
        {"python", "java", "cpp", "c", "javascript"}
    assert version.digest == qv.manifest_digest(version.manifest)


@pytest.mark.django_db
def test_artifacts_are_content_addressed(question):
    version, _ = snapshot(question)
    for link in QuestionVersionArtifact.objects.filter(version=version):
        artifact = Artifact.objects.get(digest=link.artifact_id)
        assert artifact.digest == hashlib.sha256(
            artifact.content.encode("utf-8")).hexdigest()


@pytest.mark.django_db
def test_identical_content_is_stored_once(question):
    other = make_question(title="Echo 2")
    snapshot(question)
    before = Artifact.objects.count()
    snapshot(other)
    # Only the educational metadata (the title) differs; the shared harness,
    # cases, contract and starter artifacts are reused.
    assert Artifact.objects.count() == before + 1


@pytest.mark.django_db
def test_an_unchanged_question_is_not_versioned_twice(question):
    first, _ = snapshot(question)
    second, created = snapshot(question)
    assert not created and second.pk == first.pk
    assert QuestionVersion.objects.filter(question=question).count() == 1


@pytest.mark.django_db
def test_a_snapshot_never_writes_the_question(question):
    before = Question.objects.filter(pk=question.pk).values().get()
    snapshot(question)
    assert Question.objects.filter(pk=question.pk).values().get() == before


@pytest.mark.django_db
@pytest.mark.parametrize("field,value,expected", [
    ("content", "Return the input, reversed.", change_impact.CANONICAL),
    ("hidden_test_cases", [{"stdin": "2", "expected_output": "2"}],
     change_impact.TEST_SUITE),
    ("execution_contract_version", "v2", change_impact.CANONICAL),
    ("boilerplate_code", {"python": "class Solution:\n    pass\n"},
     change_impact.LANGUAGE_BINDING),
    ("hidden_wrapper_code", {"python": "W\n{user_code}\n"},
     change_impact.HARNESS),
    ("title", "Echo, renamed", change_impact.EDUCATIONAL_METADATA),
])
def test_a_change_creates_a_child_version_with_computed_classes(
        question, field, value, expected):
    v1, _ = snapshot(question)
    Question.objects.filter(pk=question.pk).update(**{field: value})
    question.refresh_from_db()

    v2, created = snapshot(question)

    assert created and v2.number == 2 and v2.parent_id == v1.pk
    assert expected in v2.change_classes, v2.change_classes


@pytest.mark.django_db
def test_a_rollback_is_a_new_version_never_a_rewrite(question):
    v1, _ = snapshot(question)
    original = question.content
    Question.objects.filter(pk=question.pk).update(content="changed")
    question.refresh_from_db()
    v2, _ = snapshot(question)
    Question.objects.filter(pk=question.pk).update(content=original)
    question.refresh_from_db()

    v3, created = snapshot(question)

    assert created and v3.number == 3 and v3.parent_id == v2.pk
    assert v3.digest == v1.digest              # same content, new version
    assert QuestionVersion.objects.filter(question=question).count() == 3


@pytest.mark.django_db
def test_an_unbuildable_harness_is_photographed_not_skipped(db):
    broken = make_question(execution_contract_version="v9")
    version, _ = snapshot(broken)
    assert version.manifest["harness_errors"]


@pytest.mark.django_db(transaction=True)
def test_concurrent_snapshots_of_one_question_create_one_version():
    question = make_question()
    errors = []

    def worker():
        try:
            qv.snapshot_legacy(question, label="race")
        except Exception as exc:                           # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert errors == []
    assert QuestionVersion.objects.filter(question=question).count() == 1


# ═════════════════════════════════════════════════════════════
# The database keeps versions immutable
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("statement", [
    "UPDATE groups_questionversion SET digest = 'x' WHERE id = %(version)s",
    "DELETE FROM groups_questionversion WHERE id = %(version)s",
    "UPDATE groups_artifact SET content = 'x' WHERE digest = %(artifact)s",
    "DELETE FROM groups_questionversionartifact WHERE version_id = %(version)s",
])
def test_versions_artifacts_and_links_are_append_only(question, statement):
    version, _ = snapshot(question)
    artifact = QuestionVersionArtifact.objects.filter(
        version=version).first().artifact_id
    with pytest.raises(IntegrityError, match="append-only"):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(statement, {"version": version.pk,
                                       "artifact": artifact})


@pytest.mark.django_db
def test_an_artifact_cannot_be_mislabelled():
    with pytest.raises(IntegrityError), transaction.atomic():
        Artifact.objects.create(digest="0" * 64, kind=Artifact.KIND_HARNESS,
                                media_type="text/plain", content="x",
                                size_bytes=1)


@pytest.mark.django_db
def test_only_the_first_version_has_no_parent(question):
    with pytest.raises(IntegrityError), transaction.atomic():
        QuestionVersion.objects.create(
            question=question, number=2, parent=None, digest="d",
            manifest={}, origin=QuestionVersion.ORIGIN_LEGACY_SNAPSHOT)


# ═════════════════════════════════════════════════════════════
# Submissions are linked only to the version that ran
# ═════════════════════════════════════════════════════════════

@pytest.fixture
def learner(db):
    user = User.objects.create_user(username="ver", password="pw",
                                    email="ver@example.com")
    UserCodingProfile.objects.create(user=user)
    return user


def submit(user, question, monkeypatch):
    monkeypatch.setattr(coding_views, "_run_on_judge0", lambda *a, **k: {
        "status_id": 3, "status": "Accepted", "stdout": "1"})
    client = APIClient()
    client.force_authenticate(user=user)
    response = client.post(reverse("code-submit"), {
        "problem_id": question.pk, "language": "python",
        "code": "class Solution:\n    def solve(self, x):\n        return x\n",
    }, format="json")
    assert response.status_code == 200, response.data
    return CodeSubmission.objects.get(pk=response.data["submission_id"])


@pytest.mark.django_db
def test_a_submission_links_the_version_it_was_graded_against(
        question, learner, monkeypatch):
    version, _ = snapshot(question)
    assert submit(learner, question, monkeypatch).question_version == version


@pytest.mark.django_db
def test_content_edited_after_the_snapshot_links_nothing(
        question, learner, monkeypatch):
    snapshot(question)
    Question.objects.filter(pk=question.pk).update(
        content="Return the input. (Edited.)")
    question.refresh_from_db()

    assert submit(learner, question, monkeypatch).question_version is None


@pytest.mark.django_db
def test_without_any_version_the_link_is_null(question, learner,
                                              monkeypatch):
    assert submit(learner, question, monkeypatch).question_version is None


# ═════════════════════════════════════════════════════════════
# Evidence references versions, immutably
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_oracle_evidence_cannot_be_reattributed(question):
    from groups import provenance

    operator = User.objects.create_user(username="vop", password="pw",
                                        email="vop@example.com",
                                        is_staff=True)
    reference = ReferenceSolution.objects.create(
        question=question, language="python",
        source_code="class Solution:\n    def solve(self, x):\n"
                    "        return x\n")
    reference.submit_for_review()
    reference.approve(by=operator)
    version, _ = snapshot(question)
    execution = provenance.record_execution(
        question=question, reference=reference, stdin="1",
        produced_output="1", status=OracleExecution.STATUS_SUCCESS,
        execution_contract_version="v1")
    for column, value in (("question_version_id", version.pk),
                          ("source_class", "'H'")):
        with pytest.raises(IntegrityError, match="append-only"):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    f"UPDATE groups_oracleexecution SET {column} = {value} "
                    f"WHERE id = %s", [execution.pk])


# ═════════════════════════════════════════════════════════════
# The commands
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_version_command_is_a_dry_run_by_default(question, capsys):
    call_command("question_versions", "--question", str(question.pk))
    assert "would create v1" in capsys.readouterr().out
    assert not QuestionVersion.objects.exists()


@pytest.mark.django_db
def test_the_version_command_records_with_apply(question, django_user_model):
    # GR-199 (QP-G96): --apply is attributed on every database.
    operator = django_user_model.objects.create_user(
        username="qv-operator", password="pw", is_staff=True)
    call_command("question_versions", "--question", str(question.pk),
                 "--apply", "--operator", operator.username)
    assert QuestionVersion.objects.filter(question=question).count() == 1
    assert QuestionVersion.objects.get(
        question=question).created_by_id == operator.pk


@pytest.mark.django_db
def test_the_version_command_refuses_to_write_production(question,
                                                         monkeypatch):
    monkeypatch.setattr(ops, "describe_target", lambda alias: {
        "database": ops.PRODUCTION_DATABASE, "role": "x",
        "server_version": "x", "is_production": True})
    with pytest.raises(CommandError, match="production"):
        call_command("question_versions", "--question", str(question.pk),
                     "--apply")
    assert not QuestionVersion.objects.exists()


@pytest.mark.django_db
def test_the_trust_report_explains_and_writes_nothing(question, capsys):
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED,
        verified_language="python")
    question.refresh_from_db()
    snapshot(question)
    counts = (QuestionVersion.objects.count(), Artifact.objects.count())

    call_command("question_trust_report", "--question", str(question.pk),
                 "--language", "python")

    out = capsys.readouterr().out
    assert "legacy-eligible=True" in out           # the legacy rule, intact
    assert "NOT_CANONICAL" in out and "NOT_ELIGIBLE" in out
    assert (QuestionVersion.objects.count(), Artifact.objects.count()) == \
        counts
