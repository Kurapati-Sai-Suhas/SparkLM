"""
What did the execution provider actually say? (U2a)

PURE: a classification over one provider verdict dict. No requests, no ORM,
no I/O. The runner executes code; this decides what the answer MEANS, and it
is the ONE place that does so.

── The defect this fixes ──────────────────────────────────────────────────

`GradingService` used to reduce a submission like this:

    final_status = "accepted" if passed == total else "wrong_answer"
    for v in results:  5 -> time_limit, 6 -> compile_error, 7..12 -> runtime_error

Every status the scan did not name fell through to `wrong_answer`: a missing
status, In Queue (1), Processing (2), Internal Error (13), Exec Format Error
(14), any unknown id. Those are the PROVIDER failing or not yet finished, not
the learner — and `wrong_answer` is knowledge evidence, so on an
adaptive-eligible question a provider fault moved Elo, labelled the routing
log, and entered mastery and SM-2.

── Outcomes ───────────────────────────────────────────────────────────────

PENDING (not a result yet; the runner keeps polling the same token):
    QUEUED (1), PROCESSING (2)

ATTRIBUTABLE to the submitted program (a stored verdict exists):
    ACCEPTED       ran to completion (3); ACCEPTED only if output matches,
                   otherwise WRONG_ANSWER — SparkLM compares, not Judge0
    TIME_LIMIT (5), COMPILE_ERROR (6), RUNTIME_ERROR (7..12)
        technical failures: shown to the learner, stored, NEVER knowledge
        evidence (see KNOWLEDGE_EVIDENCE_STATUSES)

NOT ATTRIBUTABLE — infrastructure / provider (no verdict is created at all):
    SYSTEM_ERROR (13), EXEC_FORMAT_ERROR (14), PROVIDER_UNAVAILABLE (the
    runner reported an error: transport, auth, quota, queue full, polling
    deadline, protocol failure), INVALID_PROVIDER_RESPONSE (missing or
    malformed status, non-dict verdict, and status 4 — see below),
    UNKNOWN_PROVIDER_STATUS (an id this code has never seen)

Status 4 "Wrong Answer" is an ANOMALY (owner decision D2, 2026-11-30, adopting
the D-core policy). Judge0 reports 4 only when a submission carries an
`expected_output`, and SparkLM never sends one — it compares the output
itself. A 4 is therefore the provider describing a comparison it was never
asked to make: INVALID_PROVIDER_RESPONSE, whatever the output looks like. The
earlier U2a rule (Wrong Answer when SparkLM's comparison also mismatched,
contradiction otherwise) is withdrawn.

The vocabulary mirrors `groups/execution_status.py` on the unmerged D-core
branch so the two converge rather than conflict.
"""

from dataclasses import dataclass

QUEUED = "QUEUED"
PROCESSING = "PROCESSING"
ACCEPTED = "ACCEPTED"
WRONG_ANSWER = "WRONG_ANSWER"
COMPILE_ERROR = "COMPILE_ERROR"
RUNTIME_ERROR = "RUNTIME_ERROR"
TIME_LIMIT = "TIME_LIMIT"
SYSTEM_ERROR = "SYSTEM_ERROR"
EXEC_FORMAT_ERROR = "EXEC_FORMAT_ERROR"
PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
INVALID_PROVIDER_RESPONSE = "INVALID_PROVIDER_RESPONSE"
UNKNOWN_PROVIDER_STATUS = "UNKNOWN_PROVIDER_STATUS"

PENDING = frozenset({QUEUED, PROCESSING})

#: Outcomes that describe the submitted program and may be stored as a verdict.
ATTRIBUTABLE = frozenset({ACCEPTED, WRONG_ANSWER, COMPILE_ERROR,
                          RUNTIME_ERROR, TIME_LIMIT})

#: Program-attributable but NOT evidence about conceptual knowledge.
TECHNICAL_FAILURES = frozenset({COMPILE_ERROR, RUNTIME_ERROR, TIME_LIMIT})

#: The ONLY stored statuses that may update any learner estimator (legacy Elo,
#: routing-log labels, mastery, SM-2/HLR, Glicko shadow). Re-exported by
#: `groups.services.LEARNER_EVIDENCE_STATUSES`, which is this object.
KNOWLEDGE_EVIDENCE_STATUSES = frozenset({"accepted", "wrong_answer"})

#: Runner-side error categories this module introduces (the rest come from
#: `groups.judge0_diagnostics`).
CATEGORY_POLLING_DEADLINE = "polling_deadline"
#: The request's shared grading deadline left too little to START a
#: submission (U2a follow-up): refused before any POST, so no credit is spent.
CATEGORY_GRADING_DEADLINE = "grading_deadline"
CATEGORY_PROTOCOL_FAILURE = "protocol_failure"
CATEGORY_INVALID_RESPONSE = "invalid_provider_response"

#: Judge0 CE status ids (official docs, GET /statuses).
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

JUDGE0_PENDING_IDS = frozenset(k for k, v in JUDGE0_STATUS.items() if v in PENDING)


#: Statuses the provider may only report for something SparkLM never asks of
#: it. Each is an anomaly, never a learner outcome (owner decision D2).
_UNREQUESTED_STATUSES = {
    4: "Judge0 reported Wrong Answer, but no expected_output is ever sent; "
       "the provider compared something it was never given",
}

#: Stored form of each attributable outcome on `CodeSubmission.status`.
SUBMISSION_STATUS = {
    ACCEPTED: "accepted",
    WRONG_ANSWER: "wrong_answer",
    COMPILE_ERROR: "compile_error",
    RUNTIME_ERROR: "runtime_error",
    TIME_LIMIT: "time_limit",
}

#: When cases disagree, the first case (suite order) with one of these decides;
#: otherwise all ACCEPTED is accepted and anything else wrong_answer. This is
#: exactly the previous scan for Judge0 ids 5, 6 and 7-12.
_DOMINANT = (TIME_LIMIT, COMPILE_ERROR, RUNTIME_ERROR)


@dataclass(frozen=True)
class RunStatus:
    """The classified result of ONE execution."""

    outcome: str
    provider_status_id: object = None
    detail: str = ""
    #: runner/diagnostics category when the provider failed to answer
    category: str = ""
    #: the runner's operator-readable error line, carried verbatim
    message: str = ""

    @property
    def attributable(self):
        return self.outcome in ATTRIBUTABLE

    @property
    def pending(self):
        return self.outcome in PENDING

    def describe(self):
        """One operator-readable line. Never carries program output."""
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
    The RunStatus of one verdict dict as `_run_on_judge0` returns it.

    Total: every input maps to exactly one outcome, and nothing unrecognised
    maps to an attributable one.
    """
    if not isinstance(verdict, dict):
        return RunStatus(INVALID_PROVIDER_RESPONSE,
                         detail=f"verdict is a {type(verdict).__name__}, not a dict")

    if "error" in verdict:
        return RunStatus(
            PROVIDER_UNAVAILABLE,
            detail=str(verdict.get("judge0_detail") or "")[:300],
            category=str(verdict.get("judge0_category") or ""),
            message=str(verdict["error"])[:500])

    raw = verdict.get("status_id")
    if raw is None:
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
    return RunStatus(outcome, provider_status_id=raw,
                     detail=str(verdict.get("status") or "")[:80])


def case_outcome(run, output_matches):
    """
    The graded outcome of one test case. Only a completed run can be ACCEPTED,
    and only when its output matches; a completed run with the wrong output is
    WRONG_ANSWER. Raises for anything not attributable: a case the provider did
    not finish has no graded outcome, and inventing one is the defect fixed here.
    """
    if not run.attributable:
        raise ValueError(f"{run.outcome} is not attributable to the program")
    if run.outcome == ACCEPTED:
        return ACCEPTED if output_matches else WRONG_ANSWER
    return run.outcome


def final_status(outcomes):
    """The stored `CodeSubmission.status` for a suite of case outcomes."""
    outcomes = list(outcomes)
    if not outcomes:
        raise ValueError("no case outcomes")
    for outcome in outcomes:
        if outcome not in ATTRIBUTABLE:
            raise ValueError(f"{outcome} is not attributable to the program")
    for outcome in outcomes:
        if outcome in _DOMINANT:
            return SUBMISSION_STATUS[outcome]
    if all(o == ACCEPTED for o in outcomes):
        return SUBMISSION_STATUS[ACCEPTED]
    return SUBMISSION_STATUS[WRONG_ANSWER]


def is_knowledge_evidence(stored_status):
    """Whether a stored verdict may update any learner estimator."""
    return stored_status in KNOWLEDGE_EVIDENCE_STATUSES
