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
CERTIFICATION_LIMITS = {"cpu_time_limit": 5.0, "memory_limit": 256000}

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
                 strict=True):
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
        self.limits = dict(CERTIFICATION_LIMITS)
        self.strict = strict
        #: One sanitized record per call: no token, no URL, no key.
        self.ledger = []
        #: execution key -> the token of its UNFINISHED submission. A call
        #: for a key listed here is a retry: it re-polls, never re-POSTs.
        self._tokens = {}
        self._unresolved = set()
        self._fatal = None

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
        return {"submissions": self.provider.request_counts["submit"],
                "polls": self.provider.request_counts["poll"],
                "metadata": self.provider.request_counts["metadata"],
                "budget": self.budget.limit}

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
        key = (_sha(source), _sha(stdin))
        # A pending token for this exact execution means this call is a
        # RETRY of it: poll that token. Otherwise it is a new execution —
        # including a deliberate repeat (the Oracle runs each case twice to
        # detect nondeterminism, so a completed result is never replayed).
        token = self._tokens.get(key)
        verdict = None
        if token is None:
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
            token, verdict = self.provider.create_submission(
                source, self.language_id, stdin, limits=self.limits,
                timeout=min(POST_TIMEOUT_SECONDS, left))
            if token:
                self._tokens[key] = token
        if verdict is None:
            verdict = self.provider.poll_submission(
                token, attempts=POLL_MAX_ATTEMPTS,
                interval=POLL_INTERVAL_SECONDS, deadline=self.deadline,
                request_timeout=POLL_REQUEST_TIMEOUT_SECONDS)
        return self._finish(key, token, verdict)

    def _finish(self, key, token, verdict):
        safe = _public(verdict)
        status = execution_status.classify_judge0(verdict)
        self._note(key, token, safe, status.outcome, status)
        if status.attributable:
            self._unresolved.discard(key)
            self._tokens.pop(key, None)
            return dict(safe)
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
        if self.strict:
            raise interruption
        return safe

    def _stop(self, key, token, reason):
        self._fatal = Judge0RunInterrupted(reason, outcome="RUN_LIMIT")
        self.ledger.append({"seq": len(self.ledger) + 1,
                            "language": self.language,
                            "source_sha256": key[0][:16],
                            "stdin_sha256": key[1][:16], "token_sha256": "",
                            "outcome": "RUN_LIMIT", "status_id": None,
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
