"""
D-core pre-PR audit: the integrity guards of migration 0058.

Each test tries to produce an invalid state through BOTH the ORM and raw SQL,
because the guard's claim is that no pathway — command, shell, script, data
migration — gets past it.
"""

import hashlib
import json
import uuid

import pytest
from django.db import IntegrityError, connection, transaction

from groups import question_versions as qv
from groups.models import (
    Artifact, CodingPortal, Question, QuestionVersion, QuestionVersionArtifact,
    Topic,
)

PYTHON = ("class Solution:\n    def solve(self, x: int) -> int:\n"
          "        pass\n")


def make_question(**fields):
    portal = CodingPortal.objects.create(name=f"G {uuid.uuid4().hex[:6]}")
    topic, _ = Topic.objects.get_or_create(
        name="GuardTopic", defaults={"structure_type": "flat",
                                     "portal": portal})
    defaults = dict(title="Guarded", content="Return x.", topic=topic,
                    base_difficulty=1200.0,
                    hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
                    boilerplate_code={"python": PYTHON},
                    hidden_wrapper_code={})
    defaults.update(fields)
    return Question.objects.create(**defaults)


@pytest.fixture
def trusted(db):
    return make_question(status=Question.STATUS_PUBLISHED,
                         trust_state=Question.TRUST_ORACLE_VERIFIED,
                         verified_language="python")


def refused():
    return pytest.raises(IntegrityError, match="audit F1")


# ═════════════════════════════════════════════════════════════
# F1 — a trusted question's graded content is frozen
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("field,value", [
    ("hidden_test_cases", [{"stdin": "1", "expected_output": "2"}]),
    ("content", "Return x, plus one."),
    ("boilerplate_code", {"python": PYTHON.replace("x: int", "y: int")}),
    ("hidden_wrapper_code", {"python": "W\n{user_code}\n"}),
    ("execution_contract_version", "v2"),
    ("verified_language", "java"),
])
def test_trusted_graded_content_cannot_change(trusted, field, value):
    with refused(), transaction.atomic():
        Question.objects.filter(pk=trusted.pk).update(**{field: value})
    trusted.refresh_from_db()
    assert trusted.trust_state == Question.TRUST_ORACLE_VERIFIED


@pytest.mark.django_db
def test_a_column_scoped_save_like_every_writer_uses_is_refused(trusted):
    # The pipeline writers' shape: lock, assign one column, save it alone.
    trusted.hidden_test_cases = [{"stdin": "9", "expected_output": "9"}]
    with refused(), transaction.atomic():
        trusted.save(update_fields=["hidden_test_cases"])


@pytest.mark.django_db
def test_raw_sql_is_refused_too(trusted):
    with refused(), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("UPDATE groups_question SET content = 'x' "
                       "WHERE id = %s", [trusted.pk])


@pytest.mark.django_db
def test_an_equal_value_is_not_a_change(trusted):
    # jsonb compares by value: a rewrite of the same suite is not an edit.
    Question.objects.filter(pk=trusted.pk).update(
        hidden_test_cases=list(trusted.hidden_test_cases))


@pytest.mark.django_db
@pytest.mark.parametrize("field,value", [
    ("title", "Renamed"),
    ("status", Question.STATUS_RETIRED),
    ("base_difficulty", 1500.0),
])
def test_non_graded_fields_of_a_trusted_question_may_change(
        trusted, field, value):
    Question.objects.filter(pk=trusted.pk).update(**{field: value})


@pytest.mark.django_db
def test_demote_then_repair_is_the_allowed_order(trusted):
    Question.objects.filter(pk=trusted.pk).update(
        trust_state=Question.TRUST_UNVERIFIED, verified_language=None)
    Question.objects.filter(pk=trusted.pk).update(
        hidden_test_cases=[{"stdin": "1", "expected_output": "2"}])


@pytest.mark.django_db
def test_dropping_trust_in_the_same_statement_is_allowed(trusted):
    Question.objects.filter(pk=trusted.pk).update(
        trust_state=Question.TRUST_UNVERIFIED, verified_language=None,
        content="Edited while demoting.")


@pytest.mark.django_db
def test_an_untrusted_question_is_unaffected(db):
    question = make_question()
    Question.objects.filter(pk=question.pk).update(content="Edited.")


# ═════════════════════════════════════════════════════════════
# F5 — lineage: v(n) descends from v(n-1) of the same question
# ═════════════════════════════════════════════════════════════

def bare_version(question, number, parent=None, manifest=None):
    return QuestionVersion.objects.create(
        question=question, number=number, parent=parent,
        digest=uuid.uuid4().hex, manifest=manifest or {},
        origin=QuestionVersion.ORIGIN_LEGACY_SNAPSHOT)


def lineage_refused():
    return pytest.raises(IntegrityError, match="audit F5|parent")


@pytest.mark.django_db
def test_a_version_cannot_descend_from_another_questions_version(db):
    one, other = make_question(), make_question(title="Other")
    v1_other = bare_version(other, 1)
    bare_version(one, 1)
    with lineage_refused(), transaction.atomic():
        bare_version(one, 2, parent=v1_other)


@pytest.mark.django_db
def test_a_version_cannot_skip_a_number(db):
    question = make_question()
    v1 = bare_version(question, 1)
    with lineage_refused(), transaction.atomic():
        bare_version(question, 3, parent=v1)


@pytest.mark.django_db
def test_version_two_cannot_exist_without_version_one(db):
    question = make_question()
    with lineage_refused(), transaction.atomic(), \
            connection.cursor() as cursor:
        # A parent id that does not exist yet: the FK is deferred, the
        # lineage check is not — the forward reference a cycle needs.
        cursor.execute(
            "INSERT INTO groups_questionversion (question_id, number, "
            "parent_id, digest, manifest, origin, change_classes, "
            "change_detail, created_by_label, created_at) VALUES "
            "(%s, 2, 999999999, 'd', '{}', 'PIPELINE', '[]', '{}', '', now())",
            [question.pk])


@pytest.mark.django_db
def test_two_version_twos_are_refused(db):
    question = make_question()
    v1 = bare_version(question, 1)
    bare_version(question, 2, parent=v1)
    with pytest.raises(IntegrityError), transaction.atomic():
        bare_version(question, 2, parent=v1)


@pytest.mark.django_db
def test_the_version_writer_still_builds_a_valid_chain(db):
    question = make_question()
    v1, _ = qv.snapshot_legacy(question, label="t")
    Question.objects.filter(pk=question.pk).update(content="changed")
    question.refresh_from_db()
    v2, created = qv.snapshot_legacy(question, label="t")
    assert created and v2.parent_id == v1.pk and v2.number == 2


# ═════════════════════════════════════════════════════════════
# F6 — links are exactly the manifest
# ═════════════════════════════════════════════════════════════

def artifact(content):
    digest = hashlib.sha256(content.encode()).hexdigest()
    Artifact.objects.get_or_create(digest=digest, defaults=dict(
        kind=Artifact.KIND_PROBLEM_SPEC, media_type="application/json",
        content=content, size_bytes=len(content)))
    return digest


@pytest.mark.django_db
def test_a_link_absent_from_the_manifest_is_refused(db):
    question = make_question()
    version, _ = qv.snapshot_legacy(question, label="t")
    digest = artifact(json.dumps({"x": 1}))
    with pytest.raises(IntegrityError, match="audit F6"), \
            transaction.atomic():
        QuestionVersionArtifact.objects.create(
            version=version, role="problem_spec", artifact_id=digest)


@pytest.mark.django_db
def test_a_version_cannot_commit_with_an_unlinked_manifest_entry(db):
    question = make_question()
    digest = artifact(json.dumps({"y": 2}))
    with pytest.raises(IntegrityError, match="audit F6"), \
            transaction.atomic():
        bare_version(question, 1, manifest={"artifacts": [
            {"role": "problem_spec", "language": "", "digest": digest}]})
        with connection.cursor() as cursor:
            # What COMMIT would do: run the deferred check now.
            cursor.execute("SET CONSTRAINTS "
                           "groups_questionversion_complete_trg IMMEDIATE")


@pytest.mark.django_db
def test_a_complete_version_passes_the_commit_check(db):
    question = make_question()
    with transaction.atomic():
        qv.snapshot_legacy(question, label="t")
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS "
                           "groups_questionversion_complete_trg IMMEDIATE")


# ═════════════════════════════════════════════════════════════
# F17 — evidence and submissions link only their own question's version
# F18 — certification names a runtime of its own language
# ═════════════════════════════════════════════════════════════

def cross_refused():
    return pytest.raises(IntegrityError, match="audit F17")


@pytest.fixture
def two_questions_versions(db):
    one, other = make_question(), make_question(title="Other")
    return one, qv.snapshot_legacy(other, label="t")[0]


@pytest.mark.django_db
def test_a_submission_cannot_link_another_questions_version(
        two_questions_versions):
    from django.contrib.auth import get_user_model
    from groups.models import CodeSubmission

    question, foreign = two_questions_versions
    user = get_user_model().objects.create_user(
        username=f"x{uuid.uuid4().hex[:6]}", password="pw-12345678",
        email="x@example.com")
    with cross_refused(), transaction.atomic():
        CodeSubmission.objects.create(
            user=user, question=question, language="python", code="x",
            status="accepted", question_version=foreign)


@pytest.mark.django_db
def test_a_submission_may_link_its_own_questions_version(db):
    from django.contrib.auth import get_user_model
    from groups.models import CodeSubmission

    question = make_question()
    version, _ = qv.snapshot_legacy(question, label="t")
    user = get_user_model().objects.create_user(
        username=f"y{uuid.uuid4().hex[:6]}", password="pw-12345678",
        email="y@example.com")
    CodeSubmission.objects.create(user=user, question=question,
                                  language="python", code="x",
                                  status="accepted", question_version=version)


@pytest.mark.django_db
def test_an_oracle_row_cannot_link_another_questions_version(
        two_questions_versions):
    from groups.models import ReferenceSolution

    question, foreign = two_questions_versions
    # A reference OF this question, so the existing ownership trigger is
    # satisfied and only the version link is wrong.
    reference = ReferenceSolution.objects.create(
        question=question, language="python", source_code="x = 1\n")
    with cross_refused(), transaction.atomic(), \
            connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO groups_oracleexecution (question_id, reference_id, "
            "reference_source_hash, language, case_digest, input_digest, "
            "produced_output, output_digest, execution_contract_version, "
            "status, executed_at, executor, is_authoritative, "
            "provenance_schema_version, created_at, question_version_id, "
            "source_class) VALUES (%s, %s, %s, 'python', 'c', 'i', '', "
            "'o', 'v1', 'SUCCESS', now(), '{}', false, 1, now(), %s, '')",
            [question.pk, reference.pk, reference.source_hash, foreign.pk])


@pytest.mark.django_db
def test_partitions_attached_later_carry_the_cross_link_guard(db):
    from io import StringIO

    from django.core.management import call_command

    call_command("ensure_submission_partitions", months_ahead=14,
                 stdout=StringIO())
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*), count(t.oid) FROM pg_inherits i "
            "LEFT JOIN pg_trigger t ON t.tgrelid = i.inhrelid "
            " AND t.tgname = 'groups_codesubmission_version_question_trg' "
            "WHERE i.inhparent = 'groups_codesubmission'::regclass")
        partitions, guarded = cursor.fetchone()
    assert partitions > 0 and guarded == partitions


@pytest.mark.django_db
def test_certification_cannot_name_another_languages_runtime(db):
    from common import execution_config, languages
    from groups import execution_identity as ei
    from groups.models import CertificationEvidence, RuntimeIdentity

    question = make_question()
    version, _ = qv.snapshot_legacy(question, label="t")
    spec = ei.build_identity(
        execution_config.judge0_config(), "java", 62,
        about={"version": "1.14.0"}, config_info={},
        language_meta={"name": languages.expected_runtime("java", 62)})
    java = RuntimeIdentity.objects.create(
        identity_digest=spec.digest(), schema_version=1,
        provider=spec.provider, provider_host=spec.provider_host,
        language_key="java", language_id=62, policy_match=spec.policy_match,
        runtime_name=spec.runtime_name, expected_runtime=spec.expected_runtime,
        limits=spec.limits, assurance=spec.assurance)
    with pytest.raises(IntegrityError, match="audit F18"), \
            transaction.atomic():
        CertificationEvidence.objects.create(
            version=version, language="python", runtime_identity=java,
            probe=CertificationEvidence.PROBE_ROUND_TRIP, case_id="h1",
            outcome=CertificationEvidence.OUTCOME_PASS, harness_digest="h",
            generator_digest="g")
