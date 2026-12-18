"""
QP-G94 Agent C, task 1: structured eligibility/certification codes.

Every reason `trust_derivation.certification_state` and
`canonical_language_eligibility` give is a `Reason` (a `str` + `code`),
attached by the check that produced it. Serving maps CODES, never wording.
Local stand-in only (D3): no provider, no network.
"""
import json
import pickle
import uuid

import pytest

from groups import authoring_evidence, canonical_grading, canonical_serving
from groups import certification
from groups import trust_derivation as td
from groups.models import (
    LanguageCertification, Question, QuestionApproval, ReferenceSolution,
    VersionActivation,
)
from groups import test_qpg90_canonical_lifecycle as _p5
from groups.test_qpg90_canonical_lifecycle import (
    CASES, add_reference, certify, record, spec_json,
)
from groups import test_qpg91_canonical_chain as chain

people = _p5.people
question = _p5.question


def standin(language="python"):
    return certification.existing_standin_identity(language)


def state(version, language="python"):
    return td.certification_state(version, language, standin(language))


@pytest.fixture
def certified(question, people, tmp_path):
    """v1, certified in Python on the labelled stand-in."""
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    certify(version, people, "python")
    assert state(version).state == td.CERTIFIED
    return version


# ═════════════════════════════════════════════════════════════
# The Reason type
# ═════════════════════════════════════════════════════════════

def test_a_reason_is_a_string_that_carries_a_code():
    reason = td.Reason(td.STALE_CERTIFICATION, "certification 4 is stale")
    assert isinstance(reason, str) and "is stale" in reason
    assert reason.code == td.STALE_CERTIFICATION
    assert json.loads(json.dumps([reason])) == ["certification 4 is stale"]
    again = pickle.loads(pickle.dumps(reason))
    assert again == reason and again.code == reason.code
    assert td.reason_code("a plain string") == td.UNCODED
    assert td.reason_codes([reason, reason, "x"]) == [
        td.STALE_CERTIFICATION, td.UNCODED]
    # `coded` keeps an inner code and codes the rest.
    out = td.coded(td.NOT_ACTIVATED, [reason, "plain"])
    assert [r.code for r in out] == [td.STALE_CERTIFICATION, td.NOT_ACTIVATED]


def test_every_code_is_classified_for_serving():
    assert td.CERTIFICATION_CODES.isdisjoint(td.VERSION_CODES)
    assert td.UNSUPPORTED_LANGUAGE not in (td.CERTIFICATION_CODES
                                           | td.VERSION_CODES)


@pytest.mark.parametrize("codes,expected", [
    ([td.UNSUPPORTED_LANGUAGE], canonical_serving.LANGUAGE_UNSUPPORTED),
    ([td.STALE_CERTIFICATION, td.NOT_PUBLISHED],
     canonical_serving.CERTIFICATION_STALE),
    ([td.NO_CERTIFICATION], canonical_serving.LANGUAGE_NOT_CERTIFIED),
    ([td.INCOMPLETE_CERTIFICATION], canonical_serving.LANGUAGE_NOT_CERTIFIED),
    ([td.FAILED_CERTIFICATION], canonical_serving.LANGUAGE_NOT_CERTIFIED),
    ([td.STANDIN_ONLY], canonical_serving.LANGUAGE_NOT_CERTIFIED),
    ([td.NO_RUNTIME, td.NOT_ACTIVATED],
     canonical_serving.LANGUAGE_NOT_CERTIFIED),
    ([td.NOT_ACTIVATED], canonical_serving.QUESTION_NOT_ELIGIBLE),
    ([td.NOT_PUBLISHED, td.NO_PROMOTED_APPROVAL],
     canonical_serving.QUESTION_NOT_ELIGIBLE),
    ([td.EDUCATIONAL_BLOCK], canonical_serving.QUESTION_NOT_ELIGIBLE),
    ([], canonical_serving.LANGUAGE_NOT_CERTIFIED),
])
def test_serving_maps_codes(codes, expected):
    reasons = [td.Reason(code, "any words at all") for code in codes]
    assert canonical_serving.serving_code(reasons) == expected


def test_serving_never_reads_the_wording():
    """The QP-G91 substring rule is gone: text that SAYS "is stale" without
    the code is not stale; the code without the words is."""
    assert canonical_serving.serving_code(
        ["certification 4 (version 2) is stale: harness_digest changed"]) \
        == canonical_serving.LANGUAGE_NOT_CERTIFIED
    assert canonical_serving.serving_code(
        [td.Reason(td.STALE_CERTIFICATION, "reworded entirely")]) \
        == canonical_serving.CERTIFICATION_STALE
    # A plain uncoded reason mixed with version codes stays generic.
    assert canonical_serving.serving_code(
        [td.Reason(td.NOT_PUBLISHED, "x"), "uncoded"]) \
        == canonical_serving.LANGUAGE_NOT_CERTIFIED


@pytest.mark.django_db
def test_eligible_with_reasons_is_ambiguous_and_fails_closed(
        question, people, tmp_path, monkeypatch):
    version = record(question, people, tmp_path)
    monkeypatch.setattr(td, "canonical_language_eligibility",
                        lambda *a, **k: (True, ["but something is wrong"]))
    eligible, _reasons, code = canonical_serving.language_eligibility(
        version, "python")
    assert eligible is False
    assert code == canonical_serving.LANGUAGE_NOT_CERTIFIED


# ═════════════════════════════════════════════════════════════
# certification_state: absent / stale / incomplete / failed / reused
# ═════════════════════════════════════════════════════════════

def test_the_pure_certification_codes():
    base = dict(harness_digest="h", generator_digest="g",
                runtime_identity_id=1, risk_tier=None)
    none = td.language_certification(True, [], [], ["c01"], **base)
    assert none.code == td.NO_CERTIFICATION
    some = td.language_certification(
        True, [], [{"probe": "NEGATIVE_PROBE", "outcome": "PASS",
                    "harness_digest": "h", "generator_digest": "g",
                    "runtime_identity_id": 1}], ["c01"], **base)
    assert some.state == td.NOT_CERTIFIED
    assert some.code == td.INCOMPLETE_CERTIFICATION
    assert set(td.reason_codes(some.reasons)) == {
        td.INCOMPLETE_CERTIFICATION}
    failed = td.language_certification(
        True, [], [{"probe": "ROUND_TRIP", "case_id": "c01",
                    "outcome": "FAIL", "harness_digest": "h",
                    "generator_digest": "g", "runtime_identity_id": 1}],
        ["c01"], **base)
    assert failed.state == td.FAILED
    assert failed.code == td.FAILED_CERTIFICATION
    unsupported = td.language_certification(False, ["no binding"], [],
                                            ["c01"], **base)
    assert unsupported.code == td.UNSUPPORTED_LANGUAGE
    assert td.language_certification(
        True, [], [], ["c01"], harness_digest="h", generator_digest="g",
        runtime_identity_id=None, risk_tier=None).code == td.NO_RUNTIME


@pytest.mark.django_db
def test_no_certification_at_all(question, people, tmp_path):
    version = record(question, people, tmp_path)
    identity = certification.standin_identity("python")
    derived = td.certification_state(version, "python", identity)
    assert derived.state == td.NOT_CERTIFIED
    assert derived.code == td.NO_CERTIFICATION
    assert td.reason_codes(derived.reasons) == [td.NO_CERTIFICATION]
    assert td.certification_state(version, "python", None).code == \
        td.NO_RUNTIME


@pytest.mark.django_db
def test_reuse_by_content_address_names_the_header_of_v1(
        certified, question, people, tmp_path):
    v2 = record(question, people, tmp_path, name="v2", spec=spec_json(
        narrative="Count the entries equal to target (reworded)."))
    derived = state(v2)
    assert derived.state == td.CERTIFIED and derived.code is None
    header = LanguageCertification.objects.get(pk=derived.source)
    assert header.version_id == certified.pk and header.language == "python"


@pytest.mark.django_db
def test_another_versions_header_of_other_content_is_no_certification(
        certified, question, people, tmp_path):
    """E-07: v2 changed the suite; v1's header never certified v2."""
    v2 = record(question, people, tmp_path, name="v2",
                spec=spec_json(cases=CASES + [([4, 4], 4, 2)]))
    derived = state(v2)
    assert derived.state == td.NOT_CERTIFIED
    assert derived.code == td.NO_CERTIFICATION
    assert all("does not apply to version" in r for r in derived.reasons)


@pytest.mark.django_db
def test_an_environment_change_stales_the_versions_own_certification(
        certified, monkeypatch):
    monkeypatch.setattr(canonical_grading, "grader_digest", lambda: "e" * 64)
    derived = state(certified)
    assert derived.code == td.STALE_CERTIFICATION
    assert td.reason_codes(derived.reasons) == [td.STALE_CERTIFICATION]


@pytest.mark.django_db
def test_a_replaced_reference_is_stale_and_a_missing_one_is_named(
        certified, question, people):
    old = ReferenceSolution.objects.get(question=question, language="python",
                                        is_active=True)
    ReferenceSolution.objects.filter(pk=old.pk).update(is_active=False)
    assert state(certified).code == td.MISSING_REFERENCE
    add_reference(question, people, "python")
    assert state(certified).code == td.STALE_CERTIFICATION


@pytest.mark.django_db
def test_a_header_with_no_failing_rows_is_incomplete(question, people,
                                                     tmp_path):
    """A non-PASS header whose run recorded no FAIL probe (an interrupted
    run) is INCOMPLETE, not FAILED and not absent."""
    from groups import question_versions

    version = record(question, people, tmp_path)
    reference = add_reference(question, people, "python")
    identity = certification.standin_identity("python")
    spec, _ = question_versions.spec_for(version)
    LanguageCertification.objects.create(
        version=version, language="python", runtime_identity=identity,
        run_id=uuid.uuid4(), policy_version=td.CERT_POLICY_VERSION,
        reference=reference, reference_source_hash=reference.source_hash,
        evidence_digest="0" * 64, verdict="FAIL",
        blockers=["interrupted before the last probe"],
        recorded_by=people["author"],
        **certification.current_digests(version, spec, "python", "default"))
    derived = td.certification_state(version, "python", identity)
    assert derived.state == td.NOT_CERTIFIED
    assert derived.code == td.INCOMPLETE_CERTIFICATION


# ═════════════════════════════════════════════════════════════
# canonical_language_eligibility: version-level codes
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_eligibility_codes_before_any_approval(certified, question, people,
                                               tmp_path):
    eligible, reasons = td.canonical_language_eligibility(
        certified, "python", runtime_identity=standin())
    codes = td.reason_codes(reasons)
    assert not eligible
    assert td.STANDIN_ONLY in codes
    assert td.NOT_ACTIVATED in codes
    assert td.NOT_PUBLISHED in codes
    assert td.NO_PROMOTED_APPROVAL in codes
    assert all(isinstance(r, td.Reason) for r in reasons)
    assert all(r.startswith(td.STANDIN_LABEL) for r in reasons
               if r.code == td.STANDIN_ONLY)
    # The configured runtime: nothing observed in the test DB.
    _e, reasons = td.canonical_language_eligibility(certified, "python")
    assert td.NO_RUNTIME in td.reason_codes(reasons)
    # A superseded version is NOT_CURRENT.
    record(question, people, tmp_path, name="v2",
           spec=spec_json(cases=CASES + [([4, 4], 4, 2)]))
    _e, reasons = td.canonical_language_eligibility(certified, "python")
    assert td.NOT_CURRENT in td.reason_codes(reasons)
    # GR-124.
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_BLOCKED)
    _e, reasons = td.canonical_language_eligibility(certified, "python")
    assert td.STATUS_NOT_SERVABLE in td.reason_codes(reasons)
    # Unsupported / unknown languages.
    eligible, reasons = td.canonical_language_eligibility(certified, "cobol")
    assert not eligible and td.reason_codes(reasons) == [
        td.UNSUPPORTED_LANGUAGE]
    assert td.canonical_language_eligibility(None, "python")[1][0].code == \
        td.NO_VERSION


@pytest.mark.django_db
def test_eligibility_codes_name_the_approval_chain(question, people,
                                                   tmp_path,
                                                   django_user_model):
    """Approval present, not promoted; then an educational REJECT and a
    technical REJECT of the approved artifact — each coded by the
    sub-check that produced it (exact-sentence match, not substring)."""
    chain.pending(question)
    version, _ref, run, review, digest = chain.reviewed(question, people,
                                                        tmp_path)
    chain.approve(version, people, run, review, digest)
    VersionActivation.objects.create(question=question, version=version,
                                     activated_by=people["approver"],
                                     reason="g94 C codes test")
    _e, reasons = td.canonical_language_eligibility(version, "python")
    by_code = {}
    for reason in reasons:
        by_code.setdefault(reason.code, []).append(str(reason))
    assert any("has not been promoted" in r
               for r in by_code[td.NO_PROMOTED_APPROVAL]), by_code
    assert any("not ORACLE_VERIFIED" in r
               for r in by_code[td.NOT_ORACLE_VERIFIED]), by_code
    assert td.NOT_ACTIVATED not in by_code
    assert td.EDUCATIONAL_BLOCK not in by_code

    chain.educate(version, people, decision="reject", who="author",
                  notes="the statement is ambiguous")
    other = django_user_model.objects.create_user(
        username="g94c-second", password="pw", is_staff=True)
    chain.record_review(version, dict(people, second=other), run, digest,
                        who="second", decision="reject",
                        findings="case c03 duplicates c02")
    _e, reasons = td.canonical_language_eligibility(version, "python")
    codes = td.reason_codes(reasons)
    assert td.EDUCATIONAL_BLOCK in codes
    assert td.TECHNICAL_REJECTION in codes
    edu = [r for r in reasons if r.code == td.EDUCATIONAL_BLOCK]
    assert any("decided REJECT" in r for r in edu)
    tech = [r for r in reasons if r.code == td.TECHNICAL_REJECTION]
    assert any("REJECTED this exact artifact" in r for r in tech)
    # The decision is A's composition, unchanged: same sentences.
    assert {str(r) for r in reasons} >= set(
        authoring_evidence.canonical_promoted_approval_problems(
            version, using="default"))


@pytest.mark.django_db
def test_no_approval_is_coded(certified):
    assert not QuestionApproval.objects.exists()
    _e, reasons = td.canonical_language_eligibility(certified, "python")
    assert [r for r in reasons if r.code == td.NO_PROMOTED_APPROVAL]
    assert all(td.reason_code(r) != td.UNCODED for r in reasons)
