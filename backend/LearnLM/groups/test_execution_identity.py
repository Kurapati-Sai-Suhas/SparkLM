"""
Execution identity and submission provenance (D-core Phase 1).

The provider metadata below is what the RapidAPI deployment actually returned
on 2026-10-03 (metadata GETs only); it is fixture data here. Nothing in this
file calls the provider.
"""

import json
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from common import execution_config, languages
from groups import execution_identity as ei
from groups import services
from groups.models import (
    CodeSubmission, CodingPortal, OracleExecution, Question, ReferenceSolution,
    RuntimeIdentity, RuntimeObservation, Topic, UserCodingProfile,
)

User = get_user_model()

ABOUT = {"version": "1.14.0", "homepage": "https://judge0.com"}
CONFIG_INFO = {"cpu_time_limit": 5.0, "wall_time_limit": 10.0,
               "memory_limit": 256000, "stack_limit": 64000,
               "enable_wait_result": False, "number_of_runs": 1}
LANGUAGE_META = {
    92: {"id": 92, "name": "Python (3.11.2)", "compile_cmd": None,
         "run_cmd": "source /usr/local/bin/conda_init && conda activate "
                    "python3.11.2 && python3 script.py"},
    62: {"id": 62, "name": "Java (OpenJDK 13.0.1)",
         "compile_cmd": "/usr/local/openjdk13/bin/javac %s Main.java",
         "run_cmd": "/usr/local/openjdk13/bin/java Main"},
    54: {"id": 54, "name": "C++ (GCC 9.2.0)",
         "compile_cmd": "/usr/local/gcc-9.2.0/bin/g++ %s main.cpp",
         "run_cmd": "LD_LIBRARY_PATH=/usr/local/gcc-9.2.0/lib64 ./a.out"},
    50: {"id": 50, "name": "C (GCC 9.2.0)",
         "compile_cmd": "/usr/local/gcc-9.2.0/bin/gcc %s main.c",
         "run_cmd": "./a.out"},
    63: {"id": 63, "name": "JavaScript (Node.js 12.14.0)", "compile_cmd": None,
         "run_cmd": "/usr/local/node-12.14.0/bin/node script.js"},
}

RAPIDAPI = execution_config.judge0_config(
    {"JUDGE0_API_HOST": "judge0-ce.p.rapidapi.com", "JUDGE0_API_KEY": "k"})
SELF_HOSTED = execution_config.judge0_config(
    {"JUDGE0_URL": "http://judge0.internal:2358"})


def spec(config=RAPIDAPI, key="python", language_id=92, meta=None, **kw):
    return ei.build_identity(
        config, key, language_id, about=kw.pop("about", ABOUT),
        config_info=kw.pop("config_info", CONFIG_INFO),
        language_meta=meta if meta is not None else LANGUAGE_META[language_id],
        **kw)


# ═════════════════════════════════════════════════════════════
# Identity
# ═════════════════════════════════════════════════════════════

def test_the_observed_production_runtimes_match_policy():
    for lang in languages.REGISTRY:
        identity = spec(key=lang.key, language_id=lang.judge0_id)
        assert identity.policy_match, (lang.key, identity.runtime_name)
        assert identity.assurance == ei.ASSURANCE_MONITORED


def test_the_digest_is_stable_and_content_addressed():
    assert spec().digest() == spec().digest()
    assert spec(key="java", language_id=62).digest() != spec().digest()


@pytest.mark.parametrize("change", [
    {"about": {"version": "1.15.0"}},
    {"config_info": {**CONFIG_INFO, "cpu_time_limit": 2.0}},
    {"meta": {**LANGUAGE_META[92], "run_cmd": "python3.12 script.py"}},
    {"limits_sent": {"cpu_time_limit": 3.0}},
    {"compiler_options": "-O2"},
])
def test_any_environment_change_is_a_different_identity(change):
    assert spec(**change).digest() != spec().digest()


def test_an_unexpected_runtime_is_a_policy_mismatch_and_unknown():
    identity = spec(meta={**LANGUAGE_META[92], "name": "Python (3.12.5)"})
    assert not identity.policy_match
    assert identity.assurance == ei.ASSURANCE_UNKNOWN


def test_an_id_override_with_no_policy_entry_is_unknown():
    identity = spec(language_id=100,
                    meta={"id": 100, "name": "Python (3.12.5)"})
    assert identity.expected_runtime == ""
    assert identity.assurance == ei.ASSURANCE_UNKNOWN


def test_rapidapi_is_never_pinned_even_with_an_image_digest():
    identity = spec(image_digest="sha256:abc")
    assert identity.assurance == ei.ASSURANCE_MONITORED


def test_a_self_hosted_image_digest_is_pinned():
    assert spec(SELF_HOSTED, image_digest="sha256:abc").assurance == \
        ei.ASSURANCE_PINNED
    assert spec(SELF_HOSTED).assurance == ei.ASSURANCE_MONITORED


def test_unobserved_is_unknown():
    assert ei.assess_assurance(execution_config.PROVIDER_JUDGE0_SELF_HOSTED,
                               "sha256:abc", observed=False,
                               policy_match=True) == ei.ASSURANCE_UNKNOWN


@pytest.mark.parametrize("sent,source", [
    ({}, ei.LIMIT_PROVIDER_DEFAULT),
    ({"cpu_time_limit": 2.5}, ei.LIMIT_EXPLICIT),
])
def test_limits_record_where_they_came_from(sent, source):
    limits = ei.effective_limits(sent, CONFIG_INFO)
    assert limits["cpu_time_limit"]["source"] == source
    assert limits["wall_time_limit"] == {"value": 10.0,
                                         "source": ei.LIMIT_PROVIDER_DEFAULT}


def test_an_unknown_limit_is_recorded_as_unknown():
    assert ei.effective_limits({}, {})["memory_limit"] == {
        "value": None, "source": ei.LIMIT_UNKNOWN}


# ═════════════════════════════════════════════════════════════
# The database
# ═════════════════════════════════════════════════════════════

def store(identity, assurance=None, provider=None):
    return RuntimeIdentity.objects.create(
        identity_digest=identity.digest(), schema_version=1,
        provider=provider or identity.provider,
        provider_host=identity.provider_host,
        provider_version=identity.provider_version,
        language_key=identity.language_key,
        language_id=identity.language_id,
        runtime_name=identity.runtime_name,
        expected_runtime=identity.expected_runtime,
        policy_match=identity.policy_match,
        compile_cmd=identity.compile_cmd, run_cmd=identity.run_cmd,
        compiler_options=identity.compiler_options, limits=identity.limits,
        config_digest=identity.config_digest,
        image_digest=identity.image_digest,
        assurance=assurance or identity.assurance)


@pytest.mark.django_db
def test_the_database_refuses_a_pinned_rapidapi_identity():
    with pytest.raises(IntegrityError), transaction.atomic():
        store(spec(image_digest="sha256:abc"), assurance="PINNED")


@pytest.mark.django_db
def test_the_database_refuses_pinned_without_an_image():
    with pytest.raises(IntegrityError), transaction.atomic():
        store(spec(SELF_HOSTED), assurance="PINNED")


@pytest.mark.django_db
def test_the_database_refuses_monitored_without_a_policy_match():
    mismatch = spec(meta={**LANGUAGE_META[92], "name": "Python (3.12.5)"})
    with pytest.raises(IntegrityError), transaction.atomic():
        store(mismatch, assurance="MONITORED")


@pytest.mark.django_db
def test_identities_and_observations_are_append_only():
    identity = store(spec())
    observation = RuntimeObservation.objects.create(
        identity=identity, source=RuntimeObservation.SOURCE_METADATA_PROBE)

    for statement, row in (
            ("UPDATE groups_runtimeidentity SET runtime_name = 'x' "
             "WHERE id = %s", identity.pk),
            ("DELETE FROM groups_runtimeidentity WHERE id = %s", identity.pk),
            ("UPDATE groups_runtimeobservation SET source = 'x' "
             "WHERE id = %s", observation.pk),
            ("DELETE FROM groups_runtimeobservation WHERE id = %s",
             observation.pk)):
        with pytest.raises(IntegrityError, match="append-only"):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(statement, [row])


@pytest.mark.django_db
def test_current_identity_is_unknown_until_observed():
    assert ei.current_identity("python") == (None, ei.ASSURANCE_UNKNOWN)


def _observe(identity_spec):
    identity = store(identity_spec)
    RuntimeObservation.objects.create(
        identity=identity, source=RuntimeObservation.SOURCE_METADATA_PROBE)
    return identity


@pytest.mark.django_db
def test_a_fresh_observation_makes_grading_monitored(monkeypatch):
    for name in execution_config.ENVIRONMENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JUDGE0_API_KEY", "k")
    identity = _observe(spec())

    assert ei.current_identity("python") == (identity,
                                             ei.ASSURANCE_MONITORED)


@pytest.mark.django_db
def test_a_stale_observation_is_unknown(monkeypatch):
    for name in execution_config.ENVIRONMENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    identity = _observe(spec())
    # Observations are append-only, so age the CLOCK rather than the row.
    later = timezone.now() + ei.MONITOR_WINDOW + timedelta(minutes=1)

    assert ei.current_identity("python", now=later) == (
        identity, ei.ASSURANCE_UNKNOWN)


@pytest.mark.django_db
def test_an_observation_of_another_provider_does_not_count(monkeypatch):
    for name in execution_config.ENVIRONMENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    _observe(spec(SELF_HOSTED))

    assert ei.current_identity("python") == (None, ei.ASSURANCE_UNKNOWN)


# ═════════════════════════════════════════════════════════════
# Harness and content
# ═════════════════════════════════════════════════════════════

def _question(**fields):
    defaults = dict(title="t", content="c", hidden_wrapper_code={},
                    boilerplate_code={}, execution_contract_version="v1",
                    hidden_test_cases=[{"stdin": "1",
                                        "expected_output": "1"}])
    defaults.update(fields)
    return Question(**defaults)


def test_the_v1_python_harness_is_the_generic_template():
    assert ei.harness_template(_question(), "python") == \
        services.GENERIC_PYTHON_WRAPPER


@pytest.mark.parametrize("language", ["c", "cpp"])
def test_a_self_contained_language_has_no_harness(language):
    assert ei.harness_template(_question(), language) == "{user_code}"


def test_a_question_wrapper_is_its_own_harness():
    wrapper = "PRELUDE\n{user_code}\nEPILOGUE"
    question = _question(hidden_wrapper_code={"python": wrapper})
    assert ei.harness_template(question, "python") == wrapper
    other = _question(hidden_wrapper_code={"python": wrapper + "!"})
    assert ei.harness_digest(question, "python") != \
        ei.harness_digest(other, "python")


def test_the_generator_digest_moves_with_a_template(monkeypatch):
    before = ei.harness_generator_digest()
    assert before == ei.harness_generator_digest()
    monkeypatch.setattr(services, "GENERIC_PYTHON_WRAPPER",
                        services.GENERIC_PYTHON_WRAPPER + "\n# changed")
    assert ei.harness_generator_digest() != before


def test_the_content_digest_ignores_status_trust_and_title():
    base = ei.question_content_digest(_question())
    assert ei.question_content_digest(_question(title="other")) == base
    assert ei.question_content_digest(
        _question(status="PUBLISHED", trust_state="ORACLE_VERIFIED")) == base
    assert ei.question_content_digest(_question(hidden_test_cases=[
        {"stdin": "2", "expected_output": "2"}])) != base


def test_a_case_record_hashes_the_output_and_never_stores_it():
    record = ei.case_record(1, "ACCEPTED", {"stdout": "SECRET-INPUT-ECHO",
                                            "status_id": 3, "token": "t"})
    assert "SECRET" not in json.dumps(record)
    assert record["stdout_sha256"] == ei.sha256_text("SECRET-INPUT-ECHO")
    assert record["token"] == "t"


# ═════════════════════════════════════════════════════════════
# Submission provenance, end to end
# ═════════════════════════════════════════════════════════════

@pytest.fixture
def learner(db):
    user = User.objects.create_user(username="prov", password="pw",
                                    email="prov@example.com")
    UserCodingProfile.objects.create(user=user)
    return user


@pytest.fixture
def graded_question(db):
    portal = CodingPortal.objects.create(name="Prov Portal")
    topic, _ = Topic.objects.get_or_create(
        name="ProvSubmitTopic", defaults={"structure_type": "flat",
                                          "portal": portal})
    return Question.objects.create(
        id=8601, title="Echo", content="Return it.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"},
                           {"stdin": "2", "expected_output": "2"}],
        hidden_wrapper_code={})


def _submit(user, question, monkeypatch, outputs=("1", "2")):
    queue = list(outputs)
    monkeypatch.setattr(coding_views, "_run_on_judge0", lambda *a, **k: {
        "status_id": 3, "status": "Accepted", "stdout": queue.pop(0),
        "time": "0.01", "memory": 900, "token": "tok"})
    client = APIClient()
    client.force_authenticate(user=user)
    return client.post(reverse("code-submit"), {
        "problem_id": question.id, "language": "python",
        "code": "class Solution:\n    def solve(self, x):\n        return x\n",
    }, format="json")


@pytest.mark.django_db
def test_a_submission_records_its_full_provenance(learner, graded_question,
                                                  monkeypatch):
    for name in execution_config.ENVIRONMENT_VARIABLES + (
            "JUDGE0_CPU_TIME_LIMIT", "JUDGE0_MEMORY_LIMIT"):
        monkeypatch.delenv(name, raising=False)
    identity = _observe(spec())

    assert _submit(learner, graded_question, monkeypatch).status_code == 200

    row = CodeSubmission.objects.get(user=learner)
    assert row.provenance_version == ei.SUBMISSION_PROVENANCE_VERSION
    assert row.runtime_identity == identity
    assert row.execution_assurance == ei.ASSURANCE_MONITORED
    assert row.execution_attributable is True
    assert row.question_content_digest == \
        ei.question_content_digest(graded_question)
    assert row.harness_digest == ei.harness_digest(graded_question, "python")
    assert row.harness_generator_digest == ei.harness_generator_digest()
    # QP-G94 GR-145: grading sends the one explicit limit policy.
    assert row.limits["cpu_time_limit"] == {"value": 5.0,
                                            "source": ei.LIMIT_EXPLICIT}
    assert [c["outcome"] for c in row.case_results] == ["ACCEPTED",
                                                       "ACCEPTED"]
    assert [c["stdout_sha256"] for c in row.case_results] == [
        ei.sha256_text("1"), ei.sha256_text("2")]
    assert all("stdout" not in c for c in row.case_results)


@pytest.mark.django_db
def test_without_an_observation_the_runtime_is_honestly_unknown(
        learner, graded_question, monkeypatch):
    assert _submit(learner, graded_question, monkeypatch).status_code == 200

    row = CodeSubmission.objects.get(user=learner)
    assert row.runtime_identity is None
    assert row.execution_assurance == ei.ASSURANCE_UNKNOWN
    assert row.provenance_version == ei.SUBMISSION_PROVENANCE_VERSION


@pytest.mark.django_db
def test_a_legacy_submission_has_no_fabricated_lineage(learner,
                                                       graded_question):
    row = CodeSubmission.objects.create(
        user=learner, question=graded_question, language="python",
        code="x", status="accepted")
    for name in ("provenance_version", "runtime_identity",
                 "execution_assurance", "execution_attributable",
                 "question_content_digest", "harness_digest",
                 "harness_generator_digest", "limits", "case_results"):
        assert getattr(row, name) is None, name


@pytest.mark.django_db
def test_a_provenance_failure_does_not_fail_the_submission(
        learner, graded_question, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("provenance defect")

    monkeypatch.setattr(ei, "harness_generator_digest", broken)

    assert _submit(learner, graded_question, monkeypatch).status_code == 200
    assert CodeSubmission.objects.get(
        user=learner).harness_generator_digest is None


@pytest.mark.django_db
def test_limits_invalid_after_the_post_do_not_fail_the_submission(
        learner, graded_question, monkeypatch):
    """QP-G94 review G-11: provenance reads the limits AFTER the paid
    submissions were sent. If they became invalid in between, the learner's
    submission is still recorded (limits not known), never an HTTP 500."""
    from groups import execution_contract, services

    for name in execution_config.ENVIRONMENT_VARIABLES + (
            "JUDGE0_CPU_TIME_LIMIT", "JUDGE0_MEMORY_LIMIT"):
        monkeypatch.delenv(name, raising=False)
    graded = {"done": False}
    real_stats = services.first_case_stats
    real_limits = execution_contract.judge0_resource_limits

    def stats(results):
        graded["done"] = True            # every POST has been made
        return real_stats(results)

    def limits():
        if graded["done"]:
            raise execution_config.ExecutionConfigError(
                "JUDGE0_CPU_TIME_LIMIT became invalid")
        return real_limits()

    monkeypatch.setattr(services, "first_case_stats", stats)
    monkeypatch.setattr(execution_contract, "judge0_resource_limits", limits)

    assert _submit(learner, graded_question, monkeypatch).status_code == 200
    row = CodeSubmission.objects.get(user=learner)
    assert graded["done"]
    assert (row.limits or {}).get("cpu_time_limit", {}).get("source") != \
        ei.LIMIT_EXPLICIT


# ═════════════════════════════════════════════════════════════
# Oracle evidence carries its identity, immutably
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_an_oracle_execution_identity_cannot_be_rewritten(graded_question):
    from groups import provenance

    operator = User.objects.create_user(username="op", password="pw",
                                        email="op@example.com", is_staff=True)
    reference = ReferenceSolution.objects.create(
        question=graded_question, language="python",
        source_code="class Solution:\n    def solve(self, x):\n"
                    "        return x\n")
    reference.submit_for_review()
    reference.approve(by=operator)
    identity = store(spec())
    execution = provenance.record_execution(
        question=graded_question, reference=reference, stdin="1",
        produced_output="1", status=OracleExecution.STATUS_SUCCESS,
        execution_contract_version="v1", runtime_identity=identity)

    assert execution.runtime_identity == identity
    with pytest.raises(IntegrityError, match="append-only"):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("UPDATE groups_oracleexecution SET "
                           "runtime_identity_id = NULL WHERE id = %s",
                           [execution.pk])


# ═════════════════════════════════════════════════════════════
# The probe command: metadata only, never a submission
# ═════════════════════════════════════════════════════════════

class FakeResponse:
    def __init__(self, data, status=200):
        self._data = data
        self.status_code = status
        self.text = json.dumps(data)

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(response=self)

    def json(self):
        return self._data


def fake_metadata(runtime_overrides=None, wait=False):
    overrides = runtime_overrides or {}

    def get(url, headers=None, timeout=None):
        if url.endswith("/about"):
            return FakeResponse(ABOUT)
        if url.endswith("/config_info"):
            return FakeResponse({**CONFIG_INFO, "enable_wait_result": wait})
        language_id = int(url.rsplit("/", 1)[1])
        meta = dict(LANGUAGE_META[language_id])
        meta.update(overrides.get(language_id, {}))
        return FakeResponse(meta)
    return get


@pytest.fixture
def no_submissions(monkeypatch):
    import requests

    def refuse(*args, **kwargs):
        raise AssertionError("the identity probe must never submit")

    monkeypatch.setattr(requests, "post", refuse)
    for name in execution_config.ENVIRONMENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JUDGE0_API_KEY", "k")


@pytest.mark.django_db
def test_the_probe_prints_and_writes_nothing_by_default(no_submissions,
                                                        monkeypatch, capsys):
    import requests

    monkeypatch.setattr(requests, "get", fake_metadata())
    call_command("runtime_identity")

    out = capsys.readouterr().out
    assert "Python (3.11.2)" in out and "MONITORED" in out
    assert not RuntimeIdentity.objects.exists()
    assert not RuntimeObservation.objects.exists()


@pytest.mark.django_db
def test_the_probe_records_once_and_observes_every_time(no_submissions,
                                                        monkeypatch):
    import requests

    monkeypatch.setattr(requests, "get", fake_metadata())
    call_command("runtime_identity", "--record")
    call_command("runtime_identity", "--record")

    assert RuntimeIdentity.objects.count() == 5
    assert RuntimeObservation.objects.count() == 10
    assert set(RuntimeIdentity.objects.values_list("assurance", flat=True)) \
        == {RuntimeIdentity.ASSURANCE_MONITORED}


@pytest.mark.django_db
def test_the_probe_check_fails_on_a_silent_runtime_change(no_submissions,
                                                          monkeypatch):
    import requests

    monkeypatch.setattr(requests, "get", fake_metadata(
        {62: {"name": "Java (JDK 17.0.6)"}}, wait=True))
    with pytest.raises(CommandError, match="policy problem"):
        call_command("runtime_identity", "--check")


@pytest.mark.django_db
def test_the_probe_check_reports_the_wait_mode_mismatch(no_submissions,
                                                        monkeypatch, capsys):
    import requests

    # WAIT is opt-in since QP-G89 (the default is POLL, which is what the
    # grading runner always does): the mismatch exists only when an operator
    # configures WAIT, so configure it.
    monkeypatch.setenv("JUDGE0_RESULT_MODE", "wait")
    monkeypatch.setattr(requests, "get", fake_metadata(wait=False))
    with pytest.raises(CommandError):
        call_command("runtime_identity", "--check")
    assert "enable_wait_result=false" in capsys.readouterr().out


@pytest.mark.django_db
def test_the_default_poll_mode_reports_no_wait_mismatch(no_submissions,
                                                        monkeypatch, capsys):
    """QP-G89: under the default (POLL) a provider with waiting disabled is
    exactly what grading expects, so it is not reported as a problem."""
    import requests

    monkeypatch.delenv("JUDGE0_RESULT_MODE", raising=False)
    monkeypatch.setattr(requests, "get", fake_metadata(wait=False))
    try:
        call_command("runtime_identity", "--check")
    except CommandError:
        pass        # other checks may still fail; this one must not appear
    assert "enable_wait_result=false while" not in capsys.readouterr().out


@pytest.mark.django_db
def test_the_partitioned_submission_table_carries_no_check_constraint():
    """
    `ensure_submission_partitions` builds each month's partition with
    `CREATE TABLE ... (LIKE groups_codesubmission INCLUDING DEFAULTS)`, which
    copies no CHECK constraint, and ATTACH refuses a child missing one. Phase
    1 first declared `provenance_version` as a PositiveSmallIntegerField —
    whose CHECK broke partition maintenance (caught by test_partitions). Any
    new CHECK here must come with a partition-command change.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'groups_codesubmission'::regclass "
            "AND contype = 'c'")
        assert cursor.fetchall() == []
