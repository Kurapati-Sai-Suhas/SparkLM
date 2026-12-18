"""
The Judge0 certification runner (QP-G91, S12).

`certification.certify` and `certification.oracle_execute_canonical` take an
injected `runner(source, language, stdin)` that returns a Judge0-shaped
verdict dict. `LocalRunner` is the labelled stand-in; this module is the
runner for the REAL grading runtime. It is built on
`execution_provider.Judge0Provider` (no second Judge0 client), classifies
through `execution_status.classify_judge0` (the unified QP-G89/U2a policy),
sanitizes with `judge0_diagnostics.sanitize` and bounds time with
`grading_deadline.Deadline`.

── What one certification run may spend ────────────────────────────────────

  * ONE shared deadline for the whole run (`deadline_seconds`, bounded by
    MAX_DEADLINE_SECONDS); a submission is never STARTED with less than
    MIN_SUBMIT_SECONDS left.
  * At most POLL_MAX_ATTEMPTS polls per submission (the learner grader's
    cap), each GET bounded by what is left of the deadline.
  * A HARD cap on submissions (POSTs) per run: `max_submissions`, given
    explicitly by the operator, never a default and never "unlimited". When
    it is reached the run stops (fail closed) before the next POST.
  * Fixed execution limits (CERTIFICATION_LIMITS) on every submission, and
    nothing else: never `wait`, never `expected_output`.

On a pay-per-use RapidAPI plan the `X-RateLimit-Submissions-Limit` header is
0 and `...-Remaining` goes NEGATIVE in normal use (owner diagnostic,
2026-12-11). Neither is read here: only an HTTP 429 means rate or quota
exhaustion, and it stops the run.

── Provider failures are never evidence ────────────────────────────────────

Anything `classify_judge0` does not attribute to the program — queued or
processing at the poll cap, status 4 (never requested), 13, 14, unknown
ids, HTTP 401/403/429, timeouts, malformed JSON, invalid base64 — marks the
run INCOMPLETE and, in the default strict mode, raises `Judge0RunInterrupted`
out of the probe loop. `certify` runs every probe before its write
transaction, so an interrupted certification writes NOTHING: no FAIL header
and no BLOCKED row. The canonical Oracle instead records the interrupted
cases as UNAVAILABLE / ERROR rows (never FAILED, never negative evidence;
corrected after review E-08), and the canonical quality gate refuses to
record an incomplete campaign (review E-02). A provider failure can
therefore never become negative reference evidence, a vacuous
NEGATIVE_PROBE, or a kill (GR-120, GR-121), and a partial run can never
yield a PASS header. A re-run after an interruption POSTs again: the
re-poll path applies only within one run, so budget a full re-run.

── Duplicate submissions ───────────────────────────────────────────────────

Every execution is keyed by (source digest, stdin digest). Once a POST has
returned a token, a retry of that execution while its result is still
outstanding RE-POLLS the token; it is never submitted again. A call after
the execution COMPLETED is a new execution (the canonical Oracle runs each
case twice on purpose, and a replayed result would fake determinism).
Polls are not billed submissions; they are counted and reported
separately.

── The host ────────────────────────────────────────────────────────────────

The only RapidAPI host this runner talks to is `judge0-ce.p.rapidapi.com`
(`execution_config.DEFAULT_JUDGE0_HOST`): the language ids in
`common.languages` are Judge0 CE ids, and the owner's account is subscribed
to Judge0 CE only (2026-12-11). Any other RapidAPI host — Judge0 Extra CE
included, which would answer 403 — is refused BEFORE any request. A
self-hosted Judge0 (`JUDGE0_URL`) is allowed and never receives the key.
"""

import hashlib
import logging
import math
import time
from urllib.parse import urlparse

from common import execution_config, languages
from groups import (
    execution_identity, execution_status, grading_deadline,
    judge0_diagnostics,
)
from groups.execution_provider import Judge0Provider, ProviderMetadataError

logger = logging.getLogger(__name__)

#: The ONLY RapidAPI host a certification may run against.
CERTIFIABLE_RAPIDAPI_HOSTS = frozenset({execution_config.DEFAULT_JUDGE0_HOST})

#: Sent explicitly on EVERY certification submission. Equal to the values the
#: 2026-10-04 runtime-identity snapshot recorded as EXPLICIT (and the
#: provider's defaults then): 5 s CPU, 256000 KB memory. Wall time and stack
#: stay the provider's defaults and are recorded as such in the identity.
#: QP-G94 (GR-145): these are now the DEFAULTS of the one effective limits
#: policy, `common.execution_config.judge0_limits()`, which grading sends
#: too; a runner sends whatever that returns (validated, fail closed).
CERTIFICATION_LIMITS = execution_config.default_judge0_limits()

#: `/config_info` field that bounds each limit; a limit above it would make
#: Judge0 reject every submission.
_LIMIT_MAXIMA = {"cpu_time_limit": "max_cpu_time_limit",
                 "memory_limit": "max_memory_limit",
                 "wall_time_limit": "max_wall_time_limit",
                 "stack_limit": "max_stack_limit"}

#: Per-submission poll cap and timings: the learner grader's values
#: (`coding_views.POLL_MAX_ATTEMPTS` etc.; pinned equal by a test).
POLL_MAX_ATTEMPTS = 20
POLL_INTERVAL_SECONDS = 0.5
POST_TIMEOUT_SECONDS = 15.0
POLL_REQUEST_TIMEOUT_SECONDS = 10.0
MIN_SUBMIT_SECONDS = 3.0

#: The shared deadline of one certification run.
DEFAULT_DEADLINE_SECONDS = 900.0
MAX_DEADLINE_SECONDS = 3600.0

#: A sanity ceiling on `max_submissions`: a typo must not authorise a
#: campaign. One 12-case question needs at most 36 per language.
MAX_SUBMISSIONS_CEILING = 500

#: Metadata reads before a run: /about, /config_info, /languages/{id}.
METADATA_REQUESTS = 3

#: Provider kinds that are Judge0 deployments.
JUDGE0_PROVIDERS = frozenset({execution_config.PROVIDER_JUDGE0_RAPIDAPI,
                              execution_config.PROVIDER_JUDGE0_SELF_HOSTED})

#: Test seams: the HTTP layer handed to `Judge0Provider` (None = `requests`)
#: and the poll sleep. Tests replace both; nothing here ever reads `.env`.
_http = None
_sleep = time.sleep


class Judge0RunRefused(Exception):
    """A precondition failed before any request was made."""


class Judge0RunInterrupted(Exception):
    """
    The provider failed mid-run. Nothing the run measured may be recorded:
    the run is incomplete, never a verdict about the program.
    """

    def __init__(self, reason, *, outcome="", retryable=False):
        super().__init__(reason)
        self.reason = reason
        self.outcome = outcome
        self.retryable = retryable


def _sha(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


# ═══════════════════════════════════════════════════════════════════════
# Preconditions that need no request
# ═══════════════════════════════════════════════════════════════════════

def host_problems(config):
    """
    Why `config` must not be used for certification ([] when it may).

    RapidAPI: https, a base URL whose host IS the configured
    `X-RapidAPI-Host` (the key goes to that host and nowhere else), a host
    in CERTIFIABLE_RAPIDAPI_HOSTS, and a key. Self-hosted: allowed; the
    RapidAPI key is never sent to it (`Judge0Config.headers`).
    """
    problems = []
    parsed = urlparse(config.base_url or "")
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return ["no Judge0 base URL is configured"]
    if config.provider != execution_config.PROVIDER_JUDGE0_RAPIDAPI:
        return []
    if parsed.scheme != "https":
        problems.append("a RapidAPI base URL must be https")
    configured = (config.host or "").strip().lower()
    if hostname != configured:
        problems.append(
            f"the base URL host {hostname!r} is not the configured "
            f"X-RapidAPI-Host {configured!r}: the key would go to a host "
            f"other than the one it is configured for")
    if configured not in CERTIFIABLE_RAPIDAPI_HOSTS:
        problems.append(
            f"refusing RapidAPI host {configured!r}: certification runs "
            f"only against {sorted(CERTIFIABLE_RAPIDAPI_HOSTS)} (the Judge0 "
            f"CE catalogue that common.languages' ids name, and the only "
            f"product the account is subscribed to; Judge0 Extra CE would "
            f"answer 403). Set JUDGE0_API_HOST or JUDGE0_URL accordingly.")
    if not config.api_key:
        problems.append("JUDGE0_API_KEY is not set for the RapidAPI host")
    return problems


def _bounded_deadline(seconds):
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        raise Judge0RunRefused(f"deadline must be a number, got {seconds!r}")
    if not math.isfinite(value) or value <= 0 or value > MAX_DEADLINE_SECONDS:
        raise Judge0RunRefused(
            f"deadline must be in (0, {MAX_DEADLINE_SECONDS:g}] seconds, "
            f"got {seconds!r}")
    return value


def validate_budget(max_submissions):
    """The submission cap as an int, or Judge0RunRefused."""
    if isinstance(max_submissions, bool) or not isinstance(max_submissions,
                                                           int):
        raise Judge0RunRefused("an explicit integer submission budget "
                               "(--max-submissions N) is required")
    if max_submissions < 1 or max_submissions > MAX_SUBMISSIONS_CEILING:
        raise Judge0RunRefused(
            f"--max-submissions must be between 1 and "
            f"{MAX_SUBMISSIONS_CEILING}, got {max_submissions}")
    return max_submissions


# ═══════════════════════════════════════════════════════════════════════
# The plan: how many submissions a certification run makes
# ═══════════════════════════════════════════════════════════════════════

def planned_submissions(version, language, spec, using="default"):
    """
    The submissions `certification.certify` would make for `language`,
    counted per probe BEFORE any request (pure apart from DB reads).

        ROUND_TRIP          one per case (function problems only)
        STARTER_COMPILE /
        NEGATIVE_PROBE      one stub run per case (shared by both probes)
        LANGUAGE_REFERENCE  one per case, only with an approved, active
                            reference in that language

    The count is exact for a complete run and an upper bound otherwise: a
    run stops at the first provider failure, and `certify` re-uses an
    identical PASS header without executing. Polls are NOT submissions: each submission needs 1 to
    POLL_MAX_ATTEMPTS GETs (0 when the create response is already terminal).
    """
    from groups import certification
    from groups.canonical import kinds as k

    if spec is None:
        raise Judge0RunRefused(f"version {version.pk} is not canonical")
    problems = certification.binding_problems(version, spec, language, using)
    cases = len(spec.cases)
    reference = certification.reference_for(version.question_id, language,
                                            using)
    probes = {
        "ROUND_TRIP": cases if isinstance(spec.kind, k.FunctionKind) else 0,
        "STARTER_COMPILE+NEGATIVE_PROBE": cases,
        "LANGUAGE_REFERENCE": cases if reference is not None else 0,
    }
    if problems:
        probes = {name: 0 for name in probes}
    submissions = sum(probes.values())
    return {
        "language": language, "version": version.pk, "cases": cases,
        "probes": probes, "submissions": submissions,
        "poll_requests_min": submissions,
        "poll_requests_max": submissions * POLL_MAX_ATTEMPTS,
        "metadata_requests": METADATA_REQUESTS,
        "reference": None if reference is None else reference.pk,
        "problems": problems,
    }


def format_plan(plan):
    probes = ", ".join(f"{name} {count}"
                       for name, count in plan["probes"].items())
    lines = [
        f"PLAN {plan['language']}: {plan['submissions']} submission(s) "
        f"[{probes}] over {plan['cases']} case(s)",
        f"  poll requests       {plan['poll_requests_min']}.."
        f"{plan['poll_requests_max']} (not submissions; at most "
        f"{POLL_MAX_ATTEMPTS} per submission)",
        f"  metadata requests   {plan['metadata_requests']} (GET /about, "
        f"/config_info, /languages/{{id}})",
    ]
    for problem in plan.get("problems") or []:
        lines.append(f"  ! refused: {problem}")
    return lines


# ═══════════════════════════════════════════════════════════════════════
# The runner
# ═══════════════════════════════════════════════════════════════════════

class SubmissionBudget:
    """A hard cap on POSTs. `take()` before every POST; fail closed."""

    def __init__(self, limit):
        self.limit = validate_budget(limit)
        self.used = 0

    @property
    def exhausted(self):
        return self.used >= self.limit

    def take(self):
        if self.exhausted:
            return False
        self.used += 1
        return True


class Judge0CertificationRunner:
    """
    `runner(source, language, stdin)` on the configured Judge0 deployment,
    for ONE language and ONE certification run.

    Refuses at construction (no request) for a host that may not be used,
    an absent budget or an unbounded deadline.
    """

    def __init__(self, language, *, max_submissions,
                 deadline_seconds=DEFAULT_DEADLINE_SECONDS, config=None,
                 strict=True, limits=None):
        lang = languages.get(language)
        if lang is None:
            raise Judge0RunRefused(f"unknown language {language!r}")
        self.language = lang.key
        self.language_id = lang.judge0_id
        self.config = config or execution_config.judge0_config()
        problems = host_problems(self.config)
        if problems:
            raise Judge0RunRefused("; ".join(problems))
        self.budget = SubmissionBudget(max_submissions)
        self.deadline = grading_deadline.Deadline(
            _bounded_deadline(deadline_seconds))
        self.provider = Judge0Provider(self.config, sleep=_sleep, http=_http)
        # GR-145: the ONE effective limits policy (grading sends the same).
        try:
            self.limits = dict(limits if limits is not None
                               else execution_config.judge0_limits())
        except execution_config.ExecutionConfigError as exc:
            raise Judge0RunRefused(str(exc)) from None
        self.strict = strict
        #: One sanitized record per call: no token, no URL, no key.
        self.ledger = []
        #: The DURABLE ledger (GR-148, `groups.judge0_ledger.Ledger`), when
        #: attached: every POST is preceded by a committed INTENT and
        #: followed by its committed outcome, and a resumed run replays it.
        self.store = None
        #: (source sha, stdin sha) -> the occurrence of its CURRENT
        #: execution; it advances only when an execution completes, so a
        #: retry of an unfinished one re-polls instead of re-POSTing, and a
        #: deliberate repeat (the Oracle's second run) is a new execution.
        self._occurrence = {}
        #: execution key -> the token of its UNFINISHED submission. A call
        #: for a key listed here is a retry: it re-polls, never re-POSTs.
        self._tokens = {}
        self._attempts = {}
        self._unresolved = set()
        self._fatal = None
        #: Executions answered from the ledger without any request.
        self.replayed = 0

    def attach(self, store):
        """Bind the durable ledger session this run writes through."""
        self.store = store
        return self

    # ── state ────────────────────────────────────────────────────────

    @property
    def host(self):
        return execution_identity._host_of(self.config)

    @property
    def incomplete(self):
        """True while any execution of this run failed and is unresolved,
        or after a fatal provider failure. An incomplete run is never
        recorded."""
        return self._fatal is not None or bool(self._unresolved)

    def counts(self):
        counts = {"submissions": self.provider.request_counts["submit"],
                  "polls": self.provider.request_counts["poll"],
                  "metadata": self.provider.request_counts["metadata"],
                  "budget": self.budget.limit}
        if self.store is not None:
            counts["replayed"] = self.replayed
            counts["billed_in_run"] = self.store.possibly_billed()
        return counts

    @property
    def fatal(self):
        return self._fatal

    # ── metadata (GET only) ──────────────────────────────────────────

    def _metadata_timeout(self):
        left = self.deadline.remaining()
        if left <= 0:
            raise Judge0RunRefused("the run deadline expired before the "
                                   "provider metadata was read")
        return min(self.config.request_timeout_seconds, left)

    def observe(self):
        """
        (IdentitySpec, config_info) read from the provider's metadata for
        this runner's language and limits. Raises Judge0RunRefused,
        sanitized, when the metadata is unusable.
        """
        from groups import judge0_ledger

        try:
            judge0_ledger.assert_no_open_transaction()
        except judge0_ledger.OpenTransaction as exc:
            raise Judge0RunRefused(str(exc)) from None
        try:
            about = self.provider.about(self._metadata_timeout())
            config_info = self.provider.config_info(self._metadata_timeout())
            meta = self.provider.language(self.language_id,
                                          self._metadata_timeout())
        except ProviderMetadataError as exc:
            raise Judge0RunRefused(
                "provider metadata unavailable: "
                + judge0_diagnostics.sanitize(str(exc))) from None
        spec = execution_identity.build_identity(
            self.config, self.language, self.language_id, about=about,
            config_info=config_info, language_meta=meta,
            limits_sent=self.limits)
        return spec, config_info

    # ── one execution ────────────────────────────────────────────────

    def __call__(self, source, language, stdin=""):
        if languages.canonical(language) != self.language:
            raise Judge0RunRefused(f"this runner certifies {self.language}, "
                                   f"not {language!r}")
        if self._fatal is not None:
            raise self._fatal
        stdin = stdin or ""
        digests = (_sha(source), _sha(stdin))
        key = digests + (self._occurrence.get(digests, 1),)
        try:
            # GR-146: never a provider call inside an open transaction.
            from groups import judge0_ledger
            judge0_ledger.assert_no_open_transaction()
        except Exception as exc:                             # noqa: BLE001
            return self._stop(key, None, str(exc), outcome="OPEN_TRANSACTION")
        # A pending token for this exact execution means this call is a
        # RETRY of it: poll that token. Otherwise it is a new execution —
        # including a deliberate repeat (the Oracle runs each case twice to
        # detect nondeterminism, so a COMPLETED result is never replayed
        # within a run; on RESUME the ledger replays exactly the executions
        # the interrupted run completed, in the same order).
        token = self._tokens.get(key)
        attempt = self._attempts.get(key, 1)
        verdict = None
        if token is None and self.store is not None:
            state = self.store.state(key)
            attempt = state.attempt
            if state.state == "DONE":
                self.replayed += 1
                return self._finish(key, None, state.verdict, attempt,
                                    replay=True)
            if state.state == "UNKNOWN":
                return self._stop(key, None, (
                    f"SAFE STOP: an earlier POST of this execution "
                    f"(attempt {attempt}) may have been accepted and its "
                    f"answer was lost; it is never resubmitted "
                    f"automatically. Reconcile with `judge0_ledger "
                    f"reconcile --run {self.store.run.run_id}`"),
                    outcome="OUTCOME_UNKNOWN")
            if state.state == "REPOLL":
                token = state.token
                self._tokens[key] = token
        self._attempts[key] = attempt
        if token is None:
            if self.store is not None:
                self.budget.used = self.store.possibly_billed()
            if not self.budget.take():
                return self._stop(key, None, (
                    f"submission budget exhausted ({self.budget.used} of "
                    f"{self.budget.limit}): stopping before another POST"))
            left = self.deadline.remaining()
            if left < MIN_SUBMIT_SECONDS:
                self.budget.used -= 1          # nothing was sent
                return self._stop(key, None, (
                    f"run deadline reached ({left:.1f}s left) before a "
                    f"submission could start"))
            # The INTENT is COMMITTED before the POST is sent: a crash from
            # here on leaves a record that money may have been spent.
            if not self._journal("INTENT", key, attempt):
                self.budget.used -= 1          # nothing was sent
                return self._stop(key, None, self._fatal_reason,
                                  outcome="LEDGER_FAILURE")
            outcome, token, verdict = self.provider.submit(
                source, self.language_id, stdin, limits=self.limits,
                timeout=min(POST_TIMEOUT_SECONDS, left))
            self._last_post = outcome
            if outcome == "NOT_SUBMITTED":
                self.budget.used -= 1          # definitely not created
            if not self._journal(f"POST_{outcome}", key, attempt,
                                 token=token or "",
                                 category=(verdict or {}).get(
                                     "judge0_category", "") or ""):
                return self._stop(key, token, self._fatal_reason,
                                  outcome="LEDGER_FAILURE")
            if token:
                self._tokens[key] = token
        if verdict is None:
            before = self.provider.request_counts["poll"]
            verdict = self.provider.poll_submission(
                token, attempts=POLL_MAX_ATTEMPTS,
                interval=POLL_INTERVAL_SECONDS, deadline=self.deadline,
                request_timeout=POLL_REQUEST_TIMEOUT_SECONDS)
            if not self._journal(
                    "POLLED", key, attempt, token=token,
                    polls=self.provider.request_counts["poll"] - before,
                    status_id=verdict.get("status_id"),
                    category=verdict.get("judge0_category", "") or ""):
                return self._stop(key, token, self._fatal_reason,
                                  outcome="LEDGER_FAILURE")
        return self._finish(key, token, verdict, attempt,
                            replay=False,
                            journal=not (token is None and verdict is not None
                                         and self._last_post == "UNKNOWN"))

    #: Provider categories after which a token's result may still be
    #: fetched later (the submission exists, the poll did not finish).
    REPOLL_CATEGORIES = frozenset({
        "polling_deadline", "rate_limited", "quota", "authentication",
        "not_subscribed", "provider_unavailable"})

    def _result_class(self, token, verdict, status):
        if status.attributable:
            return "DONE"
        if token and "error" in (verdict or {}) and \
                (verdict.get("judge0_category") or "") in \
                self.REPOLL_CATEGORIES:
            return "REPOLL"
        return "CLOSED"

    def _journal(self, kind, key, attempt, **fields):
        """Append one durable ledger event (no-op without a ledger). False,
        and the run is fatally stopped, when the ledger cannot be written:
        nothing further is sent to the provider."""
        if self.store is None:
            return True
        from groups import judge0_ledger as jl

        try:
            self.store.append(kind, key=key, attempt=attempt, **fields)
            return True
        except jl.RunClosed as exc:
            self._fatal_reason = (
                f"ledger run {self.store.run.run_id} was closed "
                f"({exc.kind}) while this process executed it: stopping "
                f"before any further request (QP-G94 G-02). Nothing can be "
                f"recorded for this run")
            logger.error("judge0 certification %s: %s", self.language,
                         self._fatal_reason)
            return False
        except Exception as exc:                             # noqa: BLE001
            self._fatal_reason = (
                f"the execution ledger could not be written "
                f"({type(exc).__name__}) at {kind}: stopping before any "
                f"further request (GR-148). The run is INCOMPLETE; resume "
                f"it once the database is healthy")
            logger.error("judge0 certification %s: %s", self.language,
                         self._fatal_reason)
            return False

    _fatal_reason = ""

    _last_post = ""

    def _finish(self, key, token, verdict, attempt=1, replay=False,
                journal=True):
        safe = _public(verdict)
        status = execution_status.classify_judge0(verdict)
        self._note(key, token, safe, status.outcome, status)
        result_class = self._result_class(token, verdict, status)
        # An UNKNOWN POST gets no RESULT: its POST_UNKNOWN event already
        # says what is known, and only an operator may close it.
        if not replay and journal and not self._journal(
                "RESULT", key, attempt, token=token or "",
                result_class=result_class, outcome=status.outcome,
                status_id=safe.get("status_id"),
                category=status.category or "",
                verdict=safe if result_class == "DONE" else {},
                detail={"detail": judge0_diagnostics.sanitize(
                    status.detail or "")}):
            # The result was paid for and is not persisted: stop. A resume
            # re-polls its token (never a new POST).
            return self._stop(key, token, self._fatal_reason,
                              outcome="LEDGER_FAILURE")
        if status.attributable:
            self._unresolved.discard(key)
            self._tokens.pop(key, None)
            self._attempts.pop(key, None)
            self._occurrence[key[:2]] = key[2] + 1
            return dict(safe)
        if result_class == "CLOSED":
            # This attempt is spent; a later attempt is a new POST.
            self._tokens.pop(key, None)
            self._attempts[key] = attempt + 1
        reason = (f"provider failure ({status.outcome}"
                  + (f", {status.category}" if status.category else "")
                  + f"): {judge0_diagnostics.sanitize(status.detail)}")
        # Only a submission still pending at the poll cap may be retried,
        # and only by re-polling its token; everything else ends the run.
        repollable = (token is not None and key in self._tokens
                      and status.category == "polling_deadline"
                      and self.deadline.remaining() > POLL_INTERVAL_SECONDS)
        logger.warning("judge0 certification %s: %s", self.language,
                       judge0_diagnostics.sanitize(reason))
        interruption = Judge0RunInterrupted(reason, outcome=status.outcome,
                                            retryable=repollable)
        if repollable:
            self._unresolved.add(key)
        else:
            self._fatal = interruption
            self._journal_stop(key, status.outcome, reason)
        if self.strict:
            raise interruption
        return safe

    def _journal_stop(self, key, outcome, reason):
        if self.store is None:
            return
        try:
            self.store.append("STOPPED", outcome=outcome[:40],
                              detail={"reason": judge0_diagnostics.sanitize(
                                  reason),
                                  "source_sha256": key[0][:16]})
        except Exception:                                    # noqa: BLE001
            pass        # the run is already stopped; the INTENTs stand

    def _stop(self, key, token, reason, outcome="RUN_LIMIT"):
        self._fatal = Judge0RunInterrupted(reason, outcome=outcome)
        if outcome != "LEDGER_FAILURE":
            self._journal_stop(key, outcome, reason)
        self.ledger.append({"seq": len(self.ledger) + 1,
                            "language": self.language,
                            "source_sha256": key[0][:16],
                            "stdin_sha256": key[1][:16], "token_sha256": "",
                            "outcome": outcome, "status_id": None,
                            "category": "", "detail": reason})
        logger.warning("judge0 certification %s: %s", self.language, reason)
        if self.strict:
            raise self._fatal
        return {"error": reason, "judge0_category": "run_limit",
                "judge0_detail": reason, "judge0_retryable": False}

    def _note(self, key, token, verdict, outcome, status=None):
        self.ledger.append({
            "seq": len(self.ledger) + 1, "language": self.language,
            "source_sha256": key[0][:16], "stdin_sha256": key[1][:16],
            "token_sha256": _sha(token)[:16] if token else "",
            "outcome": outcome,
            "status_id": verdict.get("status_id"),
            "category": getattr(status, "category", "") or "",
            "detail": judge0_diagnostics.sanitize(
                getattr(status, "detail", "") or ""),
            "submissions_used": self.budget.used,
        })


def _public(verdict):
    """The verdict callers see and may store: no token, sanitized text."""
    out = {key: value for key, value in dict(verdict or {}).items()
           if key != "token"}
    for key in ("error", "judge0_detail", "status"):
        if isinstance(out.get(key), str):
            out[key] = judge0_diagnostics.sanitize(out[key])
    return out


# ═══════════════════════════════════════════════════════════════════════
# Runtime identity: what the runner certifies against
# ═══════════════════════════════════════════════════════════════════════

def identity_problems(spec, config_info, runner):
    """
    Why the observed identity must not be certified against ([] if fine).

    Exact-match runtime policy: the provider's runtime for the configured
    id must equal `languages.expected_runtime` exactly. The fixed limits
    must be within the provider's maxima, else Judge0 rejects every
    submission.
    """
    problems = []
    expected = languages.expected_runtime(runner.language, runner.language_id)
    if not expected:
        problems.append(f"no runtime is pinned for {runner.language} id "
                        f"{runner.language_id} (common.languages."
                        f"EXPECTED_RUNTIMES)")
    elif spec.runtime_name != expected:
        problems.append(
            f"runtime mismatch for {runner.language} id {runner.language_id}:"
            f" the provider reports "
            f"{judge0_diagnostics.sanitize(spec.runtime_name)!r}, policy "
            f"expects {expected!r} (exact match required; a runtime change "
            f"is a deliberate certification event)")
    for name, value in runner.limits.items():
        maximum = (config_info or {}).get(_LIMIT_MAXIMA[name])
        if isinstance(maximum, bool) or not isinstance(maximum,
                                                       (int, float)):
            problems.append(f"the provider does not report "
                            f"{_LIMIT_MAXIMA[name]}; {name}={value} cannot "
                            f"be verified")
        elif value > maximum:
            problems.append(f"{name}={value} exceeds the provider's "
                            f"{_LIMIT_MAXIMA[name]}={maximum}")
    return problems


def record_identity(spec, using, detail):
    """The content-addressed RuntimeIdentity for `spec` + one observation."""
    from groups.models import RuntimeIdentity, RuntimeObservation

    identity, _created = RuntimeIdentity.objects.using(using).get_or_create(
        identity_digest=spec.digest(),
        defaults={
            "schema_version": execution_identity.IDENTITY_SCHEMA_VERSION,
            "provider": spec.provider, "provider_host": spec.provider_host,
            "provider_version": spec.provider_version,
            "language_key": spec.language_key,
            "language_id": spec.language_id,
            "runtime_name": spec.runtime_name,
            "expected_runtime": spec.expected_runtime,
            "policy_match": spec.policy_match,
            "compile_cmd": spec.compile_cmd, "run_cmd": spec.run_cmd,
            "compiler_options": spec.compiler_options,
            "limits": spec.limits, "config_digest": spec.config_digest,
            "image_digest": spec.image_digest,
            "assurance": spec.assurance,
        })
    RuntimeObservation.objects.using(using).create(
        identity=identity, source=RuntimeObservation.SOURCE_METADATA_PROBE,
        detail=detail)
    return identity


def judge0_pairing_problems(runner, runtime_identity):
    """
    Why `runner` must not record evidence against `runtime_identity`
    ([] when it may). For `certification.runner_pairing_problems`.

    A Judge0 runner pairs only with a non-stand-in identity of the SAME
    configured provider, host, language and language id, whose runtime
    matches policy exactly and whose recorded limits are the ones the
    runner sends. Conversely a Judge0 identity is recorded only by the
    Judge0 runner: no other callable may write evidence about the grading
    runtime.
    """
    from groups import certification

    problems = []
    identity_is_judge0 = getattr(runtime_identity, "provider",
                                 None) in JUDGE0_PROVIDERS
    if not isinstance(runner, Judge0CertificationRunner):
        if identity_is_judge0 and not isinstance(runner,
                                                 certification.LocalRunner):
            problems.append(
                f"a Judge0 runtime ({runtime_identity.provider}) may be "
                f"recorded only by the Judge0 certification runner, not "
                f"{type(runner).__name__}")
        return problems
    if runtime_identity is None:
        return ["the Judge0 runner needs an observed runtime identity"]
    if certification.is_standin(runtime_identity):
        return ["the Judge0 runner may not record against the labelled "
                "local stand-in runtime"]
    expected = {
        "provider": runner.config.provider,
        "provider_host": runner.host,
        "language_key": runner.language,
        "language_id": runner.language_id,
    }
    for field, value in expected.items():
        actual = getattr(runtime_identity, field, None)
        if actual != value:
            problems.append(f"runtime identity {field} is {actual!r}, the "
                            f"runner's is {value!r}")
    want = languages.expected_runtime(runner.language, runner.language_id)
    if not runtime_identity.policy_match or not want or \
            runtime_identity.runtime_name != want or \
            runtime_identity.expected_runtime != want:
        problems.append(
            f"runtime identity {runtime_identity.pk} does not match the "
            f"runtime policy exactly ({runtime_identity.runtime_name!r} vs "
            f"{want!r})")
    limits = runtime_identity.limits or {}
    for name, value in runner.limits.items():
        entry = limits.get(name) or {}
        if entry.get("value") != value or \
                entry.get("source") != execution_identity.LIMIT_EXPLICIT:
            problems.append(f"runtime identity limit {name} is "
                            f"{entry or None!r}, the runner sends {value!r}")
    return problems


# ═══════════════════════════════════════════════════════════════════════
# QP-G94: re-observation (GR-147) and the durable ledger (GR-148)
# ═══════════════════════════════════════════════════════════════════════

#: The identity fields an operator needs to see when the runtime drifted.
_IDENTITY_FIELDS = ("provider", "provider_host", "provider_version",
                    "language_key", "language_id", "runtime_name",
                    "compile_cmd", "run_cmd", "compiler_options", "limits",
                    "config_digest", "image_digest")


def identity_differences(spec, runtime_identity):
    """[field names] on which the observed `spec` and a recorded identity
    differ (values are not printed: they may be long, and `limits` and the
    config digest are compared whole)."""
    return [name for name in _IDENTITY_FIELDS
            if getattr(spec, name, None) !=
            getattr(runtime_identity, name, None)]


def unsaved_identity(spec, using="default"):
    """A RuntimeIdentity INSTANCE for `spec`, not saved: the Judge0 command
    checks pairing before execution and records the row only with the
    evidence (GR-146: an interrupted run writes no identity). Read on the
    database the command writes to (review G-06): a row of ANOTHER database
    would lend its primary key to a reuse lookup here."""
    from groups.models import RuntimeIdentity

    existing = RuntimeIdentity.objects.using(using).filter(
        identity_digest=spec.digest()).first()
    if existing is not None:
        return existing
    return RuntimeIdentity(
        identity_digest=spec.digest(),
        schema_version=execution_identity.IDENTITY_SCHEMA_VERSION,
        provider=spec.provider, provider_host=spec.provider_host,
        provider_version=spec.provider_version,
        language_key=spec.language_key, language_id=spec.language_id,
        runtime_name=spec.runtime_name,
        expected_runtime=spec.expected_runtime,
        policy_match=spec.policy_match, compile_cmd=spec.compile_cmd,
        run_cmd=spec.run_cmd, compiler_options=spec.compiler_options,
        limits=spec.limits, config_digest=spec.config_digest,
        image_digest=spec.image_digest, assurance=spec.assurance)


def reobserve(runner, runtime_identity):
    """
    GR-147 (review E-04): re-read `/about`, `/config_info` and
    `/languages/{id}` through the runner's provider IMMEDIATELY before a
    Judge0-backed Oracle or quality-gate run, and compare the live runtime
    with the configured policy AND with the identity the certification is
    bound to. Returns the observed IdentitySpec; raises Judge0RunRefused —
    before any submission — on an outage or unusable metadata (the provider
    is UNAVAILABLE), a runtime that no longer matches policy, limits the
    provider no longer accepts, or ANY difference from the paired identity
    (drift, a different provider/host/id, changed limits or configuration).
    """
    if runtime_identity is None:
        raise Judge0RunRefused("no certified runtime identity to compare "
                               "the live runtime with")
    spec, config_info = runner.observe()
    problems = identity_problems(spec, config_info, runner)
    if spec.digest() != runtime_identity.identity_digest:
        changed = identity_differences(spec, runtime_identity)
        problems.append(
            f"runtime drift: the provider's live identity "
            f"{spec.digest()[:16]} differs from the certified runtime "
            f"{runtime_identity.pk} ({runtime_identity.identity_digest[:16]})"
            f" in {changed or ['the identity digest']}. Evidence would be "
            f"recorded against a runtime it did not execute on; re-certify "
            f"on the live runtime (a runtime change is a deliberate "
            f"certification event)")
    if problems:
        raise Judge0RunRefused("refusing before any submission: "
                               + "; ".join(problems))
    return spec


def attach_ledger(runner, *, purpose, version, observed, runtime_identity,
                  planned, plan, operator, using="default", resume=None):
    """
    Open (or resume) the durable ledger run for `runner` and attach it.
    Committed before any submission. Raises Judge0RunRefused, with nothing
    sent, when the ledger refuses: an unfinished run of the same purpose,
    version and language holds a spend; or a resume names a run of another
    purpose/version/language/budget/plan, a run whose observed runtime
    differs from the live one, a closed run, or one with UNKNOWN POSTs.
    """
    from groups import judge0_ledger as jl

    try:
        if resume:
            store = jl.Ledger.resume(
                resume, purpose=purpose, version=version,
                language=runner.language, observed_digest=observed.digest(),
                max_submissions=runner.budget.limit, plan=plan, using=using)
        else:
            store = jl.Ledger.open(
                purpose=purpose, version=version, language=runner.language,
                provider=observed.provider,
                provider_host=observed.provider_host,
                language_id=observed.language_id,
                observed_digest=observed.digest(),
                observation=jl.observation_summary(observed),
                runtime_identity=runtime_identity, limits=dict(runner.limits),
                max_submissions=runner.budget.limit,
                planned_submissions=planned, plan=plan, operator=operator,
                using=using)
        store.acquire()
    except jl.LedgerError as exc:
        raise Judge0RunRefused(str(exc)) from None
    try:
        runner.attach(store)
        runner.budget.used = store.possibly_billed()
    except BaseException:
        store.release()            # never leave the run's lock behind
        raise
    return store
