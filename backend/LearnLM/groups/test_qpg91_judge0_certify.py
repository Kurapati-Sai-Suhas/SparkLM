"""
QP-G91 S12 end to end: `certify_language --runner judge0` and the canonical
Oracle through the Judge0 certification runner, against the deterministic
fake of the Judge0 HTTP API. The fake "executes" each submission on the
local Python interpreter (`certification.LocalRunner`), so the real
cert-policy-1 probes run, but every request goes through the Judge0 wire
format. No network: `requests` itself is a tripwire.
"""

from io import StringIO

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError

from groups import certification, grading_deadline
from groups import judge0_certification as j0
from groups import trust_derivation as td
from groups.management.commands import _preimage_ops as ops
from groups.models import (
    CertificationEvidence, CodeSubmission, ExecutionFailure,
    LanguageCertification, OracleExecution, RuntimeIdentity,
    RuntimeObservation, UserCodingProfile,
)
from groups import test_qpg90_canonical_lifecycle as _p5
from groups.test_qpg90_canonical_lifecycle import (
    CASES, add_reference, record, toolchain_blocker,
)

# Fixtures, re-exported by attribute so pytest finds them here.
people = _p5.people
question = _p5.question
from groups.test_qpg91_judge0_fake import CE_HOST, FakeJudge0, Resp

KEY = "test-key-not-real"
N = len(CASES)
PLANNED = 3 * N           # ROUND_TRIP + stub + reference, one per case each


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test reached the real network layer")

    for name in ("get", "post", "put", "request"):
        monkeypatch.setattr(requests, name, refuse)
    monkeypatch.setattr(requests.Session, "request", refuse)


@pytest.fixture
def judge0_env(monkeypatch):
    monkeypatch.setenv("JUDGE0_URL", f"https://{CE_HOST}")
    monkeypatch.setenv("JUDGE0_API_HOST", CE_HOST)
    monkeypatch.setenv("JUDGE0_API_KEY", KEY)
    now = [5000.0]
    monkeypatch.setattr(grading_deadline, "_clock", lambda: now[0])
    monkeypatch.setattr(j0, "_sleep",
                        lambda seconds: now.__setitem__(0, now[0] + seconds))
    return now


@pytest.fixture
def local():
    return certification.LocalRunner()


@pytest.fixture
def fake(monkeypatch, local, judge0_env):
    instance = FakeJudge0(executor=local, pending=1)
    monkeypatch.setattr(j0, "_http", instance)
    return instance


def certify_judge0(version, people, *extra, language="python"):
    out = StringIO()
    call_command("certify_language", "--version", str(version.pk),
                 "--language", language, "--operator",
                 people["author"].username, "--runner", "judge0", *extra,
                 stdout=out)
    return out.getvalue()


def snapshot():
    return {model.__name__: model.objects.count() for model in (
        LanguageCertification, CertificationEvidence, RuntimeIdentity,
        RuntimeObservation, OracleExecution, CodeSubmission,
        ExecutionFailure, UserCodingProfile)}


def assert_nothing_written(before):
    assert snapshot() == before


@pytest.fixture
def ready(question, people, tmp_path):
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    return version


# ═════════════════════════════════════════════════════════════
# The plan, before any request
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_plan_only_prints_the_exact_plan_and_makes_no_request(ready, people,
                                                             fake):
    before = snapshot()
    output = certify_judge0(ready, people, "--plan-only")
    assert f"PLAN python: {PLANNED} submission(s)" in output
    assert f"ROUND_TRIP {N}" in output
    assert f"STARTER_COMPILE+NEGATIVE_PROBE {N}" in output
    assert f"LANGUAGE_REFERENCE {N}" in output
    assert f"poll requests       {PLANNED}.." \
           f"{PLANNED * j0.POLL_MAX_ATTEMPTS}" in output
    assert "PLAN ONLY" in output
    assert fake.calls == []
    assert_nothing_written(before)


@pytest.mark.django_db
def test_the_plan_without_a_reference_has_no_reference_runs(
        question, people, tmp_path, fake):
    version = record(question, people, tmp_path)
    plan = j0.planned_submissions(
        version, "python",
        certification.question_versions.spec_for(version)[0])
    assert plan["probes"] == {"ROUND_TRIP": N,
                              "STARTER_COMPILE+NEGATIVE_PROBE": N,
                              "LANGUAGE_REFERENCE": 0}
    assert plan["submissions"] == 2 * N and plan["problems"] == []


@pytest.mark.django_db
def test_a_run_without_an_explicit_budget_is_refused(ready, people, fake):
    before = snapshot()
    with pytest.raises(CommandError, match=r"S12.*--max-submissions"):
        certify_judge0(ready, people, "--record")
    assert fake.calls == []
    assert_nothing_written(before)


@pytest.mark.django_db
def test_a_budget_below_the_plan_is_refused_before_any_request(
        ready, people, fake):
    before = snapshot()
    with pytest.raises(CommandError, match=f"planned {PLANNED}"):
        certify_judge0(ready, people, "--max-submissions",
                       str(PLANNED - 1), "--record")
    assert fake.calls == []
    assert_nothing_written(before)


@pytest.mark.django_db
def test_production_is_still_refused(ready, people, fake, monkeypatch):
    monkeypatch.setattr(ops, "describe_target", lambda alias: {
        "database": "x", "role": "x", "server_version": "x",
        "is_production": True})
    before = snapshot()
    with pytest.raises(CommandError, match="refused on production"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    assert fake.calls == []
    assert_nothing_written(before)


@pytest.mark.django_db
def test_an_extra_ce_host_is_refused_before_any_request(ready, people, fake,
                                                        monkeypatch):
    monkeypatch.setenv("JUDGE0_URL", "")
    monkeypatch.setenv("JUDGE0_API_HOST", "judge0-extra-ce.p.rapidapi.com")
    before = snapshot()
    with pytest.raises(CommandError, match="Extra CE"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    assert fake.calls == []
    assert_nothing_written(before)


@pytest.mark.django_db
def test_the_dry_run_makes_no_request(ready, people, fake):
    before = snapshot()
    output = certify_judge0(ready, people, "--max-submissions", str(PLANNED))
    assert "DRY RUN" in output
    assert fake.calls == []
    assert_nothing_written(before)


@pytest.mark.django_db
def test_budget_flags_are_refused_for_the_local_runner(ready, people):
    with pytest.raises(CommandError, match="--runner judge0 only"):
        call_command("certify_language", "--version", str(ready.pk),
                     "--language", "python", "--operator",
                     people["author"].username, "--runner", "local",
                     "--max-submissions", "5", stdout=StringIO())


# ═════════════════════════════════════════════════════════════
# A complete run
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_complete_run_certifies_on_the_judge0_identity(ready, people,
                                                         fake):
    output = certify_judge0(ready, people, "--max-submissions",
                            str(PLANNED), "--record")

    header = LanguageCertification.objects.get(version=ready,
                                               language="python")
    assert header.verdict == "PASS", (header.blockers, output)
    identity = header.runtime_identity
    assert (identity.provider, identity.provider_host, identity.language_id,
            identity.runtime_name) == ("judge0-rapidapi", CE_HOST, 92,
                                       "Python (3.11.2)")
    assert identity.policy_match
    assert identity.assurance == RuntimeIdentity.ASSURANCE_MONITORED
    assert identity.limits["cpu_time_limit"] == {"value": 5.0,
                                                 "source": "EXPLICIT"}
    assert not certification.is_standin(identity)
    assert RuntimeObservation.objects.filter(identity=identity).exists()

    assert fake.posts == PLANNED
    assert fake.count("GET", "metadata") == j0.METADATA_REQUESTS
    assert all("expected_output" not in p and "wait" not in p
               for p in fake.payloads)
    assert f"{PLANNED} submission(s) of a budget of {PLANNED}" in output
    assert f"{fake.polls} poll(s)" in output

    probes = set(CertificationEvidence.objects.filter(
        version=ready).values_list("probe", flat=True))
    assert probes == {"ROUND_TRIP", "STARTER_COMPILE", "NEGATIVE_PROBE",
                      "LANGUAGE_REFERENCE"}
    derived = td.derive(ready, "python")
    assert derived["language_certification"].state == td.CERTIFIED
    # No learner state is touched by certification.
    assert CodeSubmission.objects.count() == 0
    assert ExecutionFailure.objects.count() == 0
    assert UserCodingProfile.objects.count() == 0


@pytest.mark.django_db
def test_an_unexpected_runtime_version_is_refused_and_nothing_recorded(
        ready, people, fake):
    fake.runtimes[92] = "Python (3.12.5)"
    before = snapshot()
    with pytest.raises(CommandError) as caught:
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    assert "3.12.5" in str(caught.value) and "3.11.2" in str(caught.value)
    assert fake.posts == 0
    assert_nothing_written(before)


# ═════════════════════════════════════════════════════════════
# Interrupted runs: incomplete, nothing recorded, never negative evidence
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("at,failure", [
    (5, Resp(None, 503, "upstream down")),                 # ROUND_TRIP
    (N + 3, Resp(None, 429, '{"message":"Too many requests"}')),  # stub
    (2 * N + 4, Resp(None, 403,
                     '{"message":"You are not subscribed to this API."}')),
])
@pytest.mark.django_db
def test_a_provider_failure_mid_run_records_nothing(ready, people, fake,
                                                    at, failure):
    fake.on_post = lambda n, payload: failure if n == at else None
    before = snapshot()
    with pytest.raises(CommandError, match="INCOMPLETE — nothing recorded"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    assert fake.posts == at
    assert_nothing_written(before)


@pytest.mark.parametrize("status_id", [4, 13, 14])
@pytest.mark.django_db
def test_a_provider_status_in_the_reference_stage_is_not_evidence(
        ready, people, fake, local, status_id):
    def executor(source, language, stdin):
        if "countMatches(self, nums, target)" in source and \
                fake.posts > 2 * N:
            return {"status_id": status_id, "status": "x", "stdout": "",
                    "stderr": "", "compile_output": ""}
        return local(source, language, stdin)

    fake.executor = executor
    before = snapshot()
    with pytest.raises(CommandError, match="INCOMPLETE"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    assert_nothing_written(before)
    assert not LanguageCertification.objects.filter(verdict="FAIL").exists()


@pytest.mark.django_db
def test_an_all_provider_failure_stub_never_becomes_a_vacuous_suite(
        ready, people, fake, local):
    """Without the strict runner, provider failures on every stub run
    would read as 'the stub passes every case' (NEGATIVE_PROBE FAIL)."""
    def executor(source, language, stdin):
        if fake.posts > N:
            return {"status_id": 13, "status": "Internal Error"}
        return local(source, language, stdin)

    fake.executor = executor
    with pytest.raises(CommandError, match="INCOMPLETE"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    assert not CertificationEvidence.objects.filter(
        probe="NEGATIVE_PROBE").exists()


@pytest.mark.django_db
def test_the_submission_cap_stops_a_run_whose_plan_was_wrong(
        ready, people, fake, monkeypatch):
    """Defence in depth: even if the plan under-counted, the runner's hard
    cap stops at the budget and the partial run records nothing."""
    real = j0.planned_submissions

    def underestimated(*args, **kwargs):
        plan = real(*args, **kwargs)
        return {**plan, "submissions": 10}

    monkeypatch.setattr(j0, "planned_submissions", underestimated)
    before = snapshot()
    with pytest.raises(CommandError, match="budget exhausted"):
        certify_judge0(ready, people, "--max-submissions", "10", "--record")
    assert fake.posts == 10
    assert_nothing_written(before)


@pytest.mark.django_db
def test_the_run_deadline_stops_the_run_and_records_nothing(ready, people,
                                                            fake):
    fake.pending = 3                        # 2 s of polling per submission
    before = snapshot()
    with pytest.raises(CommandError, match="deadline"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--deadline-seconds", "30", "--record")
    assert 0 < fake.posts < PLANNED
    assert_nothing_written(before)


# ═════════════════════════════════════════════════════════════
# Pairing (for certification.runner_pairing_problems)
# ═════════════════════════════════════════════════════════════

@pytest.fixture
def certified(ready, people, fake):
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    return LanguageCertification.objects.get(version=ready).runtime_identity


def runner(language="python", budget=5, **env):
    from common import execution_config

    base = {"JUDGE0_API_HOST": CE_HOST, "JUDGE0_API_KEY": KEY}
    base.update(env)
    return j0.Judge0CertificationRunner(
        language, max_submissions=budget,
        config=execution_config.judge0_config(base))


@pytest.mark.django_db
def test_pairing_accepts_the_same_provider_host_language_and_limits(
        certified):
    assert j0.judge0_pairing_problems(runner(), certified) == []
    assert certification.runner_pairing_problems(runner(), certified,
                                                 "default") == []


@pytest.mark.django_db
def test_pairing_refuses_another_language_host_or_the_standin(certified):
    assert j0.judge0_pairing_problems(runner("java"), certified)
    self_hosted = runner(JUDGE0_URL="http://judge0.internal:2358",
                         JUDGE0_API_KEY="")
    problems = j0.judge0_pairing_problems(self_hosted, certified)
    assert any("provider" in p for p in problems)
    assert any("provider_host" in p for p in problems)
    standin = certification.standin_identity("python")
    assert j0.judge0_pairing_problems(runner(), standin)
    assert j0.judge0_pairing_problems(runner(), None)


@pytest.mark.django_db
def test_pairing_refuses_a_policy_or_limit_mismatch(certified):
    mismatched = RuntimeIdentity(
        **{f.name: getattr(certified, f.name) for f in
           RuntimeIdentity._meta.concrete_fields if f.name != "id"})
    mismatched.runtime_name = "Python (3.12.5)"
    assert any("policy" in p for p in
               j0.judge0_pairing_problems(runner(), mismatched))
    mismatched.runtime_name = certified.runtime_name
    mismatched.limits = {**certified.limits, "cpu_time_limit": {
        "value": 5.0, "source": "PROVIDER_DEFAULT"}}
    assert any("cpu_time_limit" in p for p in
               j0.judge0_pairing_problems(runner(), mismatched))


@pytest.mark.django_db
def test_only_the_judge0_runner_may_record_against_a_judge0_identity(
        certified, local):
    def anything(source, language, stdin=""):
        return {"status_id": 3, "stdout": "", "stderr": "",
                "compile_output": ""}

    assert j0.judge0_pairing_problems(anything, certified)
    # The local runner is refused by certification itself (D-05).
    assert certification.runner_pairing_problems(local, certified,
                                                 "default")


# ═════════════════════════════════════════════════════════════
# The canonical Oracle through the Judge0 runner
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_oracle_runs_every_case_as_distinct_executions(
        ready, people, fake, certified):
    posts = fake.posts
    oracle_runner = runner(budget=2 * N)
    rows = certification.oracle_execute_canonical(
        ready, runner=oracle_runner, runtime_identity=certified,
        operator=people["author"])
    runs = getattr(certification, "ORACLE_REQUIRED_RUNS", 1)
    assert fake.posts - posts == N * runs     # no replayed results
    assert len(rows) == N * runs
    assert {row.status for row in rows} == {OracleExecution.STATUS_SUCCESS}
    assert {row.runtime_identity_id for row in rows} == {certified.pk}


@pytest.mark.django_db
def test_a_provider_failure_in_the_oracle_is_never_negative_evidence(
        ready, people, fake, certified):
    fake.on_post = lambda n, payload: Resp(None, 403, '{"message":"no"}')
    try:
        certification.oracle_execute_canonical(
            ready, runner=runner(), runtime_identity=certified,
            operator=people["author"])
    except j0.Judge0RunInterrupted:
        pass                                   # aborted: nothing recorded
    statuses = set(OracleExecution.objects.filter(
        question_version=ready).values_list("status", flat=True))
    assert OracleExecution.STATUS_FAILED not in statuses
    assert OracleExecution.STATUS_SUCCESS not in statuses


# ═════════════════════════════════════════════════════════════
# The mocked five-language matrix
# ═════════════════════════════════════════════════════════════

FIVE = ("python", "javascript", "java", "c", "cpp")


@pytest.mark.parametrize("language", FIVE)
@pytest.mark.django_db
def test_five_language_matrix_on_the_mocked_judge0(question, people,
                                                   tmp_path, fake, language):
    """Each language: the exact plan, then a complete run on the fake CE
    deployment (submissions executed by the local toolchain, Judge0
    profile flags) that certifies on a Judge0 identity bound to the
    language's CODE-registry id and its pinned runtime."""
    from common import languages

    blocker = toolchain_blocker(language)
    if blocker:
        pytest.fail(f"{language} NOT exercised: {blocker}")
    version = record(question, people, tmp_path)
    add_reference(question, people, language)

    plan_output = certify_judge0(version, people, "--plan-only",
                                 language=language)
    assert f"PLAN {language}: {PLANNED} submission(s)" in plan_output
    assert fake.calls == []

    output = certify_judge0(version, people, "--max-submissions",
                            str(PLANNED), "--record", language=language)
    header = LanguageCertification.objects.get(version=version,
                                               language=language)
    assert header.verdict == "PASS", (header.blockers, output)
    identity = header.runtime_identity
    lang = languages.get(language)
    assert identity.provider == "judge0-rapidapi"
    assert identity.provider_host == CE_HOST
    assert identity.language_id == lang.judge0_id
    assert identity.runtime_name == languages.expected_runtime(language)
    assert identity.policy_match
    assert fake.posts == PLANNED
    assert {p["language_id"] for p in fake.payloads} == {lang.judge0_id}
    assert fake.polls <= PLANNED * j0.POLL_MAX_ATTEMPTS
    assert td.derive(version, language)[
        "language_certification"].state == td.CERTIFIED
