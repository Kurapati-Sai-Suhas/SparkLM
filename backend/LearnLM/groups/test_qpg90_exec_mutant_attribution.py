"""
QP-G90 (Agent B) — GR-120: only a VALID BEHAVIOURAL kill counts toward
mutation adequacy.

Every mutant attempt is classified (`hidden_test_quality.ATTEMPT_*`):

  BEHAVIOURAL_KILL   completed with the wrong output (WRONG_ANSWER); or a
                     runtime error / memory limit on a case whose harness is
                     PROVEN in this campaign (some execution in the same
                     language ran to completion on that case); or a time
                     limit on a proven case that repeats on exactly ONE
                     confirmation run
  PASSED             completed with the expected output on this case
  STILLBORN          COMPILE_ERROR while the harness compiles for others
  HARNESS_FAILURE    the unmutated harness itself is not shown to work: a
                     compile error with no completed execution in that
                     language, or the execution contract refused the case
  PROVIDER_FAILURE   any non-attributable outcome or a runner that raised
  NEEDS_ATTRIBUTION  a crash or timeout that cannot be pinned on the mutant

Only BEHAVIOURAL_KILL becomes KILLED. Everything that is neither a kill nor a
survival is stored as EXECUTION_ERROR with the class in its detail: counted in
the tier totals, never in the kill numerator, and a blocker — the campaign is
incomplete, never silently smaller.
"""

import pytest

from groups import hidden_test_quality as q

PLAN = q.ExecutionPlan(build_executable=lambda source, language: source,
                       prepare_stdin=lambda stdin, language: stdin)
CASES = [{"stdin": "1", "expected_output": "1"},
         {"stdin": "2", "expected_output": "2"}]

OK = "ok"            # echoes stdin: passes every case
WRONG = "wrong"      # completes with the wrong output
CRASH1 = "crash1"    # runtime error on case 1
CRASH2 = "crash2"    # passes case 1, runtime error on case 2
STILL = "still"      # compile error
TLE1 = "tle1"        # time limit on case 1
PROV2 = "prov2"      # passes case 1, provider failure on case 2
FLAKY_TLE = "flaky"  # time limit on case 1 once, then completes


def verdict_for(source, stdin, calls):
    calls.append((source, stdin))
    accepted = {"status_id": 3, "status": "Accepted", "stdout": stdin}
    if source == OK:
        return accepted
    if source == WRONG:
        return {"status_id": 3, "status": "Accepted", "stdout": "999"}
    if source == CRASH1 or (source == CRASH2 and stdin == "2"):
        return {"status_id": 11, "status": "Runtime Error (NZEC)"}
    if source == CRASH2:
        return accepted
    if source == STILL:
        return {"status_id": 6, "status": "Compilation Error"}
    if source == TLE1:
        return {"status_id": 5, "status": "Time Limit Exceeded"} \
            if stdin == "1" else accepted
    if source == PROV2:
        return accepted if stdin == "1" else {
            "status_id": 13, "status": "Internal Error"}
    if source == FLAKY_TLE:
        tles = [c for c in calls if c == (FLAKY_TLE, "1")]
        return {"status_id": 5, "status": "Time Limit Exceeded"} \
            if stdin == "1" and len(tles) == 1 else accepted
    raise AssertionError(source)


def make_runner():
    calls = []

    def runner(source, language, stdin=""):
        return verdict_for(source, stdin, calls)
    runner.calls = calls
    return runner


def mutant(identifier, source, tier=2, **kwargs):
    return q.Mutant(identifier, tier, f"mutant {identifier}", source,
                    **kwargs)


def suite(mutants, runner=None):
    return q.evaluate_suite(CASES, mutants, runner or make_runner(),
                            q.InputContract(), plan=PLAN, floor=1)


def by_id(report):
    return {r.identifier: r for r in report.results}


# ── behavioural kills ──────────────────────────────────────────────────────

def test_a_wrong_answer_is_a_behavioural_kill():
    report = suite([mutant("t1-a", WRONG, tier=1), mutant("t2-a", WRONG)])
    result = by_id(report)["t2-a"]
    assert result.outcome == q.KILLED
    assert result.attempt_class == q.ATTEMPT_BEHAVIOURAL_KILL
    assert report.verdict == q.PASS


def test_a_crash_on_a_proven_case_is_a_kill_whatever_the_order():
    """'a-crash' sorts BEFORE the survivor that proves case 1 ran."""
    report = suite([mutant("t1-a", WRONG, tier=1), mutant("t2-a-crash", CRASH1),
                    mutant("t2-z-wrong", WRONG)])
    result = by_id(report)["t2-a-crash"]
    assert result.outcome == q.KILLED
    assert result.attempt_class == q.ATTEMPT_BEHAVIOURAL_KILL
    assert result.killed_by_case == 1


def test_a_crash_on_an_unproven_case_needs_attribution():
    """Case 2 never ran to completion for anyone: the harness is unproven."""
    report = suite([mutant("t1-a", WRONG, tier=1),
                    mutant("t2-crash2", CRASH2)])
    result = by_id(report)["t2-crash2"]
    assert result.outcome == q.EXECUTION_ERROR
    assert result.attempt_class == q.ATTEMPT_NEEDS_ATTRIBUTION
    assert report.verdict == q.FAIL


# ── stillborn and harness failures ─────────────────────────────────────────

def test_a_compile_error_is_stillborn_never_a_kill():
    report = suite([mutant("t1-a", WRONG, tier=1), mutant("t2-a", WRONG),
                    mutant("t2-still", STILL)])
    result = by_id(report)["t2-still"]
    assert result.outcome == q.EXECUTION_ERROR
    assert result.attempt_class == q.ATTEMPT_STILLBORN
    assert result.detail.startswith(q.ATTEMPT_STILLBORN)
    assert report.tier2_killed == 1
    # Before GR-120 this suite PASSED at a 100% Tier-2 kill rate.
    assert report.verdict == q.FAIL
    assert any("t2-still" in b for b in report.blockers)


def test_compile_errors_everywhere_are_a_harness_failure():
    report = suite([mutant("t1-a", STILL, tier=1), mutant("t2-a", STILL)])
    for result in report.results:
        assert result.outcome == q.EXECUTION_ERROR
        assert result.attempt_class == q.ATTEMPT_HARNESS_FAILURE
    assert report.tier1_killed == report.tier2_killed == 0
    assert report.verdict == q.FAIL


def test_an_execution_contract_refusal_is_a_harness_failure():
    def refuse(stdin, language):
        raise ValueError("stored case not executable under v2")

    plan = q.ExecutionPlan(build_executable=lambda s, l: s,
                           prepare_stdin=refuse)
    report = q.evaluate_suite(CASES, [mutant("t1-a", WRONG, tier=1)],
                              make_runner(), q.InputContract(), plan=plan,
                              floor=1)
    assert report.results[0].attempt_class == q.ATTEMPT_HARNESS_FAILURE
    assert report.results[0].outcome == q.EXECUTION_ERROR


# ── provider failures ─────────────────────────────────────────────────────

@pytest.mark.parametrize("verdict", [
    {"status_id": 13, "status": "Internal Error"},
    {"status_id": 2, "status": "Processing"},
    {"error": "Judge0 provider_unavailable: timed out",
     "judge0_category": "provider_unavailable"},
    {"token": "d85cd024-1548-4165-96c7-7bc88673f194"},
], ids=["internal", "processing", "transport", "bare_token"])
def test_a_provider_failure_is_never_a_kill(verdict):
    report = q.evaluate_suite(
        CASES, [mutant("t1-a", WRONG, tier=1), mutant("t2-p", "p")],
        lambda s, l, i="": (dict(verdict) if s == "p" else
                            {"status_id": 3, "status": "Accepted",
                             "stdout": "999"}),
        q.InputContract(), plan=PLAN, floor=1)
    result = by_id(report)["t2-p"]
    assert result.outcome == q.EXECUTION_ERROR
    assert result.attempt_class == q.ATTEMPT_PROVIDER_FAILURE
    assert report.verdict == q.FAIL


def test_provider_contention_after_a_valid_submission_is_not_a_kill():
    """Case 1 ran cleanly and matched; case 2 hit Internal Error."""
    report = suite([mutant("t1-a", WRONG, tier=1), mutant("t2-p", PROV2)])
    result = by_id(report)["t2-p"]
    assert result.outcome == q.EXECUTION_ERROR
    assert result.attempt_class == q.ATTEMPT_PROVIDER_FAILURE
    assert "case 2" in result.detail
    assert report.tier2_killed == 0 and report.tier2_survived == 0
    assert report.tier2_errors == 1
    assert report.verdict == q.FAIL


def test_a_raising_runner_is_a_provider_failure():
    def runner(source, language, stdin=""):
        raise ConnectionError("reset by peer")

    report = q.evaluate_suite(CASES, [mutant("t1-a", WRONG, tier=1)], runner,
                              q.InputContract(), plan=PLAN, floor=1)
    assert report.results[0].attempt_class == q.ATTEMPT_PROVIDER_FAILURE
    assert report.results[0].outcome == q.EXECUTION_ERROR


# ── timeouts ──────────────────────────────────────────────────────────────

def test_a_timeout_on_an_unproven_case_needs_attribution_and_no_rerun():
    runner = make_runner()
    report = suite([mutant("t1-a", TLE1, tier=1)], runner)
    result = report.results[0]
    assert result.outcome == q.EXECUTION_ERROR
    assert result.attempt_class == q.ATTEMPT_NEEDS_ATTRIBUTION
    assert runner.calls.count((TLE1, "1")) == 1


def test_a_reproduced_timeout_on_a_proven_case_is_a_kill():
    runner = make_runner()
    report = suite([mutant("t1-a", WRONG, tier=1), mutant("t2-tle", TLE1),
                    mutant("t2-z", WRONG)], runner)
    result = by_id(report)["t2-tle"]
    assert result.outcome == q.KILLED
    assert result.attempt_class == q.ATTEMPT_BEHAVIOURAL_KILL
    # Exactly one confirmation run: bounded, never a loop.
    assert runner.calls.count((TLE1, "1")) == 2


def test_a_timeout_that_does_not_reproduce_needs_attribution():
    runner = make_runner()
    report = suite([mutant("t1-a", WRONG, tier=1),
                    mutant("t2-flaky", FLAKY_TLE), mutant("t2-z", WRONG)],
                   runner)
    result = by_id(report)["t2-flaky"]
    assert result.outcome == q.EXECUTION_ERROR
    assert result.attempt_class == q.ATTEMPT_NEEDS_ATTRIBUTION
    assert runner.calls.count((FLAKY_TLE, "1")) == 2


# ── survivors, exclusions, and the denominator ────────────────────────────

def test_survived_equivalent_and_not_applicable_are_unchanged():
    report = suite([
        mutant("t1-a", WRONG, tier=1),
        mutant("t2-s", OK),
        mutant("t2-e", OK, equivalence_argument="adds zero"),
        mutant("t2-n", OK, applicable=False, not_applicable_reason="no loop"),
    ])
    results = by_id(report)
    assert results["t2-s"].outcome == q.SURVIVED
    assert results["t2-s"].attempt_class == q.ATTEMPT_PASSED
    assert results["t2-e"].outcome == q.EQUIVALENT
    assert results["t2-n"].outcome == q.NOT_APPLICABLE


def test_no_attempt_is_dropped_and_the_denominator_never_shrinks():
    mutants = [mutant("t1-a", WRONG, tier=1), mutant("t2-a", WRONG),
               mutant("t2-b", STILL), mutant("t2-c", PROV2),
               mutant("t2-d", CRASH2), mutant("t2-e", OK)]
    report = suite(mutants)
    assert len(report.results) == len(mutants)
    assert report.tier2_total == 5
    assert (report.tier2_killed + report.tier2_survived
            + report.tier2_equivalent + report.tier2_not_applicable
            + report.tier2_errors) == report.tier2_total
    # t2-b stillborn, t2-c provider failure; t2-d's crash is on case 2,
    # which t2-e proves, so it is a kill.
    assert report.tier2_errors == 2
    assert by_id(report)["t2-d"].outcome == q.KILLED
    # The rate is over MEASURED mutants only, and the run is incomplete.
    assert report.tier2_effective_kill_rate == pytest.approx(2 / 3)
    assert report.verdict == q.FAIL
    assert report.as_dict()["results"][0]["attempt_class"]
