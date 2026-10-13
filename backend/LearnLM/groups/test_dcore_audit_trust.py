"""
D-core pre-PR audit: derived trust reads the RIGHT evidence.

Each test builds real rows — a canonical version with its spec, a runtime
identity, certification evidence — and then changes exactly one thing the
audit found derive() blind to:

  F7  the runtime: only the deployment that GRADES the language counts
  F8  currency: "current" is the served version, not the newest row
  F9  the generator: certification is keyed to today's generator
  --  an invalid recorded spec is refused, never read as "legacy"
"""

import hashlib
import json
import uuid

import pytest

from common import execution_config, languages
from groups import execution_identity as ei
from groups import question_versions as qv
from groups import trust_derivation as td
from groups.canonical import bindings
from groups.canonical import spec as cs
from groups.models import (
    Artifact, CertificationEvidence, CodingPortal, Question, QuestionVersion,
    QuestionVersionArtifact, RuntimeIdentity, RuntimeObservation, Topic,
)

SPEC = {
    "spec_version": 1,
    "kind": {"kind": "function", "signature": {
        "name": "addTwo",
        "params": [{"name": "a", "type": "int32"},
                   {"name": "b", "type": "int32"}],
        "returns": "int32"}},
    "comparator": {"kind": "exact"},
    "output_order": "ordered",
    "constraints": [],
    "limits": {"cpu_ms": 2000, "wall_ms": 5000, "memory_kb": 128000},
    "statement": {"narrative": "Add two numbers."},
    "cases": [{"id": "h1", "input": {"args": [1, 2]}, "expected": 3}],
}


def make_question(**fields):
    portal = CodingPortal.objects.create(name=f"T {uuid.uuid4().hex[:6]}")
    topic, _ = Topic.objects.get_or_create(
        name="TrustAuditTopic", defaults={"structure_type": "flat",
                                          "portal": portal})
    defaults = dict(title="Add", content="Add two numbers.", topic=topic,
                    base_difficulty=1200.0,
                    hidden_test_cases=[{"stdin": "1\n2",
                                        "expected_output": "3"}],
                    boilerplate_code={"python": "class Solution:\n    def "
                                      "addTwo(self, a: int, b: int) -> int:"
                                      "\n        pass\n"},
                    hidden_wrapper_code={})
    defaults.update(fields)
    return Question.objects.create(**defaults)


def canonical_version(question, spec):
    v1, _ = qv.snapshot_legacy(question, label="t")
    content = json.dumps(spec, sort_keys=True)
    digest = hashlib.sha256(content.encode()).hexdigest()
    Artifact.objects.get_or_create(digest=digest, defaults=dict(
        kind=Artifact.KIND_PROBLEM_SPEC, media_type="application/json",
        content=content, size_bytes=len(content.encode())))
    manifest = {"schema": 1, "origin": QuestionVersion.ORIGIN_PIPELINE,
                "artifacts": [{"role": qv.SPEC_ROLE, "language": "",
                               "digest": digest}]}
    v2 = QuestionVersion.objects.create(
        question=question, number=2, parent=v1,
        digest=qv.manifest_digest(manifest), manifest=manifest,
        origin=QuestionVersion.ORIGIN_PIPELINE)
    QuestionVersionArtifact.objects.create(version=v2, role=qv.SPEC_ROLE,
                                           artifact_id=digest)
    return v2


def runtime(host=None):
    """A stored, observed identity for Python on the configured provider."""
    config = execution_config.judge0_config()
    if host is not None:
        config = execution_config.judge0_config(
            {"JUDGE0_URL": f"https://{host}", "JUDGE0_API_HOST": host})
    spec = ei.build_identity(
        config, "python", 92, about={"version": "1.14.0"},
        config_info={"cpu_time_limit": 5.0},
        language_meta={"name": languages.expected_runtime("python", 92),
                       "compile_cmd": "", "run_cmd": "python3 script.py"})
    identity = RuntimeIdentity.objects.create(
        identity_digest=spec.digest(), schema_version=1,
        provider=spec.provider, provider_host=spec.provider_host,
        provider_version=spec.provider_version,
        language_key=spec.language_key, language_id=spec.language_id,
        runtime_name=spec.runtime_name,
        expected_runtime=spec.expected_runtime,
        policy_match=spec.policy_match, compile_cmd=spec.compile_cmd,
        run_cmd=spec.run_cmd, compiler_options=spec.compiler_options,
        limits=spec.limits, config_digest=spec.config_digest,
        image_digest=spec.image_digest, assurance=spec.assurance)
    RuntimeObservation.objects.create(
        identity=identity, source=RuntimeObservation.SOURCE_METADATA_PROBE)
    return identity


def certify(version, identity):
    kind = cs.parse_spec(SPEC).kind
    _starter, harness = bindings.generate(kind, "python")
    common = dict(version=version, language="python",
                  runtime_identity=identity,
                  harness_digest=hashlib.sha256(harness.encode()).hexdigest(),
                  generator_digest=bindings.generator_digest(),
                  outcome=CertificationEvidence.OUTCOME_PASS)
    for probe, case in ((CertificationEvidence.PROBE_ROUND_TRIP, "h1"),
                        (CertificationEvidence.PROBE_NEGATIVE, ""),
                        (CertificationEvidence.PROBE_STARTER_COMPILE, "")):
        CertificationEvidence.objects.create(probe=probe, case_id=case,
                                             **common)


@pytest.fixture
def certified(db):
    question = make_question()
    version = canonical_version(question, SPEC)
    certify(version, runtime())
    return version


@pytest.mark.django_db
def test_a_fully_probed_binding_on_the_grading_runtime_is_certified(
        certified):
    derived = td.derive(certified, "python")
    assert derived["language_certification"].state == td.CERTIFIED, \
        derived["language_certification"].reasons
    assert derived["language_certification"].since is not None


@pytest.mark.django_db
def test_a_generator_change_stales_certification(certified, monkeypatch):
    # F9: no new version is created by a generator change; certification
    # must still notice it.
    monkeypatch.setattr(bindings, "generator_digest", lambda: "0" * 64)
    assert td.derive(certified, "python")[
        "language_certification"].state == td.NOT_CERTIFIED


@pytest.mark.django_db
def test_an_observation_of_another_deployment_vouches_for_nothing(db):
    # F7: the only observation is of a DIFFERENT host than the one grading.
    question = make_question()
    version = canonical_version(question, SPEC)
    certify(version, runtime(host="judge0.self-hosted.example"))

    derived = td.derive(version, "python")

    assert derived["execution_assurance"].state == ei.ASSURANCE_UNKNOWN
    assert derived["language_certification"].state == td.NOT_CERTIFIED
    assert any("runtime identity" in r
               for r in derived["language_certification"].reasons)


@pytest.mark.django_db
def test_current_means_served_not_newest(db):
    # F8: a question edited after its last snapshot has NO current version.
    question = make_question()
    v1, _ = qv.snapshot_legacy(question, label="t")
    before = td.derive(v1, "python")["adaptive_eligibility"].reasons
    assert not any("current version" in r for r in before)

    Question.objects.filter(pk=question.pk).update(content="Edited.")
    after = td.derive(v1, "python")["adaptive_eligibility"].reasons
    assert any("current version" in r for r in after)


@pytest.mark.django_db
def test_an_invalid_recorded_spec_is_refused_not_read_as_legacy(db):
    broken = dict(SPEC, limits={})
    version = canonical_version(make_question(), broken)

    derived = td.derive(version, "python")

    assert derived["canonical_correctness"].state == td.UNVERIFIED
    assert any("invalid" in r for r in
               derived["canonical_correctness"].reasons)
    assert derived["adaptive_eligibility"].state == td.NOT_ELIGIBLE


@pytest.mark.django_db
def test_nothing_is_eligible_under_the_uncalibrated_policy(certified):
    assert td.derive(certified, "python")[
        "adaptive_eligibility"].state == td.NOT_ELIGIBLE


# ═════════════════════════════════════════════════════════════
# Compound failures (Part 17)
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_runtime_drift_on_a_certified_language_decertifies_it(certified):
    assert td.derive(certified, "python")[
        "language_certification"].state == td.CERTIFIED
    # The provider silently moves Python to another runtime: a NEW identity
    # is observed. The probes were recorded on the old one.
    config = execution_config.judge0_config()
    drifted = ei.build_identity(
        config, "python", 92, about={"version": "1.14.0"},
        config_info={"cpu_time_limit": 5.0},
        language_meta={"name": "Python (3.12.5)", "compile_cmd": "",
                       "run_cmd": "python3 script.py"})
    identity = RuntimeIdentity.objects.create(
        identity_digest=drifted.digest(), schema_version=1,
        provider=drifted.provider, provider_host=drifted.provider_host,
        language_key="python", language_id=92,
        runtime_name=drifted.runtime_name,
        expected_runtime=drifted.expected_runtime,
        policy_match=drifted.policy_match, limits=drifted.limits,
        assurance=drifted.assurance)
    RuntimeObservation.objects.create(
        identity=identity, source=RuntimeObservation.SOURCE_METADATA_PROBE)

    derived = td.derive(certified, "python")
    assert derived["language_certification"].state == td.NOT_CERTIFIED
    assert derived["execution_assurance"].state == ei.ASSURANCE_UNKNOWN


@pytest.mark.django_db
def test_a_rollback_does_not_inherit_the_old_versions_evidence(db):
    from django.utils import timezone

    from groups.models import OracleExecution, ReferenceSolution

    question = make_question()
    v1, _ = qv.snapshot_legacy(question, label="t")
    reference = ReferenceSolution.objects.create(
        question=question, language="python", source_code="x = 1\n")
    OracleExecution.objects.create(
        question=question, reference=reference,
        reference_source_hash="a" * 64, language="python",
        case_digest="c", input_digest="i", produced_output="3",
        output_digest=hashlib.sha256(b"3").hexdigest(),
        execution_contract_version="v1",
        status=OracleExecution.STATUS_SUCCESS, executed_at=timezone.now(),
        question_version=v1, source_class="H")
    original = question.content
    Question.objects.filter(pk=question.pk).update(content="changed")
    question.refresh_from_db()
    qv.snapshot_legacy(question, label="t")
    Question.objects.filter(pk=question.pk).update(content=original)
    question.refresh_from_db()
    v3, created = qv.snapshot_legacy(question, label="t")

    assert created and v3.digest == v1.digest       # same content ...
    assert not OracleExecution.objects.filter(question_version=v3).exists()
    # ... and it is v3, not v1, that is served now: v1's evidence vouches
    # for nothing current.
    assert qv.version_for_graded_content(question) == v3
