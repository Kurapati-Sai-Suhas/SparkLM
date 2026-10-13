"""
D-core pre-PR audit, Part 16: "A learner submitted a Java solution to
question X and was marked Wrong Answer — reconstruct it six months later."

Drives the real Submit view (provider mocked: no Judge0 submission) and
checks that every field the reconstruction needs is on the stored row.
"""

import uuid

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from common import execution_config, languages
from groups import execution_identity as ei
from groups import question_versions as qv
from groups.models import (
    CodeSubmission, CodingPortal, Question, RuntimeIdentity,
    RuntimeObservation, Topic, UserCodingProfile,
)

JAVA = ("class Solution {\n    public int addTwo(int a, int b) {\n"
        "        return 0;\n    }\n}\n")
PYTHON = ("class Solution:\n    def addTwo(self, a: int, b: int) -> int:\n"
          "        pass\n")


@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name=f"O {uuid.uuid4().hex[:6]}")
    topic, _ = Topic.objects.get_or_create(
        name="ObsTopic", defaults={"structure_type": "flat", "portal": portal})
    return Question.objects.create(
        title="Add", content="Add two numbers.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1\n2", "expected_output": "3"},
                           {"stdin": "2\n2", "expected_output": "4"}],
        boilerplate_code={"python": PYTHON, "java": JAVA},
        hidden_wrapper_code={})


@pytest.fixture
def java_runtime(db):
    config = execution_config.judge0_config()
    spec = ei.build_identity(
        config, "java", 62, about={"version": "1.14.0"},
        config_info={"cpu_time_limit": 5.0, "memory_limit": 256000},
        language_meta={"name": languages.expected_runtime("java", 62),
                       "compile_cmd": "javac Main.java",
                       "run_cmd": "java Main"})
    identity = RuntimeIdentity.objects.create(
        identity_digest=spec.digest(), schema_version=1,
        provider=spec.provider, provider_host=spec.provider_host,
        provider_version=spec.provider_version, language_key="java",
        language_id=62, runtime_name=spec.runtime_name,
        expected_runtime=spec.expected_runtime,
        policy_match=spec.policy_match, compile_cmd=spec.compile_cmd,
        run_cmd=spec.run_cmd, limits=spec.limits,
        config_digest=spec.config_digest, assurance=spec.assurance)
    RuntimeObservation.objects.create(
        identity=identity, source=RuntimeObservation.SOURCE_METADATA_PROBE)
    return identity


def submit_wrong_java(question, monkeypatch):
    user = get_user_model().objects.create_user(
        username=f"o{uuid.uuid4().hex[:6]}", password="pw-12345678",
        email="o@example.com")
    UserCodingProfile.objects.create(user=user)
    outputs = iter(["3", "5"])          # case 2 is wrong
    monkeypatch.setattr(coding_views, "_run_on_judge0", lambda *a, **k: {
        "status_id": 3, "status": "Accepted", "stdout": next(outputs),
        "time": "0.1", "memory": 2048, "token": f"tok-{uuid.uuid4().hex}"})
    client = APIClient()
    client.force_authenticate(user=user)
    response = client.post(reverse("code-submit"), {
        "problem_id": question.pk, "language": "java", "code": JAVA},
        format="json")
    assert response.status_code == 200, response.data
    assert response.data["status"] == "wrong_answer"
    return CodeSubmission.objects.get(pk=response.data["submission_id"])


@pytest.mark.django_db
def test_a_java_wrong_answer_can_be_reconstructed(question, java_runtime,
                                                  monkeypatch):
    version, _ = qv.snapshot_legacy(question, label="t")
    row = submit_wrong_java(question, monkeypatch)

    # what was graded
    assert row.question_version == version
    assert row.question_content_digest == ei.question_content_digest(question)
    assert row.language == "java"
    # which harness and grading code (incl. the comparator) ran
    assert row.harness_digest == ei.harness_digest(question, "java")
    assert row.harness_generator_digest == ei.harness_generator_digest()
    # on what, with which limits, at which assurance
    assert row.runtime_identity == java_runtime
    assert row.execution_assurance == ei.ASSURANCE_MONITORED
    assert set(row.limits) == set(ei.LIMIT_FIELDS)
    assert row.limits["cpu_time_limit"]["source"] in (
        ei.LIMIT_EXPLICIT, ei.LIMIT_PROVIDER_DEFAULT)
    # per case: outcome, provider status, output HASH (never the output)
    assert [c["outcome"] for c in row.case_results] == ["ACCEPTED",
                                                        "WRONG_ANSWER"]
    assert all(len(c["stdout_sha256"]) == 64 and c["token"]
               for c in row.case_results)
    assert "5" not in str([c.get("stdout") for c in row.case_results])
    # the verdict and whether it could teach the learner model
    assert row.status == "wrong_answer"
    assert row.adaptive_eligible is False
    assert row.provenance_version == ei.SUBMISSION_PROVENANCE_VERSION


@pytest.mark.django_db
def test_a_comparator_change_is_visible_in_the_recorded_digest(monkeypatch):
    from groups import utils

    before = ei.harness_generator_digest()

    def stricter_normalisation(raw):          # a different comparator
        return raw

    monkeypatch.setattr(utils, "normalize_output", stricter_normalisation)
    assert ei.harness_generator_digest() != before


@pytest.mark.django_db
def test_without_an_observation_the_runtime_is_recorded_as_unknown(
        question, monkeypatch):
    row = submit_wrong_java(question, monkeypatch)
    assert row.runtime_identity is None
    assert row.execution_assurance == ei.ASSURANCE_UNKNOWN
    assert row.question_version is None       # no snapshot: no fabrication
