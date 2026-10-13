"""
What did the execution provider actually say? (D-core Phase 0)

PURE. A classification over one provider verdict dict — no requests, no ORM,
no I/O. The caller runs the code; this decides what the answer MEANS.

── Why this exists ─────────────────────────────────────────────────────────

`GradingService` used to reduce a submission like this:

    ok = (actual_norm == expected_norm) and verdict.get('status_id') == 3
    final_status = "accepted" if passed == total else "wrong_answer"
    for v in results:          # 5 -> time_limit, 6 -> compile_error,
        ...                    # 7..12 -> runtime_error

Every status the scan did not name fell through to `wrong_answer`: a missing
status, In Queue (1), Processing (2), Internal Error (13) and Exec Format
Error (14). Those are the PROVIDER failing, not the learner — and a provider
fault reported as Wrong Answer tells a correct learner they are wrong, and on
an adaptive-eligible question moves their rating as if they were.

The same blind spot sat in three operator tools: the Oracle blamed the
reference for a provider fault (`OracleFailed`, which blocks the problem), the
mutation gate counted a provider fault as a KILL (inflating adequacy), and
the reseed example check called it a reference runtime error.

── The state machine ───────────────────────────────────────────────────────

Every verdict lands in exactly one outcome. Six are LEARNER-ATTRIBUTABLE —
the program the learner (or reference) wrote built and ran, and the result is
about that program:

    ACCEPTED        ran to completion (graded ACCEPTED only if output matches)
    WRONG_ANSWER    ran, output wrong
    COMPILE_ERROR   did not build
    RUNTIME_ERROR   crashed (SIGSEGV, SIGFPE, NZEC, ...)
    TIME_LIMIT      exceeded the time limit
    MEMORY_LIMIT    exceeded the memory limit (Judge0 never reports this as a
                    distinct status — an MLE surfaces as a runtime error — so
                    the Judge0 adapter never produces it; the state exists so
                    a provider that does report it has somewhere to go)

Seven are NOT attributable to the learner. They never become a verdict, never
create a learner result, never move adaptive state and never count as
evidence:

    QUEUED / PROCESSING        the provider has not finished (1, 2)
    SYSTEM_ERROR               the provider's own internal error (13)
    EXEC_FORMAT_ERROR          the sandbox could not execute the binary (14)
    PROVIDER_UNAVAILABLE       no usable response: transport failure, quota,
                               subscription, rate limit, 5xx
    INVALID_PROVIDER_RESPONSE  a response without a usable status — including
                               a bare submission token, which is what a
                               provider that ignores `wait=true` returns
    UNKNOWN_PROVIDER_STATUS    a status id this code has never seen

UNKNOWN_PROVIDER_STATUS is deliberate, for the reason `judge0_diagnostics`
keeps an UNKNOWN category: a classifier that forces every value into a known
bucket is how a provider fault became a learner's Wrong Answer.
"""

from dataclasses import dataclass

from groups import judge0_diagnostics

QUEUED = "QUEUED"
PROCESSING = "PROCESSING"
ACCEPTED = "ACCEPTED"
WRONG_ANSWER = "WRONG_ANSWER"
COMPILE_ERROR = "COMPILE_ERROR"
RUNTIME_ERROR = "RUNTIME_ERROR"
TIME_LIMIT = "TIME_LIMIT"
MEMORY_LIMIT = "MEMORY_LIMIT"
SYSTEM_ERROR = "SYSTEM_ERROR"
EXEC_FORMAT_ERROR = "EXEC_FORMAT_ERROR"
PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
INVALID_PROVIDER_RESPONSE = "INVALID_PROVIDER_RESPONSE"
UNKNOWN_PROVIDER_STATUS = "UNKNOWN_PROVIDER_STATUS"

OUTCOMES = (
    QUEUED, PROCESSING, ACCEPTED, WRONG_ANSWER, COMPILE_ERROR, RUNTIME_ERROR,
    TIME_LIMIT, MEMORY_LIMIT, SYSTEM_ERROR, EXEC_FORMAT_ERROR,
    PROVIDER_UNAVAILABLE, INVALID_PROVIDER_RESPONSE, UNKNOWN_PROVIDER_STATUS,
)

#: Outcomes that describe the submitted program. The ONLY ones that may become
#: a learning verdict or a piece of execution evidence.
LEARNER_ATTRIBUTABLE = frozenset({
    ACCEPTED, WRONG_ANSWER, COMPILE_ERROR, RUNTIME_ERROR, TIME_LIMIT,
    MEMORY_LIMIT,
})

#: Everything else: the provider, not the program.
NON_ATTRIBUTABLE = frozenset(OUTCOMES) - LEARNER_ATTRIBUTABLE

#: Non-attributable outcomes where trying again later can plausibly succeed.
#: EXEC_FORMAT_ERROR, INVALID_PROVIDER_RESPONSE and UNKNOWN_PROVIDER_STATUS
#: are deliberately absent: each describes a mismatch between this platform
#: and the provider that a retry reproduces exactly. PROVIDER_UNAVAILABLE is
#: refined by its diagnostic category (a missing subscription does not appear
#: by waiting) — see `RunStatus.retryable`.
RETRYABLE = frozenset({QUEUED, PROCESSING, SYSTEM_ERROR, PROVIDER_UNAVAILABLE})

#: Judge0 CE status ids (https://ce.judge0.com, `/statuses`).
#:
#: 4 "Wrong Answer" is deliberately ABSENT (audit F3). Judge0 reports it only
#: when a submission carries an `expected_output`, and the provider adapter
#: never sends one — output is compared here, by SparkLM. A 4 is therefore the
#: provider describing a comparison it was never asked to make: an anomaly,
#: classified INVALID_PROVIDER_RESPONSE. It used to map to WRONG_ANSWER, which
#: turned a provider anomaly into a learner's verdict.
JUDGE0_STATUS = {
    1: QUEUED,
    2: PROCESSING,
    3: ACCEPTED,
    5: TIME_LIMIT,
    6: COMPILE_ERROR,
    7: RUNTIME_ERROR,    # SIGSEGV
    8: RUNTIME_ERROR,    # SIGXFSZ
    9: RUNTIME_ERROR,    # SIGFPE
    10: RUNTIME_ERROR,   # SIGABRT
    11: RUNTIME_ERROR,   # NZEC
    12: RUNTIME_ERROR,   # Other
    13: SYSTEM_ERROR,    # Internal Error
    14: EXEC_FORMAT_ERROR,
}

#: Statuses the provider may only report for something this platform never
#: asks of it. Each is an anomaly, never a learner outcome.
_UNREQUESTED_STATUSES = {
    4: "Judge0 reported Wrong Answer, but no expected_output is ever sent; "
       "the provider compared something it was never given",
}

#: How each attributable outcome is stored on `CodeSubmission.status`. Only
#: attributable outcomes have a stored form — that is the point.
SUBMISSION_STATUS = {
    ACCEPTED: "accepted",
    WRONG_ANSWER: "wrong_answer",
    COMPILE_ERROR: "compile_error",
    RUNTIME_ERROR: "runtime_error",
    TIME_LIMIT: "time_limit",
    MEMORY_LIMIT: "memory_limit",
}

#: The order the final verdict is chosen in when cases disagree. The first
#: case (in suite order) whose outcome is one of these decides the verdict;
#: otherwise every case ACCEPTED is accepted and anything else wrong_answer.
#: Preserves the pre-existing reduction exactly for Judge0 ids 5, 6 and 7-12.
_DOMINANT = (TIME_LIMIT, COMPILE_ERROR, RUNTIME_ERROR, MEMORY_LIMIT)


@dataclass(frozen=True)
class RunStatus:
    """The classified result of ONE execution."""

    outcome: str
    provider_status_id: object = None
    detail: str = ""
    #: `judge0_diagnostics` category when the provider refused or failed to
    #: answer; empty otherwise.
    category: str = ""
    #: The provider's own operator-readable error line, when there was one —
    #: carried verbatim so the remedy `judge0_diagnostics` wrote travels on.
    message: str = ""

    @property
    def attributable(self):
        return self.outcome in LEARNER_ATTRIBUTABLE

    @property
    def ran_to_completion(self):
        return self.outcome == ACCEPTED

    @property
    def retryable(self):
        if self.attributable:
            return False
        if self.outcome == PROVIDER_UNAVAILABLE and self.category:
            return judge0_diagnostics.is_retryable(self.category)
        return self.outcome in RETRYABLE

    def describe(self):
        """One operator-readable line. Never carries learner output."""
        parts = [self.outcome]
        if self.provider_status_id is not None:
            parts.append(f"status={self.provider_status_id!r}")
        if self.category:
            parts.append(f"category={self.category}")
        if self.detail:
            parts.append(f"({self.detail})")
        return " ".join(parts)


def classify_judge0(verdict):
    """
    The `RunStatus` of one Judge0 verdict dict, as `_run_on_judge0` returns it.

    Total: every input — including non-dicts and dicts missing every key —
    maps to exactly one outcome, and nothing unrecognised maps to an
    attributable one.
    """
    if not isinstance(verdict, dict):
        return RunStatus(INVALID_PROVIDER_RESPONSE,
                         detail=f"verdict is a {type(verdict).__name__}, "
                                f"not a dict")

    if "error" in verdict:
        return RunStatus(
            PROVIDER_UNAVAILABLE,
            detail=str(verdict.get("judge0_detail") or verdict["error"])[:300],
            category=str(verdict.get("judge0_category") or ""),
            message=str(verdict["error"]))

    raw = verdict.get("status_id")
    if raw is None:
        if verdict.get("token"):
            return RunStatus(
                INVALID_PROVIDER_RESPONSE,
                detail="a submission token without a status: the provider "
                       "did not wait for the result")
        return RunStatus(INVALID_PROVIDER_RESPONSE,
                         detail="the response carries no status")

    # `bool` is an `int` subclass; True must not read as status 1.
    if isinstance(raw, bool) or not isinstance(raw, int):
        return RunStatus(INVALID_PROVIDER_RESPONSE, provider_status_id=raw,
                         detail="the status id is not an integer")

    if raw in _UNREQUESTED_STATUSES:
        return RunStatus(INVALID_PROVIDER_RESPONSE, provider_status_id=raw,
                         detail=_UNREQUESTED_STATUSES[raw])
    outcome = JUDGE0_STATUS.get(raw)
    if outcome is None:
        return RunStatus(UNKNOWN_PROVIDER_STATUS, provider_status_id=raw)
    if outcome == ACCEPTED and "stdout" in (verdict.get("missing_fields")
                                            or ()):
        # A completed run whose output field never arrived: comparing "" to
        # the answer would grade the provider's omission (audit P2).
        return RunStatus(INVALID_PROVIDER_RESPONSE, provider_status_id=raw,
                         detail="an Accepted run without its stdout field")
    return RunStatus(outcome, provider_status_id=raw,
                     detail=str(verdict.get("status") or "")[:80])


def case_outcome(run, output_matches):
    """
    The graded outcome of one test case.

    Only a run that completed can be ACCEPTED, and only when its output
    matches; a completed run with the wrong output is WRONG_ANSWER. Every
    other attributable outcome is the case's outcome as it stands.

    Raises for a non-attributable run: a case the provider failed to execute
    has no graded outcome, and inventing one is the defect this module fixes.
    """
    if not run.attributable:
        raise ValueError(f"{run.outcome} is not attributable to the program "
                         f"and has no graded outcome")
    if run.outcome == ACCEPTED:
        return ACCEPTED if output_matches else WRONG_ANSWER
    return run.outcome


def final_outcome(case_outcomes):
    """
    The verdict of a whole suite from its per-case outcomes, in suite order.

    Refuses an empty suite and any non-attributable outcome: neither can
    support a verdict about the learner's program.
    """
    outcomes = list(case_outcomes)
    if not outcomes:
        raise ValueError("an empty suite cannot produce a verdict")
    stray = [o for o in outcomes if o not in LEARNER_ATTRIBUTABLE]
    if stray:
        raise ValueError(f"non-attributable outcomes cannot be reduced to a "
                         f"verdict: {sorted(set(stray))}")
    for outcome in outcomes:
        if outcome in _DOMINANT:
            return outcome
    return ACCEPTED if all(o == ACCEPTED for o in outcomes) else WRONG_ANSWER
