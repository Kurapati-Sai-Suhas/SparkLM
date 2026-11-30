"""
One wall-clock deadline shared by every Judge0 call of a grading request
(U2a follow-up).

Before this, each hidden case had its own budget — a 15 s POST plus up to
20 s of polling — so a 16-case question could hold a request for minutes. A
grading request now opens ONE `Deadline`; every submission and every poll of
every case draws on it, and the work stops when it is spent. Stopping is a
provider failure (503, nothing persisted), never a learner verdict.

The provider budget is

    GRADING_REQUEST_BUDGET_SECONDS - GRADING_RESPONSE_RESERVE_SECONDS

The reserve is what the request still needs AFTER grading: the learner-state
transaction, the coach webhook (its own `timeout=10`), serialization and
delivery. Both are Django settings. A budget that leaves nothing — reserve ≥
budget, zero, negative — yields 0 s, so every submission is refused: a
misconfiguration fails closed instead of becoming unbounded.

The deadline lives in a `ContextVar`, so the runner signature
`(source_code, language, stdin)` — the seam dozens of tests monkeypatch — is
unchanged. A nested `shared()` reuses the outer deadline; a runner called on
its own (Run Code, the oracle command) opens a fresh one for that call only.
"""

import contextvars
import logging
import time
from contextlib import contextmanager

from django.conf import settings

from common import grading_budget

logger = logging.getLogger(__name__)

#: Test seam: the deadline's clock (simulated time in tests).
_clock = time.monotonic

_current = contextvars.ContextVar("sparklm_grading_deadline", default=None)


def provider_budget_seconds():
    """
    Seconds Judge0 work may use in one request; 0.0 when misconfigured.

    Startup already refuses an invalid configuration (settings.py, GR-74).
    This re-validates against the same contract because a setting can change
    after startup (tests, a shell); an invalid value fails CLOSED — every
    submission is refused — and is logged, never clamped.
    """
    try:
        return grading_budget.validate(
            getattr(settings, "GRADING_REQUEST_BUDGET_SECONDS", None),
            getattr(settings, "GRADING_RESPONSE_RESERVE_SECONDS", None))
    except grading_budget.GradingBudgetError as exc:
        logger.error("Invalid grading budget configuration; every submission "
                     "is refused until it is fixed: %s", exc)
        return 0.0


class Deadline:
    """An absolute expiry on the deadline clock."""

    __slots__ = ("budget", "expires_at")

    def __init__(self, budget_seconds):
        self.budget = budget_seconds
        self.expires_at = _clock() + budget_seconds

    def remaining(self):
        left = self.expires_at - _clock()
        return left if left > 0 else 0.0

    def expired(self):
        return self.remaining() <= 0.0


@contextmanager
def shared():
    """
    The deadline of the current grading request, opening one if none is open.

    Only the scope that OPENED the deadline closes it, so no deadline outlives
    the request that created it.
    """
    outer = _current.get()
    if outer is not None:
        yield outer
        return
    deadline = Deadline(provider_budget_seconds())
    token = _current.set(deadline)
    try:
        yield deadline
    finally:
        _current.reset(token)


def current():
    """The open deadline, or None outside a grading request."""
    return _current.get()
