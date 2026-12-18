"""
QP-G91 Agent A (S8, GR-129): one CANONICAL QuestionVersion carried through
the official commands — oracle_execute, quality_gate, question_review,
question_review_record, educational_review_record, question_approve,
question_promote, question_status (publication) and question_trust_report,
each with `--version`.

Local stand-in only (owner decision D3): every execution here runs on this
machine's toolchains, recorded against the LABELLED stand-in runtime, on a
test database. The chain is exercised up to APPROVAL; promotion of stand-in
evidence is refused (`STANDIN_LABEL`). One test (`test_full_chain_on_a_
configured_runtime_double`) replaces the provider with a deterministic
in-process double registered as the configured runtime, to exercise the
promotion and publication code paths: it is a TEST DOUBLE of Judge0, not
Judge0, and proves nothing about the real runtime. No network call is made.
"""

import json
import re
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from groups import authoring_evidence, certification, pre_image
from groups import trust_derivation as td
from groups.models import (
    EducationalReview, OracleExecution, QualityRun,
    Question, QuestionApproval, QuestionReview, QuestionVersion,
    ReferenceSolution, RemediationBatch, RuntimeIdentity, VersionActivation,
)
from groups import test_qpg90_canonical_lifecycle as _p5
from groups.test_qpg90_canonical_lifecycle import (
    CASES, REFERENCES, _patched_getsource, add_reference, certify, record,
    spec_json, toolchain_blocker,
)

# Fixtures, re-exported by attribute so pytest finds them here.
people = _p5.people
question = _p5.question

RUBRIC = {key: True for key in EducationalReview.RUBRIC_KEYS}

#: Tier 1: a realistic misconception; tier 2: a mechanical flip. Both die on
#: case c01 ([1, 2, 1], 1 -> 2).
MUTANTS = {
    "python": [
        ("t1-first-only", 1, "class Solution:\n"
         "    def countMatches(self, nums, target):\n"
         "        return 1 if target in nums else 0\n"),
        ("t2-not-equal", 2, "class Solution:\n"
         "    def countMatches(self, nums, target):\n"
         "        return sum(1 for x in nums if x != target)\n"),
    ],
    "javascript": [
        ("t1-first-only", 1, "class Solution {\n"
         "    countMatches(nums, target) {\n"
         "        return nums.indexOf(target) >= 0 ? 1 : 0;\n    }\n}\n"),
        ("t2-not-equal", 2, "class Solution {\n"
         "    countMatches(nums, target) {\n        let c = 0;\n"
         "        for (const x of nums) { if (x !== target) c++; }\n"
         "        return c;\n    }\n}\n"),
    ],
    "java": [
        ("t1-first-only", 1, "class Solution {\n"
         "    public int countMatches(int[] nums, int target) {\n"
         "        for (int x : nums) if (x == target) return 1;\n"
         "        return 0;\n    }\n}\n"),
        ("t2-not-equal", 2, "class Solution {\n"
         "    public int countMatches(int[] nums, int target) {\n"
         "        int c = 0;\n        for (int x : nums) if (x != target) c++;\n"
         "        return c;\n    }\n}\n"),
    ],
    "c": [
        ("t1-first-only", 1,
         "int countMatches(int* nums, int numsSize, int target) {\n"
         "    for (int i = 0; i < numsSize; i++) if (nums[i] == target) "
         "return 1;\n    return 0;\n}\n"),
        ("t2-not-equal", 2,
         "int countMatches(int* nums, int numsSize, int target) {\n"
         "    int c = 0;\n"
         "    for (int i = 0; i < numsSize; i++) if (nums[i] != target) c++;\n"
         "    return c;\n}\n"),
    ],
    "cpp": [
        ("t1-first-only", 1, "class Solution {\npublic:\n"
         "    int countMatches(vector<int>& nums, int target) {\n"
         "        for (int x : nums) if (x == target) return 1;\n"
         "        return 0;\n    }\n};\n"),
        ("t2-not-equal", 2, "class Solution {\npublic:\n"
         "    int countMatches(vector<int>& nums, int target) {\n"
         "        int c = 0;\n        for (int x : nums) if (x != target) c++;\n"
         "        return c;\n    }\n};\n"),
    ],
}

#: Behaves exactly like the reference: survives every case.
SURVIVOR = ("t2-survivor", 2, "class Solution:\n"
            "    def countMatches(self, nums, target):\n"
            "        return sum(1 for x in nums if x == target) + 0\n")

LANGUAGES = ["python", "javascript", "java", "c", "cpp"]


# ═════════════════════════════════════════════════════════════
# Helpers — every step through the real command
# ═════════════════════════════════════════════════════════════

def run_cmd(name, *args):
    out = StringIO()
    call_command(name, *[str(a) for a in args], stdout=out)
    return out.getvalue()


def mutant_file(tmp_path, question, language, mutants=None, name="mutants"):
    path = tmp_path / f"{name}-{language}.json"
    rows = mutants if mutants is not None else MUTANTS[language]
    path.write_text(json.dumps({
        "question": question.pk, "input_contract": {},
        "mutants": [{"identifier": ident, "tier": tier,
                     "description": ident, "source": source,
                     "language": language}
                    for ident, tier, source in rows]}), encoding="utf-8")
    return path


def oracle(version, people, *extra):
    return run_cmd("oracle_execute", "--version", version.pk, "--runner",
                   "local", "--execute", "--operator",
                   people["author"].username, *extra)


def gate(version, people, path, *extra):
    run_cmd("quality_gate", "--version", version.pk, "--spec", path,
            "--operator", people["author"].username, "--runner", "local",
            "--record", "--confirm", *extra)
    return QualityRun.objects.filter(question_version=version).latest("pk")


def review_digest(version, people, run, who="reviewer"):
    out = run_cmd("question_review", "--version", version.pk,
                  "--quality-run", run.pk, "--operator",
                  people[who].username)
    match = re.search(r"^  digest\s+([0-9a-f]{64})", out, re.MULTILINE)
    return match.group(1), out


def record_review(version, people, run, digest, who="reviewer",
                  decision="accept", findings=""):
    args = ["--version", version.pk, "--quality-run", run.pk, "--digest",
            digest, "--decision", decision, "--operator",
            people[who].username, "--confirm"]
    if findings:
        args += ["--findings", findings]
    run_cmd("question_review_record", *args)
    return QuestionReview.objects.filter(question_version=version).latest(
        "pk")


def educate(version, people, decision="accept", who="educator",
            rubric=RUBRIC, notes=""):
    args = ["--version", version.pk, "--operator", people[who].username,
            "--decision", decision, "--rubric", json.dumps(rubric),
            "--confirm"]
    if notes:
        args += ["--notes", notes]
    run_cmd("educational_review_record", *args)


def approve(version, people, run, review, digest, who="approver", *extra):
    return run_cmd("question_approve", "--version", version.pk,
                   "--quality-run", run.pk, "--review", review.pk,
                   "--digest", digest, "--operator", people[who].username,
                   "--confirm", *extra)


def activate(version, people, reason, who="approver"):
    """`activate_version` (QP-G94, GR-144): the canonical version becomes
    the question's current content — the step before promotion."""
    return run_cmd("activate_version", "--version", version.pk, "--reason",
                   reason, "--operator", people[who].username, "--local",
                   "--apply", "--confirm")


def promote(version, people, who="approver"):
    return run_cmd("question_promote", "--version", version.pk,
                   "--operator", people[who].username, "--confirm")


def snapshot_counts():
    return {"oracle": OracleExecution.objects.count(),
            "runs": QualityRun.objects.count(),
            "reviews": QuestionReview.objects.count(),
            "approvals": QuestionApproval.objects.count(),
            "promoted": QuestionApproval.objects.filter(
                promoted_at__isnull=False).count(),
            "edu": EducationalReview.objects.count(),
            "trust": list(Question.objects.order_by("pk").values_list(
                "trust_state", "status", "verified_language"))}


def pending(question):
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_PENDING_REVIEW)
    question.refresh_from_db()


def evidence_ready(question, people, tmp_path, language="python",
                   mutants=None):
    """Version + reference + certification + Oracle + quality run."""
    if toolchain_blocker(language):
        pytest.fail(toolchain_blocker(language))
    spec_path = tmp_path / f"spec-{language}.json"
    spec_path.write_text(json.dumps(spec_json()), encoding="utf-8")
    run_cmd("version_record_canonical", "--question", question.pk, "--spec",
            spec_path, "--operator", people["author"].username,
            "--reference-language", language, "--apply")
    version = QuestionVersion.objects.filter(question=question).latest(
        "number")
    reference = add_reference(question, people, language)
    certify(version, people, language)
    oracle(version, people)
    run = gate(version, people, mutant_file(tmp_path, question, language,
                                            mutants))
    return version, reference, run


def reviewed(question, people, tmp_path, language="python"):
    """...plus an ACCEPT technical review and an educational ACCEPT."""
    version, reference, run = evidence_ready(question, people, tmp_path,
                                             language)
    digest, _out = review_digest(version, people, run)
    review = record_review(version, people, run, digest)
    educate(version, people)
    return version, reference, run, review, digest


def refused(name, match, *args):
    before = snapshot_counts()
    with pytest.raises(CommandError, match=match) as info:
        run_cmd(name, *args)
    assert snapshot_counts() == before, "a refusal left a state change"
    return str(info.value)


# ═════════════════════════════════════════════════════════════
# Positive path, every language, up to the furthest point policy allows
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.django_db
def test_canonical_chain_reaches_approval_on_the_standin(
        question, people, tmp_path, language):
    pending(question)
    version, reference, run, review, digest = reviewed(
        question, people, tmp_path, language)

    rows = OracleExecution.objects.filter(question_version=version)
    assert rows.count() == 2 * len(CASES)
    assert set(rows.values_list("status", flat=True)) == {"SUCCESS"}
    assert all(r.case_id and r.runtime_identity_id for r in rows)
    assert {r.runtime_identity.provider for r in rows} == {
        certification.STANDIN_PROVIDER}

    assert run.verdict == "PASS", run.blockers
    assert run.execution_contract_version == "canonical-1"
    assert run.question_version_id == version.pk
    assert run.runtime_identity.provider == certification.STANDIN_PROVIDER
    assert {r["outcome"] for r in run.mutant_results} == {"KILLED"}

    assert review.artifact_schema_version == 2
    assert review.question_version_id == version.pk

    out = approve(version, people, run, review, digest)
    approval = QuestionApproval.objects.get(question_version=version)
    assert approval.artifact_schema_version == 2
    assert approval.artifact_digest == digest
    assert approval.quality_run_id == run.pk
    assert approval.review_id == review.pk
    assert approval.reference_id == reference.pk
    assert approval.executed_by_id is None        # GR-133: never copied
    assert "Trust is UNCHANGED" in out

    # Promotion of stand-in evidence is REFUSED (D3): nothing stamped.
    before = snapshot_counts()
    with pytest.raises(CommandError, match=re.escape(td.STANDIN_LABEL)):
        promote(version, people)
    assert snapshot_counts() == before
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED

    eligible, reasons = td.canonical_language_eligibility(version, language)
    assert not eligible
    stand = certification.existing_standin_identity(language)
    eligible, reasons = td.canonical_language_eligibility(
        version, language, runtime_identity=stand)
    assert not eligible and any(td.STANDIN_LABEL in r for r in reasons)

    report = json.loads(run_cmd("question_trust_report", "--version",
                                version.pk, "--json"))
    labels = report["languages"][language]["labels"]
    assert td.STANDIN_LABEL in labels and "NOT ELIGIBLE" in labels
    assert "ELIGIBLE" not in labels


# ═════════════════════════════════════════════════════════════
# Oracle refusals (T6) and GR-121
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_missing_version_is_refused(people):
    refused("oracle_execute", "no such version", "--version", 999999,
            "--runner", "local", "--execute", "--operator",
            people["author"].username)
    refused("question_approve", "no such version", "--version", 999999,
            "--quality-run", 1, "--review", 1, "--digest", "0" * 64,
            "--operator", people["approver"].username, "--confirm")


@pytest.mark.django_db
def test_a_legacy_snapshot_is_not_a_canonical_version(question, people):
    from groups import question_versions as qv
    snapshot, _ = qv.snapshot_legacy(question, label="g91")
    refused("oracle_execute", "not a canonical one", "--version",
            snapshot.pk, "--runner", "local", "--execute", "--operator",
            people["author"].username)


@pytest.mark.django_db
def test_oracle_refused_before_certification_writes_nothing(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    # No stand-in runtime has ever been recorded: refused, nothing created.
    refused("oracle_execute", "certify_language", "--version", version.pk,
            "--runner", "local", "--execute", "--operator",
            people["author"].username)
    assert not RuntimeIdentity.objects.exists()
    certification.standin_identity("python")
    refused("oracle_execute", "not CERTIFIED", "--version", version.pk,
            "--runner", "local", "--execute", "--operator",
            people["author"].username)


@pytest.mark.django_db
def test_oracle_refused_with_a_missing_or_stale_reference(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    refused("oracle_execute", "no approved, active python reference",
            "--version", version.pk, "--runner", "local", "--execute",
            "--operator", people["author"].username)
    old = add_reference(question, people, "python")
    certify(version, people, "python")
    # A NEW python reference replaces the certified one: the certification
    # measured a reference that is no longer in force.
    newer = ReferenceSolution.objects.create(
        question=question, language="python",
        source_code=REFERENCES["python"] + "# second author\n",
        origin=ReferenceSolution.ORIGIN_HUMAN)
    ReferenceSolution.objects.filter(pk=old.pk).update(is_active=False)
    for action, extra in (("submit", []), ("approve", ["--confirm"]),
                          ("activate", [])):
        run_cmd("reference_review", action, newer.pk, "--operator",
                people["reviewer"].username, *extra)
    refused("oracle_execute", "not CERTIFIED",
            "--version", version.pk, "--runner", "local", "--execute",
            "--operator", people["author"].username)


@pytest.mark.django_db
def test_oracle_judge0_runner_on_standin_only_evidence_is_refused(
        question, people, tmp_path):
    """Stand-in certification never stands for the configured runtime."""
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    certify(version, people, "python")
    refused("oracle_execute", "configured provider|not CERTIFIED",
            "--version", version.pk, "--runner", "judge0", "--operator",
            people["author"].username)


@pytest.mark.django_db
def test_a_provider_failure_is_case_unavailable_never_reference_failure(
        question, people, tmp_path, monkeypatch):
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    certify(version, people, "python")
    monkeypatch.setattr(certification.LocalRunner, "__call__",
                        lambda self, source, language, stdin="":
                        {"error": "provider down"})
    out = oracle(version, people)
    assert "UNAVAILABLE" in out
    rows = OracleExecution.objects.filter(question_version=version)
    assert set(rows.values_list("status", flat=True)) == {"ERROR"}
    assert not rows.filter(status="FAILED").exists()


# ═════════════════════════════════════════════════════════════
# Quality gate refusals and the campaign (GR-112, GR-120, F-01, GR-132)
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_mutant_in_another_language_is_refused(question, people,
                                                tmp_path):
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    certify(version, people, "python")
    path = mutant_file(tmp_path, question, "java")
    refused("quality_gate", "reference language", "--version", version.pk,
            "--spec", path, "--operator", people["author"].username,
            "--runner", "local", "--record", "--confirm")


@pytest.mark.django_db
def test_an_incomplete_campaign_is_never_approved(question, people,
                                                  tmp_path, monkeypatch):
    original = certification.LocalRunner.__call__

    def flaky(self, source, language, stdin=""):
        if "PROVIDER-FAILS" in source:
            return {"error": "provider down"}
        return original(self, source, language, stdin)

    monkeypatch.setattr(certification.LocalRunner, "__call__", flaky)
    broken = MUTANTS["python"] + [(
        "t2-unmeasured", 2, "# PROVIDER-FAILS\n" + MUTANTS["python"][1][2])]
    version, _ref, run = evidence_ready(question, people, tmp_path,
                                        mutants=broken)
    assert run.verdict == "FAIL"
    row = [r for r in run.mutant_results
           if r["identifier"] == "t2-unmeasured"][0]
    assert row["outcome"] == "EXECUTION_ERROR"
    problems = _canonical_problems(run, version)
    assert any("could not be executed" in p for p in problems)


def _spec_and_ref(version):
    from groups import question_versions as qv
    spec, _ = qv.spec_for(version)
    return spec, certification.reference_for(version.question_id, "python",
                                             "default"), "default"


def _canonical_problems(run, version):
    spec, ref, alias = _spec_and_ref(version)
    return authoring_evidence.canonical_quality_run_problems(
        run, version, spec, ref, using=alias)


@pytest.mark.django_db
def test_cherry_picked_mutants_are_refused_at_approval(question, people,
                                                       tmp_path):
    pending(question)
    version, _ref, full = evidence_ready(
        question, people, tmp_path, mutants=MUTANTS["python"] + [SURVIVOR])
    assert full.verdict == "FAIL"
    easy = gate(version, people, mutant_file(tmp_path, question, "python",
                                             name="easy"))
    assert easy.verdict == "PASS"
    digest, _ = review_digest(version, people, easy)
    # Refused already at review: the passing run drops a measured mutant.
    refused("question_review_record", "omits it", "--version", version.pk,
            "--quality-run", easy.pk, "--digest", digest, "--decision",
            "accept", "--operator", people["reviewer"].username, "--confirm")


@pytest.mark.django_db
def test_gr132_reference_change_during_the_gate_records_nothing(
        question, people, tmp_path, monkeypatch):
    version = record(question, people, tmp_path)
    reference = add_reference(question, people, "python")
    certify(version, people, "python")
    oracle(version, people)
    original = certification.LocalRunner.__call__
    state = {"done": False}

    def moving(self, source, language, stdin=""):
        if not state["done"]:
            state["done"] = True
            ReferenceSolution.objects.filter(pk=reference.pk).update(
                is_active=False)
        return original(self, source, language, stdin)

    monkeypatch.setattr(certification.LocalRunner, "__call__", moving)
    path = mutant_file(tmp_path, question, "python")
    with pytest.raises(CommandError, match="GR-132"):
        run_cmd("quality_gate", "--version", version.pk, "--spec", path,
                "--operator", people["author"].username, "--runner",
                "local", "--record", "--confirm")
    assert not QualityRun.objects.exists()


# ═════════════════════════════════════════════════════════════
# Approval refusals — each leaves no row and no state change
# ═════════════════════════════════════════════════════════════

def _approve_args(version, run, review, digest, who):
    return ["--version", version.pk, "--quality-run", run.pk, "--review",
            review.pk, "--digest", digest, "--operator", who.username,
            "--confirm"]


@pytest.mark.django_db
def test_approval_refusals_on_one_chain(question, people, tmp_path,
                                        monkeypatch, django_user_model):
    pending(question)
    version, reference, run, review, digest = reviewed(question, people,
                                                       tmp_path)
    approver = people["approver"]

    # Same account in two roles: technical reviewer, educational reviewer.
    refused("question_approve", "independent reviewer",
            *_approve_args(version, run, review, digest, people["reviewer"]))
    refused("question_approve", "different person from the educational",
            *_approve_args(version, run, review, digest, people["educator"]))

    # Byte-identical bypass of the supplied digest / a mistyped digest.
    refused("question_approve", "digest mismatch",
            *_approve_args(version, run, review, "0" * 64, approver))

    # An old v2 run (kept, refused).
    old = QualityRun.objects.get(pk=run.pk)
    old.pk = None
    old.binding_version = 2
    old.save()
    refused("question_approve", "binding v2",
            *_approve_args(version, old, review, digest, approver))

    # Changed grader / changed harness generator: the binding is stale.
    monkeypatch.setattr("groups.canonical_grading.grader_digest",
                        lambda: "f" * 64)
    refused("question_approve", "STALE QUALITY RUN",
            *_approve_args(version, run, review, digest, approver))
    monkeypatch.undo()
    _patched_getsource(monkeypatch, "groups.canonical.bindings.python")
    refused("question_approve", "STALE QUALITY RUN|NOT_CERTIFIED",
            *_approve_args(version, run, review, digest, approver))
    monkeypatch.undo()

    # Finally the clean approval succeeds — the refusals were the gates.
    approve(version, people, run, review, digest)
    assert QuestionApproval.objects.filter(question_version=version).count() \
        == 1


@pytest.mark.parametrize("decision", ["reject", "revise"])
@pytest.mark.django_db
def test_an_educational_objection_blocks_approval(question, people,
                                                  tmp_path, decision):
    version, _ref, run = evidence_ready(question, people, tmp_path)
    digest, _ = review_digest(version, people, run)
    review = record_review(version, people, run, digest)
    educate(version, people)
    educate(version, people, decision=decision, who="author",
            notes="the narrative never states the return type")
    refused("question_approve", f"decided {decision.upper()}",
            *_approve_args(version, run, review, digest, people["approver"]))


@pytest.mark.django_db
def test_an_incomplete_rubric_blocks_approval(question, people, tmp_path):
    version, _ref, run = evidence_ready(question, people, tmp_path)
    digest, _ = review_digest(version, people, run)
    review = record_review(version, people, run, digest)
    educate(version, people,
            rubric=dict(RUBRIC, prerequisite_fit=False))
    refused("question_approve", "complete rubric",
            *_approve_args(version, run, review, digest, people["approver"]))


@pytest.mark.django_db
def test_a_technical_reject_blocks_and_is_not_outvoted(question, people,
                                                       tmp_path,
                                                       django_user_model):
    version, _ref, run = evidence_ready(question, people, tmp_path)
    digest, _ = review_digest(version, people, run)
    record_review(version, people, run, digest, decision="reject",
                  findings="case c07 is not a meaningful boundary")
    other = django_user_model.objects.create_user(
        username="g91-second", password="pw", is_staff=True)
    people = dict(people, second=other)
    review = record_review(version, people, run, digest, who="second")
    educate(version, people)
    refused("question_approve", "REJECTED this exact artifact",
            *_approve_args(version, run, review, digest, people["approver"]))


@pytest.mark.django_db
def test_stale_version_and_changed_suite_are_refused(question, people,
                                                     tmp_path):
    version, _ref, run = evidence_ready(question, people, tmp_path)
    digest, _ = review_digest(version, people, run)
    review = record_review(version, people, run, digest)
    educate(version, people)
    # A new version with a changed suite supersedes v_n.
    changed = spec_json(cases=CASES[:-1] + [([4, 4], 4, 2)])
    newer = record(question, people, tmp_path, spec=changed, name="v2")
    assert newer.pk != version.pk
    refused("question_approve", "STALE VERSION",
            *_approve_args(version, run, review, digest, people["approver"]))
    path = mutant_file(tmp_path, question, "python")
    refused("quality_gate", "STALE VERSION", "--version", version.pk,
            "--spec", path, "--operator", people["author"].username,
            "--runner", "local", "--record", "--confirm")
    # The old run cited for the NEW version: a run never stands for another
    # version, and its suite differs.
    problems = _canonical_problems(run, newer)
    assert any("never stands for another" in p for p in problems)
    assert any("STALE QUALITY RUN" in p for p in problems)


@pytest.mark.django_db
def test_stale_reference_after_review_is_refused(question, people, tmp_path):
    version, reference, run, review, digest = reviewed(question, people,
                                                       tmp_path)
    ReferenceSolution.objects.filter(pk=reference.pk).update(is_active=False)
    refused("question_approve", "no approved, active python reference",
            *_approve_args(version, run, review, digest, people["approver"]))


@pytest.mark.django_db
def test_byte_identical_content_does_not_escape_an_educational_reject(
        question, people, tmp_path):
    version, _ref, run = evidence_ready(question, people, tmp_path)
    educate(version, people, decision="reject", who="educator",
            notes="duplicates question 12")
    record(question, people, tmp_path,
           spec=spec_json(narrative="Reworded."), name="v2")
    v3 = record(question, people, tmp_path, name="v3")   # == v1 content
    assert v3.digest == version.digest and v3.pk != version.pk
    problems = authoring_evidence.educational_problems(
        v3.pk, using="default", require_accept=True)
    assert any("identical content" in p for p in problems)


# ═════════════════════════════════════════════════════════════
# Promotion refusals
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_legacy_approval_is_never_reused_for_canonical_promotion(
        question, people, tmp_path):
    pending(question)
    version, reference, run, review, digest = reviewed(question, people,
                                                       tmp_path)
    refused("question_promote", "no approval is bound", "--version",
            version.pk, "--operator", people["approver"].username,
            "--confirm")
    # A schema-1 approval written straight into the table for this version.
    QuestionApproval.objects.create(
        question=question, question_version=version, reference=reference,
        reference_source_hash=reference.source_hash, artifact_digest=digest,
        artifact_schema_version=1, quality_outcome={},
        reviewed_by=people["reviewer"], approved_by=people["approver"],
        approved_at=timezone.now(), quality_run=run, review=review)
    refused("question_promote", "legacy approval never stands",
            "--version", version.pk, "--operator",
            people["approver"].username, "--confirm")


@pytest.mark.django_db
def test_publication_rederives_the_canonical_chain(question, people,
                                                   tmp_path):
    pending(question)
    version, _ref, run, review, digest = reviewed(question, people,
                                                  tmp_path)
    approve(version, people, run, review, digest)
    batch = RemediationBatch.objects.create(batch_key="g91-pub",
                                            purpose="g91",
                                            created_by=people["author"])
    pre_image.capture(batch, question, people["author"])
    pre_image.freeze(batch, people["author"])
    # Even with trust forced (outside every command), publication
    # re-derives the canonical chain and refuses stand-in evidence.
    Question.objects.filter(pk=question.pk).update(
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")
    QuestionApproval.objects.filter(question_version=version).update(
        promoted_at=timezone.now(), promoted_by=people["approver"])
    question.refresh_from_db()
    with pytest.raises(CommandError, match=re.escape(td.STANDIN_LABEL)):
        run_cmd("question_status", "--batch", batch.batch_key,
                "--question", question.pk, "--to", "PUBLISHED", "--digest",
                pre_image.live_digest(question), "--reason", "g91",
                "--operator", people["approver"].username, "--local",
                "--apply")
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW


# ═════════════════════════════════════════════════════════════
# The configured-runtime path through Agent B's Judge0 certification runner,
# against B's in-process FAKE of the Judge0 HTTP API (no network: requests
# is a tripwire). Every "execution" is local; the identity is the one the
# fake reports. A test double of Judge0, not Judge0.
# ═════════════════════════════════════════════════════════════

from groups import test_qpg91_judge0_certify as _j0c  # noqa: E402

# Fixtures, re-exported by attribute so pytest finds them here.
fake = _j0c.fake
judge0_env = _j0c.judge0_env
local = _j0c.local
no_network = _j0c.no_network

JUDGE0_CERT_BUDGET = 3 * len(CASES)
#: generous ceiling for the test campaign: mutants x (cases + 1)
GATE_BUDGET = 500


@pytest.mark.django_db
def test_full_chain_on_the_configured_runtime_fake(question, people,
                                                   tmp_path, fake):
    pending(question)
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    run_cmd("certify_language", "--version", version.pk, "--language",
            "python", "--operator", people["author"].username, "--runner",
            "judge0", "--max-submissions", JUDGE0_CERT_BUDGET, "--record")
    runtime, _assurance = td.configured_runtime("python")
    assert runtime is not None and not certification.is_standin(runtime)
    assert td.certification_state(version, "python", runtime).state == \
        td.CERTIFIED

    out = run_cmd("oracle_execute", "--version", version.pk, "--runner",
                  "judge0", "--execute", "--operator",
                  people["author"].username, "--max-submissions",
                  2 * len(CASES))
    assert OracleExecution.objects.filter(
        question_version=version, runtime_identity=runtime,
        status="SUCCESS").count() == 2 * len(CASES), out
    run_cmd("quality_gate", "--version", version.pk, "--spec",
            mutant_file(tmp_path, question, "python"), "--operator",
            people["author"].username, "--runner", "judge0", "--record",
            "--confirm", "--max-submissions", GATE_BUDGET)
    run = QualityRun.objects.get(question_version=version)
    assert run.runtime_identity_id == runtime.pk
    assert run.verdict == "PASS", run.blockers
    digest, _ = review_digest(version, people, run)
    review = record_review(version, people, run, digest)
    educate(version, people)
    approve(version, people, run, review, digest)

    # Review E-01: without an ACTIVATION making this version the question's
    # current content, serving still serves the legacy columns, so promotion
    # (and publication, and eligibility) refuse and nothing is written.
    counts = snapshot_counts()
    with pytest.raises(CommandError, match="not ACTIVATED"):
        promote(version, people)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED
    assert snapshot_counts() == counts
    eligible, reasons = td.canonical_language_eligibility(
        version, "python", require_published=False)
    assert not eligible and any("not ACTIVATED" in r for r in reasons)
    # The activation writer (QP-G94, GR-144), through the real command.
    activate(version, people, "g92 E-01 test activation")
    assert VersionActivation.objects.get(question=question).version_id == \
        version.pk

    promote(version, people)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
    assert question.verified_language == "python"
    assert QuestionApproval.objects.get(
        question_version=version).promoted_at is not None

    # Not yet PUBLISHED: not eligible, for exactly that reason.
    eligible, reasons = td.canonical_language_eligibility(version, "python")
    assert not eligible and any("not PUBLISHED" in r for r in reasons), \
        reasons
    eligible, reasons = td.canonical_language_eligibility(
        version, "python", require_published=False)
    assert eligible, reasons

    batch = RemediationBatch.objects.create(batch_key="g91-pub2",
                                            purpose="g91",
                                            created_by=people["author"])
    pre_image.capture(batch, question, people["author"])
    pre_image.freeze(batch, people["author"])
    question.refresh_from_db()
    run_cmd("question_status", "--batch", batch.batch_key, "--question",
            question.pk, "--to", "PUBLISHED", "--digest",
            pre_image.live_digest(question), "--reason", "g91", "--operator",
            people["approver"].username, "--local", "--apply")
    eligible, reasons = td.canonical_language_eligibility(version, "python")
    assert eligible, reasons
    report = json.loads(run_cmd("question_trust_report", "--version",
                                version.pk, "--json"))
    assert "JUDGE0 CERTIFICATION" in report["languages"]["python"]["labels"]
    assert "ELIGIBLE" in report["languages"]["python"]["labels"]
    # Java was never certified on the configured runtime.
    eligible, _ = td.canonical_language_eligibility(version, "java")
    assert not eligible

    # A grader change stales the whole chain: eligibility withdrawn.
    import groups.canonical_grading as grading_module
    original = grading_module.grader_digest
    try:
        grading_module.grader_digest = lambda: "e" * 64
        eligible, reasons = td.canonical_language_eligibility(version,
                                                              "python")
        assert not eligible
        assert any("is stale" in r or "STALE" in r for r in reasons), reasons
    finally:
        grading_module.grader_digest = original


@pytest.mark.django_db
def test_a_plain_callable_may_not_record_against_a_judge0_identity(
        question, people, tmp_path, fake):
    """Agent B's pairing rule, now enforced in runner_pairing_problems."""
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    run_cmd("certify_language", "--version", version.pk, "--language",
            "python", "--operator", people["author"].username, "--runner",
            "judge0", "--max-submissions", JUDGE0_CERT_BUDGET, "--record")
    runtime, _ = td.configured_runtime("python")
    before = snapshot_counts()
    with pytest.raises(certification.CertificationRefused,
                       match="only by the Judge0 certification runner"):
        certification.oracle_execute_canonical(
            version, runner=lambda s, l, i="": {}, runtime_identity=runtime,
            operator=people["author"])
    assert snapshot_counts() == before


@pytest.mark.django_db
def test_an_all_provider_failure_stub_is_blocked_not_vacuous(
        question, people, tmp_path):
    """Agent B's P2: a provider fault is never negative evidence."""
    from groups import question_versions as qv

    version = record(question, people, tmp_path)
    spec, _ = qv.spec_for(version)
    rows, blockers = certification.run_probes(
        version, spec, "python", lambda s, l, i="": {"error": "down"},
        None, "default")
    probe = [r for r in rows if r["probe"] == "NEGATIVE_PROBE"][0]
    assert probe["outcome"] == "BLOCKED"
    assert not any("vacuous" in b for b in blockers)
    assert any("could not be measured" in b for b in blockers)


# ═════════════════════════════════════════════════════════════
# Migration 0066: the reverse guard runs FIRST on reverse (Agent D finding)
# ═════════════════════════════════════════════════════════════

def _guard_module():
    import importlib
    return importlib.import_module(
        "groups.migrations.0066_qpg91_canonical_chain")


def test_0066_guard_is_the_last_operation():
    from django.db import migrations
    ops = _guard_module().Migration.operations
    assert isinstance(ops[-1], migrations.RunPython)
    assert ops[-1].reverse_code is \
        _guard_module().refuse_reversal_while_canonical_runs_exist
    assert not any(isinstance(op, migrations.RunPython) for op in ops[:-1])


@pytest.mark.django_db
def test_0066_guard_refuses_only_while_canonical_runs_exist(
        question, people, tmp_path):
    import types

    from django.apps import apps as django_apps
    from django.db.migrations.exceptions import IrreversibleError

    editor = types.SimpleNamespace(
        connection=types.SimpleNamespace(alias="default"))
    guard = _guard_module().refuse_reversal_while_canonical_runs_exist
    guard(django_apps, editor)                    # empty: reverses
    evidence_ready(question, people, tmp_path)
    with pytest.raises(IrreversibleError, match="runtime_identity"):
        guard(django_apps, editor)


# ═════════════════════════════════════════════════════════════
# Review E-02 / E-03 (QP-G92): provider failures and the budget
# ═════════════════════════════════════════════════════════════

def _certified_on_fake(question, people, tmp_path):
    pending(question)
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    run_cmd("certify_language", "--version", version.pk, "--language",
            "python", "--operator", people["author"].username, "--runner",
            "judge0", "--max-submissions", JUDGE0_CERT_BUDGET, "--record")
    run_cmd("oracle_execute", "--version", version.pk, "--runner", "judge0",
            "--execute", "--operator", people["author"].username,
            "--max-submissions", 2 * len(CASES))
    return version


@pytest.mark.django_db
def test_e03_a_judge0_gate_or_oracle_without_an_explicit_budget_is_refused(
        question, people, tmp_path, fake):
    version = _certified_on_fake(question, people, tmp_path)
    posts = fake.posts
    counts = snapshot_counts()
    spec = mutant_file(tmp_path, question, "python")
    # A preview (no --record) bills too: refused before any request.
    refused("quality_gate", "pass --max-submissions", "--version", version.pk,
            "--spec", spec, "--operator", people["author"].username,
            "--runner", "judge0")
    refused("quality_gate", "pass --max-submissions", "--version", version.pk,
            "--spec", spec, "--operator", people["author"].username,
            "--runner", "judge0", "--max-submissions", 1)
    refused("oracle_execute", "pass --max-submissions", "--version",
            version.pk, "--runner", "judge0", "--execute", "--operator",
            people["author"].username)
    assert fake.posts == posts
    assert snapshot_counts() == counts


@pytest.mark.django_db
def test_e02_a_provider_failure_mid_campaign_records_nothing(
        question, people, tmp_path, fake):
    from groups.test_qpg91_judge0_fake import Resp

    version = _certified_on_fake(question, people, tmp_path)
    spec = mutant_file(tmp_path, question, "python")
    start = fake.posts
    fake.on_post = lambda n, payload: (
        Resp(None, 429, '{"message":"Too many requests"}')
        if n == start + 2 else None)
    with pytest.raises(CommandError, match="INCOMPLETE"):
        run_cmd("quality_gate", "--version", version.pk, "--spec", spec,
                "--operator", people["author"].username, "--runner",
                "judge0", "--record", "--confirm", "--max-submissions",
                GATE_BUDGET)
    assert not QualityRun.objects.filter(question_version=version).exists()
    # QP-G94 (GR-148): the interrupted run holds a (possibly) billed spend in
    # the durable ledger, so a FRESH run is refused before any POST — it
    # would pay for the completed executions again.
    from groups.judge0_ledger import Judge0LedgerRun
    ledger_run = Judge0LedgerRun.objects.get(purpose="QUALITY_GATE")
    fake.on_post = None
    posts = fake.posts
    with pytest.raises(CommandError, match="unfinished") as caught:
        run_cmd("quality_gate", "--version", version.pk, "--spec", spec,
                "--operator", people["author"].username, "--runner",
                "judge0", "--record", "--confirm", "--max-submissions",
                GATE_BUDGET)
    assert str(ledger_run.run_id) in str(caught.value)
    assert fake.posts == posts
    assert not QualityRun.objects.filter(question_version=version).exists()
    # The operator abandons the interrupted run (an attributed decision);
    # the provider has recovered: a clean run records PASS and is not
    # contradicted by any stored provider-failure run.
    run_cmd("judge0_ledger", "abandon", "--run", ledger_run.run_id,
            "--operator", people["approver"].username, "--reason",
            "provider recovered; re-running the campaign", "--confirm")
    run_cmd("quality_gate", "--version", version.pk, "--spec", spec,
            "--operator", people["author"].username, "--runner", "judge0",
            "--record", "--confirm", "--max-submissions", GATE_BUDGET)
    run = QualityRun.objects.get(question_version=version)
    assert run.verdict == "PASS", run.blockers
    from groups import authoring_evidence
    assert not authoring_evidence.campaign_problems(run, using="default")


# ═════════════════════════════════════════════════════════════
# Mutation survivors (Phase A campaign): one test per gap
# ═════════════════════════════════════════════════════════════

def _approved_and_activated_on_fake(question, people, tmp_path):
    """A canonical version approved on the CONFIGURED (fake Judge0)
    runtime and activated, ready to promote."""
    version = _certified_on_fake(question, people, tmp_path)
    run_cmd("quality_gate", "--version", version.pk, "--spec",
            mutant_file(tmp_path, question, "python"), "--operator",
            people["author"].username, "--runner", "judge0", "--record",
            "--confirm", "--max-submissions", GATE_BUDGET)
    run = QualityRun.objects.get(question_version=version)
    digest, _ = review_digest(version, people, run)
    review = record_review(version, people, run, digest)
    educate(version, people)
    approve(version, people, run, review, digest)
    activate(version, people, "g92 mutation-gap test")
    return version, run


@pytest.mark.django_db
def test_m02_evidence_on_a_non_configured_runtime_never_promotes(
        question, people, tmp_path, fake, monkeypatch):
    version, run = _approved_and_activated_on_fake(question, people,
                                                   tmp_path)
    measured = run.runtime_identity
    other = RuntimeIdentity.objects.get(pk=measured.pk)
    other.pk = None
    other.identity_digest = "0" * 64
    other.save()
    real = td.configured_runtime
    monkeypatch.setattr(td, "configured_runtime",
                        lambda lang, using="default": (other,
                                                       real(lang, using)[1]))
    counts = snapshot_counts()
    with pytest.raises(CommandError, match="not the configured grading"):
        promote(version, people)
    assert snapshot_counts() == counts


@pytest.mark.django_db
def test_m11_m12_promotion_rereads_under_its_locks(
        question, people, tmp_path, fake, monkeypatch):
    """A REJECT landing between preflight and lock is seen under lock
    47033 (E-M12), and the runtime rule is re-derived there too (E-M11)."""
    version, _run = _approved_and_activated_on_fake(question, people,
                                                    tmp_path)
    original = authoring_evidence.lock_version_for_educational_review
    taken = []

    def lock_then_reject(version_id, *, using):
        original(version_id, using=using)
        taken.append(version_id)
        if len(taken) == 1:
            educate(version, people, decision="reject", who="reviewer",
                    notes="raced the canonical promotion")

    monkeypatch.setattr(authoring_evidence,
                        "lock_version_for_educational_review",
                        lock_then_reject)
    counts = snapshot_counts()
    with pytest.raises(CommandError, match="decided REJECT"):
        promote(version, people)
    assert taken and taken[0] == version.pk
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED
    assert snapshot_counts()["promoted"] == counts["promoted"]


@pytest.mark.django_db
def test_m11_the_runtime_rule_is_rechecked_under_the_lock(
        question, people, tmp_path, fake, monkeypatch):
    version, _run = _approved_and_activated_on_fake(question, people,
                                                    tmp_path)
    original = authoring_evidence.lock_version_for_educational_review

    def lock_then_lose_runtime(version_id, *, using):
        original(version_id, using=using)
        # The configured runtime moves after the preflight passed.
        monkeypatch.setattr(td, "configured_runtime",
                            lambda lang, using="default": (None, None))

    monkeypatch.setattr(authoring_evidence,
                        "lock_version_for_educational_review",
                        lock_then_lose_runtime)
    with pytest.raises(CommandError, match="not the configured grading"):
        promote(version, people)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_m03_m05_eligibility_names_the_standin_and_a_superseded_version(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    certify(version, people, "python")
    stand = certification.existing_standin_identity("python")
    eligible, reasons = td.canonical_language_eligibility(
        version, "python", runtime_identity=stand, require_published=False)
    assert not eligible
    assert any(r.startswith(td.STANDIN_LABEL) for r in reasons), reasons
    newer = record(question, people, tmp_path, name="v2",
                   spec=spec_json(cases=CASES + [([4, 4], 4, 2)]))
    assert newer.pk != version.pk
    eligible, reasons = td.canonical_language_eligibility(
        version, "python", require_published=False)
    assert not eligible
    assert any("is not the current canonical version" in r
               for r in reasons), reasons


@pytest.mark.django_db
def test_m06_an_uncertified_language_is_named_on_the_configured_runtime(
        question, people, tmp_path, fake, monkeypatch):
    version = _certified_on_fake(question, people, tmp_path)
    monkeypatch.setattr(td, "certification_state",
                        lambda *a, **k: td.Derived(td.NOT_CERTIFIED,
                                                   ["forced for the test"]))
    eligible, reasons = td.canonical_language_eligibility(
        version, "python", require_published=False)
    assert not eligible
    assert any("python is NOT_CERTIFIED on runtime" in r for r in reasons), \
        reasons
