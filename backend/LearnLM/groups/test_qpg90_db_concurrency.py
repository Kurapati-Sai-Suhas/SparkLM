"""
QP-G90 (GR-111) — evidence writes racing the pipeline's locked writes, with
REAL separate database connections.

Each test runs two Django connections at once (two threads; Django gives each
thread its own connection) against committed data (`transaction=True`). One
command is paused INSIDE its own transaction, after its row lock, while the
other connection acts — the exact window a race would use. What PostgreSQL
reports the second connection waiting on is read from `pg_stat_activity`
joined to `pg_locks` and asserted.

No lock is added by these tests or by QP-G90: they OBSERVE the serialization
the existing code produces, or show its absence.

Observed on local PostgreSQL 15, READ COMMITTED (the project's level). Not
evidence about production lock timing on PostgreSQL 17 (GR-107).

  A  quality-run recording vs publication      serialized (FK check at COMMIT)
  B  review ACCEPT vs publication              serialized (FK check at COMMIT)
  C  Oracle evidence recording vs promotion    serialized (FK check per row)
  D  suite change vs quality-run binding       NOT serialized: no lock is
     held while mutants run; the run binds the suite it MEASURED, and the
     drift is caught (fail-closed) by `quality_run_problems` at review,
     approval and promotion.
"""

import threading
import time
import uuid

import pytest
from django.db import connection, connections

from groups import authoring_evidence, coding_views
from groups.conftest import staff_account
from groups.models import (
    CodingPortal, OracleExecution, QualityRun, Question, QuestionReview,
    ReferenceSolution, Topic,
)
from groups.test_qpg89_lifecycle import Pipeline, judge0_stand_in

BLOCKED_AFTER = 1.0
DEADLINE = 60.0

#: What each test observed, printed at the end (-s) for the report.
OBSERVED = {}


@pytest.fixture
def world(transactional_db, monkeypatch, tmp_path):
    for name in ("JUDGE0_API_HOST", "JUDGE0_API_KEY", "JUDGE0_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "2")
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_stand_in)
    tag = uuid.uuid4().hex[:8]
    portal = CodingPortal.objects.create(name=f"G90 Concurrency {tag}")
    topic = Topic.objects.create(name=f"G90Concurrency{tag}",
                                 structure_type="flat", portal=portal)
    return Pipeline(topic, tmp_path, pk=9901)


class Worker(threading.Thread):
    """Runs `target` on its OWN database connection; records the outcome."""

    def __init__(self, target):
        super().__init__(daemon=True)
        self.target = target
        self.error = None
        self.finished_at = None

    def run(self):
        try:
            self.target()
        except Exception as exc:              # noqa: BLE001 — asserted on
            self.error = exc
        finally:
            self.finished_at = time.monotonic()
            connections.close_all()


def hold_inside_transaction(monkeypatch, owner, name):
    """
    Wrap `owner.name` so the FIRST call made inside an atomic block (i.e.
    under the command's row lock) pauses until released. Calls outside a
    transaction — the preflight — pass straight through.
    """
    holding, release = threading.Event(), threading.Event()
    real = getattr(owner, name)

    def wrapper(*args, **kwargs):
        result = real(*args, **kwargs)
        if connection.in_atomic_block and not holding.is_set():
            holding.set()
            release.wait(DEADLINE)
        return result

    monkeypatch.setattr(owner, name, wrapper)
    return holding, release


def lock_waits():
    """(wait_event, statement, locktype, mode) of every OTHER backend that
    is waiting on a lock in this database."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT a.wait_event, upper(split_part(ltrim(a.query), ' ', 1)), "
            "       l.locktype, l.mode "
            "FROM pg_stat_activity a JOIN pg_locks l "
            "  ON l.pid = a.pid AND NOT l.granted "
            "WHERE a.datname = current_database() "
            "  AND a.wait_event_type = 'Lock' "
            "  AND a.pid <> pg_backend_pid()")
        return cursor.fetchall()


def wait_until_lock_wait(worker, expected):
    """
    Poll until `worker` is seen waiting on a lock matching `expected`
    (a predicate over lock_waits() rows), or finishes. Returns the waits
    observed, or None if the worker FINISHED first (not serialized).
    Polling, not a fixed sleep: under load the worker may take longer than
    a second to reach its COMMIT.
    """
    deadline = time.monotonic() + DEADLINE
    while time.monotonic() < deadline:
        waits = lock_waits()
        if any(expected(*row) for row in waits):
            return waits
        if not worker.is_alive():
            return None
        time.sleep(0.05)
    return lock_waits()


def at_commit(event, statement, locktype, mode):
    return (event, statement, locktype, mode) == (
        "transactionid", "COMMIT", "transactionid", "ShareLock")


def at_educational_lock(event, statement, locktype, mode):
    """QP-G94 (GR-153): a technical ACCEPT re-checks reviewer separation
    under the educational advisory lock (47033) that publication also
    holds, so it now waits BEFORE its insert rather than at COMMIT."""
    return (event, statement, locktype, mode) == (
        "advisory", "SELECT", "advisory", "ExclusiveLock")


def at_commit_or_educational_lock(*row):
    return at_commit(*row) or at_educational_lock(*row)


def ready_to_publish(world):
    world.through_quality()
    world.record()
    world.approve()
    world.status(Question.STATUS_PENDING_REVIEW)
    world.promote()


# ═════════════════════════════════════════════════════════════
# A — quality-run recording vs publication
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_a_quality_run_recorded_during_publication_waits_for_it(
        world, monkeypatch):
    """`quality_gate --record` takes no lock, but its row references the
    question; the deferred FK check at COMMIT needs FOR KEY SHARE on the
    question row, which conflicts with publication's FOR UPDATE. So the run
    lands AFTER publication commits — it can never be half-seen by the
    under-lock re-derivation."""
    from groups.management.commands import question_status as status_cmd

    ready_to_publish(world)
    runs_before = QualityRun.objects.filter(question=world.question).count()
    holding, release = hold_inside_transaction(
        monkeypatch, status_cmd.Command, "_publication_blockers")
    publisher = Worker(lambda: world.status(Question.STATUS_PUBLISHED))
    publisher.start()
    assert holding.wait(DEADLINE), "publication never reached its lock"

    recorder = Worker(world.quality)
    recorder.start()
    try:
        waits = wait_until_lock_wait(recorder, at_commit)
        OBSERVED["A"] = waits
        assert waits is not None, (
            f"the quality run committed while publication held the question "
            f"lock (error: {recorder.error!r})")
        assert any(at_commit(*row) for row in waits), waits
    finally:
        release.set()
        publisher.join(DEADLINE)
        recorder.join(DEADLINE)
    assert publisher.error is None, publisher.error
    assert recorder.error is None, recorder.error
    assert recorder.finished_at >= publisher.finished_at
    assert world.refresh().status == Question.STATUS_PUBLISHED
    assert QualityRun.objects.filter(
        question=world.question).count() == runs_before + 1


# ═════════════════════════════════════════════════════════════
# B — review ACCEPT vs publication
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_b_an_accept_recorded_during_publication_waits_for_it(
        world, monkeypatch):
    """The ACCEPT twin of QP-G89's REJECT test: the same FK-at-COMMIT wait.
    An ACCEPT changes no publication outcome, but the serialization is a
    property of the review TABLE, not of the decision — pinned here so a
    future `no_key=True` lock or a dropped FK is caught for both."""
    from groups.management.commands import question_status as status_cmd

    ready_to_publish(world)
    holding, release = hold_inside_transaction(
        monkeypatch, status_cmd.Command, "_publication_blockers")
    publisher = Worker(lambda: world.status(Question.STATUS_PUBLISHED))
    publisher.start()
    assert holding.wait(DEADLINE), "publication never reached its lock"

    acceptor = staff_account("g90-late-acceptor")
    recorder = Worker(lambda: world.record(account=acceptor,
                                           decision="accept"))
    recorder.start()
    try:
        waits = wait_until_lock_wait(recorder, at_commit_or_educational_lock)
        OBSERVED["B"] = waits
        assert waits is not None, (
            f"the ACCEPT committed while publication held the question lock "
            f"(error: {recorder.error!r})")
        assert any(at_commit_or_educational_lock(*row) for row in waits), \
            waits
    finally:
        release.set()
        publisher.join(DEADLINE)
        recorder.join(DEADLINE)
    assert publisher.error is None, publisher.error
    assert recorder.error is None, recorder.error
    assert recorder.finished_at >= publisher.finished_at
    assert world.refresh().status == Question.STATUS_PUBLISHED
    assert QuestionReview.objects.filter(
        question=world.question, reviewer=acceptor,
        decision=QuestionReview.DECISION_ACCEPT).exists()


# ═════════════════════════════════════════════════════════════
# C — Oracle evidence recording vs promotion
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_c_oracle_evidence_recorded_during_promotion_waits_for_it(
        world, monkeypatch):
    """Promotion re-derives the artifact — which is computed FROM the Oracle
    rows — under FOR UPDATE on the question. `oracle_execute` writes each
    row in autocommit; each row's deferred FK check (at the end of its own
    implicit transaction) needs FOR KEY SHARE on the question and waits. So
    promotion's under-lock digest is computed over a stable evidence set,
    and the new rows land after it commits."""
    world.through_quality()
    world.record()
    world.approve()
    world.status(Question.STATUS_PENDING_REVIEW)
    rows_before = OracleExecution.objects.filter(
        question=world.question).count()
    holding, release = hold_inside_transaction(
        monkeypatch, authoring_evidence, "quality_run_problems")
    promoter = Worker(world.promote)
    promoter.start()
    assert holding.wait(DEADLINE), "promotion never reached its lock"

    oracle = Worker(world.oracle)
    oracle.start()
    try:
        def per_row_fk_check(event, statement, locktype, mode):
            return (event == "transactionid" and locktype == "transactionid"
                    and mode == "ShareLock"
                    and statement in ("INSERT", "COMMIT"))

        waits = wait_until_lock_wait(oracle, per_row_fk_check)
        OBSERVED["C"] = waits
        assert waits is not None, (
            f"Oracle evidence committed while promotion held the question "
            f"lock (error: {oracle.error!r})")
        assert any(per_row_fk_check(*row) for row in waits), waits
    finally:
        release.set()
        promoter.join(DEADLINE)
        oracle.join(DEADLINE)
    assert promoter.error is None, promoter.error
    assert oracle.error is None, oracle.error
    assert oracle.finished_at >= promoter.finished_at
    assert world.refresh().trust_state == Question.TRUST_ORACLE_VERIFIED
    assert OracleExecution.objects.filter(
        question=world.question).count() > rows_before


# ═════════════════════════════════════════════════════════════
# D — concurrent suite change vs quality-run binding
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_d_a_suite_change_during_measurement_is_not_blocked_and_not_recorded(
        world, monkeypatch):
    """
    NOT serialized, by design: `quality_gate` reads the question once
    (no lock), runs every mutant, then inserts one row bound to the state
    it READ (`_record`'s docstring). A suite writer is not blocked while the
    mutants run — no lock is held for minutes of Judge0 time.

    QP-G91 GR-132: `quality_gate` now re-reads the question inside its
    record transaction and refuses to record a run whose measured suite no
    longer matches, so the stale run is never written (before QP-G91 it
    was written and refused downstream by `quality_run_problems`).
    """
    world.through_suite()
    reference = world.reference()
    world.oracle()
    measured = world.refresh()
    measured_count = len(measured.hidden_test_cases)
    runs_before = QualityRun.objects.filter(question=world.question).count()

    holding, release = threading.Event(), threading.Event()

    def stand_in_that_pauses(source, language, stdin=""):
        if not holding.is_set():
            holding.set()
            release.wait(DEADLINE)
        return judge0_stand_in(source, language, stdin)

    monkeypatch.setattr(coding_views, "_run_on_judge0", stand_in_that_pauses)
    gate = Worker(world.quality)
    gate.start()
    assert holding.wait(DEADLINE), "the gate never started measuring"

    def change_the_suite():
        from django.db import transaction
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '2s'")
            Question.objects.filter(pk=world.question.pk).update(
                hidden_test_cases=measured.hidden_test_cases + [
                    {"stdin": "[7, 7]\n7", "expected_output": "2",
                     "category": "typical"}])

    started = time.monotonic()
    writer = Worker(change_the_suite)
    writer.start()
    writer.join(DEADLINE)
    OBSERVED["D"] = {"writer_seconds": round(writer.finished_at - started, 3),
                     "writer_error": repr(writer.error),
                     "lock_waits_during_measurement": lock_waits()}
    release.set()
    gate.join(DEADLINE)

    assert writer.error is None, writer.error
    assert writer.finished_at - started < BLOCKED_AFTER, \
        "the suite writer waited: something now locks during measurement"
    from django.core.management.base import CommandError
    assert isinstance(gate.error, CommandError), gate.error
    assert "GR-132" in str(gate.error), gate.error
    OBSERVED["D"]["gate_refusal"] = str(gate.error)[:200]
    live = world.refresh()
    assert len(live.hidden_test_cases) == measured_count + 1
    # Nothing recorded: no run bound to a suite that is no longer live.
    assert QualityRun.objects.filter(
        question=world.question).count() == runs_before
    assert ReferenceSolution.objects.filter(pk=reference.pk).exists()


def test_zz_print_observed():
    print("\nQP-G90 GR-111 observations:")
    for key in sorted(OBSERVED):
        print(f"  {key}: {OBSERVED[key]}")
