"""
QP-G90 Agent P5: GR-112 (quality binding v3) and GR-115 (approvals bind the
exact QuestionVersion; an educational REJECT/REVISE blocks that version).

Every chain step runs through the real commands (the QP-G88 chain helpers),
with a deterministic stand-in for Judge0 â€” no provider, no LLM.
"""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction

from groups import authoring_evidence, execution_identity
from groups import question_versions as qv
from groups.conftest import (
    recorded_quality_run, recorded_review, staff_account,
)
from groups.models import (
    QUALITY_BINDING_VERSION, EducationalReview, QualityRun, Question,
    QuestionApproval, QuestionReview, QuestionVersion,
)
from groups import test_qpg88_evidence_integrity as _evidence
from groups.test_qpg88_evidence_integrity import (
    SHOPPED, approve, chain, gate, promote, record_review, status, trust_of,
)

# Fixtures, re-exported by attribute so pytest finds them here.
staff = _evidence.staff
topic = _evidence.topic

RUBRIC = {key: True for key in EducationalReview.RUBRIC_KEYS}


def snapshot(question):
    version, _ = qv.snapshot_legacy(question, label="test-gr115")
    return version


def unrecorded(question):
    """Edit the live content so it is no recorded version (GR-115)."""
    Question.objects.filter(pk=question.pk).update(
        content="<p>Return twice n (edited after the snapshot).</p>")
    question.refresh_from_db()


def educational(version, decision, who="edu-reviewer", notes="n/a"):
    return EducationalReview.objects.create(
        version=version, reviewer=staff_account(who), decision=decision,
        rubric=RUBRIC, notes=notes)


def ready(tmp_path, topic, staff, monkeypatch, key):
    """A chained question, snapshotted, gated and reviewed on that version."""
    question, batch, reference = chain(topic, staff, monkeypatch, key)
    version = snapshot(question)
    run = gate(tmp_path, question, staff, "s", SHOPPED)
    review = record_review(question, run, staff_account(f"{key}-reviewer"))
    return question, batch, reference, version, run, review


# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
# GR-112 â€” quality binding v3
# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

def test_binding_version_is_3_and_policy_is_v2():
    assert QUALITY_BINDING_VERSION == 3
    assert authoring_evidence.QUALITY_POLICY_VERSION == "quality-gate/v2"


@pytest.mark.django_db
def test_v3_binds_the_case_order(tmp_path, topic, staff, monkeypatch):
    question, _batch, reference = chain(topic, staff, monkeypatch, "g112-o")
    before = authoring_evidence.binding_digest(question, reference)
    question.hidden_test_cases = list(reversed(question.hidden_test_cases))
    # Same multiset of cases, different order: v2 kept the binding.
    assert authoring_evidence.binding_digest(question, reference) != before


@pytest.mark.django_db
def test_v3_binds_the_reference_language_harness(tmp_path, topic, staff,
                                                 monkeypatch):
    question, _batch, reference = chain(topic, staff, monkeypatch, "g112-h")
    before = authoring_evidence.binding_digest(question, reference)
    original = execution_identity.harness_template
    monkeypatch.setattr(
        execution_identity, "harness_template",
        lambda q, lang: original(q, lang) + ("\n# changed" if lang ==
                                             reference.language else ""))
    assert authoring_evidence.binding_digest(question, reference) != before


@pytest.mark.django_db
def test_v3_binds_the_grader_and_comparator(tmp_path, topic, staff,
                                            monkeypatch):
    question, _batch, reference = chain(topic, staff, monkeypatch, "g112-g")
    before = authoring_evidence.binding_digest(question, reference)
    monkeypatch.setattr(execution_identity, "harness_generator_digest",
                        lambda: "f" * 64)
    assert authoring_evidence.binding_digest(question, reference) != before


@pytest.mark.django_db
def test_v3_binds_the_contract_version(tmp_path, topic, staff, monkeypatch):
    question, _batch, reference = chain(topic, staff, monkeypatch, "g112-c")
    before = authoring_evidence.binding_digest(question, reference)
    question.execution_contract_version = "v3"
    assert authoring_evidence.binding_digest(question, reference) != before


@pytest.mark.django_db
def test_a_v2_run_is_kept_and_refused_with_rerun(tmp_path, topic, staff,
                                                 monkeypatch):
    question, _batch, reference = chain(topic, staff, monkeypatch, "g112-v2")
    old = recorded_quality_run(question, reference, recorded_by=staff,
                               binding_version=2)
    problems = authoring_evidence.quality_run_problems(old, question,
                                                       reference)
    assert any("binding v2" in p and "Re-run the gate" in p
               for p in problems), problems
    assert QualityRun.objects.filter(pk=old.pk).exists()


@pytest.mark.django_db
def test_a_v2_run_is_refused_at_approval(tmp_path, topic, staff,
                                         monkeypatch):
    question, _batch, reference, _version, _run, _review = ready(
        tmp_path, topic, staff, monkeypatch, "g112-a")
    old = recorded_quality_run(question, reference, recorded_by=staff,
                               binding_version=2)
    # Refused at review (an ACCEPT of it is never recorded) ...
    with pytest.raises(CommandError, match="binding v2"):
        record_review(question, old, staff_account("g112-a-r2"))
    # ... and at approval, given a review row written without the command.
    review = recorded_review(question, reference, old,
                             reviewer=staff_account("g112-a-r3"))
    with pytest.raises(CommandError, match="binding v2"):
        approve(question, staff, old, review)


# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
# GR-115 â€” the exact version
# â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

@pytest.mark.django_db
def test_run_review_and_approval_bind_the_live_version(tmp_path, topic,
                                                      staff, monkeypatch):
    question, _b, _r, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "g115-bind")
    approve(question, staff, run, review)
    approval = QuestionApproval.objects.get(question=question)
    assert run.question_version_id == version.pk
    assert review.question_version_id == version.pk
    assert approval.question_version_id == version.pk


@pytest.mark.django_db
def test_approval_refused_when_content_is_not_a_recorded_version(
        tmp_path, topic, staff, monkeypatch):
    question, _batch, _reference = chain(topic, staff, monkeypatch, "g115-nv")
    unrecorded(question)
    run = gate(tmp_path, question, staff, "s", SHOPPED)
    review = record_review(question, run, staff_account("g115-nv-r"))
    assert run.question_version_id is None
    with pytest.raises(CommandError, match="not a recorded QuestionVersion"):
        approve(question, staff, run, review)
    assert not QuestionApproval.objects.filter(question=question).exists()


@pytest.mark.django_db
def test_a_run_measured_on_no_version_is_refused(tmp_path, topic, staff,
                                                 monkeypatch):
    question, _batch, _reference = chain(topic, staff, monkeypatch, "g115-rv")
    unrecorded(question)
    run = gate(tmp_path, question, staff, "s", SHOPPED)   # before snapshot
    version = snapshot(question)
    review = record_review(question, run, staff_account("g115-rv-r"))
    assert review.question_version_id == version.pk
    with pytest.raises(CommandError,
                       match="Re-run the gate on version 2"):
        approve(question, staff, run, review)


@pytest.mark.parametrize("decision", ["REJECT", "REVISE"])
@pytest.mark.django_db
def test_educational_objection_blocks_approval(tmp_path, topic, staff,
                                               monkeypatch, decision):
    question, _b, _r, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, f"g115-ea-{decision}")
    educational(version, decision, notes="misaligned with the objective")
    with pytest.raises(CommandError, match=f"decided {decision}"):
        approve(question, staff, run, review)
    assert not QuestionApproval.objects.filter(question=question).exists()


@pytest.mark.django_db
def test_an_educational_accept_does_not_replace_the_technical_review(
        tmp_path, topic, staff, monkeypatch):
    question, _batch, _reference = chain(topic, staff, monkeypatch, "g115-sp")
    version = snapshot(question)
    run = gate(tmp_path, question, staff, "s", SHOPPED)
    educational(version, "ACCEPT")
    with pytest.raises(CommandError):
        call_command("question_approve", "--question", str(question.pk),
                     "--operator", staff.username, "--quality-run",
                     str(run.pk), "--review", "999999", "--digest", "0" * 64,
                     "--confirm", stdout=StringIO())
    assert not QuestionApproval.objects.filter(question=question).exists()


@pytest.mark.parametrize("decision", ["REJECT", "REVISE"])
@pytest.mark.django_db
def test_educational_objection_after_approval_blocks_promotion(
        tmp_path, topic, staff, monkeypatch, decision):
    question, batch, _r, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, f"g115-ep-{decision}")
    approve(question, staff, run, review)
    educational(version, decision, notes="too advanced for the topic")
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    with pytest.raises(CommandError, match=f"decided {decision}"):
        promote(question, staff)
    assert trust_of(question) == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_educational_reject_after_promotion_blocks_publication(
        tmp_path, topic, staff, monkeypatch):
    question, batch, _r, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "g115-pub")
    approve(question, staff, run, review)
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    promote(question, staff)
    educational(version, "REJECT", notes="duplicates question 12")
    with pytest.raises(CommandError, match="decided REJECT"):
        status(question, batch, staff, Question.STATUS_PUBLISHED)
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW


@pytest.mark.django_db
def test_a_reject_of_an_older_version_does_not_block_a_new_one(
        tmp_path, topic, staff, monkeypatch):
    question, _batch, _reference = chain(topic, staff, monkeypatch, "g115-nw")
    old = snapshot(question)
    educational(old, "REJECT", notes="statement is unclear")
    Question.objects.filter(pk=question.pk).update(
        content="<p>Return twice the integer n.</p>")
    question.refresh_from_db()
    new = snapshot(question)
    assert new.pk != old.pk
    run = gate(tmp_path, question, staff, "s", SHOPPED)
    review = record_review(question, run, staff_account("g115-nw-r"))
    approve(question, staff, run, review)
    assert QuestionApproval.objects.get(
        question=question).question_version_id == new.pk


@pytest.mark.django_db
def test_a_pre_gr115_approval_is_kept_and_refused(tmp_path, topic, staff,
                                                  monkeypatch):
    question, batch, _r, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "g115-legacy")
    approve(question, staff, run, review)
    bound = QuestionApproval.objects.get(question=question)
    # An approval recorded before GR-115: same evidence, no version.
    legacy = QuestionApproval.objects.create(
        question=question, reference=bound.reference,
        reference_source_hash=bound.reference_source_hash,
        artifact_digest=bound.artifact_digest,
        quality_outcome=bound.quality_outcome, quality_run=run,
        review=review, reviewed_by_id=bound.reviewed_by_id,
        reviewed_at=bound.reviewed_at, approved_by_id=bound.approved_by_id,
        approved_at=bound.approved_at.replace(year=bound.approved_at.year + 1))
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    with pytest.raises(CommandError,
                       match="predates version binding .GR-115.*re-approve "
                             "on version 1"):
        promote(question, staff)
    assert QuestionApproval.objects.filter(pk=legacy.pk,
                                           question_version=None).exists()
    assert trust_of(question) == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_an_approval_of_an_earlier_version_is_stale(tmp_path, topic, staff,
                                                   monkeypatch):
    question, batch, _r, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "g115-stale")
    approve(question, staff, run, review)
    Question.objects.filter(pk=question.pk).update(title="Double it again")
    question.refresh_from_db()
    snapshot(question)
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    with pytest.raises(CommandError, match="vouches for version 1"):
        promote(question, staff)


# â”€â”€ database â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@pytest.mark.django_db
def test_the_database_refuses_a_version_of_another_question(
        tmp_path, topic, staff, monkeypatch):
    question, _b, reference, _v, _run, _review = ready(
        tmp_path, topic, staff, monkeypatch, "g115-x")
    other = Question.objects.create(title="Other", content="<p>x</p>",
                                    topic=topic, hidden_test_cases=[])
    foreign = snapshot(other)
    with pytest.raises(IntegrityError, match="different question"):
        with transaction.atomic():
            recorded_quality_run(question, reference, recorded_by=staff,
                                 question_version=foreign)


@pytest.mark.django_db
def test_a_version_bound_approval_must_rest_on_evidence(
        tmp_path, topic, staff, monkeypatch):
    question, _b, reference, version, _run, _review = ready(
        tmp_path, topic, staff, monkeypatch, "g115-chk")
    with pytest.raises(IntegrityError, match="approval_version_rests_on"):
        with transaction.atomic():
            QuestionApproval.objects.create(
                question=question, reference=reference,
                reference_source_hash=reference.source_hash,
                artifact_digest="0" * 64, approved_by=staff,
                approved_at=version.created_at, question_version=version)


@pytest.mark.django_db
def test_the_bound_version_of_an_approval_cannot_be_rewritten(
        tmp_path, topic, staff, monkeypatch):
    question, _b, _r, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "g115-rw")
    approve(question, staff, run, review)
    with pytest.raises(IntegrityError, match="append-only"):
        with transaction.atomic():
            QuestionApproval.objects.filter(question=question).update(
                question_version=None)


@pytest.mark.django_db
def test_an_educational_review_takes_the_publication_lock(
        tmp_path, topic, staff, monkeypatch):
    """0065: an EducationalReview INSERT holds advisory lock (47033, v) â€”
    the lock publication and promotion take before re-reading reviews."""
    question, _batch, _reference = chain(topic, staff, monkeypatch, "g115-lk")
    version = snapshot(question)
    with transaction.atomic():
        educational(version, "ACCEPT")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                "AND classid = %s AND objid = %s AND pid = pg_backend_pid()",
                [authoring_evidence.EDUCATIONAL_LOCK_NAMESPACE, version.pk])
            assert cursor.fetchone()[0] == 1


@pytest.mark.django_db
def test_promotion_holds_the_lock_and_rereads_under_it(
        tmp_path, topic, staff, monkeypatch):
    """A REJECT that lands after the preflight is seen under the lock."""
    question, batch, _r, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "g115-late")
    approve(question, staff, run, review)
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    original = authoring_evidence.lock_version_for_educational_review
    taken = []

    def lock_then_reject(version_id, *, using):
        original(version_id, using=using)
        taken.append(version_id)
        if len(taken) == 1:
            # Simulates a REJECT committed between preflight and lock.
            educational(QuestionVersion.objects.get(pk=version_id),
                        "REJECT", notes="raced the promotion")

    monkeypatch.setattr(authoring_evidence,
                        "lock_version_for_educational_review",
                        lock_then_reject)
    with pytest.raises(CommandError, match="decided REJECT"):
        promote(question, staff)
    assert taken == [version.pk]
    assert trust_of(question) == Question.TRUST_UNVERIFIED
    assert QuestionReview.objects.filter(question=question).count() == 1


@pytest.mark.django_db
def test_publication_holds_the_lock_and_rereads_under_it(
        tmp_path, topic, staff, monkeypatch):
    """The publication twin of the promotion test (mutation D-M17): a
    REJECT that lands after publication's preflight is seen under the lock,
    and the question is not published."""
    question, batch, _r, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "g115-pub")
    approve(question, staff, run, review)
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    promote(question, staff)
    original = authoring_evidence.lock_version_for_educational_review
    taken = []

    def lock_then_reject(version_id, *, using):
        original(version_id, using=using)
        taken.append(version_id)
        if len(taken) == 1:
            educational(QuestionVersion.objects.get(pk=version_id),
                        "REJECT", notes="raced the publication")

    monkeypatch.setattr(authoring_evidence,
                        "lock_version_for_educational_review",
                        lock_then_reject)
    with pytest.raises(CommandError, match="decided REJECT"):
        status(question, batch, staff, Question.STATUS_PUBLISHED)
    assert taken == [version.pk]
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW
