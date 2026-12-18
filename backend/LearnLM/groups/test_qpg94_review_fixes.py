"""
QP-G94 lead: regressions for the independent review's findings (Agent E,
E_review.md), each written to FAIL on the reviewed tree and pass on the
fix. The reviewer's repro tests asserted the faulty behaviour; these assert
the corrected one.

  G-01  the eligibility cache key covers every language the decision reads
        (the reference language, the quality campaign's runtime language),
        and an entry expires with the EARLIEST of their observations;
  G-02  an operator decision (abandon / reconcile) is refused while ANY
        process executes the run; no event is ever appended after a
        terminal one; a run closed mid-flight stops at once and says it
        cannot be resumed;
  G-03  an activation from a host whose clock is behind the one in force is
        refused (it would never be in force);
  G-04  a second run of the same work is refused while the first executes,
        even before it has spent anything;
  G-05  a resume re-reads the ledger AFTER it holds the run's lock;
  G-06  `unsaved_identity` reads the database the command writes to;
  G-07  `certify_language --record` never silently moves a certified
        configured runtime;
  G-08  every deny-list protects the ledger; `judge0_ledger` writes pass a
        production gate with an exactly-sufficient grant list;
  G-10  a GR-153 separation reason is coded EDUCATIONAL_BLOCK.
"""

import datetime
import types
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.utils import timezone

from groups import authoring_evidence, canonical_serving, execution_identity
from groups import judge0_certification as j0
from groups import judge0_ledger as jl
from groups import trust_derivation as td
from groups.management.commands import _preimage_ops as ops
from groups.models import (
    EducationalReview, LanguageCertification, Question, VersionActivation,
)
from groups import test_qpg90_canonical_lifecycle as _p5
from groups.test_qpg90_canonical_lifecycle import (
    add_reference, record, spec_json,
)
from groups import test_qpg91_canonical_chain as chain
from groups import test_qpg91_judge0_certify as _c
from groups.test_qpg91_judge0_certify import N, PLANNED, certify_judge0
from groups import test_qpg94_serving_cache as _cache
from groups.test_qpg94_grants_support import (
    UNTESTABLE, database_name, service_login,
)

people = _p5.people
question = _p5.question
judge0_env = _c.judge0_env
local = _c.local
fake = _c.fake
no_network = _c.no_network            # autouse: requests is a tripwire
ready = _c.ready
canonical = _cache.canonical

Event = jl.Judge0LedgerEvent
AT = N + 2              # an execution in the middle of the run
TTL = canonical_serving.CACHE_TTL_ENV


@pytest.fixture(autouse=True)
def default_limits(monkeypatch):
    for name in ("JUDGE0_CPU_TIME_LIMIT", "JUDGE0_MEMORY_LIMIT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def clean_cache():
    canonical_serving.eligibility_cache.clear()
    yield
    canonical_serving.eligibility_cache.clear()


class Crash(BaseException):
    """A process kill: nothing in the code under test may catch it."""


def crashed_run(monkeypatch, version, people):
    """An UNFINISHED run with a spend: the process died at INTENT #AT."""
    original = jl.Ledger.append
    seen = {"n": 0}

    def append(self, kind, *args, **kwargs):
        if kind == Event.INTENT:
            seen["n"] += 1
            if seen["n"] == AT:
                raise Crash("killed")
        return original(self, kind, *args, **kwargs)

    monkeypatch.setattr(jl.Ledger, "append", append)
    with pytest.raises(Crash):
        certify_judge0(version, people, "--max-submissions", str(PLANNED),
                       "--record")
    monkeypatch.setattr(jl.Ledger, "append", original)
    return jl.Judge0LedgerRun.objects.get()


def kinds(run):
    return list(Event.objects.filter(run=run).order_by("pk")
                .values_list("kind", flat=True))


def ledger_cmd(action, run, people, *extra, alias=None):
    args = [action, "--run", str(run.run_id), "--operator",
            people["approver"].username, "--reason", "g94 review fix",
            "--confirm", *extra]
    if alias:
        args += ["--alias", alias]
    out = StringIO()
    call_command("judge0_ledger", *args, stdout=out)
    return out.getvalue()


def obs(pk, identity_id, observed_at):
    return types.SimpleNamespace(pk=pk, identity_id=identity_id,
                                 observed_at=observed_at)


# ═════════════════════════════════════════════════════════════
# G-01 — the cache key covers every language the decision reads
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_g01_a_reference_language_header_moves_the_javascript_key(
        canonical, people):
    _question, version = canonical
    add_reference(version.question, people, "python")
    js0 = td.eligibility_fingerprint(version, "javascript")[0]
    _cache.new_header(version, people)               # a new PYTHON header
    assert td.eligibility_fingerprint(version, "javascript")[0] != js0


@pytest.mark.django_db
def test_g01_a_reference_language_runtime_change_moves_the_javascript_key(
        canonical, monkeypatch):
    _question, version = canonical
    js0 = td.eligibility_fingerprint(version, "javascript")[0]
    real = execution_identity.latest_observation
    monkeypatch.setattr(
        execution_identity, "latest_observation",
        lambda language, using=None: obs(987654, 4321, timezone.now())
        if language == "python" else real(language, using))
    assert td.eligibility_fingerprint(version, "javascript")[0] != js0


@pytest.mark.django_db
def test_g01_an_entry_expires_with_the_earliest_dependent_observation(
        canonical, monkeypatch):
    _question, version = canonical
    now = timezone.now()
    seen = {"python": obs(11, 1, now - datetime.timedelta(minutes=50)),
            "javascript": obs(12, 2, now)}
    monkeypatch.setattr(execution_identity, "latest_observation",
                        lambda language, using=None: seen.get(language))
    _key, expires_at = td.eligibility_fingerprint(version, "javascript")
    assert expires_at == (seen["python"].observed_at
                          + execution_identity.MONITOR_WINDOW)


@pytest.mark.django_db
def test_g01_the_quality_campaign_runtime_language_is_a_dependency(
        question, people, tmp_path, monkeypatch):
    chain.pending(question)
    version, _reference, run, _review, _digest = chain.reviewed(
        question, people, tmp_path)
    assert run.runtime_identity.language_key == "python"
    # Make python NOT the reference language: it then enters the key only
    # as the language the quality campaign ran on.
    monkeypatch.setattr(td, "stored_manifest",
                        lambda version_, alias: {"reference_language":
                                                 "javascript"},
                        raising=False)
    java0 = td.eligibility_fingerprint(version, "java")[0]
    real = execution_identity.latest_observation
    monkeypatch.setattr(
        execution_identity, "latest_observation",
        lambda language, using=None: obs(55555, 777, timezone.now())
        if language == "python" else real(language, using))
    assert td.eligibility_fingerprint(version, "java")[0] != java0


@pytest.mark.django_db
def test_g01_a_cached_javascript_positive_is_not_reused_after_a_python_change(
        canonical, people, monkeypatch):
    _question, version = canonical
    add_reference(version.question, people, "python")
    monkeypatch.setenv(TTL, "30")
    calls = _cache.counting_predicate(monkeypatch, eligible=("javascript",))
    assert canonical_serving.language_eligibility(version, "javascript")[0]
    assert canonical_serving.language_eligibility(version, "javascript")[0]
    assert calls.count((version.pk, "javascript")) == 1     # cached
    _cache.new_header(version, people)       # the reference language moved
    canonical_serving.language_eligibility(version, "javascript")
    assert calls.count((version.pk, "javascript")) == 2     # re-decided


# ═════════════════════════════════════════════════════════════
# G-02 — no operator decision on an executing run; nothing after the end
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_g02_abandon_is_refused_while_this_process_executes_the_run(
        ready, people, fake):
    refusals = []

    def on_post(n, payload):
        if n == 3 and not refusals:
            run = jl.Judge0LedgerRun.objects.get()
            try:
                ledger_cmd("abandon", run, people)
            except CommandError as exc:
                refusals.append(str(exc))
            else:
                refusals.append("ACCEPTED")
        return None

    fake.on_post = on_post
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    fake.on_post = None
    assert refusals and "executing" in refusals[0], refusals
    run = jl.Judge0LedgerRun.objects.get()
    assert Event.ABANDONED not in kinds(run)
    assert kinds(run)[-1] == Event.COMPLETED
    assert fake.posts == PLANNED
    assert LanguageCertification.objects.get(version=ready).verdict == "PASS"


@pytest.mark.django_db(transaction=True)
def test_g02_operator_decisions_are_refused_while_another_process_executes(
        ready, people, fake, monkeypatch):
    run = crashed_run(monkeypatch, ready, people)
    before = kinds(run)
    other = connections.create_connection("default")
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s, %s)",
                           [jl.LOCK_NAMESPACE, run.pk])
        with pytest.raises(CommandError, match="another process"):
            ledger_cmd("abandon", run, people)
        with pytest.raises(CommandError, match="another process"):
            ledger_cmd("reconcile", run, people, "--decision", "abandon")
        assert jl.is_executing(run)
        assert kinds(run) == before                 # nothing written
    finally:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s, %s)",
                           [jl.LOCK_NAMESPACE, run.pk])
        other.close()
    assert not jl.is_executing(run)
    ledger_cmd("abandon", run, people)              # now it may be closed
    assert kinds(run)[-1] == Event.ABANDONED


@pytest.mark.django_db
def test_g02_nothing_is_appended_after_a_terminal_event(ready, people, fake,
                                                        monkeypatch):
    run = crashed_run(monkeypatch, ready, people)
    stale = jl.Ledger(run)                     # read before the abandon
    assert stale.terminal_kind is None
    jl.abandon(run, operator=people["approver"], reason="closed")
    with pytest.raises(jl.RunClosed, match="ABANDONED"):
        stale.append(Event.STOPPED, outcome="late")
    assert stale.terminal_kind == Event.ABANDONED
    from django.db import transaction
    with pytest.raises(jl.RunClosed):
        with transaction.atomic():
            jl.Ledger(run).complete({"artifact": None})
    assert kinds(run)[-1] == Event.ABANDONED


@pytest.mark.django_db
def test_g02_a_run_closed_mid_flight_stops_at_once_and_says_so(
        ready, people, fake):
    def on_post(n, payload):
        if n == 3:
            # A decision that bypassed the operator command (e.g. SQL):
            # the database still refuses every later event.
            run = jl.Judge0LedgerRun.objects.get()
            Event.objects.create(run=run, kind=Event.ABANDONED,
                                 recorded_by=people["approver"],
                                 detail={"reason": "bypass"})
        return None

    fake.on_post = on_post
    with pytest.raises(CommandError) as caught:
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    fake.on_post = None
    message = str(caught.value)
    assert fake.posts == 3                     # not one POST after closing
    assert "closed (ABANDONED)" in message
    assert "no longer be resumed" in message
    assert "resume with --resume" not in message
    run = jl.Judge0LedgerRun.objects.get()
    assert kinds(run)[-1] == Event.ABANDONED   # nothing after the end
    assert not LanguageCertification.objects.exists()


# ═════════════════════════════════════════════════════════════
# G-04 / G-05 — opening and resuming are race-free
# ═════════════════════════════════════════════════════════════

def open_run(version, people, purpose="CERTIFY", language="python"):
    return jl.Ledger.open(
        purpose=purpose, version=version, language=language,
        provider="judge0", provider_host="judge0.test", language_id=92,
        observed_digest="a" * 64, observation={"source": "g94 G-04"},
        runtime_identity=None, limits={"cpu_time_limit": 5.0},
        max_submissions=10, planned_submissions=5, plan={"g94": "G-04"},
        operator=people["author"])


@pytest.mark.django_db
def test_g04_a_second_run_is_refused_while_the_first_executes(ready,
                                                              people):
    first = open_run(ready, people)
    assert first.possibly_billed() == 0           # nothing spent yet
    with pytest.raises(jl.RunExecuting, match="executing"):
        open_run(ready, people)
    assert jl.Judge0LedgerRun.objects.count() == 1
    # Another purpose or language is other work: not blocked.
    open_run(ready, people, language="javascript").release()
    first.release()
    # A stopped run with no spend no longer blocks a new one.
    open_run(ready, people).release()


@pytest.mark.django_db(transaction=True)
def test_g04_a_run_executing_in_another_process_blocks_a_new_one(ready,
                                                                 people):
    first = open_run(ready, people)
    first.release()
    other = connections.create_connection("default")
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s, %s)",
                           [jl.LOCK_NAMESPACE, first.run.pk])
        with pytest.raises(jl.RunExecuting, match="another process"):
            open_run(ready, people)
    finally:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s, %s)",
                           [jl.LOCK_NAMESPACE, first.run.pk])
        other.close()
    open_run(ready, people).release()


def resume_args(run):
    return dict(purpose=run.purpose, version=run.version,
                language=run.language,
                observed_digest=run.observed_identity_digest,
                max_submissions=run.max_submissions, plan=run.plan)


@pytest.mark.django_db
def test_g05_resume_sees_an_unknown_post_written_before_it_took_the_lock(
        ready, people, fake, monkeypatch):
    run = crashed_run(monkeypatch, ready, people)
    store = jl.Ledger.resume(run.run_id, **resume_args(run))
    # Another driver wrote an INTENT with no outcome in between.
    jl.Ledger(run).append(Event.INTENT, key=("c" * 64, "d" * 64, 1),
                          attempt=1)
    with pytest.raises(jl.LedgerError, match="SAFE STOP"):
        store.acquire()
    assert not jl.is_executing(run)               # the lock was released


@pytest.mark.django_db
def test_g05_resume_sees_an_abandon_written_before_it_took_the_lock(
        ready, people, fake, monkeypatch):
    run = crashed_run(monkeypatch, ready, people)
    store = jl.Ledger.resume(run.run_id, **resume_args(run))
    jl.abandon(run, operator=people["approver"], reason="in between")
    with pytest.raises(jl.RunClosed, match="ABANDONED"):
        store.acquire()
    assert not jl.is_executing(run)


@pytest.mark.django_db
def test_a_resume_on_a_changed_provider_configuration_is_refused(
        ready, people, fake, monkeypatch):
    """The ledger's OWN observation check (mutation G-M15 survived the
    existing test, whose runtime change is refused earlier by policy): a
    provider configuration change that still matches policy gives another
    identity digest, and the run must not be resumed on it."""
    run = crashed_run(monkeypatch, ready, people)
    posts = fake.posts
    fake.config_info["stack_limit"] = 32000      # in policy, new identity
    with pytest.raises(CommandError, match="runtime changed since the run"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record", "--resume", str(run.run_id))
    assert fake.posts == posts


# ═════════════════════════════════════════════════════════════
# G-03 — the activation in force never depends on a slow client clock
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_g03_an_activation_from_a_slow_clock_is_refused(question, people,
                                                        tmp_path,
                                                        monkeypatch):
    from groups.test_qpg94_activation import activate

    v1 = record(question, people, tmp_path)
    activate(v1, people["approver"])
    Question.objects.filter(pk=question.pk).update(hidden_test_cases=[])
    v2 = record(question, people, tmp_path, name="v2",
                spec=spec_json(narrative="reworded for g94 G-03"))
    rows = VersionActivation.objects.count()
    real_now = timezone.now
    slow = real_now() - datetime.timedelta(minutes=5)
    monkeypatch.setattr(timezone, "now", lambda: slow)
    with pytest.raises(CommandError, match="is not later than activation"):
        activate(v2, people["approver"])
    monkeypatch.setattr(timezone, "now", real_now)
    assert VersionActivation.objects.count() == rows      # nothing written
    assert authoring_evidence.current_canonical_version(question).pk == v1.pk
    activate(v2, people["approver"])                      # clock corrected
    assert authoring_evidence.current_canonical_version(question).pk == v2.pk


@pytest.mark.django_db
def test_g03_a_written_row_that_is_not_in_force_rolls_back(question, people,
                                                           tmp_path,
                                                           monkeypatch):
    """The post-condition on its own: whatever the cause, an activation
    that would not be the one in force is never left behind."""
    from groups.management.commands import activate_version as command
    from groups.test_qpg94_activation import activate

    v1 = record(question, people, tmp_path)
    activate(v1, people["approver"])
    first = authoring_evidence.latest_activation(question.pk,
                                                 using="default")
    Question.objects.filter(pk=question.pk).update(hidden_test_cases=[])
    v2 = record(question, people, tmp_path, name="v2",
                spec=spec_json(narrative="reworded for g94 G-03 post"))
    rows = VersionActivation.objects.count()
    real = command.evidence.latest_activation
    calls = {"n": 0}

    def stale(question_id, *, using):
        calls["n"] += 1
        found = real(question_id, using=using)
        # Every read before the insert is honest; the one after it is not.
        return first if found is not None and found.version_id == v2.pk \
            else found

    monkeypatch.setattr(command.evidence, "latest_activation", stale)
    with pytest.raises(CommandError, match="would not be the one in force"):
        activate(v2, people["approver"])
    assert VersionActivation.objects.count() == rows
    assert calls["n"] >= 1


# ═════════════════════════════════════════════════════════════
# G-06 / G-07 — the identity a certification uses and records
# ═════════════════════════════════════════════════════════════

def test_g06_unsaved_identity_reads_the_write_alias():
    from django.utils.connection import ConnectionDoesNotExist

    spec = types.SimpleNamespace(digest=lambda: "0" * 64)
    with pytest.raises(ConnectionDoesNotExist):
        j0.unsaved_identity(spec, using="g94-no-such-alias")


@pytest.mark.django_db
def test_g07_certification_never_silently_moves_a_certified_runtime(
        ready, people, fake, monkeypatch):
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    from groups.models import RuntimeObservation

    posts = fake.posts
    observations = RuntimeObservation.objects.count()
    # A configuration change gives a different identity (limits are part
    # of it) while python is CERTIFIED on the configured one.
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "4.0")
    with pytest.raises(CommandError, match="CERTIFIED identity"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    assert fake.posts == posts                         # nothing sent
    assert RuntimeObservation.objects.count() == observations
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record", "--accept-identity-change")
    assert fake.posts == posts + PLANNED
    assert RuntimeObservation.objects.count() == observations + 1


# ═════════════════════════════════════════════════════════════
# G-08 — the ledger inside the role contract
# ═════════════════════════════════════════════════════════════

def test_every_deny_list_protects_the_ledger():
    """No writing role may UPDATE, DELETE or TRUNCATE the ledger: every
    `*_FORBIDDEN` list (and the derived rollback list) names all six."""
    lists = {name: value for name, value in vars(ops).items()
             if name.endswith("_FORBIDDEN") and isinstance(value, tuple)
             and name != "OPERATOR_IDENTITY_FORBIDDEN"}
    assert len(lists) >= 15, sorted(lists)
    _required, rollback = ops.rollback_privileges(
        (("groups_question", "content", "UPDATE"),))
    lists["rollback_privileges(content)"] = rollback
    missing = {name: [entry for entry in ops.JUDGE0_LEDGER_IMMUTABLE
                      if entry not in entries]
               for name, entries in lists.items()}
    assert {k: v for k, v in missing.items() if v} == {}
    assert len(ops.JUDGE0_LEDGER_IMMUTABLE) == 6


@pytest.mark.django_db
def test_g08_judge0_ledger_writes_pass_the_production_gate(ready, people,
                                                           fake,
                                                           monkeypatch):
    run = crashed_run(monkeypatch, ready, people)
    before = kinds(run)
    monkeypatch.setattr(
        ops, "describe_target",
        lambda alias: {"database": "neondb", "role": "learnlm_census_ro",
                       "server_version": "17.11", "is_production": True})
    for action, extra in (("abandon", ()),
                          ("reconcile", ("--decision", "abandon"))):
        with pytest.raises(CommandError, match="not an authorized role"):
            ledger_cmd(action, run, people, *extra)
    assert kinds(run) == before


def as_production(monkeypatch, service):
    monkeypatch.setattr(ops, "PRODUCTION_DATABASE", database_name())
    monkeypatch.setattr(ops, "ALLOWED_LEDGER_OPERATOR_ROLES",
                        frozenset({service}))


@pytest.mark.django_db(transaction=True)
def test_g08_the_operator_list_is_exactly_sufficient_on_production(
        ready, people, fake, monkeypatch):
    run = crashed_run(monkeypatch, ready, people)
    grants = ops.LEDGER_OPERATOR_GRANTS
    assert ops.CANONICAL_COMMAND_GRANTS["judge0_ledger"][1] == grants
    before = kinds(run)
    for dropped in grants:
        if dropped.startswith(UNTESTABLE):
            continue
        with service_login([g for g in grants if g != dropped], "lmin") as (
                alias, service, _person):
            with monkeypatch.context() as patch:
                as_production(patch, service)
                with pytest.raises(ops.GateFailure, match="cannot"):
                    ledger_cmd("abandon", run, people, alias=alias)
        assert kinds(run) == before, dropped
    with service_login(grants, "lfull") as (alias, service, _person):
        with monkeypatch.context() as patch:
            as_production(patch, service)
            out = ledger_cmd("abandon", run, people, alias=alias)
    assert "production      True" in out
    assert kinds(run)[-1] == Event.ABANDONED


@pytest.mark.django_db(transaction=True)
def test_g08_an_over_granted_role_is_refused_on_production(ready, people,
                                                          fake,
                                                          monkeypatch):
    """A role that could TRUNCATE the spend record fails the gate, even
    though it holds every grant the decision needs."""
    run = crashed_run(monkeypatch, ready, people)
    before = kinds(run)
    grants = ops.LEDGER_OPERATOR_GRANTS + (
        "GRANT TRUNCATE ON groups_judge0ledgerevent TO {role}",)
    with service_login(grants, "lover") as (alias, service, _person):
        with monkeypatch.context() as patch:
            as_production(patch, service)
            with pytest.raises(ops.GateFailure, match="must not"):
                ledger_cmd("abandon", run, people, alias=alias)
    assert kinds(run) == before


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("role", sorted(ops.ALLOWED_ORACLE_ROLES
                                        | ops.ALLOWED_CERTIFY_ROLES))
def test_g08_both_ledger_roles_pass_the_operator_gate(role):
    with service_login(ops.production_role_grants(role), "lrole") as (
            alias, _service, _person):
        assert ops.gate_write_privilege(
            alias, required=ops.LEDGER_OPERATOR_PROBE,
            forbidden=ops.LEDGER_OPERATOR_FORBIDDEN)


@pytest.mark.django_db
def test_gr157_a_ledger_refusal_in_the_gate_is_not_called_a_provider_failure(
        question, people, tmp_path, fake, monkeypatch):
    from django.db import DatabaseError

    from groups import test_qpg91_canonical_chain as _chain

    version = _chain._certified_on_fake(question, people, tmp_path)
    spec = _chain.mutant_file(tmp_path, question, "python")
    original = jl.Ledger.append
    seen = {"n": 0}

    def append(self, kind, *args, **kwargs):
        if kind == Event.INTENT and self.run.purpose == "QUALITY_GATE":
            seen["n"] += 1
            if seen["n"] == 2:
                raise DatabaseError("permission denied for table "
                                    "groups_judge0ledgerevent")
        return original(self, kind, *args, **kwargs)

    monkeypatch.setattr(jl.Ledger, "append", append)
    with pytest.raises(CommandError) as caught:
        call_command("quality_gate", "--version", str(version.pk), "--spec",
                     str(spec), "--operator", people["author"].username,
                     "--runner", "judge0", "--record", "--confirm",
                     "--max-submissions", str(_chain.GATE_BUDGET),
                     stdout=StringIO())
    message = str(caught.value)
    assert "INCOMPLETE" in message
    assert "execution ledger refused the campaign" in message
    assert "provider failed" not in message


# ═════════════════════════════════════════════════════════════
# G-10 — GR-153 reasons carry their own code
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_g10_a_separation_violation_is_coded_educational_block(
        question, people, tmp_path):
    chain.pending(question)
    version, _reference, run, review, digest = chain.reviewed(
        question, people, tmp_path)
    chain.approve(version, people, run, review, digest)
    chain.activate(version, people, "g94 G-10")
    # The technical reviewer ALSO records an educational review (written
    # around the recording command, which refuses it).
    EducationalReview.objects.create(
        version=version, reviewer=people["reviewer"],
        decision=EducationalReview.DECISION_ACCEPT,
        rubric={key: True for key in EducationalReview.RUBRIC_KEYS})
    _eligible, reasons = td.canonical_language_eligibility(version, "python")
    separation = [r for r in reasons if "GR-153" in str(r)]
    assert separation, [str(r) for r in reasons]
    assert {r.code for r in separation} == {td.EDUCATIONAL_BLOCK}
