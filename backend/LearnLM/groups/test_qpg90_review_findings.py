"""
QP-G90 independent review (Agent D): each finding it proved, kept as a
regression test. Every test asserts the CORRECT behaviour; the review's
reproduction of the defect is the same scenario before the fix.

D-04 (Run redaction defeated by an encoded wrapper) is not here: it is
documented as a limit, not fixed by redaction (register GR-128).
"""
import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from groups import authoring_evidence, certification
from groups import trust_derivation as td
from groups.conftest import staff_account
from groups.models import (
    EducationalReview, LanguageCertification, Question, QuestionApproval,
    ReferenceSolution, VersionActivation,
)
from groups import test_qpg90_canonical_lifecycle as _canonical
from groups import test_qpg90_gr112_gr115 as _gr115
from groups.test_qpg90_canonical_lifecycle import (
    add_reference, certify, record, standin,
)
from groups.test_qpg90_gr112_gr115 import (
    RUBRIC, SHOPPED, approve, educational, gate, promote, ready,
    record_review, snapshot, status,
)

# Fixtures, re-exported by attribute so pytest finds them here.
people = _canonical.people
question = _canonical.question
staff = _gr115.staff
topic = _gr115.topic

WRONG_PYTHON = ("class Solution:\n"
                "    def countMatches(self, nums, target):\n"
                "        return 0\n")


# ═════════════════════════════════════════════════════════════
# D-01: a certification is bound to the reference it measured
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_d01_a_replaced_reference_does_not_keep_the_certification(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    old_reference = add_reference(question, people, "python")
    certify(version, people, "python")
    header = LanguageCertification.objects.get(version=version,
                                               language="python")
    assert header.verdict == "PASS", header.blockers
    runtime = standin("python")
    assert td.certification_state(version, "python", runtime).state == \
        td.CERTIFIED

    # One active reference per language: the old one is retired and a
    # WRONG one is approved and activated through the reviewed route.
    ReferenceSolution.objects.filter(pk=old_reference.pk).update(
        is_active=False)
    wrong = ReferenceSolution.objects.create(
        question=question, language="python", source_code=WRONG_PYTHON,
        origin=ReferenceSolution.ORIGIN_HUMAN)
    for action, extra in (("submit", []), ("approve", ["--confirm"]),
                          ("activate", [])):
        call_command("reference_review", action, str(wrong.pk),
                     "--operator", people["reviewer"].username, *extra,
                     stdout=StringIO())

    state = td.certification_state(version, "python", runtime)
    assert state.state == td.NOT_CERTIFIED
    assert any("no longer the approved, active reference" in reason
               for reason in state.reasons), state.reasons
    # And the evidence agrees: a fresh run of the same policy FAILS parity.
    fresh, created, _plan = certification.certify(
        version, "python", runner=certification.LocalRunner(),
        runtime_identity=runtime, recorded_by=people["author"], record=True)
    assert created and fresh.verdict == "FAIL", fresh.blockers


@pytest.mark.django_db
def test_d01b_no_reference_at_all_is_not_already_certified(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    reference = add_reference(question, people, "python")
    certify(version, people, "python")
    ReferenceSolution.objects.filter(pk=reference.pk).update(is_active=False)
    runtime = standin("python")
    assert td.certification_state(version, "python", runtime).state \
        == td.NOT_CERTIFIED
    header, created, _plan = certification.certify(
        version, "python", runner=certification.LocalRunner(),
        runtime_identity=runtime, recorded_by=people["author"], record=True)
    assert created and header.verdict == "FAIL", header.blockers


# ═════════════════════════════════════════════════════════════
# D-02: an educational REJECT judges content, not a version number
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_d02_rejected_content_cannot_be_approved_again_by_reverting(
        tmp_path, topic, staff, monkeypatch):
    question, _batch, _ref, v1, _run, _review = ready(
        tmp_path, topic, staff, monkeypatch, "d02")
    educational(v1, EducationalReview.DECISION_REJECT, notes="misleading")
    original = question.content

    Question.objects.filter(pk=question.pk).update(content="<p>edited</p>")
    question.refresh_from_db()
    snapshot(question)
    Question.objects.filter(pk=question.pk).update(content=original)
    question.refresh_from_db()
    v3 = snapshot(question)
    assert v3.pk != v1.pk and v3.digest == v1.digest

    run = gate(tmp_path, question, staff, "d02b", SHOPPED)
    review = record_review(question, run, staff_account("d02-reviewer2"))
    with pytest.raises(CommandError, match="identical content"):
        approve(question, staff, run, review)
    assert not QuestionApproval.objects.filter(question=question).exists()


# ═════════════════════════════════════════════════════════════
# D-03: educational reviewer ≠ approver, in either order
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_d03_the_educational_reviewer_cannot_then_approve(
        tmp_path, topic, staff, monkeypatch):
    question, _batch, _ref, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "d03")
    call_command("educational_review_record", "--version", str(version.pk),
                 "--operator", staff.username, "--decision", "accept",
                 "--rubric", json.dumps(RUBRIC), "--confirm",
                 stdout=StringIO())
    with pytest.raises(CommandError, match="educational reviewer"):
        approve(question, staff, run, review)
    assert not QuestionApproval.objects.filter(question=question).exists()


# ═════════════════════════════════════════════════════════════
# D-05: the LIBRARY refuses local execution as runtime evidence
# ═════════════════════════════════════════════════════════════

def _judge0_identity():
    import hashlib

    from groups.models import RuntimeIdentity

    fields = {
        "schema_version": 1, "provider": "judge0",
        "provider_host": "judge0.example.test", "provider_version": "1.14.0",
        "language_key": "python", "language_id": 71,
        "runtime_name": "Python (3.11.2)", "expected_runtime": "",
        "policy_match": True, "compile_cmd": "", "run_cmd": "",
        "compiler_options": "", "limits": {}, "config_digest": "",
        "image_digest": "", "assurance": RuntimeIdentity.ASSURANCE_UNKNOWN}
    return RuntimeIdentity.objects.create(
        identity_digest=hashlib.sha256(json.dumps(
            fields, sort_keys=True).encode()).hexdigest(), **fields)


@pytest.mark.django_db
def test_d05_local_runner_evidence_cannot_certify_a_judge0_runtime(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    judge0 = _judge0_identity()
    with pytest.raises(certification.CertificationRefused,
                       match="labelled stand-in runtime"):
        certification.certify(
            version, "python", runner=certification.LocalRunner(),
            runtime_identity=judge0, recorded_by=people["author"],
            record=True)
    assert not LanguageCertification.objects.filter(version=version).exists()
    with pytest.raises(certification.CertificationRefused,
                       match="labelled stand-in runtime"):
        certification.oracle_execute_canonical(
            version, runner=certification.LocalRunner(),
            runtime_identity=judge0, operator=people["author"])


@pytest.mark.django_db
def test_d05b_stand_in_evidence_is_refused_off_a_test_database(
        question, people, tmp_path, monkeypatch):
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    runtime = certification.standin_identity("python")
    monkeypatch.setattr(certification, "_database_name",
                        lambda alias: "learnlm_production")
    with pytest.raises(certification.CertificationRefused,
                       match="only on a test database"):
        certification.certify(
            version, "python", runner=certification.LocalRunner(),
            runtime_identity=runtime, recorded_by=people["author"],
            record=True)
    assert not LanguageCertification.objects.filter(version=version).exists()


# ═════════════════════════════════════════════════════════════
# D-06: a REJECT after publication says what is true
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_d06_a_reject_after_publication_reports_the_true_state(
        tmp_path, topic, staff, monkeypatch):
    """Withdrawal stays a deliberate, separate act (an owner decision); the
    command must not claim the published version is now blocked."""
    question, batch, _ref, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "d06")
    approve(question, staff, run, review)
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    promote(question, staff)
    status(question, batch, staff, Question.STATUS_PUBLISHED)
    out = StringIO()
    call_command("educational_review_record", "--version", str(version.pk),
                 "--operator", staff_account("d06-educator").username,
                 "--decision", "reject", "--rubric", json.dumps(RUBRIC),
                 "--notes", "teaches a misconception", "--confirm",
                 stdout=out)
    printed = out.getvalue()
    assert "already PUBLISHED" in printed
    assert "does NOT withdraw" in printed
    assert "is now BLOCKED" not in printed
    # ...and any NEW approval of that content is refused.
    assert authoring_evidence.educational_problems(version.pk,
                                                   using="default")


# ═════════════════════════════════════════════════════════════
# D-10: one rule for "the current canonical version"
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_d10_an_activation_of_legacy_content_leaves_no_canonical_current(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    assert authoring_evidence.current_canonical_version(question).pk \
        == version.pk
    VersionActivation.objects.create(question=question, version=None,
                                     activated_by=people["author"],
                                     reason="serve legacy")
    assert authoring_evidence.current_canonical_version(question) is None
    assert td.current_version_id(question, "default") is None


# ═════════════════════════════════════════════════════════════
# GR-110 at the database (the D-M08 gap): the stamp is set once
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_database_lets_the_promotion_stamp_be_set_only_once(
        tmp_path, topic, staff, monkeypatch):
    question, _batch, _ref, _version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "g110")
    approve(question, staff, run, review)
    approval = QuestionApproval.objects.get(question=question)
    stamp = ("UPDATE groups_questionapproval SET promoted_at = %s, "
             "promoted_by_id = %s WHERE id = %s")
    with connection.cursor() as cursor:
        with pytest.raises(IntegrityError, match="both fields together"):
            with transaction.atomic():
                cursor.execute("UPDATE groups_questionapproval SET "
                               "promoted_at = %s WHERE id = %s",
                               [timezone.now(), approval.pk])
        cursor.execute(stamp, [timezone.now(), staff.pk, approval.pk])
        with pytest.raises(IntegrityError, match="set once"):
            with transaction.atomic():
                cursor.execute(stamp, [timezone.now(), staff.pk, approval.pk])
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                cursor.execute("DELETE FROM groups_questionapproval "
                               "WHERE id = %s", [approval.pk])


# ═════════════════════════════════════════════════════════════
# Mutation D-M22: digests only the HEADER binds also stale it
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_grader_change_stales_every_certification(
        question, people, tmp_path, monkeypatch):
    """The grader digest is bound by the header alone (probe rows carry the
    harness and generator digests), so the header comparison is the only
    thing that notices a comparator or status-machine change."""
    from groups import canonical_grading

    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    certify(version, people, "python")
    runtime = standin("python")
    assert td.certification_state(version, "python", runtime).state \
        == td.CERTIFIED
    monkeypatch.setattr(canonical_grading, "grader_digest",
                        lambda: "0" * 64)
    state = td.certification_state(version, "python", runtime)
    assert state.state == td.NOT_CERTIFIED
    assert any("grader_digest changed" in reason for reason in state.reasons), \
        state.reasons
