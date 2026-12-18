"""
QP-G94 (GR-145): ONE runtime configuration of the execution limits.

Grading, the Oracle, the quality gate and certification all send
`common.execution_config.judge0_limits()` (5.0 s / 256000 KB unless
JUDGE0_CPU_TIME_LIMIT / JUDGE0_MEMORY_LIMIT override them). A misconfigured
value fails closed before any request; the runtime identity records the
effective limits; and a routine `runtime_identity --record` never silently
moves the configured runtime away from a certified identity.

Every provider is mocked (`requests` is a tripwire; the fake Judge0 is
`groups.test_qpg91_judge0_fake.FakeJudge0`). No network.
"""

from io import StringIO

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError

from common import execution_config as ec
from groups import execution_contract
from groups import judge0_certification as j0
from groups import trust_derivation as td
from groups.models import (
    CertificationEvidence, LanguageCertification, RuntimeIdentity,
    RuntimeObservation,
)
from groups import test_qpg91_judge0_certify as _c
from groups.test_qpg91_judge0_certify import PLANNED, certify_judge0

people = _c.people
question = _c.question
judge0_env = _c.judge0_env
local = _c.local
fake = _c.fake
no_network = _c.no_network
ready = _c.ready

LIMIT_VARS = ("JUDGE0_CPU_TIME_LIMIT", "JUDGE0_MEMORY_LIMIT")


@pytest.fixture(autouse=True)
def default_limits(monkeypatch):
    for name in LIMIT_VARS:
        monkeypatch.delenv(name, raising=False)


def _grading_payload(monkeypatch):
    from groups import test_execution_contract as tec

    return tec._capture_judge0_payload(monkeypatch)


# ═════════════════════════════════════════════════════════════
# One source, one default
# ═════════════════════════════════════════════════════════════

def test_unset_limits_take_the_certified_defaults():
    assert ec.judge0_limits() == {"cpu_time_limit": 5.0,
                                  "memory_limit": 256000}
    assert execution_contract.judge0_resource_limits() == ec.judge0_limits()
    assert j0.CERTIFICATION_LIMITS == ec.judge0_limits()


def test_grading_and_certification_send_the_same_limits(monkeypatch):
    payload = _grading_payload(monkeypatch)
    assert {k: payload[k] for k in ("cpu_time_limit", "memory_limit")} == \
        {"cpu_time_limit": 5.0, "memory_limit": 256000}
    runner = j0.Judge0CertificationRunner(
        "python", max_submissions=1,
        config=ec.judge0_config({"JUDGE0_API_HOST": _c.CE_HOST,
                                 "JUDGE0_API_KEY": _c.KEY}))
    assert runner.limits == {"cpu_time_limit": 5.0, "memory_limit": 256000}


def test_an_override_reaches_grading_and_certification_alike(monkeypatch):
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "4")
    monkeypatch.setenv("JUDGE0_MEMORY_LIMIT", "128000")
    payload = _grading_payload(monkeypatch)
    runner = j0.Judge0CertificationRunner(
        "python", max_submissions=1,
        config=ec.judge0_config({"JUDGE0_API_HOST": _c.CE_HOST,
                                 "JUDGE0_API_KEY": _c.KEY}))
    assert runner.limits == {"cpu_time_limit": 4.0, "memory_limit": 128000}
    assert {k: payload[k] for k in runner.limits} == runner.limits


def test_a_partial_override_keeps_the_other_default(monkeypatch):
    monkeypatch.setenv("JUDGE0_MEMORY_LIMIT", "131072")
    assert ec.judge0_limits() == {"cpu_time_limit": 5.0,
                                  "memory_limit": 131072}


@pytest.mark.parametrize("name,value", [
    ("JUDGE0_CPU_TIME_LIMIT", "abc"), ("JUDGE0_CPU_TIME_LIMIT", "nan"),
    ("JUDGE0_CPU_TIME_LIMIT", "inf"), ("JUDGE0_CPU_TIME_LIMIT", "0"),
    ("JUDGE0_CPU_TIME_LIMIT", "-1"), ("JUDGE0_CPU_TIME_LIMIT", "15.5"),
    ("JUDGE0_MEMORY_LIMIT", "1.5"), ("JUDGE0_MEMORY_LIMIT", "1e5"),
    ("JUDGE0_MEMORY_LIMIT", "+256000"), ("JUDGE0_MEMORY_LIMIT", "-5"),
    ("JUDGE0_MEMORY_LIMIT", "1024"), ("JUDGE0_MEMORY_LIMIT", "999999"),
    ("JUDGE0_MEMORY_LIMIT", "２５６０００"),
])
def test_an_invalid_value_fails_closed_naming_the_fix(monkeypatch, name,
                                                     value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ec.ExecutionConfigError) as caught:
        ec.judge0_limits()
    message = str(caught.value)
    assert name in message and "unset it to use the default" in message
    # Grading refuses BEFORE building a request, never with a default.
    posted = []
    from groups import coding_views
    monkeypatch.setattr(coding_views.requests, "post",
                        lambda *a, **k: posted.append(1))
    with pytest.raises(ValueError):
        coding_views._run_on_judge0("print(1)", "python", "1")
    assert posted == []
    with pytest.raises(j0.Judge0RunRefused, match=name):
        j0.Judge0CertificationRunner(
            "python", max_submissions=1,
            config=ec.judge0_config({"JUDGE0_API_HOST": _c.CE_HOST,
                                     "JUDGE0_API_KEY": _c.KEY}))


def test_the_limit_variables_are_read_only_in_execution_config():
    assert set(LIMIT_VARS) <= set(ec.ENVIRONMENT_VARIABLES)


# ═════════════════════════════════════════════════════════════
# Commands
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_certify_refuses_a_misconfigured_limit_before_any_request(
        ready, people, fake, monkeypatch):
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "99")
    with pytest.raises(CommandError, match="JUDGE0_CPU_TIME_LIMIT"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    assert fake.calls == []
    assert not LanguageCertification.objects.exists()


@pytest.mark.django_db
def test_the_identity_records_the_effective_limits_as_explicit(
        ready, people, fake):
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    identity = LanguageCertification.objects.get().runtime_identity
    assert identity.limits["cpu_time_limit"] == {"value": 5.0,
                                                 "source": "EXPLICIT"}
    assert identity.limits["memory_limit"] == {"value": 256000,
                                               "source": "EXPLICIT"}


def _runtime_identity(fake, monkeypatch, *args):
    monkeypatch.setattr(requests, "get", fake.get)
    out = StringIO()
    call_command("runtime_identity", *args, stdout=out)
    return out.getvalue()


def _counts():
    return (RuntimeIdentity.objects.count(),
            RuntimeObservation.objects.count(),
            CertificationEvidence.objects.count())


@pytest.mark.django_db
def test_a_routine_probe_keeps_the_certified_identity(ready, people, fake,
                                                     monkeypatch):
    """E-10: with one limits policy a routine `runtime_identity --record`
    records the SAME content-addressed identity certification is bound to,
    so the configured runtime stays the certified one."""
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    certified = LanguageCertification.objects.get().runtime_identity
    _runtime_identity(fake, monkeypatch, "--record")
    configured, _assurance = td.configured_runtime("python")
    assert configured.pk == certified.pk
    assert td.certification_state(ready, "python", configured).state == \
        td.CERTIFIED
    assert fake.posts == PLANNED            # the probe never submits


@pytest.mark.django_db
def test_a_changed_setting_never_silently_moves_the_certified_runtime(
        ready, people, fake, monkeypatch):
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    certified = LanguageCertification.objects.get().runtime_identity
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "4")
    before = _counts()
    with pytest.raises(CommandError, match="accept-identity-change"):
        _runtime_identity(fake, monkeypatch, "--record")
    assert _counts() == before
    assert td.configured_runtime("python")[0].pk == certified.pk

    # Deliberately: recorded, and the certification no longer applies on
    # the configured runtime (re-certification needed).
    output = _runtime_identity(fake, monkeypatch, "--record",
                               "--accept-identity-change")
    assert "cpu_time_limit" in output or "limits" in output
    configured = td.configured_runtime("python")[0]
    assert configured.pk != certified.pk
    assert configured.limits["cpu_time_limit"]["value"] == 4.0
    assert td.certification_state(ready, "python", configured).state != \
        td.CERTIFIED


@pytest.mark.django_db
def test_runtime_identity_refuses_a_misconfigured_limit_before_any_request(
        fake, monkeypatch):
    monkeypatch.setenv("JUDGE0_MEMORY_LIMIT", "lots")
    with pytest.raises(CommandError, match="JUDGE0_MEMORY_LIMIT"):
        _runtime_identity(fake, monkeypatch, "--record")
    assert fake.calls == []
    assert RuntimeIdentity.objects.count() == 0


@pytest.mark.django_db
def test_limits_the_provider_would_reject_are_never_recorded(fake,
                                                            monkeypatch):
    fake.config_info["max_cpu_time_limit"] = 3.0      # below the 5.0 sent
    with pytest.raises(CommandError, match="exceeds the provider"):
        _runtime_identity(fake, monkeypatch, "--record")
    assert RuntimeIdentity.objects.count() == 0


@pytest.mark.django_db
def test_certification_after_a_changed_limit_is_a_new_identity(
        ready, people, fake, monkeypatch):
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record")
    first = LanguageCertification.objects.get().runtime_identity
    monkeypatch.setenv("JUDGE0_MEMORY_LIMIT", "128000")
    # Review G-07: moving a CERTIFIED configured runtime is deliberate.
    with pytest.raises(CommandError, match="accept-identity-change"):
        certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                       "--record")
    certify_judge0(ready, people, "--max-submissions", str(PLANNED),
                   "--record", "--accept-identity-change")
    second = LanguageCertification.objects.latest("pk").runtime_identity
    assert second.pk != first.pk
    assert second.limits["memory_limit"]["value"] == 128000
    assert {p["memory_limit"] for p in fake.payloads[PLANNED:]} == {128000}
