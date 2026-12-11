"""
QP-G90 (Agent B) — GR-121 / GR-50: the Oracle and the reseed example check
never blame the reference for a provider, contention or protocol failure.

Four classes, kept apart:

  reference-program defect   compile error, a signalled crash (SIGSEGV,
                             SIGFPE, SIGABRT, SIGXFSZ, NZEC), memory limit
                             -> OracleFailed / EXAMPLE_RUNTIME_ERROR
  contention (ambiguous)     time limit, "Runtime Error (Other)" (Judge0 12:
                             SIGKILL, which a loaded host also produces)
                             -> OracleContention (an OracleUnavailable) /
                                EXAMPLE_UNRESOLVED; never blocks, certifies
                                nothing
  provider failure           any non-attributable outcome, a runner that
                             raised -> OracleUnavailable / EXAMPLE_UNRESOLVED
  invalid response           not a dict, no status, an unrequested 4, an
                             unknown id -> OracleProtocolFailure (an
                             OracleUnavailable) / EXAMPLE_UNRESOLVED

No retries are added: one execution, one classification.
"""

import types

import pytest

from groups import execution_status as es
from groups.models import CodingPortal, Question, Topic
from groups.oracle import (
    OracleContention, OracleFailed, OracleProtocolFailure, OracleService,
    OracleUnavailable,
)

SOLUTION = "class Solution:\n    def solve(self, x):\n        return x\n"
SECRET_URL = "https://judge0.internal.example/submissions/abc?token=SEKRET99"


class Runner:
    def __init__(self, verdict=None, exc=None):
        self.verdict, self.exc, self.calls = verdict, exc, 0

    def __call__(self, source, language, stdin=""):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return self.verdict if not isinstance(self.verdict, dict) \
            else dict(self.verdict)


def _pair():
    question = Question(id=None, title="o", content="c",
                        hidden_test_cases=[{"stdin": "1",
                                            "expected_output": "1"}],
                        hidden_wrapper_code={}, boilerplate_code={},
                        execution_contract_version="v1")
    reference = types.SimpleNamespace(
        pk=1, question_id=None, is_canonical=True, language="python",
        source_code=SOLUTION, review_state="APPROVED", is_active=True,
        has_valid_approval_provenance=True)
    return question, reference


DEFECTS = {
    "compile_error": {"status_id": 6, "status": "Compilation Error",
                      "compile_output": "SyntaxError"},
    "sigsegv": {"status_id": 7, "status": "Runtime Error (SIGSEGV)"},
    "sigfpe": {"status_id": 9, "status": "Runtime Error (SIGFPE)"},
    "nzec": {"status_id": 11, "status": "Runtime Error (NZEC)",
             "stderr": "ZeroDivisionError"},
}

CONTENTION = {
    "time_limit": {"status_id": 5, "status": "Time Limit Exceeded"},
    "runtime_other": {"status_id": 12, "status": "Runtime Error (Other)"},
}

INVALID = {
    "not_a_dict": "<html>502 Bad Gateway</html>",
    "no_status": {"stdout": "1"},
    "unrequested_4": {"status_id": 4, "status": "Wrong Answer", "stdout": "1"},
    "unknown_id": {"status_id": 99, "status": "?"},
}

PROVIDER = {
    "internal_error": {"status_id": 13, "status": "Internal Error"},
    "transport": {"error": f"Judge0 provider_unavailable: {SECRET_URL}",
                  "judge0_category": "provider_unavailable"},
}


# ═════════════════════════════════════════════════════════════
# Oracle
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("name", sorted(DEFECTS))
def test_a_reference_defect_still_fails_the_reference(name):
    question, reference = _pair()
    with pytest.raises(OracleFailed):
        OracleService(Runner(DEFECTS[name])).run(question, reference, "1",
                                                 verify_determinism=False)


@pytest.mark.parametrize("name", sorted(CONTENTION))
def test_possible_contention_never_blames_the_reference(name):
    question, reference = _pair()
    runner = Runner(CONTENTION[name])
    with pytest.raises(OracleContention) as raised:
        OracleService(runner).run(question, reference, "1",
                                  verify_determinism=False)
    assert not isinstance(raised.value, OracleFailed)
    # Callers that already treat OracleUnavailable as "retry later, record
    # nothing negative" keep doing so.
    assert isinstance(raised.value, OracleUnavailable)
    assert raised.value.kind == "contention"
    assert runner.calls == 1, "no unbounded (or any) retry"


@pytest.mark.parametrize("name", sorted(INVALID))
def test_an_invalid_response_is_its_own_class(name):
    question, reference = _pair()
    with pytest.raises(OracleProtocolFailure) as raised:
        OracleService(Runner(INVALID[name])).run(question, reference, "1",
                                                 verify_determinism=False)
    assert isinstance(raised.value, OracleUnavailable)
    assert raised.value.kind == "invalid_response"
    assert raised.value.outcome in es.NON_ATTRIBUTABLE


@pytest.mark.parametrize("name", sorted(PROVIDER))
def test_a_provider_failure_is_unavailable_and_sanitized(name):
    question, reference = _pair()
    with pytest.raises(OracleUnavailable) as raised:
        OracleService(Runner(PROVIDER[name])).run(question, reference, "1",
                                                  verify_determinism=False)
    assert not isinstance(raised.value, (OracleFailed, OracleContention))
    assert raised.value.kind == "provider_failure"
    assert "SEKRET99" not in str(raised.value)


def test_a_runner_that_raises_is_a_provider_failure_not_a_crash():
    """It used to escape as a raw exception and end the operator command."""
    question, reference = _pair()
    runner = Runner(exc=ConnectionError(f"timed out: {SECRET_URL}"))
    with pytest.raises(OracleUnavailable) as raised:
        OracleService(runner).run(question, reference, "1",
                                  verify_determinism=False)
    assert raised.value.kind == "provider_failure"
    assert "SEKRET99" not in str(raised.value)
    assert "judge0.internal" not in str(raised.value)
    assert runner.calls == 1


def test_contention_on_the_second_determinism_run_is_not_nondeterminism():
    question, reference = _pair()
    verdicts = [{"status_id": 3, "status": "Accepted", "stdout": "1"},
                CONTENTION["time_limit"]]

    def runner(source, language, stdin=""):
        return dict(verdicts.pop(0))

    with pytest.raises(OracleContention):
        OracleService(runner).run(question, reference, "1",
                                  verify_determinism=True)


# ═════════════════════════════════════════════════════════════
# Reseed example check
# ═════════════════════════════════════════════════════════════

@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name="G90 EC Portal")
    topic, _ = Topic.objects.get_or_create(
        name="G90ECTopic", defaults={"structure_type": "flat",
                                     "portal": portal})
    q = Question.objects.create(
        id=9121, title="Echo", content="Return the input.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={})
    q.boilerplate_code = {
        "python": "class Solution:\n    def solve(self, x: int) -> int:\n"
                  "        pass\n"}
    return q


def _check(question, runner):
    from groups import reseed_example_check as ec

    reference = ec.ReferenceCandidate(SOLUTION, "python", origin="llm",
                                      provider="test", prompt_version="v1")
    return ec.check_example(question, reference, [1], 1, runner)


@pytest.mark.django_db
@pytest.mark.parametrize("name", sorted(CONTENTION))
def test_the_example_check_does_not_blame_the_reference_for_contention(
        question, name):
    from groups import reseed_example_check as ec

    record = _check(question, Runner(CONTENTION[name]))
    assert record["verdict"] == ec.EXAMPLE_UNRESOLVED
    assert "contention" in record["detail"]


@pytest.mark.django_db
@pytest.mark.parametrize("name", sorted(DEFECTS))
def test_the_example_check_still_reports_a_reference_defect(question, name):
    from groups import reseed_example_check as ec

    record = _check(question, Runner(DEFECTS[name]))
    assert record["verdict"] == ec.EXAMPLE_RUNTIME_ERROR


@pytest.mark.django_db
@pytest.mark.parametrize("name", sorted(INVALID) + sorted(PROVIDER))
def test_the_example_check_survives_and_stores_no_provider_text(question,
                                                                name):
    from groups import reseed_example_check as ec

    verdict = (INVALID[name] if name in INVALID else PROVIDER[name])
    if isinstance(verdict, dict):
        verdict = {**verdict, "stderr": f"isolate: box 7 {SECRET_URL}"}
    record = _check(question, Runner(verdict))
    assert record["verdict"] == ec.EXAMPLE_UNRESOLVED
    assert "SEKRET99" not in repr(record)
    assert record["stderr"] is None


@pytest.mark.django_db
def test_the_example_check_sanitizes_a_runner_exception(question):
    from groups import reseed_example_check as ec

    record = _check(question,
                    Runner(exc=ConnectionError(f"timed out: {SECRET_URL}")))
    assert record["verdict"] == ec.EXAMPLE_UNRESOLVED
    assert "SEKRET99" not in repr(record)
    assert "judge0.internal" not in repr(record)
