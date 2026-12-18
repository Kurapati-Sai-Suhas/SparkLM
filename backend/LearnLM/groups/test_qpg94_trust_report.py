"""
QP-G94 Agent C, task 2 (GR-150): `question_trust_report --version` reports
what is TRUE of exactly this version.

  * certification is content-addressed across versions: a reused header is
    named (with the version it belongs to); another version's header of
    OTHER content is "NO CERTIFICATION" for this one (review E-07);
  * absent / stale / incomplete / stand-in / Judge0 certification are
    distinct labels, each from a structured code;
  * one language's certification is never claimed for another;
  * activation, technical approval (+ promotion) and educational review are
    three separate lines;
  * the evidence reported is the evidence the APPROVAL cites, not the
    latest run.

Stand-in tests run locally (D3). The Judge0 tests use Agent B's in-process
FAKE of the Judge0 HTTP API (no network; a test double, not Judge0).
"""
import json

import pytest

from groups import canonical_grading
from groups import trust_derivation as td
from groups.models import QualityRun, VersionActivation
from groups import test_qpg90_canonical_lifecycle as _p5
from groups.test_qpg90_canonical_lifecycle import (
    CASES, add_reference, certify, record, spec_json,
)
from groups import test_qpg91_canonical_chain as chain

people = _p5.people
question = _p5.question
fake = chain.fake
judge0_env = chain.judge0_env
local = chain.local
no_network = chain.no_network


def report(version, *extra):
    return json.loads(chain.run_cmd("question_trust_report", "--version",
                                    version.pk, "--json", *extra))


def labels(payload, language):
    return payload["languages"][language]["labels"]


@pytest.fixture
def certified(question, people, tmp_path):
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    certify(version, people, "python")
    return version


# ═════════════════════════════════════════════════════════════
# Stand-in, absent, stale, reused
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_standin_certification_is_labelled_and_never_eligible(certified):
    payload = report(certified)
    py = payload["languages"]["python"]
    assert td.STANDIN_LABEL in py["labels"]
    assert "NOT ELIGIBLE" in py["labels"] and "ELIGIBLE" not in py["labels"]
    assert "JUDGE0 CERTIFICATION" not in py["labels"]
    # Nothing observed on the configured provider in the test DB.
    assert "NO CONFIGURED RUNTIME" in py["labels"]
    assert py["standin"]["state"] == td.CERTIFIED
    assert py["standin"]["header"]["version"] == certified.pk
    assert td.STANDIN_ONLY not in py["reason_codes"]  # configured runtime
    assert td.NO_RUNTIME in py["reason_codes"]
    assert td.NOT_ACTIVATED in py["reason_codes"]


@pytest.mark.django_db
def test_one_languages_certification_is_never_claimed_for_another(
        certified):
    payload = report(certified, "--language", "javascript",
                     "--language", "java")
    for language in ("javascript", "java"):
        entry = payload["languages"][language]
        assert td.STANDIN_LABEL not in entry["labels"], language
        assert "JUDGE0 CERTIFICATION" not in entry["labels"], language
        assert "standin" not in entry, language
        assert "NOT ELIGIBLE" in entry["labels"]
        assert "MISSING REFERENCE" in entry["labels"]


@pytest.mark.django_db
def test_e07_v2_of_other_content_shows_no_certification_not_stale(
        certified, question, people, tmp_path):
    v2 = record(question, people, tmp_path, name="v2",
                spec=spec_json(cases=CASES + [([4, 4], 4, 2)]))
    py = report(v2)["languages"]["python"]
    assert td.STANDIN_LABEL not in py["labels"]
    assert py["standin"]["code"] == td.NO_CERTIFICATION
    assert py["standin"]["header"] is None
    assert "STALE CERTIFICATION" not in py["labels"]


@pytest.mark.django_db
def test_a_reused_header_names_the_version_it_belongs_to(
        certified, question, people, tmp_path):
    v2 = record(question, people, tmp_path, name="v2", spec=spec_json(
        narrative="Count entries equal to target (reworded)."))
    header = report(v2)["languages"]["python"]["standin"]["header"]
    assert header["version"] == certified.pk
    assert header["reused_from_other_version"] is True


@pytest.mark.django_db
def test_stale_is_reported_as_stale(certified, monkeypatch):
    monkeypatch.setattr(canonical_grading, "grader_digest", lambda: "d" * 64)
    py = report(certified)["languages"]["python"]
    assert py["standin"]["code"] == td.STALE_CERTIFICATION
    assert td.STANDIN_LABEL not in py["labels"]


@pytest.mark.django_db
def test_version_lines_keep_activation_approval_and_education_apart(
        question, people, tmp_path):
    chain.pending(question)
    version, _ref, run, review, digest = chain.reviewed(question, people,
                                                        tmp_path)
    payload = report(version)
    assert payload["activation"]["state"] == "NO ACTIVATION"
    assert payload["technical_approval"]["label"] == "NO TECHNICAL APPROVAL"
    assert [r["decision"] for r in payload["educational_reviews"]] == [
        "ACCEPT"]
    assert payload["educational_reviews"][0]["rubric_complete"] is True
    assert [r["decision"] for r in payload["technical_reviews"]] == [
        "ACCEPT"]
    version_labels = [item["label"] for item in payload["version_labels"]]
    assert "NOT ACTIVATED" in version_labels
    assert "NO TECHNICAL APPROVAL" in version_labels

    chain.approve(version, people, run, review, digest)
    VersionActivation.objects.create(question=question, version=version,
                                     activated_by=people["approver"],
                                     reason="g94 C report test")
    payload = report(version)
    assert payload["activation"]["state"] == "THIS VERSION"
    approval = payload["technical_approval"]
    assert approval["label"] == "TECHNICAL APPROVAL (NOT PROMOTED)"
    assert approval["cites"]["quality_run"] == run.pk
    assert approval["cites"]["review"] == review.pk
    version_labels = [item["label"] for item in payload["version_labels"]]
    assert "ACTIVATED" in version_labels
    assert "NOT ACTIVATED" not in version_labels
    # The text rendering prints the three lines separately.
    text = chain.run_cmd("question_trust_report", "--version", version.pk)
    assert "  activation      THIS VERSION" in text
    assert "  technical       TECHNICAL APPROVAL (NOT PROMOTED)" in text
    assert "  educational     " in text and ":ACCEPT" in text


# ═════════════════════════════════════════════════════════════
# The configured runtime (fake Judge0): what the approval cites
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_judge0_certification_and_the_evidence_the_approval_cites(
        question, people, tmp_path, fake):
    version, run = chain._approved_and_activated_on_fake(question, people,
                                                         tmp_path)
    payload = report(version)
    py = payload["languages"]["python"]
    assert "JUDGE0 CERTIFICATION" in py["labels"]
    assert py["configured"]["state"] == td.CERTIFIED
    assert py["configured"]["header"]["version"] == version.pk
    assert py["configured"]["runtime_language"] == "python"
    # Approved and activated but NOT promoted: not eligible, and why.
    assert "NOT ELIGIBLE" in py["labels"]
    assert td.NO_PROMOTED_APPROVAL in py["reason_codes"]
    approval = payload["technical_approval"]
    assert approval["cites"]["quality_run"] == run.pk
    assert approval["cites"]["quality_run_runtime"] == run.runtime_identity_id
    cert = approval["cites"]["reference_certification"]
    assert cert["state"] == td.CERTIFIED
    assert cert["header"] == py["configured"]["header"]["id"]
    # Java has no Judge0 certification at all on this database.
    java = report(version, "--language", "java")["languages"]["java"]
    assert "JUDGE0 CERTIFICATION" not in java["labels"]

    # A NEWER quality run does not replace what the approval cites.
    chain.run_cmd("quality_gate", "--version", version.pk, "--spec",
                  chain.mutant_file(tmp_path, question, "python",
                                    name="again"),
                  "--operator", people["author"].username, "--runner",
                  "judge0", "--record", "--confirm", "--max-submissions",
                  chain.GATE_BUDGET)
    newer = QualityRun.objects.filter(question_version=version).latest("pk")
    assert newer.pk != run.pk
    approval = report(version)["technical_approval"]
    assert approval["cites"]["quality_run"] == run.pk
    assert approval["latest_quality_run"] == newer.pk
    assert f"run {run.pk}" in approval["note"]


@pytest.mark.django_db
def test_promoted_and_published_is_eligible_with_no_reasons(
        question, people, tmp_path, fake):
    from groups import pre_image
    from groups.models import Question, RemediationBatch

    version, _run = chain._approved_and_activated_on_fake(question, people,
                                                          tmp_path)
    chain.promote(version, people)
    batch = RemediationBatch.objects.create(batch_key="g94c-pub",
                                            purpose="g94c",
                                            created_by=people["author"])
    question.refresh_from_db()
    pre_image.capture(batch, question, people["author"])
    pre_image.freeze(batch, people["author"])
    question.refresh_from_db()
    chain.run_cmd("question_status", "--batch", batch.batch_key,
                  "--question", question.pk, "--to", "PUBLISHED",
                  "--digest", pre_image.live_digest(question), "--reason",
                  "g94c", "--operator", people["approver"].username,
                  "--local", "--apply")
    assert Question.objects.get(pk=question.pk).status == \
        Question.STATUS_PUBLISHED
    payload = report(version)
    py = payload["languages"]["python"]
    assert "ELIGIBLE" in py["labels"] and "JUDGE0 CERTIFICATION" in \
        py["labels"]
    assert py["reason_codes"] == [] and py["eligibility"]["eligible"]
    assert payload["technical_approval"]["label"] == \
        "TECHNICAL APPROVAL PROMOTED"
