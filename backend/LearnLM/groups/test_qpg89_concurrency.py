"""
QP-G89 — concurrency with REAL separate database connections.

Every test here runs two Django connections at once (two threads; Django
gives each thread its own connection) against committed data
(`transaction=True`). Nothing is a monkeypatched window inside one
connection: where a test pauses a command, it pauses it INSIDE its own
transaction while another connection acts, which is exactly the race.

Local PostgreSQL 15, READ COMMITTED (the project's isolation level). Not
evidence about production lock timing on PostgreSQL 17 (GR-107).
"""

import threading
import time

import pytest
from django.core.management.base import CommandError
from django.db import OperationalError, connection, connections, transaction

from groups.conftest import staff_account
from groups.models import CodingPortal, Question, QuestionReview, Topic
from groups.test_qpg89_lifecycle import Pipeline, judge0_stand_in

#: How long the main thread waits to decide that a connection is BLOCKED.
BLOCKED_AFTER = 1.0
#: Upper bound for anything that should finish (a hung test fails, not
#: hangs).
DEADLINE = 30.0


@pytest.fixture
def world(transactional_db, monkeypatch, tmp_path):
    from groups import coding_views

    for name in ("JUDGE0_API_HOST", "JUDGE0_API_KEY", "JUDGE0_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "2")
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_stand_in)
    portal = CodingPortal.objects.create(name="G89 Concurrency Portal")
    topic = Topic.objects.create(name="G89ConcurrencyTopic",
                                 structure_type="flat", portal=portal)
    return Pipeline(topic, tmp_path, pk=9891)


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
        except Exception as exc:              # noqa: BLE001 — reported below
            self.error = exc
        finally:
            self.finished_at = time.monotonic()
            connections.close_all()


def blocked(worker):
    worker.join(BLOCKED_AFTER)
    return worker.is_alive()


# ═════════════════════════════════════════════════════════════
# Simultaneous writes to one question's suite
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_a_concurrent_suite_write_waits_for_the_expansion_lock(
        world, monkeypatch):
    """While `expand_hidden_tests` holds the question's row lock inside its
    write transaction, another connection's write to that row cannot
    proceed: it waits, and with a lock timeout it fails instead of
    interleaving. (QP-G88 F-09 added the under-lock state comparison; this
    shows the lock it relies on is real across connections.)"""
    from groups.management.commands import expand_hidden_tests as expand_cmd

    world.capture()
    world.generate()
    world.orchestrate()
    world.contract()

    holding, release = threading.Event(), threading.Event()
    real_check = expand_cmd.Command._check_invariants
    calls = {"n": 0}

    def check_then_hold(self, *args, **kwargs):
        result = real_check(self, *args, **kwargs)
        calls["n"] += 1
        if calls["n"] == 2:
            # Call 1 is the plan; call 2 is inside `_apply`'s transaction,
            # after the row lock and the write.
            holding.set()
            release.wait(DEADLINE)
        return result

    monkeypatch.setattr(expand_cmd.Command, "_check_invariants",
                        check_then_hold)
    expander = Worker(world.suite)
    expander.start()
    assert holding.wait(DEADLINE), "the expansion never reached its lock"

    def concurrent_write():
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '500ms'")
            Question.objects.filter(pk=world.question.pk).update(
                hidden_test_cases=[{"stdin": "[1]\n1",
                                    "expected_output": "1"}])

    writer = Worker(concurrent_write)
    writer.start()
    writer.join(DEADLINE)
    release.set()
    expander.join(DEADLINE)

    assert isinstance(writer.error, OperationalError), writer.error
    assert "lock timeout" in str(writer.error)
    assert expander.error is None, expander.error
    assert len(world.refresh().hidden_test_cases) == 12


# ═════════════════════════════════════════════════════════════
# A REJECT recorded around publication (GR-111)
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_a_rejection_cannot_be_recorded_inside_the_publication_window(
        world, monkeypatch):
    """
    Publication re-derives the evidence chain under the question's row lock
    (QP-G88 F-17), but a review is a row in ANOTHER table, so QP-G88 listed
    a residual (GR-111): a REJECT committed after the re-derivation and
    before the publication commits.

    OBSERVED here with two real connections: that window does not exist.
    The review row's foreign key to the question is checked at COMMIT
    (Django's constraints are DEFERRABLE INITIALLY DEFERRED), and that check
    needs a FOR KEY SHARE lock on the question row — which conflicts with the
    FOR UPDATE lock publication holds until it commits. PostgreSQL reports
    the recorder waiting at COMMIT on a transaction lock. So the two
    serialize: the REJECT lands after the publication (and then blocks any
    later re-promotion or re-publication of that artifact).

    What keeps it true, and what this test pins: publication's
    `select_for_update()` is FOR UPDATE (not `no_key=True`, which would not
    conflict), and the review row references the question. No code change
    was needed in QP-G89.
    """
    from groups.management.commands import question_status as status_cmd

    world.through_quality()
    world.record()
    world.approve()
    world.status(Question.STATUS_PENDING_REVIEW)
    world.promote()

    holding, release = threading.Event(), threading.Event()
    calls = {"n": 0}
    real = status_cmd.Command._publication_blockers

    def rederive_then_hold(self, *args, **kwargs):
        result = real(self, *args, **kwargs)
        calls["n"] += 1
        if calls["n"] == 2:            # the re-derivation UNDER the lock
            holding.set()
            release.wait(DEADLINE)
        return result

    monkeypatch.setattr(status_cmd.Command, "_publication_blockers",
                        rederive_then_hold)
    publisher = Worker(lambda: world.status(Question.STATUS_PUBLISHED))
    publisher.start()
    assert holding.wait(DEADLINE), "publication never reached its lock"

    rejecter = staff_account("g89-late-rejecter")
    recorder = Worker(lambda: world.record(
        account=rejecter, decision="reject", findings="found too late"))
    recorder.start()
    assert blocked(recorder), (
        "the REJECT was committed while publication held the question lock "
        f"(error: {recorder.error!r})")
    # What PostgreSQL says the recorder is waiting on.
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT wait_event_type, wait_event, left(query, 60) "
            "FROM pg_stat_activity WHERE datname = current_database() "
            "AND state = 'active' AND wait_event_type = 'Lock' "
            "AND pid <> pg_backend_pid()")
        waiting = cursor.fetchall()
    # Observed: [('Lock', 'transactionid', 'COMMIT')] — the deferred
    # foreign-key check at the recorder's COMMIT.
    assert any(event == "transactionid" and query.startswith("COMMIT")
               for _type, event, query in waiting), waiting

    release.set()
    publisher.join(DEADLINE)
    recorder.join(DEADLINE)
    assert publisher.error is None, publisher.error
    assert recorder.error is None, recorder.error
    assert recorder.finished_at >= publisher.finished_at
    assert world.refresh().status == Question.STATUS_PUBLISHED
    assert QuestionReview.objects.filter(
        question=world.question, decision=QuestionReview.DECISION_REJECT,
        reviewer=rejecter).exists()


@pytest.mark.django_db(transaction=True)
def test_a_rejection_committed_first_stops_publication(world):
    """The other order, with real connections: the REJECT commits before
    publication takes its lock, and the under-lock re-derivation sees it."""
    world.through_quality()
    world.record()
    world.approve()
    world.status(Question.STATUS_PENDING_REVIEW)
    world.promote()

    rejecter = staff_account("g89-early-rejecter")
    recorder = Worker(lambda: world.record(
        account=rejecter, decision="reject", findings="found in time"))
    recorder.start()
    recorder.join(DEADLINE)
    assert recorder.error is None, recorder.error

    with pytest.raises(CommandError, match="REJECTED this exact artifact"):
        world.status(Question.STATUS_PUBLISHED)
    assert world.refresh().status == Question.STATUS_PENDING_REVIEW
