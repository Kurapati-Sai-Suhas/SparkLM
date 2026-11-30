"""
GR-74 — the grading-budget configuration contract (owner decision D4/D10).

The total request budget and the response reserve must be finite, positive
(reserve may be zero), within documented maxima, and the reserve must be
strictly smaller than the budget. Anything else is a configuration error:
at startup it stops Django with ImproperlyConfigured; at runtime (a setting
changed after startup) the provider budget fails closed at 0 s, so every
submission is refused rather than allowed to run unbounded. Nothing is
silently clamped.
"""

import math
import os
import pathlib
import subprocess
import sys

import pytest

from common import grading_budget as gb
from groups import grading_deadline

BIG = 1e9


# ── The validator ─────────────────────────────────────────────────────────

def test_documented_defaults_and_maxima():
    assert gb.DEFAULT_REQUEST_BUDGET_SECONDS == 40.0
    assert gb.DEFAULT_RESPONSE_RESERVE_SECONDS == 15.0
    assert math.isfinite(gb.MAX_REQUEST_BUDGET_SECONDS)
    assert math.isfinite(gb.MAX_RESPONSE_RESERVE_SECONDS)
    assert gb.MAX_RESPONSE_RESERVE_SECONDS < gb.MAX_REQUEST_BUDGET_SECONDS
    assert gb.validate(40.0, 15.0) == 25.0


@pytest.mark.parametrize("budget,reserve", [
    (40.0, 15.0),                                   # ordinary
    (40, 15),                                       # ints are numbers too
    (gb.MAX_REQUEST_BUDGET_SECONDS, 15.0),          # upper boundary, total
    (gb.MAX_REQUEST_BUDGET_SECONDS, gb.MAX_RESPONSE_RESERVE_SECONDS),
    (10.0, 0.0),                                    # zero reserve is allowed
    (0.5, 0.25),                                    # tiny but well-formed
])
def test_valid_configuration_yields_the_difference(budget, reserve):
    assert gb.validate(budget, reserve) == pytest.approx(float(budget) - float(reserve))


@pytest.mark.parametrize("budget,reserve,fragment", [
    (float("inf"), 15.0, "finite"),
    (float("-inf"), 15.0, "finite"),
    (float("nan"), 15.0, "finite"),
    (40.0, float("inf"), "finite"),
    (40.0, float("-inf"), "finite"),
    (40.0, float("nan"), "finite"),
    (BIG, 15.0, "at most"),
    (40.0, BIG, "at most"),
    (gb.MAX_REQUEST_BUDGET_SECONDS + 0.001, 15.0, "at most"),
    (100.0, gb.MAX_RESPONSE_RESERVE_SECONDS + 0.001, "at most"),
    (0.0, 0.0, "greater than 0"),
    (0, 0, "greater than 0"),
    (-1.0, 0.0, "greater than 0"),
    (40.0, -0.5, "0 or more"),
    (40.0, 40.0, "smaller than"),                   # reserve == budget
    (40.0, 41.0, "smaller than"),                   # reserve > budget
    ("40", 15.0, "number"),                         # strings are not numbers
    (None, 15.0, "number"),
    (True, 0.0, "number"),                          # bool is not a duration
])
def test_invalid_configuration_is_rejected_with_a_clear_reason(budget, reserve, fragment):
    with pytest.raises(gb.GradingBudgetError) as info:
        gb.validate(budget, reserve)
    assert fragment in str(info.value)


# ── Parsing environment strings ──────────────────────────────────────────

def test_unset_environment_uses_the_documented_defaults():
    assert gb.from_environment({}) == (40.0, 15.0)


def test_numeric_strings_parse():
    env = {gb.REQUEST_BUDGET_ENV: " 60 ", gb.RESPONSE_RESERVE_ENV: "12.5"}
    assert gb.from_environment(env) == (60.0, 12.5)


@pytest.mark.parametrize("raw", ["abc", "", "40s", "inf", "-inf", "nan", "NaN",
                                 "1e309", "1e9", "0", "-5"])
def test_bad_environment_values_are_rejected(raw):
    with pytest.raises(gb.GradingBudgetError) as info:
        gb.from_environment({gb.REQUEST_BUDGET_ENV: raw})
    assert gb.REQUEST_BUDGET_ENV in str(info.value)


def test_reserve_not_smaller_than_budget_is_rejected_from_environment():
    with pytest.raises(gb.GradingBudgetError):
        gb.from_environment({gb.REQUEST_BUDGET_ENV: "20", gb.RESPONSE_RESERVE_ENV: "20"})


# ── Runtime: a setting changed after startup fails closed ───────────────

@pytest.mark.parametrize("budget,reserve", [
    (float("inf"), 15.0), (float("-inf"), 15.0), (float("nan"), 15.0),
    (40.0, float("nan")), (BIG, 15.0), (0.0, 0.0), (-3.0, 0.0),
    (20.0, 20.0), (20.0, 30.0), ("40", 15.0),
])
def test_runtime_misconfiguration_fails_closed(settings, caplog, budget, reserve):
    settings.GRADING_REQUEST_BUDGET_SECONDS = budget
    settings.GRADING_RESPONSE_RESERVE_SECONDS = reserve
    assert grading_deadline.provider_budget_seconds() == 0.0
    assert any("grading budget" in r.getMessage().lower() for r in caplog.records)


def test_runtime_valid_configuration_is_used(settings):
    settings.GRADING_REQUEST_BUDGET_SECONDS = gb.MAX_REQUEST_BUDGET_SECONDS
    settings.GRADING_RESPONSE_RESERVE_SECONDS = 20.0
    assert grading_deadline.provider_budget_seconds() == gb.MAX_REQUEST_BUDGET_SECONDS - 20.0


# ── Startup: Django refuses to configure with a bad value ───────────────

def _django_setup(extra_env):
    """Import settings in a fresh interpreter; returns (returncode, output)."""
    project = pathlib.Path(__file__).resolve().parent.parent
    env = {k: v for k, v in os.environ.items()
           if k not in (gb.REQUEST_BUDGET_ENV, gb.RESPONSE_RESERVE_ENV)}
    env.update({"DJANGO_SETTINGS_MODULE": "LearnLM.settings", "DJANGO_DEBUG": "true"})
    env.update(extra_env)
    code = ("import django\n"
            "from django.conf import settings\n"
            "django.setup()\n"
            "print('OK', settings.GRADING_REQUEST_BUDGET_SECONDS,"
            " settings.GRADING_RESPONSE_RESERVE_SECONDS)\n")
    proc = subprocess.run([sys.executable, "-c", code], cwd=project, env=env,
                          capture_output=True, text=True, timeout=180)
    return proc.returncode, proc.stdout + proc.stderr


def test_startup_accepts_the_defaults():
    code, out = _django_setup({})
    assert code == 0, out[-2000:]
    assert "OK 40.0 15.0" in out


@pytest.mark.parametrize("env", [
    {gb.REQUEST_BUDGET_ENV: "inf"},
    {gb.REQUEST_BUDGET_ENV: "not-a-number"},
    {gb.REQUEST_BUDGET_ENV: "100000"},
    {gb.REQUEST_BUDGET_ENV: "30", gb.RESPONSE_RESERVE_ENV: "30"},
], ids=["inf", "non_numeric", "huge", "reserve_equals_budget"])
def test_startup_rejects_invalid_values_with_improperly_configured(env):
    code, out = _django_setup(env)
    assert code != 0
    assert "ImproperlyConfigured" in out
    assert "GRADING_" in out
