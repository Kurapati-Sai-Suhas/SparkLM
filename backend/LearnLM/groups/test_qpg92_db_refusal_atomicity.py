"""
QP-G92 (Agent D) — refusals and failures leave NOTHING behind, and a refused
command re-run is refused again the same way (idempotent refusal).

Every test runs with `transaction=True`, so each command's own
`transaction.atomic()` is a REAL transaction (not a savepoint inside the
test's): what is asserted is committed database state.

"Nothing behind" is measured, not inferred: `fingerprint()` hashes every
row of every `groups_*` table and `auth_user` (content, ordered), so a
refusal that wrote ANY row anywhere — an audit row, a half evidence row, a
column — changes it.

Commands driven (all existing QP-G90 commands, through `call_command`):
question_approve, question_promote, question_status --to PUBLISHED,
educational_review_record, certify_language. Fault injection (a failure
AFTER the command's first write, inside its transaction) proves the write
set is atomic, then the same command re-run without the fault succeeds, and
re-run once more is refused with no change.
"""

import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection

from groups.conftest import recorded_quality_run, recorded_review, staff_account
from groups.models import (
    CertificationEvidence, CodingPortal, EducationalReview,
    LanguageCertification, Question, QuestionApproval, Topic,
)
from groups import test_qpg88_evidence_integrity as _evidence
from groups.test_qpg88_evidence_integrity import (
    approve, promote, status, trust_of,
)
from groups.test_qpg90_gr112_gr115 import RUBRIC, ready

# Fixtures, re-exported by attribute so pytest finds them here.
staff = _evidence.staff
topic = _evidence.topic


# ═════════════════════════════════════════════════════════════
# Helpers
# ═════════════════════════════════════════════════════════════

def fingerprint():
    """{table: (rows, md5 of every row, ordered)} for every groups_ table
    and auth_user — committed state, so any written row changes it."""
    state = {}
    with connection.cursor() as cursor:
        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = "
                       "'public' AND (tablename LIKE 'groups\\_%%' "
                       "OR tablename = 'auth_user') ORDER BY tablename")
        tables = [row[0] for row in cursor.fetchall()]
        for table in tables:
            cursor.execute(
                f"SELECT count(*), md5(coalesce(string_agg(to_jsonb(t)::text, "
                f"chr(10) ORDER BY to_jsonb(t)::text), '')) FROM \"{table}\" t")
            state[table] = tuple(cursor.fetchone())
    return state


def changed(before, after):
    return sorted(t for t in set(before) | set(after)
                  if before.get(t) != after.get(t))


def refused_twice(call, match):
    """Run a refused command twice: each time it raises CommandError
    matching `match`, the committed state is byte-identical to before, and
    the two refusals say the same thing. Returns the message."""
    before = fingerprint()
    messages = []
    for attempt in (1, 2):
        with pytest.raises(CommandError, match=match) as refused:
            call()
        messages.append(str(refused.value))
        after = fingerprint()
        assert after == before, (f"attempt {attempt} changed "
                                 f"{changed(before, after)}")
    assert messages[0] == messages[1], messages
    return messages[0]


def educational(version, decision, who, notes="g92: blocks this content"):
    call_command("educational_review_record", "--version", str(version.pk),
                 "--operator", who.username, "--decision", decision.lower(),
                 "--rubric", json.dumps(RUBRIC), "--notes", notes,
                 "--confirm", stdout=StringIO())


def approved_and_pending(tmp_path, topic, staff, monkeypatch, key):
    question, batch, reference, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, key)
    approve(question, staff, run, review)
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    return question, batch, version


# ═════════════════════════════════════════════════════════════
# Refusals: nothing written, refused again identically
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_approval_refused_by_an_educational_reject(tmp_path, topic, staff,
                                                   monkeypatch):
    question, _b, _r, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "g92-ra")
    educational(version, "reject", staff_account("g92-ra-edu"))
    refused_twice(lambda: approve(question, staff, run, review),
                  "decided REJECT")
    assert not QuestionApproval.objects.filter(question=question).exists()


@pytest.mark.django_db(transaction=True)
def test_approval_refused_for_a_binding_v2_run(tmp_path, topic, staff,
                                               monkeypatch):
    question, _b, reference, _v, _run, _review = ready(
        tmp_path, topic, staff, monkeypatch, "g92-v2")
    old = recorded_quality_run(question, reference, recorded_by=staff,
                               binding_version=2)
    review = recorded_review(question, reference, old,
                             reviewer=staff_account("g92-v2-r"))
    refused_twice(lambda: approve(question, staff, old, review),
                  "binding v2")
    assert not QuestionApproval.objects.filter(question=question).exists()


@pytest.mark.django_db(transaction=True)
def test_promotion_refused_without_an_approval(tmp_path, topic, staff,
                                               monkeypatch):
    question, _b, _r, _v, _run, _review = ready(
        tmp_path, topic, staff, monkeypatch, "g92-np")
    refused_twice(lambda: promote(question, staff), "has no approval")
    assert trust_of(question) == Question.TRUST_UNVERIFIED


@pytest.mark.django_db(transaction=True)
def test_promotion_refused_by_a_reject_after_approval(tmp_path, topic, staff,
                                                      monkeypatch):
    question, _batch, version = approved_and_pending(
        tmp_path, topic, staff, monkeypatch, "g92-pr")
    educational(version, "reject", staff_account("g92-pr-edu"))
    refused_twice(lambda: promote(question, staff), "decided REJECT")
    assert trust_of(question) == Question.TRUST_UNVERIFIED
    assert not QuestionApproval.objects.filter(
        question=question, promoted_at__isnull=False).exists()


@pytest.mark.django_db(transaction=True)
def test_publication_refused_by_a_reject_after_promotion(tmp_path, topic,
                                                         staff, monkeypatch):
    question, batch, version = approved_and_pending(
        tmp_path, topic, staff, monkeypatch, "g92-pub")
    promote(question, staff)
    educational(version, "revise", staff_account("g92-pub-edu"))
    refused_twice(
        lambda: status(question, batch, staff, Question.STATUS_PUBLISHED),
        "decided REVISE")
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW


@pytest.mark.django_db(transaction=True)
def test_the_approver_cannot_record_the_educational_review(tmp_path, topic,
                                                           staff, monkeypatch):
    question, _batch, version = approved_and_pending(
        tmp_path, topic, staff, monkeypatch, "g92-own")
    refused_twice(lambda: educational(version, "accept", staff),
                  "educational reviewer must be another account")
    assert not EducationalReview.objects.filter(version=version).exists()


@pytest.mark.django_db(transaction=True)
def test_a_bare_reject_is_refused(tmp_path, topic, staff, monkeypatch):
    _q, _b, _r, version, _run, _review = ready(
        tmp_path, topic, staff, monkeypatch, "g92-bare")
    reviewer = staff_account("g92-bare-edu")     # before the fingerprint
    refused_twice(lambda: educational(version, "reject", reviewer,
                                      notes=""),
                  "--notes")
    assert not EducationalReview.objects.filter(version=version).exists()


@pytest.mark.django_db(transaction=True)
def test_the_local_runner_refusal_writes_no_certification(tmp_path,
                                                          monkeypatch):
    from groups import certification
    from groups.test_qpg90_canonical_lifecycle import record

    portal_topic = CodingPortal.objects.create(name="G92 cert")
    topic_row = Topic.objects.create(
        name="G92CertTopic", structure_type="flat", portal=portal_topic)
    question = Question.objects.create(
        title="Count", content="<p>Count.</p>", topic=topic_row,
        base_difficulty=1200.0, boilerplate_code={}, hidden_test_cases=[],
        hidden_wrapper_code={}, status=Question.STATUS_DRAFT)
    people = {"author": staff_account("g92-cert-author")}
    version = record(question, people, tmp_path)
    monkeypatch.setattr(certification, "_database_name",
                        lambda alias: "learnlm")

    def certify():
        call_command("certify_language", "--version", str(version.pk),
                     "--language", "python", "--operator",
                     people["author"].username, "--runner", "local",
                     "--record", stdout=StringIO())

    refused_twice(certify, "only on a test database")
    assert not LanguageCertification.objects.exists()
    assert not CertificationEvidence.objects.exists()


# ═════════════════════════════════════════════════════════════
# Failures after a first write roll back the whole write set
# ═════════════════════════════════════════════════════════════

class Injected(RuntimeError):
    pass


@pytest.mark.django_db(transaction=True)
def test_a_promotion_failing_after_its_first_write_leaves_nothing(
        tmp_path, topic, staff, monkeypatch):
    """Promotion writes the question's trust columns, THEN stamps the
    approval. A failure at the stamp must undo the trust write: never an
    ORACLE_VERIFIED question whose approval is unstamped."""
    question, _batch, _version = approved_and_pending(
        tmp_path, topic, staff, monkeypatch, "g92-fault")
    before = fingerprint()
    real_save = QuestionApproval.save
    reached = []

    def failing_stamp(self, *args, **kwargs):
        if "promoted_at" in (kwargs.get("update_fields") or ()):
            # The question row was already saved in this transaction.
            with connection.cursor() as cursor:
                cursor.execute("SELECT trust_state FROM groups_question "
                               "WHERE id = %s", [question.pk])
                reached.append(cursor.fetchone()[0])
            raise Injected("stamp failed")
        return real_save(self, *args, **kwargs)

    monkeypatch.setattr(QuestionApproval, "save", failing_stamp)
    for _attempt in (1, 2):
        with pytest.raises(Injected):
            promote(question, staff)
        assert fingerprint() == before
    # The fault really came AFTER the first write, inside the transaction.
    assert reached == [Question.TRUST_ORACLE_VERIFIED] * 2
    assert trust_of(question) == Question.TRUST_UNVERIFIED

    monkeypatch.setattr(QuestionApproval, "save", real_save)
    promote(question, staff)
    assert trust_of(question) == Question.TRUST_ORACLE_VERIFIED
    stamped = QuestionApproval.objects.get(question=question)
    assert stamped.promoted_at is not None

    # Re-running a completed promotion is an idempotent no-op: it says so
    # and changes nothing, however often it is run.
    done = fingerprint()
    for _attempt in (1, 2):
        out = StringIO()
        call_command("question_promote", "--question", str(question.pk),
                     "--operator", staff.username, "--confirm", stdout=out)
        assert "already ORACLE_VERIFIED; nothing to do" in out.getvalue()
        assert fingerprint() == done


@pytest.mark.django_db(transaction=True)
def test_an_educational_review_failing_after_its_insert_leaves_nothing(
        tmp_path, topic, staff, monkeypatch):
    """The review row and its advisory lock are one transaction: a failure
    after the INSERT leaves no row (and so no phantom REJECT)."""
    _q, _b, _r, version, _run, _review = ready(
        tmp_path, topic, staff, monkeypatch, "g92-efault")
    reviewer = staff_account("g92-efault-edu")
    before = fingerprint()
    real_save = EducationalReview.save

    def save_then_fail(self, *args, **kwargs):
        real_save(self, *args, **kwargs)
        assert EducationalReview.objects.filter(pk=self.pk).exists()
        raise Injected("after insert")

    monkeypatch.setattr(EducationalReview, "save", save_then_fail)
    for _attempt in (1, 2):
        with pytest.raises(Injected):
            educational(version, "reject", reviewer)
        assert fingerprint() == before
    monkeypatch.setattr(EducationalReview, "save", real_save)
    educational(version, "reject", reviewer)
    assert EducationalReview.objects.filter(
        version=version, decision="REJECT").count() == 1

# ═════════════════════════════════════════════════════════════
# The rehearsal script's restated guards stay equal to the suite's
# ═════════════════════════════════════════════════════════════

def _rehearsal_module():
    import importlib.util
    import pathlib

    path = (pathlib.Path(__file__).resolve().parent.parent / "scripts"
            / "qpg92_local_reseed_rehearsal.py")
    spec = importlib.util.spec_from_file_location("_g92_rehearsal", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)      # definitions only; main() not run
    return module


def test_the_rehearsal_restates_the_suite_guards_exactly():
    """Shipped code may not import conftest (test_qpg90_db_privileges), so
    the rehearsal restates two values; they must not drift."""
    import conftest as root
    from groups import conftest as support

    rehearsal = _rehearsal_module()
    assert rehearsal.AUTO_QUESTION_ID_FLOOR == support.AUTO_QUESTION_ID_FLOOR
    for host in ("", "127.0.0.1", "::1", "localhost", "LOCALHOST",
                 "localhost.localdomain", "127.8.9.10", "10.0.0.5",
                 "192.168.1.2", "ep-x.neon.tech", "db.example.com",
                 "0.0.0.0", "::"):
        assert rehearsal._is_local(host) == root._is_local(host), host
    for name, allowed in (("learnlm_g92_reseed", True),
                          ("test_learnlm_g92_reseed_x1", True),
                          ("learnlm_db", False), ("neondb", False),
                          ("test_learnlm_db", False),
                          ("learnlm_g92_reseed;drop", False),
                          ("Learnlm_g92_reseed", False)):
        assert bool(rehearsal.NAME_PATTERN.match(name)) is allowed, name
