"""
The durable, resumable Judge0 execution ledger (QP-G94, GR-146 + GR-148).

── Why ─────────────────────────────────────────────────────────────────────

Before QP-G94 a Judge0 certification made every provider call inside ONE
open database transaction (review E-05), and the runner kept its tokens in
memory only (review E-08). A commit failure at the end meant a full spend
with nothing recorded; a crash meant the next run POSTed everything again;
and a POST whose answer was lost was invisible.

── What it records ─────────────────────────────────────────────────────────

`Judge0LedgerRun` — one per Judge0 run of `certify_language`,
`oracle_execute --version` or `quality_gate --version`: the purpose, the
version and language, the provider/host/language id, the runtime OBSERVATION
the run was checked against (GR-147), the effective limits (GR-145), the
operator's submission budget and the plan.

`Judge0LedgerEvent` — append-only facts about one EXECUTION, keyed by
(run, source sha256, stdin sha256, occurrence) and its attempt number:

    INTENT              written and COMMITTED before the POST is sent
    POST_ACCEPTED       a token came back (the token is kept: it is the only
                        way to fetch a result that was paid for)
    POST_TERMINAL       the create response already carried a result
    POST_NOT_SUBMITTED  definitely no submission (never connected, or a 4xx)
    POST_UNKNOWN        the POST may have been accepted and the answer lost
    POLLED              one poll batch: how many GETs, how it ended
    RESULT              the classified result, sanitized, never the token:
                        DONE (attributable), REPOLL (token still pending or
                        the poll failed), CLOSED (a terminal provider failure)
    STOPPED             the run stopped (budget, deadline, provider failure,
                        an unknown outcome)
    RECONCILED          an OPERATOR's decision about an unknown POST
    COMPLETED           the run's evidence was written (in the SAME
                        transaction as the evidence)
    ABANDONED           an OPERATOR closed the run without evidence

Every event except COMPLETED is written in its own DURABLE transaction
(`transaction.atomic(durable=True)`): it is committed before the next
provider call, and it cannot be written at all from inside a caller's open
transaction — which is how GR-146 is enforced, not merely documented.

── Resume ──────────────────────────────────────────────────────────────────

An unfinished run is resumed by `--resume RUN_ID`. Replay is deterministic:
the commands make the same calls in the same order, and for each execution

    a DONE result         is returned from the ledger (no request)
    a token               is POLLED (never re-POSTed)
    a CLOSED attempt or a
    NOT_SUBMITTED POST    gets a new attempt (a new POST, within budget)
    an UNKNOWN POST, or an
    INTENT with no outcome  is a SAFE STOP until an operator reconciles it
                        (`judge0_ledger reconcile` / `abandon`); it is never
                        resubmitted automatically

The budget holds across restarts: every INTENT whose attempt was not
definitely refused counts against the run's `max_submissions`.

── Concurrency (QP-G94 review G-02, G-04, G-05) ────────────────────────────

  * EXECUTING a run holds its session lock (LOCK_NAMESPACE, run) from the
    moment the run is opened (or resumed) until the command ends; a second
    driver is refused.
  * An OPERATOR decision (`reconcile`, `abandon`) takes that same lock for
    the length of the decision, so it is refused while any process — this
    one included — executes the run: an abandon can never strand paid-for
    results of a run that is still POSTing, and a `resubmit` can never mark
    an INTENT whose POST is still in flight as lost.
  * EVERY event insert (append, complete, reconcile, abandon) takes the
    run's transaction lock (APPEND_LOCK_NAMESPACE, run) and re-checks, in
    the database, that the run has no terminal event: nothing is ever
    appended after COMPLETED or ABANDONED, whatever a process holds in
    memory.
  * OPENING a run serialises on (purpose, version, language) and refuses
    while another unfinished run of the same triple holds a spend OR is
    being executed; the new run is locked before its row commits.
  * A RESUME re-reads the ledger after it holds the run's lock.

Writers: this module only (`groups.question_writers.EVIDENCE_WRITERS`).
"""

import contextlib
import hashlib
import json
import threading
import uuid

from django.conf import settings
from django.db import connections, models, transaction
from django.db.models import Q

#: Advisory-lock namespace: one SESSION lock per run while it executes, so
#: two processes can never drive the same run (and spend twice).
LOCK_NAMESPACE = 47094

#: Transaction lock per run: every event insert re-checks "not closed"
#: under it (G-02), so the check and the insert are one step.
APPEND_LOCK_NAMESPACE = LOCK_NAMESPACE + 1

#: Transaction lock per (purpose, version, language): opening a run checks
#: the unfinished runs and inserts its own row under it (G-04).
OPEN_LOCK_NAMESPACE = LOCK_NAMESPACE + 2

MAX_VERDICT_BYTES = 65536

#: GR-159 (QP-G95): the provider token is readable only by the roles that
#: drive and RESUME runs (certification, Oracle/gate). Every event that
#: carries one also says so in `detail[TOKEN_HELD]` (written by `append`),
#: so a token-free reader (`Ledger(..., tokens=False)`: `judge0_ledger show`,
#: `reconcile`, `abandon`, `describe`) classifies each execution exactly as
#: a token reader does without ever selecting the `token` column. Presence
#: is not a secret; the value is.
TOKEN_HELD = "token_held"

#: Kinds that ALWAYS carry a token (a POST answered with one, and a poll of
#: one). A token-free reader that meets one without the marker is reading a
#: run written before QP-G95 and refuses rather than guess.
_ALWAYS_TOKENED = ("POST_ACCEPTED", "POLLED")

#: (alias, run pk) of every run THIS process is executing or deciding on.
#: A PostgreSQL session lock is re-entrant within its own session, so the
#: database lock alone cannot see this process's own runs.
_HELD = set()
_HELD_GUARD = threading.Lock()


class LedgerError(Exception):
    """The ledger refused (nothing was sent to the provider)."""


class RunClosed(LedgerError):
    """The run already has its terminal event (COMPLETED or ABANDONED)."""

    def __init__(self, message, kind):
        super().__init__(message)
        self.kind = kind


class RunExecuting(LedgerError):
    """Another driver (another process, or this one) holds the run."""


class OpenTransaction(LedgerError):
    """GR-146: a provider call was attempted inside an open transaction."""


# ═══════════════════════════════════════════════════════════════════════
# Models
# ═══════════════════════════════════════════════════════════════════════

class Judge0LedgerRun(models.Model):
    """One Judge0 run. Append-only (database trigger, migration 0068)."""

    PURPOSE_CERTIFY = "CERTIFY"
    PURPOSE_ORACLE = "ORACLE"
    PURPOSE_QUALITY_GATE = "QUALITY_GATE"
    PURPOSE_CHOICES = [(PURPOSE_CERTIFY, "certify_language --runner judge0"),
                       (PURPOSE_ORACLE, "oracle_execute --version"),
                       (PURPOSE_QUALITY_GATE, "quality_gate --version")]

    run_id = models.UUIDField(unique=True, default=uuid.uuid4,
                              editable=False)
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES)
    version = models.ForeignKey("groups.QuestionVersion",
                                on_delete=models.PROTECT,
                                related_name="judge0_ledger_runs")
    language = models.CharField(max_length=20)
    provider = models.CharField(max_length=40)
    provider_host = models.CharField(max_length=255)
    language_id = models.IntegerField()
    #: The runtime identity digest the provider's metadata yielded just
    #: before the run (GR-147) — what every execution was checked against.
    observed_identity_digest = models.CharField(max_length=64)
    #: A sanitized summary of that observation (no key, no URL).
    observation = models.JSONField(default=dict)
    #: The identity the evidence pairs with (Oracle / gate); NULL for a
    #: certification, whose identity is recorded with its evidence.
    runtime_identity = models.ForeignKey(
        "groups.RuntimeIdentity", on_delete=models.PROTECT, null=True,
        blank=True, related_name="judge0_ledger_runs")
    limits = models.JSONField(default=dict)
    max_submissions = models.PositiveIntegerField()
    planned_submissions = models.PositiveIntegerField()
    #: What the run measures (e.g. the mutant file's digest): a resume must
    #: present exactly the same.
    plan_digest = models.CharField(max_length=64)
    plan = models.JSONField(default=dict)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,
                                    on_delete=models.PROTECT,
                                    related_name="judge0_ledger_runs")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "groups"
        constraints = [
            models.CheckConstraint(
                condition=Q(max_submissions__gte=1)
                & Q(max_submissions__lte=500),
                name="judge0_ledger_run_budget_bounded"),
            models.CheckConstraint(
                condition=Q(planned_submissions__lte=models.F(
                    "max_submissions")),
                name="judge0_ledger_run_budget_covers_plan"),
            models.CheckConstraint(
                condition=Q(observed_identity_digest__regex=r"^[0-9a-f]{64}$"),
                name="judge0_ledger_run_names_an_observation"),
        ]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise LedgerError("Judge0LedgerRun is append-only")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.purpose} {self.run_id} v{self.version_id} {self.language}"


class Judge0LedgerEvent(models.Model):
    """One fact about one execution of a run. Append-only."""

    INTENT = "INTENT"
    POST_ACCEPTED = "POST_ACCEPTED"
    POST_TERMINAL = "POST_TERMINAL"
    POST_NOT_SUBMITTED = "POST_NOT_SUBMITTED"
    POST_UNKNOWN = "POST_UNKNOWN"
    POLLED = "POLLED"
    RESULT = "RESULT"
    STOPPED = "STOPPED"
    RECONCILED = "RECONCILED"
    COMPLETED = "COMPLETED"
    ABANDONED = "ABANDONED"
    KINDS = (INTENT, POST_ACCEPTED, POST_TERMINAL, POST_NOT_SUBMITTED,
             POST_UNKNOWN, POLLED, RESULT, STOPPED, RECONCILED, COMPLETED,
             ABANDONED)
    TERMINAL_KINDS = (COMPLETED, ABANDONED)
    OPERATOR_KINDS = (RECONCILED, ABANDONED)

    DONE = "DONE"
    REPOLL = "REPOLL"
    CLOSED = "CLOSED"
    RESULT_CLASSES = (DONE, REPOLL, CLOSED)

    run = models.ForeignKey(Judge0LedgerRun, on_delete=models.PROTECT,
                            related_name="events")
    kind = models.CharField(max_length=20,
                            choices=[(k, k) for k in KINDS])
    source_sha256 = models.CharField(max_length=64, blank=True, default="")
    stdin_sha256 = models.CharField(max_length=64, blank=True, default="")
    occurrence = models.PositiveIntegerField(default=0)
    attempt = models.PositiveIntegerField(default=0)
    #: The provider token of a POST, kept ONLY so a paid-for result can be
    #: fetched on resume. Never printed, never in a verdict or a log.
    token = models.CharField(max_length=64, blank=True, default="")
    result_class = models.CharField(max_length=8, blank=True, default="")
    outcome = models.CharField(max_length=40, blank=True, default="")
    status_id = models.IntegerField(null=True, blank=True)
    category = models.CharField(max_length=40, blank=True, default="")
    #: RESULT only: the sanitized public verdict (no token).
    verdict = models.JSONField(default=dict, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    polls = models.PositiveIntegerField(default=0)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,
                                    on_delete=models.PROTECT, null=True,
                                    blank=True,
                                    related_name="judge0_ledger_events")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "groups"
        indexes = [models.Index(fields=["run", "kind"],
                                name="judge0_ledger_run_kind")]
        constraints = [
            # A run ends once: completed with evidence, or abandoned.
            models.UniqueConstraint(
                fields=["run"], condition=Q(kind__in=["COMPLETED",
                                                      "ABANDONED"]),
                name="judge0_ledger_one_terminal_event"),
            # One POST attempt per execution and attempt number.
            models.UniqueConstraint(
                fields=["run", "source_sha256", "stdin_sha256",
                        "occurrence", "attempt"],
                condition=Q(kind="INTENT"),
                name="judge0_ledger_one_intent_per_attempt"),
            models.CheckConstraint(
                condition=~Q(kind__in=["RECONCILED", "ABANDONED"])
                | Q(recorded_by__isnull=False),
                name="judge0_ledger_operator_decisions_are_attributed"),
            models.CheckConstraint(
                condition=~Q(kind="RESULT")
                | Q(result_class__in=["DONE", "REPOLL", "CLOSED"]),
                name="judge0_ledger_result_is_classified"),
            models.CheckConstraint(
                condition=~Q(kind__in=["INTENT", "POST_ACCEPTED",
                                       "POST_TERMINAL", "POST_NOT_SUBMITTED",
                                       "POST_UNKNOWN", "RESULT"])
                | (Q(source_sha256__regex=r"^[0-9a-f]{64}$")
                   & Q(stdin_sha256__regex=r"^[0-9a-f]{64}$")
                   & Q(occurrence__gte=1) & Q(attempt__gte=1)),
                name="judge0_ledger_execution_events_are_keyed"),
        ]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise LedgerError("Judge0LedgerEvent is append-only")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.run_id} {self.kind} {self.source_sha256[:8]}"


# ═══════════════════════════════════════════════════════════════════════
# GR-146: no provider call inside an open transaction
# ═══════════════════════════════════════════════════════════════════════

def open_transactions():
    """Aliases with an atomic block open that is not a test case's own."""
    held = []
    for conn in connections.all(initialized_only=True):
        if any(not getattr(block, "_from_testcase", False)
               for block in conn.atomic_blocks):
            held.append(conn.alias)
    return held


def assert_no_open_transaction():
    held = open_transactions()
    if held:
        raise OpenTransaction(
            f"refusing a provider call inside an open database transaction "
            f"on {held} (GR-146): a commit failure would lose a paid-for "
            f"result and the transaction would hold locks for the whole "
            f"run. Execute first, then persist in a short transaction.")


def _take_session_lock(run, using):
    """The run's EXECUTION lock (session level), or RunExecuting. Held by
    whoever drives the run, and by an operator for one decision."""
    key = (using, run.pk)
    with _HELD_GUARD:
        if key in _HELD:
            raise RunExecuting(
                f"run {run.run_id} is executing in another process or "
                f"command (held here); refusing to drive or decide on it "
                f"twice")
        _HELD.add(key)
    try:
        with connections[using].cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s, %s)",
                           [LOCK_NAMESPACE, run.pk])
            (got,) = cursor.fetchone()
    except BaseException:
        with _HELD_GUARD:
            _HELD.discard(key)
        raise
    if not got:
        with _HELD_GUARD:
            _HELD.discard(key)
        raise RunExecuting(
            f"run {run.run_id} is executing in another process; refusing to "
            f"drive or decide on it twice — wait for that process to stop")


def _drop_session_lock(run, using):
    key = (using, run.pk)
    try:
        with connections[using].cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s, %s)",
                           [LOCK_NAMESPACE, run.pk])
    except Exception:                                       # noqa: BLE001
        # A broken connection releases its session locks by itself.
        pass
    finally:
        with _HELD_GUARD:
            _HELD.discard(key)


def is_executing(run, using="default"):
    """Is ANY driver (this process or another) holding `run` right now?
    Read-only: a lock obtained to answer is released at once."""
    with _HELD_GUARD:
        if (using, run.pk) in _HELD:
            return True
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s, %s)",
                       [LOCK_NAMESPACE, run.pk])
        (got,) = cursor.fetchone()
        if got:
            cursor.execute("SELECT pg_advisory_unlock(%s, %s)",
                           [LOCK_NAMESPACE, run.pk])
    return not got


def _lock_open_run(run, using):
    """Inside the caller's transaction: take the run's APPEND lock, then
    refuse (RunClosed) if the run already has its terminal event. Every
    event insert goes through here, so no event follows a terminal one."""
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                       [APPEND_LOCK_NAMESPACE, run.pk])
    kind = (Judge0LedgerEvent.objects.using(using)
            .filter(run=run, kind__in=Judge0LedgerEvent.TERMINAL_KINDS)
            .values_list("kind", flat=True).first())
    if kind:
        raise RunClosed(f"run {run.run_id} was already closed ({kind}); "
                        f"nothing may be appended", kind)


def _triple_key(purpose, version, language):
    digest = hashlib.sha256(f"{purpose}\0{version.pk}\0{language}"
                            .encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big", signed=True)


def safe_stop_message(run, unknown):
    return (f"SAFE STOP: run {run.run_id} has {len(unknown)} "
            f"submission(s) whose outcome is UNKNOWN (the POST was sent "
            f"and its answer lost). They are never resubmitted "
            f"automatically. Reconcile: `judge0_ledger reconcile --run "
            f"{run.run_id} --decision resubmit|abandon --operator U "
            f"--reason TEXT`.")


def next_step(store):
    """What an operator may do with an interrupted run: resume it, or —
    when an operator closed it meanwhile — nothing but a new run."""
    run_id = store.run.run_id
    if store.terminal_kind:
        return (f"Ledger run {run_id} is {store.terminal_kind}: it can no "
                f"longer be resumed or recorded (its events stay for "
                f"audit); a new run is required.")
    return (f"Ledger run {run_id} keeps every submission made; resume with "
            f"--resume {run_id} (completed results are replayed, pending "
            f"tokens re-polled, nothing paid twice), or close it with "
            f"`judge0_ledger abandon --run {run_id}`.")


def plan_digest(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, default=str)
                          .encode("utf-8")).hexdigest()


def observation_summary(spec, detail=None):
    """The sanitized record of the observation a run was checked against."""
    from django.utils import timezone

    return {"identity_digest": spec.digest(),
            "provider_version": spec.provider_version,
            "runtime_name": spec.runtime_name,
            "expected_runtime": spec.expected_runtime,
            "language_id": spec.language_id,
            "limits": spec.limits, "config_digest": spec.config_digest,
            "observed_at": timezone.now().isoformat(),
            **(detail or {})}


# ═══════════════════════════════════════════════════════════════════════
# The session a runner writes through
# ═══════════════════════════════════════════════════════════════════════

class ExecutionState:
    NEW = "NEW"
    DONE = "DONE"
    REPOLL = "REPOLL"
    UNKNOWN = "UNKNOWN"

    def __init__(self, state, attempt, token="", verdict=None):
        self.state = state
        self.attempt = attempt
        self.token = token
        self.verdict = verdict


class Ledger:
    """
    The durable record one runner writes through. Every `append` commits on
    its own (durable) before the caller makes its next provider call.
    """

    def __init__(self, run, using="default", *, tokens=True):
        """`tokens=False` (GR-159): a READ-ONLY view that never selects the
        `token` column, for the roles that may not read it. It classifies
        every execution exactly as the token view does, and refuses to
        drive the run (`append`)."""
        self.run = run
        self.using = using
        self.tokens = tokens
        self._locked = False
        self._reload()

    def _reload(self):
        """(Re)build the in-memory index from the database."""
        self._attempts = {}       # key -> {attempt: {"kinds": set, ...}}
        self._reconciled = set()  # (key, attempt)
        self._terminal = None
        events = (Judge0LedgerEvent.objects.using(self.using)
                  .filter(run=self.run).order_by("pk"))
        if not self.tokens:
            events = events.defer("token")
        for event in events:
            self._index(event)

    # ── creation and resume ─────────────────────────────────────────

    @classmethod
    def open(cls, *, purpose, version, language, provider, provider_host,
             language_id, observed_digest, observation, runtime_identity,
             limits, max_submissions, planned_submissions, plan, operator,
             using="default"):
        """Create (and COMMIT) a new run, refusing while an unfinished run
        of the same purpose, version and language may hold a spend or is
        being executed. The check and the insert are serialised per
        (purpose, version, language), and the new run's execution lock is
        taken before its row commits (G-04): a concurrent opener sees it
        held. The returned ledger HOLDS that lock (`release()` drops it)."""
        assert_no_open_transaction()
        locked = None
        try:
            with transaction.atomic(using=using, durable=True):
                with connections[using].cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                                   [OPEN_LOCK_NAMESPACE,
                                    _triple_key(purpose, version, language)])
                for other in unfinished_runs(purpose, version, language,
                                             using):
                    spent = Ledger(other, using).possibly_billed()
                    if spent:
                        raise LedgerError(
                            f"run {other.run_id} ({purpose} version "
                            f"{version.pk} {language}) is unfinished and "
                            f"holds {spent} possibly billed submission(s): "
                            f"resume it with --resume {other.run_id}, or "
                            f"close it with `judge0_ledger abandon --run "
                            f"{other.run_id}`. A new run would pay for them "
                            f"again.")
                    if is_executing(other, using):
                        raise RunExecuting(
                            f"run {other.run_id} ({purpose} version "
                            f"{version.pk} {language}) is unfinished and is "
                            f"executing in another process; refusing to "
                            f"start a second run of the same work")
                run = Judge0LedgerRun(
                    purpose=purpose, version=version, language=language,
                    provider=provider, provider_host=provider_host,
                    language_id=language_id,
                    observed_identity_digest=observed_digest,
                    observation=observation,
                    runtime_identity=runtime_identity,
                    limits=limits, max_submissions=max_submissions,
                    planned_submissions=planned_submissions,
                    plan_digest=plan_digest(plan), plan=plan,
                    recorded_by_id=operator.pk)
                run.full_clean()
                run.save(using=using)
                # Taken INSIDE the transaction, as its last statement: a
                # concurrent opener (waiting on the open lock) then sees the
                # run held. A session lock outlives a rollback, so a failed
                # COMMIT drops it below.
                _take_session_lock(run, using)
                locked = run
        except BaseException:
            if locked is not None:
                _drop_session_lock(locked, using)
            raise
        ledger = cls(run, using)
        ledger._locked = True
        return ledger

    @classmethod
    def resume(cls, run_id, *, purpose, version, language, observed_digest,
               max_submissions, plan, using="default"):
        """The unfinished run `run_id`, or LedgerError naming why it may not
        be resumed with these arguments. Refuses BEFORE any request."""
        assert_no_open_transaction()
        run = get_run(run_id, using)
        problems = []
        if run.purpose != purpose:
            problems.append(f"it is a {run.purpose} run, not {purpose}")
        if run.version_id != version.pk:
            problems.append(f"it ran version {run.version_id}, not "
                            f"{version.pk}")
        if run.language != language:
            problems.append(f"it ran {run.language}, not {language}")
        if run.max_submissions != max_submissions:
            problems.append(
                f"its budget is --max-submissions {run.max_submissions} "
                f"(given {max_submissions}); a resume keeps the run's "
                f"budget — a different budget is a new run")
        if run.plan_digest != plan_digest(plan):
            problems.append("it measured a different plan (mutants, spec "
                            "or reference changed); start a new run")
        if run.observed_identity_digest != observed_digest:
            problems.append(
                f"the provider's runtime changed since the run started "
                f"(observed {observed_digest[:16]}, the run was checked "
                f"against {run.observed_identity_digest[:16]}); abandon it "
                f"with `judge0_ledger abandon --run {run.run_id}`")
        ledger = cls(run, using)
        if ledger.terminal_kind:
            problems.append(f"it is already {ledger.terminal_kind}")
        if problems:
            raise LedgerError(f"refusing to resume run {run_id}: "
                              + "; ".join(problems))
        unknown = ledger.unknown_attempts()
        if unknown:
            raise LedgerError(safe_stop_message(run, unknown))
        return ledger

    # ── the session lock ────────────────────────────────────────────

    def acquire(self):
        """A SESSION advisory lock for the run's execution; refuses when
        another driver (another process, or this one) holds it. Idempotent
        for a ledger that already holds it (`open`).

        G-05: the in-memory index was built BEFORE the lock; another driver
        may have written events since. Once the lock is held nobody else
        can, so the index is rebuilt and the run re-checked (closed, or an
        UNKNOWN POST appeared) before any request."""
        if self._locked:
            return
        _take_session_lock(self.run, self.using)
        self._locked = True
        try:
            self._reload()
            if self._terminal:
                raise RunClosed(f"run {self.run.run_id} was already closed "
                                f"({self._terminal})", self._terminal)
            unknown = self.unknown_attempts()
            if unknown:
                raise LedgerError(safe_stop_message(self.run, unknown))
        except BaseException:
            self.release()
            raise

    def release(self):
        if not self._locked:
            return
        self._locked = False
        _drop_session_lock(self.run, self.using)

    # ── reading ─────────────────────────────────────────────────────

    def _index(self, event):
        kind = event.kind
        if kind in Judge0LedgerEvent.TERMINAL_KINDS:
            self._terminal = kind
            return
        if not event.source_sha256:
            return
        key = (event.source_sha256, event.stdin_sha256, event.occurrence)
        if kind == Judge0LedgerEvent.RECONCILED:
            self._reconciled.add((key, event.attempt))
            return
        attempts = self._attempts.setdefault(key, {})
        entry = attempts.setdefault(event.attempt, {"kinds": set(),
                                                    "token": "",
                                                    "held": False,
                                                    "result": None,
                                                    "verdict": None})
        entry["kinds"].add(kind)
        if self.tokens:
            if event.token:
                entry["token"] = event.token
                entry["held"] = True
        else:
            # GR-159: presence from the marker; `event.token` is deferred
            # and is never touched (reading it would SELECT the column).
            held = bool((event.detail or {}).get(TOKEN_HELD))
            if kind in _ALWAYS_TOKENED and not held:
                raise LedgerError(
                    f"run {self.run.run_id} predates token-presence markers "
                    f"(QP-G95, GR-159): its {kind} event cannot be "
                    f"classified without reading the provider token. Read it "
                    f"through the certification or Oracle role.")
            entry["held"] = entry["held"] or held
        if kind == Judge0LedgerEvent.RESULT:
            entry["result"] = event.result_class
            entry["verdict"] = event.verdict

    @property
    def terminal_kind(self):
        return self._terminal

    def state(self, key):
        """The ExecutionState of execution `key` (source, stdin, occ)."""
        attempts = self._attempts.get(key) or {}
        if not attempts:
            return ExecutionState(ExecutionState.NEW, 1)
        last = max(attempts)
        entry = attempts[last]
        kinds = entry["kinds"]
        E = Judge0LedgerEvent
        reconciled = (key, last) in self._reconciled
        posted = kinds & {E.POST_ACCEPTED, E.POST_TERMINAL,
                          E.POST_NOT_SUBMITTED, E.POST_UNKNOWN}
        if entry["result"] == E.DONE:
            return ExecutionState(ExecutionState.DONE, last,
                                  verdict=dict(entry["verdict"] or {}))
        if E.POST_UNKNOWN in kinds or (E.INTENT in kinds and not posted):
            # The POST was sent (or may have been) and its answer is lost:
            # only an operator may decide it was spent and lost.
            if reconciled:
                return ExecutionState(ExecutionState.NEW, last + 1)
            return ExecutionState(ExecutionState.UNKNOWN, last)
        # `held`, not `token`: identical in a token view, and the only
        # thing a token-free view knows (GR-159). Its REPOLL carries "".
        if entry["result"] == E.REPOLL and entry["held"]:
            return ExecutionState(ExecutionState.REPOLL, last,
                                  token=entry["token"])
        if entry["result"] == E.CLOSED or E.POST_NOT_SUBMITTED in kinds:
            return ExecutionState(ExecutionState.NEW, last + 1)
        if entry["held"] and (E.POST_ACCEPTED in kinds
                              or E.POST_TERMINAL in kinds):
            # Accepted, or terminal before its result was persisted:
            # fetch it again by its token, never by a new POST.
            return ExecutionState(ExecutionState.REPOLL, last,
                                  token=entry["token"])
        if reconciled:
            return ExecutionState(ExecutionState.NEW, last + 1)
        return ExecutionState(ExecutionState.UNKNOWN, last)

    def unknown_attempts(self):
        return [(key, self.state(key).attempt) for key in self._attempts
                if self.state(key).state == ExecutionState.UNKNOWN]

    def possibly_billed(self):
        """POSTs that may have created a billable submission: every INTENT
        whose attempt was not definitely refused. Counted across restarts."""
        E = Judge0LedgerEvent
        return sum(1 for attempts in self._attempts.values()
                   for entry in attempts.values()
                   if E.INTENT in entry["kinds"]
                   and E.POST_NOT_SUBMITTED not in entry["kinds"])

    def counts(self):
        E = Judge0LedgerEvent
        out = {"possibly_billed": self.possibly_billed(), "done": 0,
               "pending_tokens": 0, "unknown": 0}
        for key in self._attempts:
            state = self.state(key).state
            if state == ExecutionState.DONE:
                out["done"] += 1
            elif state == ExecutionState.REPOLL:
                out["pending_tokens"] += 1
            elif state == ExecutionState.UNKNOWN:
                out["unknown"] += 1
        out["intents"] = sum(1 for attempts in self._attempts.values()
                             for entry in attempts.values()
                             if E.INTENT in entry["kinds"])
        return out

    # ── writing ─────────────────────────────────────────────────────

    def append(self, kind, key=None, attempt=0, **fields):
        """Write ONE event in its own durable transaction (committed when
        this returns). Refuses inside a caller's open transaction."""
        if not self.tokens:
            raise LedgerError("a token-free view of a ledger run is read-only "
                              "and cannot drive it (GR-159)")
        if fields.get("token"):
            # GR-159: presence, never the value, for token-free readers.
            fields["detail"] = {**(fields.get("detail") or {}),
                                TOKEN_HELD: True}
        if self._terminal:
            raise LedgerError(f"run {self.run.run_id} is "
                              f"{self._terminal}; nothing may be appended")
        if key is not None:
            fields.update(source_sha256=key[0], stdin_sha256=key[1],
                          occurrence=key[2])
        verdict = fields.get("verdict")
        if verdict is not None and len(json.dumps(
                verdict, default=str)) > MAX_VERDICT_BYTES:
            # Too large to replay: keep the classification only; a resume
            # re-polls the token instead of replaying.
            fields["verdict"] = {"oversized": True}
            if fields.get("result_class") == Judge0LedgerEvent.DONE:
                fields["result_class"] = Judge0LedgerEvent.REPOLL
        try:
            with transaction.atomic(using=self.using, durable=True):
                # G-02: the database decides, not this process's memory.
                _lock_open_run(self.run, self.using)
                event = Judge0LedgerEvent(run=self.run, kind=kind,
                                          attempt=attempt, **fields)
                event.save(using=self.using)
        except RunClosed as exc:
            self._terminal = exc.kind
            raise
        self._index(event)
        return event

    def complete(self, detail):
        """
        The COMPLETED event, written INSIDE the caller's write transaction
        (with the evidence it vouches for, or not at all). Re-checks under
        a transaction-level advisory lock that the run is still open.
        """
        connection = connections[self.using]
        if not connection.in_atomic_block:
            raise LedgerError("complete() must run inside the evidence "
                              "write transaction")
        try:
            _lock_open_run(self.run, self.using)
        except RunClosed as exc:
            self._terminal = exc.kind
            raise
        event = Judge0LedgerEvent(run=self.run,
                                  kind=Judge0LedgerEvent.COMPLETED,
                                  detail=detail)
        event.save(using=self.using)
        return event

    def note_completed(self):
        """After the caller's transaction committed."""
        self._terminal = Judge0LedgerEvent.COMPLETED


def get_run(run_id, using="default"):
    try:
        key = uuid.UUID(str(run_id))
    except ValueError:
        raise LedgerError(f"no such ledger run: {run_id!r}") from None
    run = Judge0LedgerRun.objects.using(using).filter(run_id=key).first()
    if run is None:
        raise LedgerError(f"no such ledger run: {run_id}")
    return run


def unfinished_runs(purpose, version, language, using="default"):
    closed = Judge0LedgerEvent.objects.using(using).filter(
        kind__in=Judge0LedgerEvent.TERMINAL_KINDS).values("run_id")
    return list(Judge0LedgerRun.objects.using(using)
                .filter(purpose=purpose, version=version, language=language)
                .exclude(pk__in=closed).order_by("pk"))


# ═══════════════════════════════════════════════════════════════════════
# Operator decisions (`judge0_ledger` command)
# ═══════════════════════════════════════════════════════════════════════

def reconcile(run, *, decision, operator, reason, using="default"):
    """
    An operator's decision about every UNKNOWN submission of `run`:

      resubmit   each unknown POST is treated as spent and lost; it stays
                 counted against the budget, and a resume may POST that
                 execution again (a deliberate, attributed choice)
      abandon    the run is closed without evidence (ABANDONED)

    Returns the events written. Refuses a run with nothing to reconcile
    (for `resubmit`), one that is already closed, and — G-02 — one that any
    process (this one included) is executing: the decision holds the run's
    execution lock until it is committed.
    """
    if not (reason or "").strip():
        raise LedgerError("a reconciliation needs --reason")
    if decision not in ("resubmit", "abandon"):
        raise LedgerError(f"unknown decision {decision!r} "
                          f"(resubmit or abandon)")
    assert_no_open_transaction()
    with operator_decision(run, using):
        # read while nobody can write; never the token (GR-159)
        ledger = Ledger(run, using, tokens=False)
        if ledger.terminal_kind:
            raise RunClosed(f"run {run.run_id} is already "
                            f"{ledger.terminal_kind}", ledger.terminal_kind)
        if decision == "abandon":
            return [_abandon_held(run, ledger, operator, reason, using)]
        unknown = ledger.unknown_attempts()
        if not unknown:
            raise LedgerError(f"run {run.run_id} has no submission whose "
                              f"outcome is unknown")
        events = []
        with transaction.atomic(using=using, durable=True):
            _lock_open_run(run, using)
            for key, attempt in unknown:
                event = Judge0LedgerEvent(
                    run=run, kind=Judge0LedgerEvent.RECONCILED,
                    source_sha256=key[0], stdin_sha256=key[1],
                    occurrence=key[2], attempt=attempt,
                    recorded_by_id=operator.pk,
                    detail={"decision": "resubmit",
                            "reason": reason.strip()})
                event.save(using=using)
                events.append(event)
        return events


def abandon(run, *, operator, reason, using="default"):
    """Close `run` without evidence. Refused while any process executes it
    (G-02) and when it is already closed."""
    if not (reason or "").strip():
        raise LedgerError("abandoning a run needs --reason")
    assert_no_open_transaction()
    with operator_decision(run, using):
        return _abandon_held(run, Ledger(run, using, tokens=False),
                             operator, reason, using)


@contextlib.contextmanager
def operator_decision(run, using="default"):
    """Hold the run's EXECUTION lock for one operator decision: refused
    (RunExecuting) while another driver holds it; no driver can start or
    resume the run until the decision is committed."""
    _take_session_lock(run, using)
    try:
        yield
    finally:
        _drop_session_lock(run, using)


def _abandon_held(run, ledger, operator, reason, using):
    with transaction.atomic(using=using, durable=True):
        _lock_open_run(run, using)
        event = Judge0LedgerEvent(
            run=run, kind=Judge0LedgerEvent.ABANDONED,
            recorded_by_id=operator.pk,
            detail={"reason": reason.strip(), **ledger.counts()})
        event.save(using=using)
    return event


def describe(run, using="default"):
    """Operator lines for one run (no token is ever shown — or read:
    GR-159, a token-free view)."""
    ledger = Ledger(run, using, tokens=False)
    counts = ledger.counts()
    lines = [
        f"run {run.run_id}  {run.purpose}  version {run.version_id}  "
        f"{run.language}  [{ledger.terminal_kind or 'UNFINISHED'}]",
        f"  provider            {run.provider} {run.provider_host} id "
        f"{run.language_id}",
        f"  observed identity   {run.observed_identity_digest[:16]}",
        f"  budget              {counts['possibly_billed']} possibly billed "
        f"of {run.max_submissions} (planned {run.planned_submissions}; "
        f"{counts['intents']} POST attempt(s))",
        f"  executions          {counts['done']} done, "
        f"{counts['pending_tokens']} pending token(s), "
        f"{counts['unknown']} UNKNOWN",
    ]
    return lines
