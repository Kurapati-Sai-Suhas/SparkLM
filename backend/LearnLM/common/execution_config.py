"""
common.execution_config — the ONE source of the execution provider's
configuration (D-core Phase 0).

── Why this exists ─────────────────────────────────────────────────────────

HISTORICAL (before D-core Phase 0; QP-G90 §13 misread this as current).
Three places named the Judge0 host, with two different defaults:

    LearnLM/settings.py   JUDGE0_API_HOST default "judge0-extra-ce.p.rapidapi.com"
    .env.example          JUDGE0_API_HOST=judge0-extra-ce.p.rapidapi.com
    groups/coding_views   JUDGE0_API_HOST default "judge0-ce.p.rapidapi.com"

and `oracle_execute` read the environment a fourth time with no default at all.
Judge0 CE and Judge0 Extra CE are DIFFERENT products with different language
catalogues, so which runtime a language id named depended on which module
asked. Nothing actually read the settings value — grading has always used
`coding_views`' default — so `judge0-ce` is the effective production default
and becomes the only one.

TODAY (pinned by `test_execution_config` and `test_qpg91_judge0_runner`):
`DEFAULT_JUDGE0_HOST` below is the single source; `settings.py` holds no
Judge0 constant; `.env.example` says `judge0-ce.p.rapidapi.com`; the owner's
local configuration and Render name the same host, and the RapidAPI account
is subscribed to Judge0 CE only (owner diagnostic, 2026-12-11). The
certification runner refuses any other RapidAPI host
(`groups.judge0_certification.host_problems`).

Everything that needs the host, the base URL, the key or the result mode reads
it here, at call time. The settings constants are gone, so a second default
cannot reappear by accident; `test_execution_config` pins that no module reads
the Judge0 environment variables directly.

── What is deliberately NOT configured here ────────────────────────────────

Language ids (`common.languages`) keep their own home: a language id is part
of a language's identity.

── Execution limits: ONE source (QP-G94, GR-145) ──────────────────────────

Until QP-G94 certification sent CPU 5.0 s / memory 256000 KB on every
submission while learner grading sent `JUDGE0_CPU_TIME_LIMIT` /
`JUDGE0_MEMORY_LIMIT` only when an operator set them. The two therefore
recorded DIFFERENT runtime identities, and a routine `runtime_identity
--record` could switch the configured runtime away from the certified one
and withdraw eligibility (review E-10). `judge0_limits()` below is now the
only reader of those two variables and the only definition of the limits
every Judge0 submission carries — grading, the Oracle, the quality gate and
certification alike (`groups.execution_contract.judge0_resource_limits`
delegates here). Unset, each defaults to the value the 2026-10-04 identity
snapshot recorded as the provider's own default (5.0 s, 256000 KB), so the
explicit values change nothing the provider did not already apply. An
invalid value fails CLOSED with a message naming the variable and the fix;
it is never silently replaced by the default.

This module answers "which provider, how do we talk to it, and under which
limits".

Plain data — no Django import — for the same reason `common.languages` has
none: the runner, the oracle command and the settings module all import it.
"""

import math
import os
from dataclasses import dataclass, field
from urllib.parse import urlparse

#: The provider every grading request has gone to when no host is configured.
DEFAULT_JUDGE0_HOST = "judge0-ce.p.rapidapi.com"

#: How a submission's result is obtained.
#:
#: WAIT  — one POST with `wait=true`; the response carries the result. This is
#:         what production has always done.
#: POLL  — POST without waiting, then GET the token until it reaches a
#:         terminal status. For a provider whose `enable_wait_result` is off.
#:
#: The RapidAPI deployment's `/config_info` reported `enable_wait_result:
#: false` on 2026-10-03, and the U2a follow-up (2026-11-30) recorded that the
#: official host answers `wait=true` with `400 {"error":"wait not allowed"}`.
#: So the default is POLL (QP-G89, reconciling D-core with U2a): the grading
#: runner (`coding_views._run_on_judge0`) always uses `wait=false` plus token
#: polling under one shared deadline, whatever this says, and the default now
#: describes what grading actually does. WAIT stays available behind
#: configuration for `execution_provider.Judge0Provider`, and a WAIT response
#: without a status is still classified as an invalid provider response
#: (never a verdict) by `groups.execution_status`.
RESULT_MODE_WAIT = "wait"
RESULT_MODE_POLL = "poll"
RESULT_MODES = (RESULT_MODE_WAIT, RESULT_MODE_POLL)

#: Provider kinds, for execution provenance.
PROVIDER_JUDGE0_RAPIDAPI = "judge0-rapidapi"
PROVIDER_JUDGE0_SELF_HOSTED = "judge0-self-hosted"

#: Every environment variable this module owns. Nothing else may read them.
ENVIRONMENT_VARIABLES = (
    "JUDGE0_API_HOST", "JUDGE0_URL", "JUDGE0_API_KEY",
    "JUDGE0_RESULT_MODE", "JUDGE0_POLL_ATTEMPTS",
    "JUDGE0_POLL_INTERVAL_SECONDS",
    "JUDGE0_CPU_TIME_LIMIT", "JUDGE0_MEMORY_LIMIT",
)

#: The effective execution limits when nothing is configured (GR-145): the
#: values the 2026-10-04 runtime-identity snapshot recorded as the RapidAPI
#: CE deployment's own defaults, and the values every certification so far
#: was bound to.
DEFAULT_CPU_TIME_LIMIT = 5.0
DEFAULT_MEMORY_LIMIT = 256000

#: Sanity bounds. Judge0 CE's documented maxima are 15 s CPU and 512000 KB
#: (`max_cpu_time_limit`, `max_memory_limit`); its minimum memory limit is
#: 2048 KB. A value outside is a typo, and a submission carrying it would be
#: rejected by the provider (a 503 for every learner), so it is refused here,
#: before any request.
CPU_TIME_LIMIT_BOUNDS = (0.1, 15.0)
MEMORY_LIMIT_BOUNDS = (2048, 512000)

#: Judge0 payload field -> the environment variable that overrides it.
LIMIT_VARIABLES = (("cpu_time_limit", "JUDGE0_CPU_TIME_LIMIT"),
                   ("memory_limit", "JUDGE0_MEMORY_LIMIT"))


class ExecutionConfigError(ValueError):
    """The execution provider is configured with a value that cannot work."""


@dataclass(frozen=True)
class Judge0Config:
    host: str
    base_url: str
    # Never in a repr, a log line or an exception message.
    api_key: str = field(repr=False)
    result_mode: str = RESULT_MODE_POLL
    poll_attempts: int = 10
    poll_interval_seconds: float = 1.0
    request_timeout_seconds: float = 15.0

    @property
    def provider(self):
        """Which kind of Judge0 deployment `base_url` points at."""
        hostname = (urlparse(self.base_url).hostname or "").lower()
        if hostname == "rapidapi.com" or hostname.endswith(".rapidapi.com"):
            return PROVIDER_JUDGE0_RAPIDAPI
        return PROVIDER_JUDGE0_SELF_HOSTED

    @property
    def configured(self):
        """Whether a request could possibly succeed."""
        if not self.base_url:
            return False
        if self.provider == PROVIDER_JUDGE0_RAPIDAPI:
            return bool(self.api_key)
        return True

    def headers(self):
        """
        Request headers for this provider.

        The RapidAPI key is sent ONLY to a RapidAPI host. Previously it was
        attached to every request, so pointing `JUDGE0_URL` at a self-hosted
        instance would have handed the production key to whatever answered
        there.
        """
        headers = {"Content-Type": "application/json"}
        if self.provider == PROVIDER_JUDGE0_RAPIDAPI:
            headers["X-RapidAPI-Key"] = self.api_key or ""
            headers["X-RapidAPI-Host"] = self.host
        return headers


def _positive_int(raw, name, default):
    if raw in (None, ""):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ExecutionConfigError(f"{name} must be an integer, got {raw!r}")
    if value < 1:
        raise ExecutionConfigError(f"{name} must be at least 1, got {value}")
    return value


def _positive_float(raw, name, default):
    if raw in (None, ""):
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ExecutionConfigError(f"{name} must be a number, got {raw!r}")
    # `float()` accepts "nan" and "inf": a NaN interval crashes time.sleep and
    # an infinite one hangs the request forever (audit F4).
    if not math.isfinite(value):
        raise ExecutionConfigError(f"{name} must be finite, got {raw!r}")
    if value <= 0:
        raise ExecutionConfigError(f"{name} must be positive, got {value}")
    return value


def _limit_fix(name, default):
    return (f"Set {name} to a value within the bounds, or unset it to use "
            f"the default {default!r} (the value certification is bound "
            f"to); a changed value is a new runtime identity and needs "
            f"re-certification.")


def default_judge0_limits():
    """The limits with nothing configured (a fresh dict)."""
    return {"cpu_time_limit": DEFAULT_CPU_TIME_LIMIT,
            "memory_limit": DEFAULT_MEMORY_LIMIT}


def judge0_limits(environ=None):
    """
    The EFFECTIVE execution limits every Judge0 submission carries
    (QP-G94, GR-145): `{"cpu_time_limit": float, "memory_limit": int}`.

    Read at call time from `environ` (default `os.environ`). Each variable
    unset or empty takes its default; a value that is not a finite number
    in bounds (CPU seconds), or not a whole number of KB in bounds (memory),
    raises `ExecutionConfigError` naming the variable and the fix. Never a
    silent fall-back: a misconfiguration must stop execution before any
    request, not run under limits nobody chose.
    """
    env = os.environ if environ is None else environ
    limits = default_judge0_limits()
    cpu_raw = (env.get("JUDGE0_CPU_TIME_LIMIT") or "").strip()
    if cpu_raw:
        low, high = CPU_TIME_LIMIT_BOUNDS
        try:
            cpu = float(cpu_raw)
        except ValueError:
            raise ExecutionConfigError(
                f"JUDGE0_CPU_TIME_LIMIT must be a number of seconds, got "
                f"{cpu_raw!r}. "
                + _limit_fix("JUDGE0_CPU_TIME_LIMIT", DEFAULT_CPU_TIME_LIMIT))
        if not math.isfinite(cpu) or not low <= cpu <= high:
            raise ExecutionConfigError(
                f"JUDGE0_CPU_TIME_LIMIT must be within [{low:g}, {high:g}] "
                f"seconds, got {cpu_raw!r}. "
                + _limit_fix("JUDGE0_CPU_TIME_LIMIT", DEFAULT_CPU_TIME_LIMIT))
        limits["cpu_time_limit"] = cpu
    memory_raw = (env.get("JUDGE0_MEMORY_LIMIT") or "").strip()
    if memory_raw:
        low, high = MEMORY_LIMIT_BOUNDS
        if not (memory_raw.isascii() and memory_raw.isdigit()):
            raise ExecutionConfigError(
                f"JUDGE0_MEMORY_LIMIT must be a whole number of KB, got "
                f"{memory_raw!r}. "
                + _limit_fix("JUDGE0_MEMORY_LIMIT", DEFAULT_MEMORY_LIMIT))
        memory = int(memory_raw)
        if not low <= memory <= high:
            raise ExecutionConfigError(
                f"JUDGE0_MEMORY_LIMIT must be within [{low}, {high}] KB, "
                f"got {memory_raw!r}. "
                + _limit_fix("JUDGE0_MEMORY_LIMIT", DEFAULT_MEMORY_LIMIT))
        limits["memory_limit"] = memory
    return limits


def judge0_config(environ=None):
    """
    The Judge0 configuration, read from `environ` (default: `os.environ`).

    Read at call time, never cached, so a test or an operator that changes
    the environment is seen immediately. Raises `ExecutionConfigError` for a
    value that cannot work — an unknown result mode is a deployment mistake
    that must be loud, not a silent fall-back to a mode nobody chose.
    """
    env = os.environ if environ is None else environ
    host = (env.get("JUDGE0_API_HOST") or "").strip() or DEFAULT_JUDGE0_HOST
    base_url = (env.get("JUDGE0_URL") or "").strip() or f"https://{host}"
    mode = (env.get("JUDGE0_RESULT_MODE") or "").strip().lower() \
        or RESULT_MODE_POLL
    if mode not in RESULT_MODES:
        raise ExecutionConfigError(
            f"JUDGE0_RESULT_MODE must be one of {', '.join(RESULT_MODES)}, "
            f"got {mode!r}")
    return Judge0Config(
        host=host,
        base_url=base_url.rstrip("/"),
        api_key=(env.get("JUDGE0_API_KEY") or "").strip(),
        result_mode=mode,
        poll_attempts=_positive_int(env.get("JUDGE0_POLL_ATTEMPTS"),
                                    "JUDGE0_POLL_ATTEMPTS", 10),
        poll_interval_seconds=_positive_float(
            env.get("JUDGE0_POLL_INTERVAL_SECONDS"),
            "JUDGE0_POLL_INTERVAL_SECONDS", 1.0),
    )
