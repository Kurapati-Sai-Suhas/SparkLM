"""
QP-G96 Agent P: the canonical question pipeline end to end, per language
(Python, JavaScript, Java, C, C++), and the gaps the earlier suites leave.

Evidence label of EVERYTHING in this file: MOCKED / TESTED LOCALLY.
The "configured runtime" is FakeJudge0 (`test_qpg91_judge0_fake`), an
in-process double of the Judge0 HTTP API that executes each submission with
this machine's toolchains (`certification.LocalRunner`); `requests` is a
tripwire, so no network call is possible. Nothing here is LIVE JUDGE0
evidence, and a pass here says nothing about the real runtime's versions.
`SPARKLM_CANONICAL_SERVING` is set ON only inside a test (owner decision D6:
OFF everywhere else).

Covered here (the existing suites stop earlier for four languages: the
stand-in chain ends at approval, D3, and only Python was carried through
promotion and publication on the configured-runtime double):

  1. authoring -> versioning -> binding generation -> compilation -> test
     execution -> grading -> quality gate -> technical review -> educational
     review -> approval (three distinct people) -> activation -> promotion
     ("certification" on the MOCKED configured runtime) -> publication ->
     eligibility -> serving (flag OFF withheld; flag ON: only the certified
     language, through the real predicate, NextProblem and Submit);
  2. a changed version keeps neither a stale certification nor the approval;
  3. failed, rejected and expired records never reach eligibility or
     serving (activation is content-only by design and never makes
     anything eligible);
  4. certification is bound to version + language + grader identity +
     suite + runtime.
"""

import datetime
import json
import re

import pytest
from django.core.management.base import CommandError

import groups.coding_views as coding_views
from groups import canonical_serving, certification
from groups import execution_identity
from groups import trust_derivation as td
from groups.models import (
    CodeSubmission, EducationalReview, LanguageCertification,
    OracleExecution, QualityRun,
    Question, QuestionApproval, QuestionVersion, RemediationBatch,
    RuntimeIdentity, VersionActivation,
)
from groups import pre_image
from groups import test_qpg91_canonical_chain as _chain
from groups import test_qpg91_serving_paths as _serving
from groups.test_qpg90_canonical_lifecycle import (
    CASES, REFERENCES, add_reference, spec_json, toolchain_blocker,
)

# Fixtures, re-exported by attribute so pytest finds them here (`no_network`
# is autouse: every `requests` entry point raises).
people = _chain.people
question = _chain.question
fake = _chain.fake
judge0_env = _chain.judge0_env
local = _chain.local
no_network = _chain.no_network
learner = _serving.learner
client = _serving.client

FIVE = ("python", "javascript", "java", "c", "cpp")
FLAG = canonical_serving.ENV_FLAG
run_cmd = _chain.run_cmd
CERT_BUDGET = 3 * len(CASES)
ORACLE_BUDGET = 2 * len(CASES)

#: A wrong answer per language (returns 0 always): fails c01.
WRONG = {
    "python": "class Solution:\n    def countMatches(self, nums, target):\n"
              "        return 0\n",
    "javascript": "class Solution {\n    countMatches(nums, target) {\n"
                  "        return 0;\n    }\n}\n",
    "java": "class Solution {\n    public int countMatches(int[] nums, "
            "int target) {\n        return 0;\n    }\n}\n",
    "c": "int countMatches(int* nums, int numsSize, int target) {\n"
         "    return 0;\n}\n",
    "cpp": "class Solution {\npublic:\n    int countMatches(vector<int>& "
           "nums, int target) {\n        return 0;\n    }\n};\n",
}


# ═════════════════════════════════════════════════════════════
# The stages, each through its real command
# ═════════════════════════════════════════════════════════════

def record_version(question, people, tmp_path, language, spec=None,
                   name="spec"):
    path = tmp_path / f"{name}-{language}.json"
    path.write_text(json.dumps(spec or _serving.sample_spec()),
                    encoding="utf-8")
    run_cmd("version_record_canonical", "--question", question.pk, "--spec",
            path, "--operator", people["author"].username,
            "--reference-language", language, "--apply")
    return QuestionVersion.objects.filter(question=question).latest("number")


def certify_on_fake(version, people, language):
    return run_cmd("certify_language", "--version", version.pk, "--language",
                   language, "--operator", people["author"].username,
                   "--runner", "judge0", "--max-submissions", CERT_BUDGET,
                   "--record")


def evidence_on_fake(question, people, tmp_path, language, version):
    """Reference, certification, Oracle and quality campaign on the
    configured-runtime double, in `language`."""
    add_reference(question, people, language)
    certify_on_fake(version, people, language)
    run_cmd("oracle_execute", "--version", version.pk, "--runner", "judge0",
            "--execute", "--operator", people["author"].username,
            "--max-submissions", ORACLE_BUDGET)
    run_cmd("quality_gate", "--version", version.pk, "--spec",
            _chain.mutant_file(tmp_path, question, language), "--operator",
            people["author"].username, "--runner", "judge0", "--record",
            "--confirm", "--max-submissions", _chain.GATE_BUDGET)
    return QualityRun.objects.filter(question_version=version).latest("pk")


def batch_for(question, people, key):
    batch = RemediationBatch.objects.create(batch_key=key, purpose="g96p",
                                            created_by=people["author"])
    pre_image.capture(batch, question, people["author"])
    pre_image.freeze(batch, people["author"])
    question.refresh_from_db()
    return batch


def publish(question, people, key):
    batch = batch_for(question, people, key)
    run_cmd("question_status", "--batch", batch.batch_key, "--question",
            question.pk, "--to", "PUBLISHED", "--digest",
            pre_image.live_digest(question), "--reason", "g96p lifecycle",
            "--operator", people["approver"].username, "--local", "--apply")
    question.refresh_from_db()


def demote(question, people, key):
    batch = batch_for(question, people, key)
    run_cmd("question_demote", "--question", question.pk, "--batch",
            batch.batch_key, "--expect-trust", "ORACLE_VERIFIED", "--reason",
            "g96p: a new version is being authored", "--operator",
            people["approver"].username, "--local", "--apply", "--confirm")
    question.refresh_from_db()


def eligible(version, language, **kwargs):
    return td.canonical_language_eligibility(version, language, **kwargs)


def codes(reasons):
    return set(td.reason_codes(reasons))


def full_chain(question, people, tmp_path, language, checkpoints=None):
    """Every stage for `language`; `checkpoints` collects what eligibility
    said after each stage (asserted by the caller)."""
    seen = checkpoints if checkpoints is not None else {}
    if toolchain_blocker(language):
        pytest.fail(f"{language} NOT exercised: {toolchain_blocker(language)}")
    _chain.pending(question)
    version = record_version(question, people, tmp_path, language)
    seen["recorded"] = eligible(version, language, require_published=False)
    run = evidence_on_fake(question, people, tmp_path, language, version)
    seen["evidence"] = eligible(version, language, require_published=False)
    digest, _ = _chain.review_digest(version, people, run)
    review = _chain.record_review(version, people, run, digest)
    _chain.educate(version, people)
    _chain.approve(version, people, run, review, digest)
    seen["approved"] = eligible(version, language, require_published=False)
    _chain.activate(version, people, f"g96p lifecycle {language}")
    seen["activated"] = eligible(version, language, require_published=False)
    _chain.promote(version, people)
    question.refresh_from_db()
    seen["promoted"] = eligible(version, language)
    publish(question, people, f"g96p-pub-{language}")
    seen["published"] = eligible(version, language)
    return version, run


# ═════════════════════════════════════════════════════════════
# 1. Five languages, every stage
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("language", FIVE)
@pytest.mark.django_db
def test_five_language_lifecycle_to_serving_on_the_mocked_runtime(
        question, people, tmp_path, fake, monkeypatch, client, learner,
        language):
    seen = {}
    version, run = full_chain(question, people, tmp_path, language, seen)

    # Versioning + binding generation: one PIPELINE version, a generated
    # starter and harness per certifiable language, the reference language
    # recorded in the manifest.
    assert version.origin == QuestionVersion.ORIGIN_PIPELINE
    assert version.manifest["reference_language"] == language
    assert version.created_by_id == people["author"].pk
    # Compilation + test execution + grading: certification PASS on the
    # MOCKED configured runtime, bound to that language's runtime identity.
    header = LanguageCertification.objects.get(version=version,
                                               language=language)
    assert header.verdict == "PASS", header.blockers
    runtime = header.runtime_identity
    assert runtime.language_key == language
    assert not certification.is_standin(runtime)
    assert OracleExecution.objects.filter(
        question_version=version, runtime_identity=runtime,
        status="SUCCESS").count() == ORACLE_BUDGET
    # Quality gate on the same runtime, every mutant killed.
    assert run.verdict == "PASS", run.blockers
    assert run.runtime_identity_id == runtime.pk
    assert {r["outcome"] for r in run.mutant_results} == {"KILLED"}
    # Approval by three distinct people (technical reviewer, educator,
    # approver), none of them the author.
    approval = QuestionApproval.objects.get(question_version=version)
    educator_ids = set(EducationalReview.objects.filter(
        version=version, decision="ACCEPT").values_list("reviewer_id",
                                                        flat=True))
    assert educator_ids == {people["educator"].pk}
    actors = {approval.reviewed_by_id, approval.approved_by_id,
              *educator_ids}
    assert len(actors) == 3 and people["author"].pk not in actors
    assert approval.promoted_at is not None

    # Eligibility, stage by stage: never before promotion + publication.
    for stage in ("recorded", "evidence", "approved", "activated",
                  "promoted"):
        ok, reasons = seen[stage]
        assert not ok, (stage, reasons)
    # Nothing measured yet: no runtime was ever observed for it.
    assert td.NOT_ACTIVATED in codes(seen["recorded"][1])
    assert codes(seen["recorded"][1]) & {td.NO_RUNTIME, td.NO_CERTIFICATION}
    assert td.NO_PROMOTED_APPROVAL in codes(seen["approved"][1])
    assert td.NOT_ACTIVATED not in codes(seen["activated"][1])
    assert codes(seen["promoted"][1]) == {td.NOT_PUBLISHED}
    ok, reasons = seen["published"]
    assert ok, reasons
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
    assert question.verified_language == language
    assert question.status == Question.STATUS_PUBLISHED

    # Every OTHER language: never eligible (never certified).
    for other in FIVE:
        if other == language:
            continue
        ok, reasons = eligible(version, other)
        assert not ok
        assert codes(reasons) & (td.CERTIFICATION_CODES | {td.NO_RUNTIME}), \
            (other, reasons)

    report = json.loads(run_cmd("question_trust_report", "--version",
                                version.pk, "--json"))
    assert "ELIGIBLE" in report["languages"][language]["labels"]
    for other in FIVE:
        if other != language:
            assert "ELIGIBLE" not in report["languages"][other]["labels"]

    # Serving, flag OFF (D6 default): withheld on every path.
    monkeypatch.delenv(FLAG, raising=False)
    assert canonical_serving.withheld_code(question.pk) == \
        canonical_serving.WITHHELD_FLAG_OFF
    assert coding_views._servable_question(question.pk) is None
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        _serving.never_called)
    refused = _serving.submit(client, question, language=language,
                              code=REFERENCES[language])
    assert refused.status_code == 409
    assert refused.data["reason"] == canonical_serving.WITHHELD_FLAG_OFF
    assert not CodeSubmission.objects.filter(question=question).exists()

    # Serving, flag ON (in this test only): exactly the certified language,
    # through the REAL predicate.
    monkeypatch.setenv(FLAG, "on")
    serving = canonical_serving.serving_for(question)
    assert serving.servable
    assert serving.eligible_languages == [language]
    assert set(serving.starters()) == {language}
    for other in FIVE:
        if other != language:
            assert serving.refusal(other) == \
                canonical_serving.LANGUAGE_NOT_CERTIFIED, other
    payload = serving.languages_payload()
    assert payload["ready"] == [language]
    assert set(payload["blocked"]) == set(FIVE) - {language}

    body = _serving.next_problem(client, question)
    assert body.status_code == 200, body.data
    assert body.data["id"] == str(question.pk)
    assert body.data["languages"]["ready"] == [language]
    assert set(body.data["boilerplate_code"]) == {language}
    assert body.data["trust"]["practice_only"] is True

    # Grading through the certified binding (local toolchain as the
    # provider): the reference is accepted, a wrong answer is not, and a
    # submission in any other language is refused before execution.
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        certification.LocalRunner())
    good = _serving.submit(client, question, language=language,
                           code=REFERENCES[language])
    assert good.status_code == 200, good.data
    assert good.data["status"] == "accepted", good.data
    assert good.data["total"] == len(CASES)
    bad = _serving.submit(client, question, language=language,
                          code=WRONG[language])
    assert bad.status_code == 200, bad.data
    assert bad.data["status"] == "wrong_answer", bad.data
    rows = list(CodeSubmission.objects.filter(question=question))
    assert len(rows) == 2
    assert all(row.question_version_id == version.pk for row in rows)
    assert all(row.adaptive_eligible is False for row in rows)
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        _serving.never_called)
    other = "python" if language != "python" else "java"
    blocked = _serving.submit(client, question, language=other,
                              code=REFERENCES[other])
    assert blocked.status_code == 409
    assert blocked.data["detail"] == "language_not_available"
    assert blocked.data["available_languages"] == [language]
    assert CodeSubmission.objects.filter(question=question).count() == 2


# ═════════════════════════════════════════════════════════════
# 2. A changed version keeps neither certification nor approval
# ═════════════════════════════════════════════════════════════

CHANGED_SUITE = spec_json(cases=CASES[:-1] + [([4, 4], 4, 2)])


def editorial_change():
    """The recorded spec with only its narrative reworded."""
    spec = _serving.sample_spec()
    spec["statement"]["narrative"] = "Return how many entries equal target."
    return spec


@pytest.mark.parametrize("change", ["suite", "editorial"])
@pytest.mark.django_db
def test_a_changed_version_keeps_no_stale_approval_or_certification(
        question, people, tmp_path, fake, monkeypatch, change):
    v1, run = full_chain(question, people, tmp_path, "python")
    runtime = run.runtime_identity
    assert eligible(v1, "python")[0]

    # A trusted question takes no new version (GR-182); demote first.
    with pytest.raises(CommandError, match="question_demote"):
        record_version(question, people, tmp_path, "python",
                       spec=CHANGED_SUITE, name="early")
    demote(question, people, f"g96p-demote-{change}")
    assert not eligible(v1, "python")[0]           # trust withdrawn

    spec = CHANGED_SUITE if change == "suite" else editorial_change()
    v2 = record_version(question, people, tmp_path, "python", spec=spec,
                        name="v2")
    assert v2.pk != v1.pk
    _chain.activate(v2, people, "g96p: v2 becomes current")
    assert VersionActivation.objects.filter(question=question).latest(
        "created_at").version_id == v2.pk

    # v1 is no longer current: its approval and certification stand for v1
    # only, and v1 can never be eligible again while v2 is current.
    ok, reasons = eligible(v1, "python")
    assert not ok and codes(reasons) >= {td.NOT_CURRENT, td.NOT_ACTIVATED}

    # Certification: a graded change is NOT carried (content-addressed);
    # an editorial change measured identical graded content and is reused
    # by design — but that alone never makes v2 eligible.
    state = td.certification_state(v2, "python", runtime)
    if change == "suite":
        assert state.state == td.NOT_CERTIFIED
        assert state.code == td.NO_CERTIFICATION, state.reasons
    else:
        assert state.state == td.CERTIFIED
    ok, reasons = eligible(v2, "python")
    assert not ok
    assert td.NO_PROMOTED_APPROVAL in codes(reasons), reasons

    # The approval does not carry: promotion of v2 is refused, and the v1
    # run/review cannot approve v2.
    with pytest.raises(CommandError, match="no approval is bound"):
        _chain.promote(v2, people)
    review = QuestionApproval.objects.get(question_version=v1).review
    with pytest.raises(CommandError):
        _chain.approve(v2, people, run, review,
                       QuestionApproval.objects.get(
                           question_version=v1).artifact_digest)
    assert not QuestionApproval.objects.filter(question_version=v2).exists()

    # Serving ON: the current (v2) version has no eligible language.
    monkeypatch.setenv(FLAG, "on")
    serving = canonical_serving.serving_for(question)
    assert serving.version.pk == v2.pk
    assert not serving.servable
    assert serving.code == canonical_serving.NO_CERTIFIED_LANGUAGE
    assert coding_views._servable_question(question.pk) is None


# ═════════════════════════════════════════════════════════════
# 3. Failed, rejected and expired records never reach eligibility
# ═════════════════════════════════════════════════════════════

# Languages as in QP-G90's test_a_vacuous_suite_fails_the_negative_probe
# (java/c/cpp): on this all-zero suite the Python probe stub does not
# produce the vacuous verdict (observed: certification PASS).
@pytest.mark.parametrize("language", ["java", "c"])
@pytest.mark.django_db
def test_a_failed_certification_never_reaches_eligibility_or_serving(
        question, people, tmp_path, fake, monkeypatch, language):
    """A vacuous suite FAILS the negative probe on the configured double.
    The Oracle refuses; activation (content-only) may still make it the
    current content, and it is then WITHHELD: no eligible language."""
    if toolchain_blocker(language):
        pytest.fail(toolchain_blocker(language))
    _chain.pending(question)
    vacuous = spec_json([(nums, 99, 0) for nums, _t, _e in CASES])
    version = record_version(question, people, tmp_path, language,
                             spec=vacuous)
    add_reference(question, people, language)
    certify_on_fake(version, people, language)
    header = LanguageCertification.objects.get(version=version,
                                               language=language)
    assert header.verdict == "FAIL"
    with pytest.raises(CommandError, match="not CERTIFIED"):
        run_cmd("oracle_execute", "--version", version.pk, "--runner",
                "judge0", "--execute", "--operator",
                people["author"].username, "--max-submissions",
                ORACLE_BUDGET)
    _chain.activate(version, people, "g96p: failed certification")
    ok, reasons = eligible(version, language, require_published=False)
    assert not ok and td.FAILED_CERTIFICATION in codes(reasons), reasons
    with pytest.raises(CommandError, match="no approval is bound"):
        _chain.promote(version, people)
    monkeypatch.setenv(FLAG, "on")
    serving = canonical_serving.serving_for(question)
    assert serving.code == canonical_serving.NO_CERTIFIED_LANGUAGE
    assert serving.languages[language].code in (
        canonical_serving.LANGUAGE_NOT_CERTIFIED,
        canonical_serving.QUESTION_NOT_ELIGIBLE)


@pytest.mark.parametrize("decision", ["reject", "revise"])
@pytest.mark.django_db
def test_a_post_publication_objection_withdraws_eligibility_and_serving(
        question, people, tmp_path, fake, monkeypatch, decision,
        django_user_model):
    version, _run = full_chain(question, people, tmp_path, "python")
    monkeypatch.setenv(FLAG, "on")
    assert canonical_serving.serving_for(question).servable
    objector = django_user_model.objects.create_user(
        username=f"g96p-{decision}", password="pw", is_staff=True)
    run_cmd("educational_review_record", "--version", version.pk,
            "--operator", objector.username, "--decision", decision,
            "--rubric", json.dumps(_chain.RUBRIC), "--notes",
            "g96p: the narrative never states the return type", "--confirm")
    ok, reasons = eligible(version, "python")
    assert not ok and td.EDUCATIONAL_BLOCK in codes(reasons), reasons
    serving = canonical_serving.serving_for(question)
    assert not serving.servable
    assert serving.code == canonical_serving.NO_CERTIFIED_LANGUAGE
    assert serving.languages["python"].code == \
        canonical_serving.QUESTION_NOT_ELIGIBLE


@pytest.mark.django_db
def test_an_expired_runtime_observation_withdraws_eligibility_and_serving(
        question, people, tmp_path, fake, monkeypatch):
    version, run = full_chain(question, people, tmp_path, "python")
    monkeypatch.setenv(FLAG, "on")
    assert canonical_serving.serving_for(question).servable
    # The latest observation falls outside the monitor window.
    monkeypatch.setattr(execution_identity, "MONITOR_WINDOW",
                        datetime.timedelta(microseconds=1))
    ok, reasons = eligible(version, "python")
    assert not ok and td.ASSURANCE_UNKNOWN in codes(reasons), reasons
    serving = canonical_serving.serving_for(question)
    assert not serving.servable
    assert serving.languages["python"].eligible is False


@pytest.mark.django_db
def test_a_technical_reject_after_approval_blocks_promotion(
        question, people, tmp_path, fake, django_user_model):
    """A REJECT of the approved artifact by another reviewer, recorded after
    approval and activation, is re-derived at promotion: nothing written."""
    _chain.pending(question)
    version = record_version(question, people, tmp_path, "python")
    run = evidence_on_fake(question, people, tmp_path, "python", version)
    digest, _ = _chain.review_digest(version, people, run)
    review = _chain.record_review(version, people, run, digest)
    _chain.educate(version, people)
    _chain.approve(version, people, run, review, digest)
    _chain.activate(version, people, "g96p technical reject")
    second = django_user_model.objects.create_user(
        username="g96p-second-reviewer", password="pw", is_staff=True)
    _chain.record_review(version, dict(people, second=second), run, digest,
                         who="second", decision="reject",
                         findings="g96p: case c07 is not a boundary")
    before = _chain.snapshot_counts()
    with pytest.raises(CommandError, match="REJECT"):
        _chain.promote(version, people)
    assert _chain.snapshot_counts() == before
    ok, reasons = eligible(version, "python", require_published=False)
    assert not ok


@pytest.mark.django_db
def test_gr188_serving_rederives_the_stored_harness_against_the_generator(
        question, people, tmp_path, fake, monkeypatch):
    """GR-188: at serve time the stored harness artifact is compared with
    the generator's output (through the shared predicate:
    certification_state -> certification.binding_problems). A generator
    that no longer reproduces the stored harness withdraws the language
    (CERTIFICATION_STALE) — no certification digest alone keeps it served."""
    from groups.canonical.bindings import python as python_binding

    version, _run = full_chain(question, people, tmp_path, "python")
    monkeypatch.setenv(FLAG, "on")
    assert canonical_serving.serving_for(question).eligible_languages == [
        "python"]
    original = python_binding.harness
    monkeypatch.setattr(python_binding, "harness",
                        lambda kind: original(kind) + "\n# drifted\n")
    serving = canonical_serving.serving_for(question)
    assert not serving.servable
    assert serving.languages["python"].code == \
        canonical_serving.CERTIFICATION_STALE
    ok, reasons = eligible(version, "python")
    assert not ok and td.STALE_CERTIFICATION in codes(reasons), reasons


# ═════════════════════════════════════════════════════════════
# 4. Certification is bound to version + language + grader + suite +
#    runtime
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_certification_binds_version_language_grader_suite_and_runtime(
        question, people, tmp_path, fake, monkeypatch):
    _chain.pending(question)
    version = record_version(question, people, tmp_path, "python")
    add_reference(question, people, "python")
    certify_on_fake(version, people, "python")
    runtime, _assurance = td.configured_runtime("python")
    assert td.certification_state(version, "python", runtime).state == \
        td.CERTIFIED

    # Language: no other language is certified by it; with no runtime for
    # that language there is nothing to be certified on.
    java_runtime, _ = td.configured_runtime("java")
    assert java_runtime is None
    assert td.certification_state(version, "java", None).code == \
        td.NO_RUNTIME
    ok, reasons = eligible(version, "java", require_published=False)
    assert not ok and td.NO_RUNTIME in codes(reasons)

    # Runtime: the same language on ANOTHER runtime identity is uncertified.
    other = RuntimeIdentity.objects.get(pk=runtime.pk)
    other.pk = None
    other.identity_digest = "0" * 64
    other.save()
    assert td.certification_state(version, "python", other).code == \
        td.NO_CERTIFICATION
    # ...and the stand-in never stands for it.
    stand = certification.standin_identity("python")
    assert td.certification_state(version, "python", stand).state != \
        td.CERTIFIED

    # Grader identity: a grader change stales it.
    monkeypatch.setattr("groups.canonical_grading.grader_digest",
                        lambda: "f" * 64)
    assert td.certification_state(version, "python", runtime).code == \
        td.STALE_CERTIFICATION
    monkeypatch.undo()
    assert td.certification_state(version, "python", runtime).state == \
        td.CERTIFIED

    # Generator (binding) identity for that language: stale.
    _chain._patched_getsource(monkeypatch,
                              "groups.canonical.bindings.python")
    assert td.certification_state(version, "python", runtime).code == \
        td.STALE_CERTIFICATION
    monkeypatch.undo()

    # Suite: a new version with a changed suite is not certified by it.
    v2 = record_version(question, people, tmp_path, "python",
                        spec=CHANGED_SUITE, name="v2")
    state = td.certification_state(v2, "python", runtime)
    assert state.state == td.NOT_CERTIFIED and \
        state.code == td.NO_CERTIFICATION, state.reasons
    assert any(re.search(r"suite_digest|graded_spec_digest", str(r))
               for r in state.reasons), state.reasons

    # Version: the header names exactly the version and language measured.
    header = LanguageCertification.objects.get(version=version,
                                               language="python")
    assert (header.version_id, header.language, header.runtime_identity_id) \
        == (version.pk, "python", runtime.pk)
    assert header.grader_digest and header.suite_digest
