"""
QP-G94 (GR-146, GR-148): no provider HTTP inside a database transaction,
and the durable, resumable Judge0 execution ledger.

Every interruption point is forced through the REAL `certify_language`
command against the in-process fake Judge0 (`FakeJudge0`; `requests` is a
tripwire): before the POST, during the POST, after acceptance before the
token is persisted, after the token is persisted, during polling, after the
terminal response before the result is persisted, and during the final
certification write. After each: nothing is certified, the ledger holds
what was spent, and a `--resume` finishes WITHOUT paying twice (or SAFE
STOPS until an operator reconciles an unknown POST). No network.
"""

from io import StringIO

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, connections, transaction

from groups import certification
from groups import judge0_certification as j0
from groups import judge0_ledger as jl
from groups import trust_derivation as td
from groups.execution_provider import Judge0Provider
from groups.models import (
    CertificationEvidence, LanguageCertification, OracleExecution,
    QualityRun, RuntimeIdentity, RuntimeObservation,
)
from groups import test_qpg91_judge0_certify as _c
from groups.test_qpg91_judge0_certify import N, PLANNED, certify_judge0
from groups.test_qpg91_judge0_fake import CE_HOST, FakeJudge0, Resp

people = _c.people
question = _c.question
judge0_env = _c.judge0_env
local = _c.local
fake = _c.fake
no_network = _c.no_network
ready = _c.ready

Event = jl.Judge0LedgerEvent


class Crash(BaseException):
    """A process kill: nothing in the code under test may catch it."""


@pytest.fixture(autouse=True)
def default_limits(monkeypatch):
    for name in ("JUDGE0_CPU_TIME_LIMIT", "JUDGE0_MEMORY_LIMIT"):
        monkeypatch.delenv(name, raising=False)


def evidence():
    return {"headers": LanguageCertification.objects.count(),
            "rows": CertificationEvidence.objects.count(),
            "identities": RuntimeIdentity.objects.count(),
            "observations": RuntimeObservation.objects.count()}


NOTHING = {"headers": 0, "rows": 0, "identities": 0, "observations": 0}


def the_run():
    return jl.Judge0LedgerRun.objects.get()


def kinds(run=None):
    run = run or the_run()
    return list(Event.objects.filter(run=run).order_by("pk")
                .values_list("kind", flat=True))


def crash_on(monkeypatch, kind, nth=1, after=False):
    """Kill the process at the `nth` append of `kind` — before it is
    persisted, or (after=True) right after it is committed."""
    original = jl.Ledger.append
    seen = {"n": 0}

    def append(self, k, *args, **kwargs):
        if k == kind:
            seen["n"] += 1
            if seen["n"] == nth:
                if after:
                    original(self, k, *args, **kwargs)
                raise Crash(f"killed at {kind} #{nth}")
        return original(self, k, *args, **kwargs)

    monkeypatch.setattr(jl.Ledger, "append", append)
    return lambda: monkeypatch.setattr(jl.Ledger, "append", original)


def resume(version, people, run, *extra, budget=PLANNED):
    return certify_judge0(version, people, "--max-submissions", str(budget),
                          "--record", "--resume", str(run.run_id), *extra)


def assert_certified(version):
    header = LanguageCertification.objects.get(version=version)
    assert header.verdict == "PASS", header.blockers
    assert td.derive(version, "python")[
        "language_certification"].state == td.CERTIFIED
    run = jl.Judge0LedgerRun.objects.latest("pk")
    completed = Event.objects.get(run=run, kind=Event.COMPLETED)
    assert completed.detail["certification"] == header.pk
    return header


# ═════════════════════════════════════════════════════════════
# GR-146 — never inside a transaction
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_no_provider_request_is_made_inside_a_transaction(ready, people,
                                                          fake):
    seen = []
    post, get = fake.post, fake.get

    def watched_post(*args, **kwargs):
        seen.append(jl.open_transactions())
        return post(*args, **kwargs)

    def watched_get(*args, **kwargs):
        seen.append(jl.open_transactions())
        return get(*args, **kwargs)

    fake.post, fake.get = watched_post, watched_get
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    assert len(seen) >= PLANNED + j0.METADATA_REQUESTS
    assert all(held == [] for held in seen)
    assert_certified(ready)


@pytest.mark.django_db
def test_a_provider_call_inside_an_open_transaction_is_refused(fake):
    runner = _c.runner()
    with transaction.atomic():
        with pytest.raises(j0.Judge0RunInterrupted, match="GR-146"):
            runner("print(42)", "python", "")
    assert fake.calls == []
    with transaction.atomic():
        with pytest.raises(j0.Judge0RunRefused, match="GR-146"):
            _c.runner().observe()
    assert fake.calls == []


@pytest.mark.django_db
def test_a_ledger_event_cannot_be_written_inside_a_caller_transaction(
        ready, people, fake):
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    store = jl.Ledger(the_run())
    store._terminal = None
    with transaction.atomic():
        with pytest.raises(RuntimeError, match="durable"):
            store.append(Event.STOPPED, detail={})


@pytest.mark.django_db
def test_a_complete_run_journals_every_submission(ready, people, fake):
    output = certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                            "--record")
    run = the_run()
    events = kinds(run)
    assert events.count(Event.INTENT) == PLANNED
    assert events.count(Event.POST_ACCEPTED) == PLANNED
    assert events.count(Event.RESULT) == PLANNED
    assert events.count(Event.POLLED) == PLANNED
    assert events[-1] == Event.COMPLETED
    # Each INTENT was committed BEFORE its POST: order per execution.
    for key in Event.objects.filter(run=run, kind=Event.INTENT).values_list(
            "source_sha256", "stdin_sha256", "occurrence"):
        per = list(Event.objects.filter(
            run=run, source_sha256=key[0], stdin_sha256=key[1],
            occurrence=key[2]).order_by("pk").values_list("kind", flat=True))
        assert per == [Event.INTENT, Event.POST_ACCEPTED, Event.POLLED,
                       Event.RESULT]
    assert run.observed_identity_digest == \
        LanguageCertification.objects.get().runtime_identity.identity_digest
    assert run.limits == {"cpu_time_limit": 5.0, "memory_limit": 256000}
    # Tokens are kept for resume but never printed or put in a verdict.
    tokens = set(Event.objects.filter(run=run).exclude(token="")
                 .values_list("token", flat=True))
    assert tokens and not any(t in output for t in tokens)
    for verdict in Event.objects.filter(run=run, kind=Event.RESULT) \
            .values_list("verdict", flat=True):
        assert "token" not in verdict
    assert str(run.run_id) in output and "COMPLETED" in output
    assert_certified(ready)


# ═════════════════════════════════════════════════════════════
# GR-148 — forced interruption at every boundary, then resume
# ═════════════════════════════════════════════════════════════

AT = 7          # the interrupted execution (a ROUND_TRIP case)


@pytest.mark.django_db
def test_interrupted_before_the_post_resumes_without_paying_twice(
        ready, people, fake, monkeypatch):
    restore = crash_on(monkeypatch, Event.INTENT, nth=AT)
    with pytest.raises(Crash):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    restore()
    assert evidence() == NOTHING
    assert fake.posts == AT - 1
    run = the_run()
    assert Event.COMPLETED not in kinds(run)
    resume(ready, people, run)
    assert fake.posts == PLANNED                 # nothing paid twice
    assert_certified(ready)


@pytest.mark.django_db
def test_interrupted_during_the_post_is_a_safe_stop_until_reconciled(
        ready, people, fake, monkeypatch):
    fake.on_post = lambda n, payload: (requests.ReadTimeout("read timed out")
                                       if n == AT else None)
    with pytest.raises(CommandError, match="INCOMPLETE"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED + 2),
                       "--record")
    fake.on_post = None
    assert evidence() == NOTHING
    run = the_run()
    assert Event.POST_UNKNOWN in kinds(run)
    posts = fake.posts
    with pytest.raises(CommandError, match="SAFE STOP"):
        resume(ready, people, run, budget=PLANNED + 2)
    assert fake.posts == posts                       # never resubmitted

    call_command("judge0_ledger", "reconcile", "--run", str(run.run_id),
                 "--decision", "resubmit", "--operator",
                 people["approver"].username, "--reason",
                 "provider dashboard shows no completed submission",
                 "--confirm", stdout=StringIO())
    reconciled = Event.objects.get(run=run, kind=Event.RECONCILED)
    assert reconciled.recorded_by == people["approver"]
    resume(ready, people, run, budget=PLANNED + 2)
    assert fake.posts == PLANNED + 1     # only the unknown one again
    assert jl.Ledger(run).possibly_billed() == PLANNED + 1
    assert_certified(ready)


@pytest.mark.django_db
def test_interrupted_after_acceptance_before_the_token_is_persisted(
        ready, people, fake, monkeypatch):
    restore = crash_on(monkeypatch, Event.POST_ACCEPTED, nth=AT)
    with pytest.raises(Crash):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED + 1),
                       "--record")
    restore()
    assert evidence() == NOTHING
    assert fake.posts == AT
    run = the_run()
    state = jl.Ledger(run).unknown_attempts()
    assert len(state) == 1                 # an INTENT with no outcome
    with pytest.raises(CommandError, match="SAFE STOP"):
        resume(ready, people, run, budget=PLANNED + 1)
    assert fake.posts == AT
    call_command("judge0_ledger", "reconcile", "--run", str(run.run_id),
                 "--decision", "resubmit", "--operator",
                 people["approver"].username, "--reason", "lost token",
                 "--confirm", stdout=StringIO())
    resume(ready, people, run, budget=PLANNED + 1)
    assert fake.posts == PLANNED + 1
    assert_certified(ready)


@pytest.mark.django_db
def test_interrupted_after_the_token_is_persisted_repolls_it(
        ready, people, fake, monkeypatch):
    restore = crash_on(monkeypatch, Event.POST_ACCEPTED, nth=AT, after=True)
    with pytest.raises(Crash):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    restore()
    assert evidence() == NOTHING and fake.posts == AT
    run = the_run()
    resume(ready, people, run)
    assert fake.posts == PLANNED            # the token was polled, not re-POSTed
    assert_certified(ready)


@pytest.mark.django_db
def test_interrupted_during_polling_repolls_the_token(ready, people, fake):
    target = {}

    def on_poll(token, k):
        if not target and token.startswith(f"{AT:08d}"):
            target["token"] = token
        if target.get("token") == token and k == 1:
            raise Crash("killed mid-poll")
        return None

    fake.on_poll = on_poll
    with pytest.raises(Crash):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    fake.on_poll = None
    assert evidence() == NOTHING and fake.posts == AT
    resume(ready, people, the_run())
    assert fake.posts == PLANNED
    assert fake._polls[target["token"]] >= 2      # polled again by token
    assert_certified(ready)


@pytest.mark.django_db
def test_interrupted_after_the_terminal_response_before_the_result(
        ready, people, fake, monkeypatch):
    restore = crash_on(monkeypatch, Event.RESULT, nth=AT)
    with pytest.raises(Crash):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    restore()
    assert evidence() == NOTHING and fake.posts == AT
    polls = fake.polls
    resume(ready, people, the_run())
    assert fake.posts == PLANNED
    assert fake.polls > polls
    assert_certified(ready)


@pytest.mark.django_db
def test_a_failed_final_write_records_nothing_and_resume_pays_nothing(
        ready, people, fake, monkeypatch):
    original = certification.write_certification

    def failing(prepared, rows, blockers, **kwargs):
        def boom(header):
            raise DatabaseError("connection lost at COMMIT")
        return original(prepared, rows, blockers,
                        **{**kwargs, "before_commit": boom})

    monkeypatch.setattr(certification, "write_certification", failing)
    with pytest.raises(CommandError, match="WRITE FAILED") as caught:
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    monkeypatch.setattr(certification, "write_certification", original)
    run = the_run()
    assert str(run.run_id) in str(caught.value)
    assert evidence() == NOTHING           # identity rolled back as well
    assert Event.COMPLETED not in kinds(run)
    assert kinds(run).count(Event.RESULT) == PLANNED   # the spend is recorded
    assert fake.posts == PLANNED

    output = resume(ready, people, run)
    assert fake.posts == PLANNED                  # zero new submissions
    assert f"{PLANNED} replayed from the ledger" in output
    assert_certified(ready)


@pytest.mark.django_db
def test_a_ledger_write_failure_stops_before_any_further_request(
        ready, people, fake, monkeypatch):
    original = jl.Ledger.append
    seen = {"n": 0}

    def append(self, kind, *args, **kwargs):
        if kind == Event.INTENT:
            seen["n"] += 1
            if seen["n"] == AT:
                raise DatabaseError("disk full")
        return original(self, kind, *args, **kwargs)

    monkeypatch.setattr(jl.Ledger, "append", append)
    with pytest.raises(CommandError, match="ledger could not be written"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    assert fake.posts == AT - 1
    assert evidence() == NOTHING


# ═════════════════════════════════════════════════════════════
# Budget across restarts, one run at a time
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_budget_holds_across_restarts(ready, people, fake, monkeypatch):
    fake.on_post = lambda n, payload: (requests.ReadTimeout("lost")
                                       if n == AT else None)
    with pytest.raises(CommandError, match="INCOMPLETE"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    fake.on_post = None
    run = the_run()
    call_command("judge0_ledger", "reconcile", "--run", str(run.run_id),
                 "--decision", "resubmit", "--operator",
                 people["approver"].username, "--reason", "lost",
                 "--confirm", stdout=StringIO())
    # The lost POST counts: the plan needs one more than the budget.
    with pytest.raises(CommandError, match="budget exhausted"):
        resume(ready, people, run)
    assert fake.posts == PLANNED            # never beyond the budget
    assert jl.Ledger(run).possibly_billed() == PLANNED
    assert not LanguageCertification.objects.exists()


@pytest.mark.django_db
def test_a_resume_must_match_its_run(ready, people, fake, monkeypatch):
    restore = crash_on(monkeypatch, Event.INTENT, nth=AT)
    with pytest.raises(Crash):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    restore()
    run = the_run()
    posts = fake.posts
    with pytest.raises(CommandError, match="budget"):
        resume(ready, people, run, budget=PLANNED + 5)
    with pytest.raises(CommandError, match="no such ledger run"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record", "--resume", "not-a-uuid")
    fake.runtimes[92] = "Python (3.11.9)"
    with pytest.raises(CommandError):
        resume(ready, people, run)
    assert fake.posts == posts


@pytest.mark.django_db
def test_a_new_run_is_refused_while_an_unfinished_one_holds_a_spend(
        ready, people, fake, monkeypatch):
    restore = crash_on(monkeypatch, Event.INTENT, nth=AT)
    with pytest.raises(Crash):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    restore()
    run = the_run()
    posts = fake.posts
    with pytest.raises(CommandError, match="unfinished"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    assert fake.posts == posts
    with pytest.raises(CommandError, match="--confirm"):
        call_command("judge0_ledger", "abandon", "--run", str(run.run_id),
                     "--operator", people["approver"].username, "--reason",
                     "x", stdout=StringIO())
    call_command("judge0_ledger", "abandon", "--run", str(run.run_id),
                 "--operator", people["approver"].username, "--reason",
                 "operator restarts from scratch", "--confirm",
                 stdout=StringIO())
    with pytest.raises(CommandError, match="ABANDONED"):
        resume(ready, people, run)
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    assert_certified(ready)


@pytest.mark.django_db(transaction=True)
def test_two_processes_can_never_drive_one_run(ready, people, fake,
                                               monkeypatch):
    restore = crash_on(monkeypatch, Event.INTENT, nth=AT)
    with pytest.raises(Crash):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    restore()
    run = the_run()
    other = connections.create_connection("default")
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s, %s)",
                           [jl.LOCK_NAMESPACE, run.pk])
        posts = fake.posts
        with pytest.raises(CommandError, match="another process"):
            resume(ready, people, run)
        assert fake.posts == posts
    finally:
        # The other process finishes (a pooled connection may outlive
        # close(), so its lock is released explicitly, as `Ledger.release`
        # does).
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s, %s)",
                           [jl.LOCK_NAMESPACE, run.pk])
        other.close()
    resume(ready, people, run)
    assert fake.posts == PLANNED


# ═════════════════════════════════════════════════════════════
# The ledger itself
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_ledger_is_append_only_in_the_database(ready, people, fake):
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    run = the_run()
    for sql in ("UPDATE groups_judge0ledgerevent SET token = '' WHERE "
                "run_id = %s",
                "DELETE FROM groups_judge0ledgerevent WHERE run_id = %s",
                "UPDATE groups_judge0ledgerrun SET max_submissions = 500 "
                "WHERE id = %s",
                "DELETE FROM groups_judge0ledgerrun WHERE id = %s"):
        with pytest.raises(DatabaseError, match="append-only"):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(sql, [run.pk])
    with pytest.raises(jl.LedgerError):
        run.save()


@pytest.mark.django_db
def test_a_run_closes_exactly_once(ready, people, fake):
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    run = the_run()
    with pytest.raises(jl.LedgerError, match="already"):
        jl.abandon(run, operator=people["approver"], reason="x")
    from django.db import IntegrityError
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Event.objects.create(run=run, kind=Event.ABANDONED,
                                 recorded_by=people["approver"])


@pytest.mark.django_db
def test_operator_decisions_are_attributed_and_reasoned(ready, people,
                                                        fake):
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    from django.db import IntegrityError
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Event.objects.create(run=the_run(), kind=Event.RECONCILED)
    with pytest.raises(CommandError, match="operator"):
        call_command("judge0_ledger", "abandon", "--run",
                     str(the_run().run_id), "--reason", "x", "--confirm",
                     stdout=StringIO())


@pytest.mark.django_db
def test_show_never_prints_a_token(ready, people, fake):
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    out = StringIO()
    call_command("judge0_ledger", "show", stdout=out)
    text = out.getvalue()
    assert str(the_run().run_id) in text and "COMPLETED" in text
    for token in Event.objects.exclude(token="").values_list("token",
                                                             flat=True):
        assert token not in text


# ═════════════════════════════════════════════════════════════
# The provider's POST outcome
# ═════════════════════════════════════════════════════════════

def _provider(fake):
    from common import execution_config

    config = execution_config.judge0_config(
        {"JUDGE0_API_HOST": CE_HOST, "JUDGE0_API_KEY": _c.KEY})
    return Judge0Provider(config, sleep=lambda s: None, http=fake)


@pytest.mark.parametrize("override,outcome", [
    (None, "ACCEPTED"),
    (requests.ConnectTimeout("never connected"), "NOT_SUBMITTED"),
    (requests.ReadTimeout("read"), "UNKNOWN"),
    (requests.ConnectionError("reset after send"), "UNKNOWN"),
    (Resp(None, 429, '{"message":"Too many requests"}'), "NOT_SUBMITTED"),
    (Resp(None, 403, '{"message":"not subscribed"}'), "NOT_SUBMITTED"),
    (Resp(None, 503, "upstream"), "UNKNOWN"),
    (Resp(None, 201, "<html>"), "UNKNOWN"),
    (Resp([], 201), "UNKNOWN"),
    (Resp({"status": {"id": 1}}, 201), "UNKNOWN"),
    (Resp({"token": "t" * 36, "status": {"id": 3, "description": "A"},
           "stdout": None, "stderr": None, "compile_output": None}, 201),
     "TERMINAL"),
])
def test_submit_says_what_is_known_about_the_post(override, outcome):
    fake = FakeJudge0()
    if isinstance(override, Resp) and override._data is None and \
            override.status_code == 201:
        override = _c.Resp(_NOT_JSON(), 201, "<html>")
    fake.on_post = lambda n, payload: override
    got, token, verdict = _provider(fake).submit("print(1)", 92, "")
    assert got == outcome
    assert (token is not None) == (outcome in ("ACCEPTED", "TERMINAL"))


def _NOT_JSON():
    from groups import test_qpg91_judge0_fake as f
    return f._NO_JSON


# ═════════════════════════════════════════════════════════════
# The Oracle and the gate: incomplete records nothing; resume replays
# ═════════════════════════════════════════════════════════════

from groups import test_qpg91_canonical_chain as _chain  # noqa: E402


def _certified_python(version, people):
    certify_judge0(version, people, "--max-submissions", str(PLANNED),
                   "--record")


def _oracle(version, people, *extra):
    out = StringIO()
    call_command("oracle_execute", "--version", str(version.pk), "--runner",
                 "judge0", "--execute", "--operator",
                 people["author"].username, "--max-submissions",
                 str(2 * N + 2), *extra, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_an_interrupted_oracle_records_nothing_and_resumes(
        ready, people, fake):
    _certified_python(ready, people)
    start = fake.posts
    fake.on_post = lambda n, payload: (
        Resp(None, 429, '{"message":"Too many requests"}')
        if n == start + 9 else None)
    with pytest.raises(CommandError, match="INCOMPLETE") as caught:
        _oracle(ready, people)
    fake.on_post = None
    assert not OracleExecution.objects.exists()       # not even ERROR rows
    run = jl.Judge0LedgerRun.objects.get(purpose="ORACLE")
    assert str(run.run_id) in str(caught.value)
    _oracle(ready, people, "--resume", str(run.run_id))
    rows = OracleExecution.objects.filter(question_version=ready)
    assert rows.count() == 2 * N
    assert set(rows.values_list("status", flat=True)) == {"SUCCESS"}
    # 8 done before; the 429 was definitely NOT submitted, so it is POSTed
    # again on resume and is never billed; nothing completed is re-POSTed.
    assert fake.posts - start == 2 * N + 1
    assert jl.Ledger(run).possibly_billed() == 2 * N
    assert Event.objects.filter(run=run, kind=Event.COMPLETED).exists()


@pytest.mark.django_db
def test_an_interrupted_gate_resumes_without_paying_twice(
        question, people, tmp_path, fake):
    version = _chain._certified_on_fake(question, people, tmp_path)
    spec = _chain.mutant_file(tmp_path, question, "python")
    start = fake.posts

    def args(*extra):
        return ["quality_gate", "--version", str(version.pk), "--spec",
                str(spec), "--operator", people["author"].username,
                "--runner", "judge0", "--record", "--confirm",
                "--max-submissions", str(_chain.GATE_BUDGET), *extra]

    fake.on_post = lambda n, payload: (requests.ReadTimeout("lost")
                                       if n == start + 2 else None)
    with pytest.raises(CommandError, match="INCOMPLETE"):
        call_command(*args(), stdout=StringIO())
    fake.on_post = None
    assert not QualityRun.objects.exists()
    run = jl.Judge0LedgerRun.objects.get(purpose="QUALITY_GATE")
    with pytest.raises(CommandError, match="SAFE STOP"):
        call_command(*args("--resume", str(run.run_id)), stdout=StringIO())
    call_command("judge0_ledger", "reconcile", "--run", str(run.run_id),
                 "--decision", "resubmit", "--operator",
                 people["approver"].username, "--reason", "lost",
                 "--confirm", stdout=StringIO())
    call_command(*args("--resume", str(run.run_id)), stdout=StringIO())
    assert QualityRun.objects.get(question_version=version).verdict == "PASS"
    done_first = 1                           # the POST before the lost one
    assert jl.Ledger(run).possibly_billed() == fake.posts - start
    assert fake.posts - start >= done_first + 2


# ═════════════════════════════════════════════════════════════
# Migration 0068
# ═════════════════════════════════════════════════════════════

def _migration():
    import importlib
    return importlib.import_module(
        "groups.migrations.0068_qpg94_judge0_ledger")


def test_0068_depends_on_0067_and_its_guard_is_last():
    from django.db import migrations
    module = _migration()
    assert ("groups", "0067_qpg94_activation") in \
        module.Migration.dependencies
    ops = module.Migration.operations
    assert isinstance(ops[-1], migrations.RunPython)
    assert ops[-1].reverse_code is \
        module.refuse_reversal_while_ledger_runs_exist
    assert not any(isinstance(op, migrations.RunPython) for op in ops[:-1])


@pytest.mark.django_db
def test_0068_reversal_is_refused_while_a_run_exists(ready, people, fake):
    import types

    from django.apps import apps as django_apps
    from django.db.migrations.exceptions import IrreversibleError

    editor = types.SimpleNamespace(
        connection=types.SimpleNamespace(alias="default"))
    guard = _migration().refuse_reversal_while_ledger_runs_exist
    guard(django_apps, editor)
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    with pytest.raises(IrreversibleError, match="ledger run"):
        guard(django_apps, editor)
