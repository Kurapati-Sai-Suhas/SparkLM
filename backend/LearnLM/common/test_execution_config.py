"""
One execution-provider configuration source (D-core Phase 0).

The host used to have two defaults — judge0-extra-ce in settings and
.env.example, judge0-ce in the grader — and the Oracle command read the
environment a third time with none. These tests pin one source and one
default, and that the RapidAPI key travels only to a RapidAPI host.
"""

import ast
import os

import pytest

from common import execution_config as ec

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_the_default_is_the_host_grading_has_always_used():
    config = ec.judge0_config({})
    assert config.host == "judge0-ce.p.rapidapi.com"
    assert config.base_url == "https://judge0-ce.p.rapidapi.com"
    assert config.provider == ec.PROVIDER_JUDGE0_RAPIDAPI
    # POLL since QP-G89: the official host refuses wait=true (U2a), and the
    # grading runner always polls.
    assert config.result_mode == ec.RESULT_MODE_POLL


def test_a_rapidapi_host_receives_the_key():
    config = ec.judge0_config({"JUDGE0_API_KEY": "k-123"})
    headers = config.headers()
    assert headers["X-RapidAPI-Key"] == "k-123"
    assert headers["X-RapidAPI-Host"] == "judge0-ce.p.rapidapi.com"


@pytest.mark.parametrize("url", ["https://judge0.internal.example",
                                 "http://127.0.0.1:2358",
                                 "https://rapidapi.com.attacker.example"])
def test_a_self_hosted_url_never_receives_the_rapidapi_key(url):
    config = ec.judge0_config({"JUDGE0_API_KEY": "k-123", "JUDGE0_URL": url})
    assert config.provider == ec.PROVIDER_JUDGE0_SELF_HOSTED
    assert "X-RapidAPI-Key" not in config.headers()
    assert "k-123" not in repr(config.headers())


def test_the_key_never_appears_in_the_repr():
    config = ec.judge0_config({"JUDGE0_API_KEY": "secret-key-value"})
    assert "secret-key-value" not in repr(config)


def test_an_unknown_result_mode_is_loud():
    with pytest.raises(ec.ExecutionConfigError, match="JUDGE0_RESULT_MODE"):
        ec.judge0_config({"JUDGE0_RESULT_MODE": "sometimes"})


@pytest.mark.parametrize("name,value", [
    ("JUDGE0_POLL_ATTEMPTS", "0"), ("JUDGE0_POLL_ATTEMPTS", "many"),
    ("JUDGE0_POLL_INTERVAL_SECONDS", "-1"),
    ("JUDGE0_POLL_INTERVAL_SECONDS", "soon"),
])
def test_unusable_poll_settings_are_loud(name, value):
    with pytest.raises(ec.ExecutionConfigError, match=name):
        ec.judge0_config({name: value})


def test_poll_mode_is_selectable():
    config = ec.judge0_config({"JUDGE0_RESULT_MODE": "POLL"})
    assert config.result_mode == ec.RESULT_MODE_POLL


def test_rapidapi_without_a_key_is_not_configured():
    assert ec.judge0_config({}).configured is False
    assert ec.judge0_config({"JUDGE0_API_KEY": "k"}).configured is True
    assert ec.judge0_config({"JUDGE0_URL": "http://x:1"}).configured is True


# ═════════════════════════════════════════════════════════════
# One source in the repository
# ═════════════════════════════════════════════════════════════

def _environment_reads(path):
    """Judge0 variable names read from os.environ / os.getenv in `path`."""
    tree = ast.parse(open(path, encoding="utf-8").read())
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = ast.unparse(func)
            if name in ("os.environ.get", "os.getenv", "environ.get",
                        "getenv") and node.args and isinstance(
                    node.args[0], ast.Constant):
                found.add(node.args[0].value)
        elif isinstance(node, ast.Subscript) and \
                ast.unparse(node.value) in ("os.environ", "environ") and \
                isinstance(node.slice, ast.Constant):
            found.add(node.slice.value)
    return found & set(ec.ENVIRONMENT_VARIABLES)


def test_no_module_but_execution_config_reads_the_judge0_environment():
    from groups import question_writers

    offenders = {}
    for rel in question_writers.python_files(ROOT):
        if rel in ("common/execution_config.py", "sparklm_test_isolation.py",
                   # QP-G95: the owner-run canary blanks JUDGE0_API_KEY for
                   # every non-live step and keeps the shell's value only for
                   # an authorised live `execute` (it never reads .env).
                   "scripts/qpg95_canary_campaign.py"):
            continue
        reads = _environment_reads(os.path.join(ROOT, rel))
        if reads:
            offenders[rel] = sorted(reads)
    assert offenders == {}


def test_settings_no_longer_carries_a_second_default():
    from django.conf import settings

    assert not hasattr(settings, "JUDGE0_API_HOST")
    assert not hasattr(settings, "JUDGE0_API_KEY")


def _code_strings(path):
    """String constants that are code, not docstrings."""
    tree = ast.parse(open(path, encoding="utf-8").read())
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)) and node.body and \
                isinstance(node.body[0], ast.Expr) and \
                isinstance(node.body[0].value, ast.Constant):
            docstrings.add(id(node.body[0].value))
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docstrings]


def test_no_tracked_configuration_defaults_to_the_extra_ce_product():
    example = open(os.path.join(ROOT, ".env.example"), encoding="utf-8")
    settings_lines = [line for line in example.read().splitlines()
                      if not line.lstrip().startswith("#")]
    assert not any("judge0-extra-ce" in line for line in settings_lines)

    for rel in ("LearnLM/settings.py", "groups/coding_views.py",
                "common/execution_config.py",
                "groups/management/commands/oracle_execute.py"):
        assert not any("judge0-extra-ce" in s
                       for s in _code_strings(os.path.join(ROOT, rel))), rel


@pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "NaN", "Infinity"])
def test_a_non_finite_poll_interval_is_refused(raw):
    # float() accepts these; a NaN interval crashes time.sleep and an
    # infinite one hangs the request (audit F4).
    with pytest.raises(ec.ExecutionConfigError,
                       match="finite"):
        ec.judge0_config(
            {"JUDGE0_POLL_INTERVAL_SECONDS": raw})
