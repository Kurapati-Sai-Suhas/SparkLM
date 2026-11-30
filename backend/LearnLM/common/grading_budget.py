"""
common.grading_budget — the configuration contract for the shared grading
deadline (GR-74; owner decisions D4 and D10, 2026-11-30).

Pure: no Django import, so `settings.py` can call it while settings load.

The contract
------------
    GRADING_REQUEST_BUDGET_SECONDS     total wall-clock budget of ONE grading
                                       request; default 40
    GRADING_RESPONSE_RESERVE_SECONDS   part of it kept back for the learner-state
                                       transaction, the coach webhook,
                                       serialization and delivery; default 15

    provider budget = budget − reserve   (what Judge0 work may use)

Both values must be real numbers, finite, and:

    0 < budget  ≤ MAX_REQUEST_BUDGET_SECONDS   (120)
    0 ≤ reserve ≤ MAX_RESPONSE_RESERVE_SECONDS (60)
    reserve < budget

Nothing is clamped. An out-of-contract value is a configuration error:
`from_environment` raises `GradingBudgetError`, which `settings.py` turns into
`ImproperlyConfigured` at startup; `groups.grading_deadline` re-validates at
call time and fails CLOSED (0 s, every submission refused) if a setting was
changed to something invalid after startup.

Why the maxima are finite and these sizes: Daphne runs without
`--http-timeout`, Render's proxy timeout is unknown, the Run button's client
times out at 75 s, and one grade holds the single serialised worker. A
budget over two minutes is never a sensible production value, and `inf` (or a
typo such as 40000) used to make the per-case attempt caps the only bound —
about 225 s per hidden case.
"""

import math

REQUEST_BUDGET_ENV = "GRADING_REQUEST_BUDGET_SECONDS"
RESPONSE_RESERVE_ENV = "GRADING_RESPONSE_RESERVE_SECONDS"

DEFAULT_REQUEST_BUDGET_SECONDS = 40.0
DEFAULT_RESPONSE_RESERVE_SECONDS = 15.0

#: Documented upper bounds (seconds). Changing them is a reviewed code change,
#: never an environment tweak.
MAX_REQUEST_BUDGET_SECONDS = 120.0
MAX_RESPONSE_RESERVE_SECONDS = 60.0


class GradingBudgetError(ValueError):
    """A grading-budget value outside the documented contract."""


def _seconds(value, name):
    # bool is an int subclass; True must not read as one second.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GradingBudgetError(
            f"{name} must be a number of seconds, got {type(value).__name__}")
    value = float(value)
    if not math.isfinite(value):
        raise GradingBudgetError(f"{name} must be finite, got {value!r}")
    return value


def validate(request_budget, response_reserve):
    """The provider budget (seconds) for a valid pair; raises otherwise."""
    budget = _seconds(request_budget, REQUEST_BUDGET_ENV)
    reserve = _seconds(response_reserve, RESPONSE_RESERVE_ENV)
    if not budget > 0:
        raise GradingBudgetError(
            f"{REQUEST_BUDGET_ENV} must be greater than 0, got {budget!r}")
    if budget > MAX_REQUEST_BUDGET_SECONDS:
        raise GradingBudgetError(
            f"{REQUEST_BUDGET_ENV} must be at most {MAX_REQUEST_BUDGET_SECONDS:g}, "
            f"got {budget!r}")
    if reserve < 0:
        raise GradingBudgetError(
            f"{RESPONSE_RESERVE_ENV} must be 0 or more, got {reserve!r}")
    if reserve > MAX_RESPONSE_RESERVE_SECONDS:
        raise GradingBudgetError(
            f"{RESPONSE_RESERVE_ENV} must be at most "
            f"{MAX_RESPONSE_RESERVE_SECONDS:g}, got {reserve!r}")
    if not reserve < budget:
        raise GradingBudgetError(
            f"{RESPONSE_RESERVE_ENV} ({reserve!r}) must be smaller than "
            f"{REQUEST_BUDGET_ENV} ({budget!r})")
    return budget - reserve


def _parse(raw, name, default):
    if raw is None:
        return default
    try:
        return float(raw.strip())
    except (AttributeError, ValueError):
        raise GradingBudgetError(
            f"{name} must be a number of seconds, got {raw!r}") from None


def from_environment(environ):
    """(budget, reserve) from an environment mapping; raises GradingBudgetError."""
    budget = _parse(environ.get(REQUEST_BUDGET_ENV), REQUEST_BUDGET_ENV,
                    DEFAULT_REQUEST_BUDGET_SECONDS)
    reserve = _parse(environ.get(RESPONSE_RESERVE_ENV), RESPONSE_RESERVE_ENV,
                     DEFAULT_RESPONSE_RESERVE_SECONDS)
    validate(budget, reserve)
    return budget, reserve
