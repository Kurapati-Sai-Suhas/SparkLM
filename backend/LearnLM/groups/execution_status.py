"""
What did the execution provider actually say? (D-core Phase 0 + U2a,
reconciled in QP-G89.)

PURE: a classification over one provider verdict dict. No requests, no ORM,
no I/O (the only import, `judge0_diagnostics`, is pure too). The runner
executes code; this module decides what the answer MEANS, and it is the ONE
place that does so. Every path that executes code classifies through
`classify_judge0`: Submit (`GradingService`), Run, the agent's
`grade_submission`, the Oracle, the mutation gate and the reseed example
check.

── The defect both branches fixed ─────────────────────────────────────────

`GradingService` used to reduce a submission like this:

    ok = (actual_norm == expected_norm) and verdict.get('status_id') == 3
    final_status = "accepted" if passed == total else "wrong_answer"
    for v in results:  5 -> time_limit, 6 -> compile_error, 7..12 -> runtime_error

Every status the scan did not name fell through to `wrong_answer`: a missing
status, In Queue (1), Processing (2), Internal Error (13), Exec Format Error
(14), any unknown id. Those are the PROVIDER failing or not finished, not the
learner — and `wrong_answer` is knowledge evidence, so on an
adaptive-eligible question a provider fault moved Elo, labelled the routing
log and entered mastery and SM-2. The same blind spot made the Oracle blame
the reference (`OracleFailed`), the mutation gate count a provider fault as a
kill, and the reseed example check call it a reference runtime error.

── The table ───────────────────────────────────────────────────────────────

Every verdict lands in exactly one OUTCOME; `_TABLE` gives each outcome its
properties, and every public set below is DERIVED from it:

  outcome                    attrib.  pending  technical  retryable  stored
  QUEUED                     no       yes      -          yes        -
  PROCESSING                 no       yes      -          yes        -
  ACCEPTED                   yes      no       no         no         accepted
  WRONG_ANSWER               yes      no       no         no         wrong_answer
  COMPILE_ERROR              yes      no       yes        no         compile_error
  RUNTIME_ERROR              yes      no       yes        no         runtime_error
  TIME_LIMIT                 yes      no       yes        no         time_limit
  MEMORY_LIMIT               yes      no       yes        no         memory_limit
  SYSTEM_ERROR               no       no       -          yes        -
  EXEC_FORMAT_ERROR          no       no       -          no         -
  PROVIDER_UNAVAILABLE       no       no       -          by category -
  INVALID_PROVIDER_RESPONSE  no       no       -          no         -
  UNKNOWN_PROVIDER_STATUS    no       no       -          no         -

ATTRIBUTABLE outcomes describe the submitted program and are the only ones
that may become a stored verdict or execution evidence. TECHNICAL failures
are attributable (shown and stored) but are NOT knowledge evidence: the only
stored statuses that may update any learner estimator — legacy Elo, the
routing-log label, routing telemetry, mastery, SM-2/HLR incl.
`last_practiced`, the Glicko shadow — are `accepted` and `wrong_answer`
(`KNOWLEDGE_EVIDENCE_STATUSES`, re-exported as
`groups.services.LEARNER_EVIDENCE_STATUSES`; the same object).

NON-ATTRIBUTABLE outcomes never become a verdict, never create a learner
result, never move adaptive state and never count as evidence anywhere.

Judge0 status 4 "Wrong Answer" is an ANOMALY (owner decision D2, 2026-11-30;
D-core audit F3). Judge0 reports 4 only when a submission carries an
`expected_output`, and SparkLM never sends one — it compares the output
itself. A 4 is the provider describing a comparison it was never asked to
make: INVALID_PROVIDER_RESPONSE, whatever the output looks like.

MEMORY_LIMIT: Judge0 never reports an MLE as its own status (it surfaces as a
runtime error), so the Judge0 adapter never produces it; the state exists so
a provider that does report it is stored as what it is.

UNKNOWN_PROVIDER_STATUS is deliberate: a classifier that forces every value
into a known bucket is how a provider fault became a learner's Wrong Answer.

Results are obtained with `wait=false` and token polling under one shared
grading deadline (U2a follow-up; `coding_views._run_on_judge0`,
`groups.grading_deadline`). Nothing here depends on the provider honouring
`wait=true`.
"""

from dataclasses import dataclass

from groups import judge0_diagnostics

# ── Outcomes ─────────────────────────────────────────────────────────────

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


@dataclass(frozen=True)
class _Row:
    attributable: bool
    pending: bool
    technical: bool
    retryable: bool
    stored: str = ""


#: THE classification table. Every public set below is derived from it.
_TABLE = {
    QUEUED:                    _Row(False, True,  False, True),
    PROCESSING:                _Row(False, True,  False, True),
    ACCEPTED:                  _Row(True,  False, False, False, "accepted"),
    WRONG_ANSWER:              _Row(True,  False, False, False, "wrong_answer"),
    COMPILE_ERROR:             _Row(True,  False, True,  False, "compile_error"),
    RUNTIME_ERROR:             _Row(True,  False, True,  False, "runtime_error"),
    TIME_LIMIT:                _Row(True,  False, True,  False, "time_limit"),
    MEMORY_LIMIT:              _Row(True,  False, True,  False, "memory_limit"),
    SYSTEM_ERROR:              _Row(False, False, False, True),
    EXEC_FORMAT_ERROR:         _Row(False, False, False, False),
    # Refined per diagnostic category: see `RunStatus.retryable`.
    PROVIDER_UNAVAILABLE:      _Row(False, False, False, True),
    INVALID_PROVIDER_RESPONSE: _Row(False, False, False, False),
    UNKNOWN_PROVIDER_STATUS:   _Row(False, False, False, False),
}

#: Outcomes that describe the submitted program: the ONLY ones that may become
#: a stored verdict or a piece of execution evidence. (D-core name.)
LEARNER_ATTRIBUTABLE = frozenset(o for o in OUTCOMES if _TABLE[o].attributable)
#: U2a name for the same set — the same object, not a copy.
ATTRIBUTABLE = LEARNER_ATTRIBUTABLE
#: The provider, not the program.
NON_ATTRIBUTABLE = frozenset(OUTCOMES) - LEARNER_ATTRIBUTABLE
#: Not a result yet: the runner keeps polling the same token.
PENDING = frozenset(o for o in OUTCOMES if _TABLE[o].pending)
#: Program-attributable but NOT evidence about conceptual knowledge.
TECHNICAL_FAILURES = frozenset(o for o in OUTCOMES if _TABLE[o].technical)
#: Non-attributable outcomes where trying again later can plausibly succeed.
RETRYABLE = frozenset(o for o in OUTCOMES if _TABLE[o].retryable)

#: Stored form of each attributable outcome on `CodeSubmission.status`.
SUBMISSION_STATUS = {o: _TABLE[o].stored for o in OUTCOMES if _TABLE[o].stored}

#: The ONLY stored statuses that may update any learner estimator (legacy Elo,
#: routing-log label, routing telemetry, mastery, SM-2/HLR incl.
#: `last_practiced`, Glicko shadow). Re-exported by
#: `groups.services.LEARNER_EVIDENCE_STATUSES`, which is this object.
KNOWLEDGE_EVIDENCE_STATUSES = frozenset(
    SUBMISSION_STATUS[o] for o in LEARNER_ATTRIBUTABLE - TECHNICAL_FAILURES)
#: Stored, shown to the learner, never evidence.
TECHNICAL_FAILURE_STATUSES = frozenset(
    SUBMISSION_STATUS[o] for o in TECHNICAL_FAILURES)

# ── Runner-side error categories (U2a; the rest are judge0_diagnostics') ──

CATEGORY_POLLING_DEADLINE = "polling_deadline"
#: The request's shared grading deadline left too little to START a
#: submission: refused before any POST, so no credit is spent.
CATEGORY_GRADING_DEADLINE = "grading_deadline"
CATEGORY_PROTOCOL_FAILURE = "protocol_failure"
CATEGORY_INVALID_RESPONSE = "invalid_provider_response"

#: Retryability of the runner's own categories, which
#: `judge0_diagnostics.is_retryable` does not know. Used when a verdict does
#: not carry an explicit `judge0_retryable` boolean.
_CATEGORY_RETRYABLE = {
    CATEGORY_POLLING_DEADLINE: True,
    CATEGORY_GRADING_DEADLINE: True,
    CATEGORY_INVALID_RESPONSE: True,
    CATEGORY_PROTOCOL_FAILURE: False,
}

# ── Judge0 CE status ids (GET /statuses) ─────────────────────────────────

JUDGE0_STATUS = {
    1: QUEUED,
    2: PROCESSING,
    3: ACCEPTED,
    # 4 is deliberately ABSENT: see _UNREQUESTED_STATUSES.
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

#: The ids the runner keeps polling.
JUDGE0_PENDING_IDS = frozenset(k for k, v in JUDGE0_STATUS.items()
                               if v in PENDING)

#: Statuses the provider may only report for something SparkLM never asks of
#: it. Each is an anomaly, never a learner outcome (owner decision D2).
_UNREQUESTED_STATUSES = {
    4: "Judge0 reported Wrong Answer, but no expected_output is ever sent; "
       "the provider compared something it was never given",
}

#: When cases disagree, the first case (suite order) with one of these decides;
#: otherwise all ACCEPTED is accepted and anything else wrong_answer. Exactly
#: the pre-existing scan for Judge0 ids 5, 6 and 7-12.
_DOMINANT = (TIME_LIMIT, COMPILE_ERROR, RUNTIME_ERROR, MEMORY_LIMIT)


def _table_problems():
    problems = []
    if len(set(OUTCOMES)) != len(OUTCOMES) or set(_TABLE) != set(OUTCOMES):
        problems.append("_TABLE and OUTCOMES disagree")
    for outcome, row in _TABLE.items():
        if row.attributable != bool(row.stored):
            problems.append(f"{outcome}: attributable iff it has a stored form")
        if row.attributable and (row.pending or row.retryable):
            problems.append(f"{outcome}: an attributable outcome is final")
        if row.technical and not row.attributable:
            problems.append(f"{outcome}: technical implies attributable")
    if set(JUDGE0_STATUS.values()) - set(OUTCOMES):
        problems.append("JUDGE0_STATUS maps to an unknown outcome")
    if set(JUDGE0_STATUS) & set(_UNREQUESTED_STATUSES):
        problems.append("an unrequested status is also mapped")
    if MEMORY_LIMIT in JUDGE0_STATUS.values():
        problems.append("Judge0 has no memory-limit status")
    if set(_DOMINANT) != TECHNICAL_FAILURES:
        problems.append("every technical failure must dominate the reduction")
    if KNOWLEDGE_EVIDENCE_STATUSES != frozenset({"accepted", "wrong_answer"}):
        problems.append("knowledge evidence is exactly accepted/wrong_answer")
    return problems


_PROBLEMS = _table_problems()
if _PROBLEMS:                      # not `assert`: must survive `python -O`
    raise RuntimeError("execution_status table is inconsistent: "
                       + "; ".join(_PROBLEMS))


@dataclass(frozen=True)
class RunStatus:
    """The classified result of ONE execution."""

    outcome: str
    provider_status_id: object = None
    detail: str = ""
    #: runner / `judge0_diagnostics` category when the provider failed to
    #: answer; empty otherwise
    category: str = ""
    #: the runner's operator-readable error line (may carry provider text:
    #: operator logs only, sanitized — never a learner response)
    message: str = ""
    #: the runner's explicit `judge0_retryable`, when it gave a boolean
    retryable_hint: object = None

    @property
    def attributable(self):
        return self.outcome in LEARNER_ATTRIBUTABLE

    @property
    def pending(self):
        return self.outcome in PENDING

    @property
    def ran_to_completion(self):
        return self.outcome == ACCEPTED

    @property
    def retryable(self):
        if self.attributable:
            return False
        if self.outcome == PROVIDER_UNAVAILABLE:
            if isinstance(self.retryable_hint, bool):
                return self.retryable_hint
            if self.category in _CATEGORY_RETRYABLE:
                return _CATEGORY_RETRYABLE[self.category]
            if self.category:
                return judge0_diagnostics.is_retryable(self.category)
        return self.outcome in RETRYABLE

    def describe(self):
        """
        One operator-readable line. Never carries program output, and the
        provider detail is sanitized: this line is stored in append-only
        evidence (QualityRun mutant results, the reseed example check), so a
        URL, token or query string in it could never be cleaned up (QP-G89,
        Agent E M2).
        """
        parts = [self.outcome]
        if self.provider_status_id is not None:
            parts.append(f"status={self.provider_status_id!r}")
        if self.category:
            parts.append(f"category={self.category}")
        if self.detail:
            parts.append(f"({judge0_diagnostics.sanitize(str(self.detail))})")
        return " ".join(parts)


def classify_judge0(verdict):
    """
    The `RunStatus` of one verdict dict as `_run_on_judge0` (or any injected
    runner) returns it.

    Total: every input — non-dicts, dicts missing every key — maps to exactly
    one outcome, and nothing unrecognised maps to an attributable one.
    """
    if not isinstance(verdict, dict):
        return RunStatus(INVALID_PROVIDER_RESPONSE,
                         detail=f"verdict is a {type(verdict).__name__}, "
                                f"not a dict")

    if "error" in verdict:
        hint = verdict.get("judge0_retryable")
        return RunStatus(
            PROVIDER_UNAVAILABLE,
            detail=str(verdict.get("judge0_detail")
                       or verdict["error"] or "")[:300],
            category=str(verdict.get("judge0_category") or ""),
            message=str(verdict["error"])[:500],
            retryable_hint=hint if isinstance(hint, bool) else None)

    raw = verdict.get("status_id")
    if raw is None:
        if verdict.get("token"):
            return RunStatus(
                INVALID_PROVIDER_RESPONSE,
                detail="a submission token without a status: the result was "
                       "never fetched (the provider did not wait, or the "
                       "token was not polled)")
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
        # the answer would grade the provider's omission (D-core audit P2).
        return RunStatus(INVALID_PROVIDER_RESPONSE, provider_status_id=raw,
                         detail="an Accepted run without its stdout field")

    return RunStatus(outcome, provider_status_id=raw,
                     detail=str(verdict.get("status") or "")[:80])


def case_outcome(run, output_matches):
    """
    The graded outcome of one test case. Only a completed run can be ACCEPTED,
    and only when its output matches; a completed run with the wrong output is
    WRONG_ANSWER; any other attributable outcome stands as it is.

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
    The verdict OUTCOME of a whole suite from its per-case outcomes, in suite
    order. Refuses an empty suite and any non-attributable outcome.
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


def final_status(case_outcomes):
    """The STORED `CodeSubmission.status` for a suite (U2a name)."""
    return SUBMISSION_STATUS[final_outcome(case_outcomes)]


def is_knowledge_evidence(stored_status):
    """Whether a stored verdict may update any learner estimator."""
    return stored_status in KNOWLEDGE_EVIDENCE_STATUSES


def is_technical_failure(stored_status):
    """A stored verdict that is shown and kept, but is never evidence."""
    return stored_status in TECHNICAL_FAILURE_STATUSES
