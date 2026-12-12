"""
QP-G92 (Agent D) — educational REJECT racing approval, promotion and
publication on the LEGACY chain, with two REAL database connections.

0065 makes every EducationalReview INSERT take
`pg_advisory_xact_lock(47033, version)` in a BEFORE INSERT trigger; approval,
promotion and publication take the same lock (through
`authoring_evidence.lock_version_for_educational_review`) and re-read the
educational reviews under it. So for every pair, in either order:

  * the lock holder commits first; the other connection is SEEN waiting on
    an `advisory` lock in `pg_locks` (asserted, not assumed);
  * a REJECT that commits first is seen under the lock and the act is
    refused with nothing written;
  * an act that commits first stands, and the REJECT that waited for it
    lands afterwards and blocks the NEXT stage (never lost, never
    half-seen).

Pattern and helpers from `test_qpg90_db_concurrency.py`: one command is
paused INSIDE its transaction right after it took the lock, while the other
connection acts.
"""

import json
import threading
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection

from groups import authoring_evidence
from groups.conftest import staff_account
from groups.models import EducationalReview, Question, QuestionApproval
from groups import test_qpg88_evidence_integrity as _evidence
from groups.test_qpg88_evidence_integrity import (
    approve, promote, status, trust_of,
)
from groups.test_qpg90_db_concurrency import (
    DEADLINE, Worker, hold_inside_transaction, wait_until_lock_wait,
)
from groups.test_qpg90_gr112_gr115 import RUBRIC, ready

staff = _evidence.staff
topic = _evidence.topic

#: What each race observed, printed at the end (-s) for the report.
OBSERVED = {}


def advisory(event, statement, locktype, mode):
    return locktype == "advisory" and event == "advisory"


def reject(version, who, notes="g92 race: the objective is not taught"):
    call_command("educational_review_record", "--version", str(version.pk),
                 "--operator", who.username, "--decision", "reject",
                 "--rubric", json.dumps(RUBRIC), "--notes", notes,
                 "--confirm", stdout=StringIO())


def hold_the_educational_lock(monkeypatch):
    """Pause the act (approval/promotion/publication) right after it took
    the 47033 lock, inside its transaction."""
    return hold_inside_transaction(monkeypatch, authoring_evidence,
                                   "lock_version_for_educational_review")


def hold_a_reject_after_its_insert(monkeypatch):
    """Pause an EducationalReview INSERT after the row (and, through the
    0065 trigger, the lock) exists, before its transaction commits."""
    holding, release = threading.Event(), threading.Event()
    real = EducationalReview.save

    def save(self, *args, **kwargs):
        real(self, *args, **kwargs)
        if connection.in_atomic_block and not holding.is_set():
            holding.set()
            release.wait(DEADLINE)

    monkeypatch.setattr(EducationalReview, "save", save)
    return holding, release


def race(first, second, holding, release, key):
    """Start `first`, wait until it holds the lock, start `second`, observe
    it waiting on the advisory lock, release, join both."""
    one = Worker(first)
    one.start()
    assert holding.wait(DEADLINE), f"{key}: the first act never took the lock"
    two = Worker(second)
    two.start()
    try:
        waits = wait_until_lock_wait(two, advisory)
        OBSERVED[key] = waits
        assert waits is not None, (
            f"{key}: the second connection finished while the first held "
            f"the 47033 lock (error: {two.error!r})")
        assert any(advisory(*row) for row in waits), waits
    finally:
        release.set()
        one.join(DEADLINE)
        two.join(DEADLINE)
    assert not one.is_alive() and not two.is_alive()
    return one, two


# ═════════════════════════════════════════════════════════════
# Approval vs REJECT
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_e1_a_reject_during_approval_waits_then_blocks_promotion(
        tmp_path, topic, staff, monkeypatch):
    question, batch, _ref, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "g92-e1")
    educator = staff_account("g92-e1-edu")
    holding, release = hold_the_educational_lock(monkeypatch)
    approver, rejecter = race(lambda: approve(question, staff, run, review),
                              lambda: reject(version, educator),
                              holding, release, "E1 approval holds")
    assert approver.error is None, approver.error
    assert rejecter.error is None, rejecter.error
    assert rejecter.finished_at >= approver.finished_at
    assert QuestionApproval.objects.filter(
        question=question, question_version=version).count() == 1
    assert EducationalReview.objects.filter(version=version,
                                            decision="REJECT").count() == 1
    # The approval stands; the REJECT that waited for it blocks promotion.
    monkeypatch.undo()
    _evidence.judge0(monkeypatch)
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    with pytest.raises(CommandError, match="decided REJECT"):
        promote(question, staff)
    assert trust_of(question) == Question.TRUST_UNVERIFIED


@pytest.mark.django_db(transaction=True)
def test_e2_an_approval_during_a_reject_waits_then_is_refused(
        tmp_path, topic, staff, monkeypatch):
    question, _batch, _ref, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, "g92-e2")
    educator = staff_account("g92-e2-edu")
    holding, release = hold_a_reject_after_its_insert(monkeypatch)
    rejecter, approver = race(lambda: reject(version, educator),
                              lambda: approve(question, staff, run, review),
                              holding, release, "E2 REJECT holds")
    assert rejecter.error is None, rejecter.error
    assert isinstance(approver.error, CommandError), approver.error
    assert "decided REJECT" in str(approver.error)
    assert not QuestionApproval.objects.filter(question=question).exists()
    assert EducationalReview.objects.filter(version=version,
                                            decision="REJECT").count() == 1


# ═════════════════════════════════════════════════════════════
# Promotion vs REJECT
# ═════════════════════════════════════════════════════════════

def approved_and_pending(tmp_path, topic, staff, monkeypatch, key):
    question, batch, _ref, version, run, review = ready(
        tmp_path, topic, staff, monkeypatch, key)
    approve(question, staff, run, review)
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    return question, batch, version


@pytest.mark.django_db(transaction=True)
def test_e3_a_reject_during_promotion_waits_then_blocks_publication(
        tmp_path, topic, staff, monkeypatch):
    question, batch, version = approved_and_pending(
        tmp_path, topic, staff, monkeypatch, "g92-e3")
    educator = staff_account("g92-e3-edu")
    holding, release = hold_the_educational_lock(monkeypatch)
    promoter, rejecter = race(lambda: promote(question, staff),
                              lambda: reject(version, educator),
                              holding, release, "E3 promotion holds")
    assert promoter.error is None, promoter.error
    assert rejecter.error is None, rejecter.error
    assert rejecter.finished_at >= promoter.finished_at
    assert trust_of(question) == Question.TRUST_ORACLE_VERIFIED
    # Promotion stood; the REJECT blocks the next stage (publication).
    monkeypatch.undo()
    _evidence.judge0(monkeypatch)
    with pytest.raises(CommandError, match="decided REJECT"):
        status(question, batch, staff, Question.STATUS_PUBLISHED)
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW


@pytest.mark.django_db(transaction=True)
def test_e4_a_promotion_during_a_reject_waits_then_is_refused(
        tmp_path, topic, staff, monkeypatch):
    question, _batch, version = approved_and_pending(
        tmp_path, topic, staff, monkeypatch, "g92-e4")
    educator = staff_account("g92-e4-edu")
    holding, release = hold_a_reject_after_its_insert(monkeypatch)
    rejecter, promoter = race(lambda: reject(version, educator),
                              lambda: promote(question, staff),
                              holding, release, "E4 REJECT holds")
    assert rejecter.error is None, rejecter.error
    assert isinstance(promoter.error, CommandError), promoter.error
    assert "decided REJECT" in str(promoter.error)
    assert trust_of(question) == Question.TRUST_UNVERIFIED
    assert not QuestionApproval.objects.filter(
        question=question, promoted_at__isnull=False).exists()


# ═════════════════════════════════════════════════════════════
# Publication vs REJECT
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_e5_a_publication_during_a_reject_waits_then_is_refused(
        tmp_path, topic, staff, monkeypatch):
    question, batch, version = approved_and_pending(
        tmp_path, topic, staff, monkeypatch, "g92-e5")
    promote(question, staff)
    educator = staff_account("g92-e5-edu")
    holding, release = hold_a_reject_after_its_insert(monkeypatch)
    rejecter, publisher = race(
        lambda: reject(version, educator),
        lambda: status(question, batch, staff, Question.STATUS_PUBLISHED),
        holding, release, "E5 REJECT holds vs publication")
    assert rejecter.error is None, rejecter.error
    assert isinstance(publisher.error, CommandError), publisher.error
    assert "decided REJECT" in str(publisher.error)
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW


def test_zz_print_observed():
    print("\nQP-G92 educational-lock observations (47033):")
    for key in sorted(OBSERVED):
        print(f"  {key}: {OBSERVED[key]}")
