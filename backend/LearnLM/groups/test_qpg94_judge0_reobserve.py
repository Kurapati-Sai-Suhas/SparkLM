"""
QP-G94 (GR-147, review E-04): before a Judge0-backed canonical Oracle or
quality-gate run, the live runtime is RE-OBSERVED (`/about`,
`/config_info`, `/languages/{id}` through the provider, mocked here) and
compared with the configured policy AND the certified identity. Drift,
missing metadata, an outage or an unexpected identity refuse BEFORE any
submission, write no evidence and open no ledger run; a clean
re-observation is recorded on the ledger run as the observation used.

The fake Judge0 (`FakeJudge0`) stands in for the provider; `requests` is a
tripwire. No network.
"""

from io import StringIO

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError

from groups import judge0_ledger as jl
from groups import trust_derivation as td
from groups.models import OracleExecution, QualityRun
from groups import test_qpg91_judge0_certify as _c
from groups import test_qpg91_canonical_chain as _chain
from groups.test_qpg91_judge0_certify import N, PLANNED, certify_judge0
from groups.test_qpg91_judge0_fake import Resp

people = _c.people
question = _c.question
judge0_env = _c.judge0_env
local = _c.local
fake = _c.fake
no_network = _c.no_network
ready = _c.ready


@pytest.fixture(autouse=True)
def default_limits(monkeypatch):
    for name in ("JUDGE0_CPU_TIME_LIMIT", "JUDGE0_MEMORY_LIMIT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def certified(ready, people, fake):
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    runtime, _ = td.configured_runtime("python")
    assert td.certification_state(ready, "python", runtime).state == \
        td.CERTIFIED
    return runtime


def oracle(version, people):
    out = StringIO()
    call_command("oracle_execute", "--version", str(version.pk), "--runner",
                 "judge0", "--execute", "--operator",
                 people["author"].username, "--max-submissions", str(2 * N),
                 stdout=out)
    return out.getvalue()


def gate(version, people, tmp_path, question):
    out = StringIO()
    call_command("quality_gate", "--version", str(version.pk), "--spec",
                 str(_chain.mutant_file(tmp_path, question, "python")),
                 "--operator", people["author"].username, "--runner",
                 "judge0", "--record", "--confirm", "--max-submissions",
                 str(_chain.GATE_BUDGET), stdout=out)
    return out.getvalue()


def nothing_happened(fake, posts):
    assert fake.posts == posts
    assert not OracleExecution.objects.exists()
    assert not QualityRun.objects.exists()
    assert not jl.Judge0LedgerRun.objects.exclude(purpose="CERTIFY").exists()


# ═════════════════════════════════════════════════════════════
# A clean re-observation is used and recorded
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_oracle_reobserves_and_records_the_observation_used(
        ready, people, fake, certified):
    metadata = fake.count("GET", "metadata")
    output = oracle(ready, people)
    assert fake.count("GET", "metadata") - metadata == 3
    assert "re-observed" in output
    run = jl.Judge0LedgerRun.objects.get(purpose="ORACLE")
    assert run.observed_identity_digest == certified.identity_digest
    assert run.runtime_identity_id == certified.pk
    assert run.observation["runtime_name"] == "Python (3.11.2)"
    assert run.observation["identity_digest"] == certified.identity_digest
    assert OracleExecution.objects.filter(
        question_version=ready, runtime_identity=certified,
        status="SUCCESS").count() == 2 * N


@pytest.mark.django_db
def test_the_gate_reobserves_and_records_the_observation_used(
        question, people, tmp_path, fake):
    version = _chain._certified_on_fake(question, people, tmp_path)
    runtime, _ = td.configured_runtime("python")
    metadata = fake.count("GET", "metadata")
    gate(version, people, tmp_path, question)
    assert fake.count("GET", "metadata") - metadata == 3
    run = jl.Judge0LedgerRun.objects.get(purpose="QUALITY_GATE")
    assert run.observed_identity_digest == runtime.identity_digest
    assert QualityRun.objects.get(question_version=version).verdict == "PASS"


# ═════════════════════════════════════════════════════════════
# Refused before any submission
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_runtime_drift_refuses_the_oracle(ready, people, fake, certified):
    fake.runtimes[92] = "Python (3.11.3)"       # the provider upgraded
    posts = fake.posts
    with pytest.raises(CommandError) as caught:
        oracle(ready, people)
    message = str(caught.value)
    assert "nothing sent" in message
    assert "3.11.3" in message and "drift" in message
    nothing_happened(fake, posts)


@pytest.mark.django_db
def test_a_changed_provider_configuration_is_drift(ready, people, fake,
                                                   certified):
    fake.config_info["max_queue_size"] = 1000   # anything in /config_info
    posts = fake.posts
    with pytest.raises(CommandError, match=r"drift.*config_digest"):
        oracle(ready, people)
    nothing_happened(fake, posts)


@pytest.mark.django_db
def test_a_changed_provider_version_is_drift(ready, people, fake, certified):
    real_get = fake.get

    def get(url, headers=None, timeout=None):
        response = real_get(url, headers=headers, timeout=timeout)
        if url.endswith("/about"):
            return Resp({"version": "1.15.0"})
        return response

    fake.get = get
    posts = fake.posts
    with pytest.raises(CommandError, match=r"drift.*provider_version"):
        oracle(ready, people)
    nothing_happened(fake, posts)


@pytest.mark.django_db
def test_missing_language_metadata_refuses(ready, people, fake, certified):
    del fake.runtimes[92]                       # /languages/92 -> 404
    posts = fake.posts
    with pytest.raises(CommandError, match="metadata unavailable"):
        oracle(ready, people)
    nothing_happened(fake, posts)


@pytest.mark.django_db
def test_a_language_without_a_runtime_name_refuses(ready, people, fake,
                                                   certified):
    real_get = fake.get

    def get(url, headers=None, timeout=None):
        if url.endswith("/languages/92"):
            real_get(url, headers=headers, timeout=timeout)
            return Resp({"id": 92})              # no name, no commands
        return real_get(url, headers=headers, timeout=timeout)

    fake.get = get
    posts = fake.posts
    with pytest.raises(CommandError, match="runtime mismatch"):
        oracle(ready, people)
    nothing_happened(fake, posts)


@pytest.mark.parametrize("failure", [
    requests.ConnectionError("connection refused"),
    requests.ReadTimeout("read timed out"),
    Resp(None, 503, "upstream down"),
    Resp(None, 429, '{"message":"Too many requests"}'),
])
@pytest.mark.django_db
def test_a_provider_outage_is_unavailable_never_evidence(
        ready, people, fake, certified, failure):
    real_get = fake.get

    def get(url, headers=None, timeout=None):
        if "/submissions/" not in url:
            fake._record("GET", url, headers, timeout, "metadata")
            if isinstance(failure, BaseException):
                raise failure
            return failure
        return real_get(url, headers=headers, timeout=timeout)

    fake.get = get
    posts = fake.posts
    with pytest.raises(CommandError, match="metadata unavailable"):
        oracle(ready, people)
    nothing_happened(fake, posts)


@pytest.mark.django_db
def test_an_unexpected_identity_for_the_configured_id_refuses(
        ready, people, fake, certified):
    """The configured id now names another language entirely."""
    fake.runtimes[92] = "Java (OpenJDK 13.0.1)"
    posts = fake.posts
    with pytest.raises(CommandError) as caught:
        oracle(ready, people)
    assert "runtime mismatch" in str(caught.value)
    nothing_happened(fake, posts)


@pytest.mark.django_db
def test_changed_limits_since_certification_refuse(ready, people, fake,
                                                   certified, monkeypatch):
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "4")
    posts = fake.posts
    with pytest.raises(CommandError, match="limit"):
        oracle(ready, people)
    nothing_happened(fake, posts)


@pytest.mark.django_db
def test_drift_refuses_the_gate(question, people, tmp_path, fake):
    version = _chain._certified_on_fake(question, people, tmp_path)
    fake.runtimes[92] = "Python (3.12.0)"
    posts = fake.posts
    with pytest.raises(CommandError, match="drift"):
        gate(version, people, tmp_path, question)
    assert fake.posts == posts
    assert not QualityRun.objects.exists()
    assert not jl.Judge0LedgerRun.objects.filter(
        purpose="QUALITY_GATE").exists()


@pytest.mark.django_db
def test_an_outage_refuses_the_gate(question, people, tmp_path, fake):
    version = _chain._certified_on_fake(question, people, tmp_path)
    del fake.runtimes[92]
    posts = fake.posts
    with pytest.raises(CommandError, match="metadata unavailable"):
        gate(version, people, tmp_path, question)
    assert fake.posts == posts
    assert not QualityRun.objects.exists()
