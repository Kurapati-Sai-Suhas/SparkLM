"""
QP-G87: authoring integrity — GR-102, GR-103, GR-104 and GR-105.

The QP-G86b.3 closeout tests (E1 through the real authoring commands, E3
through the real trust chain) live in `test_qpg86b_legacy_reseed_retired`,
beside the route witness map they feed.

Local/synthetic database only. Judge0 is replaced by an in-process stand-in
everywhere it would be reached, no LLM provider is constructed, and no
production alias is used.

Each section names the defect it holds closed. The RED evidence — every one
of these scenarios succeeding on 45c5410 — was recorded before the fix and
is kept with the QP-G87 report, not here: the interface that RED ran through
(`--quality-report`) no longer exists.

    GR-102  quality evidence is a recorded run bound to what it measured
    GR-103  a generated artifact is applied only to the question, batch and
            pre-image it was generated for, byte for byte
    GR-104  approval needs a recorded, independent, still-current review
    GR-105  a suite is authored only against a declared signature and
            contract, whatever any language's admission check says
"""

import ast
import datetime
import inspect
import json
import pathlib
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connections, transaction
from django.utils import timezone

from groups import (
    authoring_evidence, pre_image, provenance, question_artifact,
    reseed_authoring, reseed_generation,
)
from groups.conftest import (
    bound_approval, bound_manifest, bypassing_append_only, gate_report,
    recorded_quality_run, recorded_review, staff_account, write_slice,
)
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust
from groups.management.commands import expand_hidden_tests as expand_cmd
from groups.management.commands import question_review_record as record_cmd
from groups.models import (
    CodingPortal, OracleExecution, QualityRun, Question, QuestionApproval,
    QuestionReview, ReferenceSolution, RemediationAction, RemediationBatch,
    ReseedLedger, Topic,
)
from groups.test_approval_write_path import approval_connection

LANGUAGES = ("python", "javascript", "java", "c", "cpp")

SOLUTION = ("class Solution:\n"
            "    def solve(self, s: str) -> str:\n"
            "        return s.upper()\n")
CASES = [{"stdin": '["ab"]', "expected_output": "AB", "category": "typical"},
         {"stdin": '["cd"]', "expected_output": "CD", "category": "singleton"}]


# ═════════════════════════════════════════════════════════════
# Fixtures
# ═════════════════════════════════════════════════════════════

@pytest.fixture
def topic(db):
    portal = CodingPortal.objects.create(name="QPG87 Portal")
    row, _ = Topic.objects.get_or_create(
        name="QPG87Topic", defaults={"structure_type": "flat",
                                     "portal": portal})
    return row


@pytest.fixture
def approver(db):
    return staff_account("g87-approver")


@pytest.fixture
def reviewer(db):
    return staff_account("g87-reviewer")


def make_question(topic, pk=9870, **overrides):
    fields = dict(
        id=pk, title="Authoring integrity", content="Statement.",
        topic=topic, base_difficulty=1200.0,
        boilerplate_code={"python": "class Solution:\n"
                                    "    def solve(self, s: str): pass\n"},
        hidden_test_cases=json.loads(json.dumps(CASES)),
        hidden_wrapper_code={}, execution_contract_version="v3",
        status=Question.STATUS_PUBLISHED)
    fields.update(overrides)
    return Question.objects.create(**fields)


def canonical(question, approver, language="python", source=SOLUTION):
    row = ReferenceSolution.objects.create(question=question,
                                           language=language,
                                           source_code=source)
    row.submit_for_review()
    row.approve(by=approver)
    row.activate()
    row.refresh_from_db()
    return row


def record_evidence(question, reference, approver):
    for case in question.hidden_test_cases:
        for _ in range(question_artifact.REQUIRED_AGREEING_RUNS):
            provenance.record_execution(
                question=question, reference=reference, stdin=case["stdin"],
                produced_output=case["expected_output"],
                status=OracleExecution.STATUS_SUCCESS,
                execution_contract_version=question.execution_contract_version,
                executor={"operator": approver.username})


@pytest.fixture
def question(topic):
    return make_question(topic)


@pytest.fixture
def reference(question, approver):
    return canonical(question, approver)


@pytest.fixture
def evidence(question, reference, approver):
    record_evidence(question, reference, approver)
    return True


@pytest.fixture
def run(question, reference, evidence, approver):
    return recorded_quality_run(question, reference, recorded_by=approver)


def digest_of(question, reference, run_row):
    return trust.build(question, reference,
                       authoring_evidence.outcome_of(run_row),
                       using="default").digest()


def approve(question, approver, run_row, review_row, digest=None, *extra):
    question.refresh_from_db()
    reference = trust.resolve_reference(question)
    call_command("question_approve", "--question", str(question.pk),
                 "--operator", approver.username,
                 "--quality-run", str(run_row.pk),
                 "--review", str(review_row.pk),
                 "--digest", digest or digest_of(question, reference, run_row),
                 "--confirm", *extra, stdout=StringIO())
    return QuestionApproval.objects.get(question=question)


def refusal(callable_, *args, **kwargs):
    with pytest.raises(CommandError) as caught:
        callable_(*args, **kwargs)
    return str(caught.value)


# ═════════════════════════════════════════════════════════════
# GR-102 — quality evidence is a recorded run, bound to what it measured
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("command", ["question_review", "question_approve"])
def test_no_command_accepts_a_report_file_any_more(command):
    from django.core.management import load_command_class
    parser = load_command_class("groups", command).create_parser(
        "manage.py", command)
    options = {option for action in parser._actions
               for option in action.option_strings}
    assert "--quality-report" not in options
    assert "--quality-run" in options


@pytest.mark.django_db
def test_a_bound_run_and_an_independent_review_approve(
        question, reference, run, reviewer, approver):
    """The positive path: the evidence an approval now rests on."""
    review = recorded_review(question, reference, run, reviewer=reviewer)
    approval = approve(question, approver, run, review)
    assert approval.quality_run_id == run.pk
    assert approval.review_id == review.pk
    assert approval.reviewed_by_id == reviewer.pk
    assert approval.approved_by_id == approver.pk
    assert approval.quality_outcome == authoring_evidence.outcome_of(
        run).as_dict()


@pytest.mark.django_db
def test_a_run_with_no_mutation_campaign_is_refused(question, reference,
                                                    evidence, approver,
                                                    reviewer):
    """A missing campaign is not a pass — the hand-typed `[]` case."""
    empty = recorded_quality_run(question, reference, recorded_by=approver,
                                 mutant_results=[], tier1_kill_rate=1.0,
                                 tier2_kill_rate=1.0, verdict="PASS",
                                 blockers=[])
    review = recorded_review(question, reference, empty, reviewer=reviewer)
    message = refusal(approve, question, approver, empty, review)
    assert "missing mutation campaign is not a pass" in message
    assert not QuestionApproval.objects.exists()


def digested(rows):
    """Hand-built rows in the shape the gate records since QP-G88 (F-01):
    each with the digest of a synthetic mutant source."""
    return [dict(row, source_sha256=authoring_evidence.mutant_source_digest(
        "python", f"# synthetic mutant {row['identifier']}\n"))
        for row in rows]


@pytest.mark.django_db
@pytest.mark.parametrize("tier", [1, 2])
def test_a_run_missing_one_tier_is_refused(question, reference, evidence,
                                           approver, reviewer, tier):
    rows = digested([{"identifier": "only", "tier": 3 - tier,
                      "outcome": "KILLED", "killed_by_case": 1}])
    partial = recorded_quality_run(question, reference, recorded_by=approver,
                                   mutant_results=rows, tier1_kill_rate=1.0,
                                   tier2_kill_rate=1.0, verdict="PASS",
                                   blockers=[])
    problems = authoring_evidence.quality_run_problems(partial, question,
                                                       reference)
    assert any(f"no Tier-{tier} mutant was measured" in p for p in problems)


@pytest.mark.django_db
@pytest.mark.parametrize("rows,fragment", [
    ("not a list", "records no mutant results"),
    ([{"identifier": "a", "tier": 3, "outcome": "KILLED"}], "has tier 3"),
    ([{"identifier": "a", "tier": 1, "outcome": "MAGIC"}], "has outcome"),
    ([{"tier": 1, "outcome": "KILLED"}], "has no identifier"),
    ([{"identifier": "a", "tier": 1, "outcome": "KILLED"},
      {"identifier": "a", "tier": 2, "outcome": "KILLED"}], "recorded twice"),
    (["row"], "is not an object"),
])
def test_a_malformed_record_fails_closed(question, reference, evidence,
                                         approver, rows, fragment):
    bad = recorded_quality_run(question, reference, recorded_by=approver,
                               mutant_results=rows)
    problems = authoring_evidence.quality_run_problems(bad, question,
                                                       reference)
    assert any(fragment in problem for problem in problems), problems


@pytest.mark.django_db
def test_rates_that_disagree_with_their_own_results_are_refused(
        question, reference, evidence, approver):
    """Survivors recorded, but the stored rate typed as 1.0."""
    inflated = recorded_quality_run(
        question, reference, recorded_by=approver,
        report=gate_report(tier1=("t1",), tier2=("t2", "t3")))
    rows = list(inflated.mutant_results)
    rows[1] = dict(rows[1], outcome="SURVIVED")
    with bypassing_append_only():           # the database refuses it (0056)
        QualityRun.objects.filter(pk=inflated.pk).update(mutant_results=rows)
    inflated.refresh_from_db()
    problems = authoring_evidence.quality_run_problems(inflated, question,
                                                       reference)
    assert any("its own results give" in p for p in problems), problems


@pytest.mark.django_db
@pytest.mark.parametrize("field,value,fragment", [
    ("verdict", "FAIL", "did not pass"),
    ("blockers", ["floor"], "gate blocker"),
    ("binding_version", 99, "binding v99"),
    ("policy_version", "quality-gate/v0", "applied policy"),
])
def test_a_failing_or_foreign_version_run_is_refused(
        question, reference, evidence, approver, field, value, fragment):
    row = recorded_quality_run(question, reference, recorded_by=approver,
                               **{field: value})
    problems = authoring_evidence.quality_run_problems(row, question,
                                                       reference)
    assert any(fragment in problem for problem in problems), problems


@pytest.mark.django_db
def test_a_run_of_another_question_is_refused(topic, question, reference,
                                              evidence, approver, reviewer):
    other = make_question(topic, pk=9871)
    other_run = recorded_quality_run(other, canonical(other, approver),
                                     recorded_by=approver)
    # Since QP-G88 (0056) the database refuses a review of this question
    # that cites the other question's run, so the approval below is handed
    # the foreign run beside a legitimate review — the command must still
    # refuse the run itself.
    with pytest.raises(IntegrityError, match="which measured question"):
        with transaction.atomic():
            recorded_review(question, reference, other_run,
                            reviewer=reviewer)
    own_run = recorded_quality_run(question, reference, recorded_by=approver)
    review = recorded_review(question, reference, own_run, reviewer=reviewer)
    message = refusal(approve, question, approver, other_run, review)
    assert f"measured question {other.pk}, not {question.pk}" in message


@pytest.mark.django_db
@pytest.mark.parametrize("change,fragment", [
    ("suite", "the hidden-test suite"),
    ("expected", "the hidden-test suite"),
    ("category", "the hidden-test suite"),
    ("statement", "the statement"),
    ("contract", "the execution contract"),
    ("starter", "starters, wrappers or reference"),
    ("wrapper", "starters, wrappers or reference"),
])
def test_a_run_goes_stale_when_what_it_measured_changes(
        question, reference, run, change, fragment):
    assert authoring_evidence.quality_run_problems(run, question,
                                                   reference) == []
    cases = json.loads(json.dumps(question.hidden_test_cases))
    if change == "suite":
        cases.append({"stdin": '["ef"]', "expected_output": "EF"})
        question.hidden_test_cases = cases
    elif change == "expected":
        cases[0]["expected_output"] = "XY"
        question.hidden_test_cases = cases
    elif change == "category":
        cases[0]["category"] = "renamed"
        question.hidden_test_cases = cases
    elif change == "statement":
        question.content += " edited"
    elif change == "contract":
        question.execution_contract_version = "v1"
    elif change == "starter":
        question.boilerplate_code = dict(question.boilerplate_code,
                                         java="class Solution {}")
    else:
        question.hidden_wrapper_code = {"python": "# wrapper"}
    question.save()
    problems = authoring_evidence.quality_run_problems(run, question,
                                                       reference)
    assert any("STALE QUALITY RUN" in p and fragment in p for p in problems)


@pytest.mark.django_db
def test_a_run_goes_stale_when_the_reference_or_its_language_changes(
        question, reference, run, approver):
    reference.deactivate()
    replacement = canonical(question, approver, language="java",
                            source="class Solution {}")
    problems = authoring_evidence.quality_run_problems(run, question,
                                                       replacement)
    assert any(f"canonical reference is now {replacement.pk}" in p
               for p in problems)
    assert any("'python' reference; the canonical one is 'java'" in p
               for p in problems)


@pytest.mark.django_db
def test_a_reordered_suite_stales_its_run_under_binding_v3(question, reference,
                                                           run):
    """
    GR-112 (owner-approved, QP-G90) reverses the QP-G87 rule "a reorder is
    not drift": binding v3 binds the cases IN ORDER, because the order is
    what a learner and the gate meet (the first failing case is reported).
    """
    question.hidden_test_cases = list(reversed(question.hidden_test_cases))
    question.save()
    problems = authoring_evidence.quality_run_problems(run, question,
                                                       reference)
    assert any("STALE QUALITY RUN" in p and "hidden-test suite" in p
               for p in problems), problems


@pytest.mark.django_db
def test_approval_refuses_a_stale_run_even_with_a_fresh_review(
        question, reference, run, approver, reviewer):
    """The GREEN of RED r102d: evidence re-recorded, the run was not."""
    cases = question.hidden_test_cases + [{"stdin": '["ef"]',
                                           "expected_output": "EF"}]
    question.hidden_test_cases = cases
    question.save()
    record_evidence(question, reference, approver)
    review = recorded_review(question, reference, run, reviewer=reviewer)
    message = refusal(approve, question, approver, run, review)
    assert "STALE QUALITY RUN" in message


@pytest.mark.django_db
def test_promotion_refuses_a_run_that_went_stale_after_approval(
        question, reference, run, approver, reviewer):
    review = recorded_review(question, reference, run, reviewer=reviewer)
    approve(question, approver, run, review)
    question.content += " edited"
    question.save()
    message = refusal(call_command, "question_promote", "--question",
                      str(question.pk), "--operator", approver.username,
                      "--confirm", stdout=StringIO())
    assert "STALE APPROVAL" in message and "STALE QUALITY RUN" in message
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_promotion_refuses_a_legacy_approval_with_no_bound_evidence(
        question, reference, evidence, approver):
    """The GREEN of RED r104b: a typed verdict and a self-review."""
    typed = {"tier1_kill_rate": 1.0, "tier2_kill_rate": 1.0, "blockers": [],
             "mutant_identifiers": ["t1-a", "t2-b"]}
    QuestionApproval.objects.create(
        question=question, reference=reference,
        reference_source_hash=reference.source_hash,
        artifact_digest=trust.build(
            question, reference,
            question_artifact.QualityOutcome.from_mapping(typed),
            using="default").digest(),
        quality_outcome=typed, approved_by_id=approver.pk,
        approved_at=timezone.now())
    message = refusal(call_command, "question_promote", "--question",
                      str(question.pk), "--operator", approver.username,
                      "--confirm", stdout=StringIO())
    assert "names no recorded quality run" in message
    assert "names no recorded review" in message
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_promotion_refuses_a_substituted_frozen_verdict(
        question, reference, evidence, approver, reviewer):
    approval = bound_approval(question, reference, approver=approver,
                              reviewer=reviewer)
    with bypassing_append_only():  # GR-110 test-only
        QuestionApproval.objects.filter(pk=approval.pk).update(quality_outcome={
            "tier1_kill_rate": 1.0, "tier2_kill_rate": 1.0, "blockers": [],
            "mutant_identifiers": ["other"]})
    message = refusal(call_command, "question_promote", "--question",
                      str(question.pk), "--operator", approver.username,
                      "--confirm", stdout=StringIO())
    assert "has been substituted" in message
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_promotion_rechecks_the_binding_under_the_lock(
        question, reference, evidence, approver, reviewer, monkeypatch):
    """
    The preflight passes; then the binding drifts before the lock. Only the
    re-check UNDER the lock can see it — simulated by failing the second
    call to `quality_run_problems`.
    """
    bound_approval(question, reference, approver=approver, reviewer=reviewer)
    real = authoring_evidence.quality_run_problems
    calls = []

    def drifting(run_row, q, ref):
        calls.append(q.pk)
        return real(run_row, q, ref) if len(calls) == 1 else ["drifted"]

    monkeypatch.setattr(authoring_evidence, "quality_run_problems", drifting)
    message = refusal(call_command, "question_promote", "--question",
                      str(question.pk), "--operator", approver.username,
                      "--confirm", stdout=StringIO())
    assert "between preflight and write" in message and "drifted" in message
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED


# ── quality_gate --record ──────────────────────────────────────────

WRONG = "class Solution:\n    def solve(self, s: str) -> str:\n        return s\n"


def spec_for(tmp_path, question, name="spec.json"):
    path = tmp_path / name
    path.write_text(json.dumps({
        "question": question.pk,
        "input_contract": {"description": "one string"},
        "mutants": [
            {"identifier": "t1-a", "tier": 1, "description": "x",
             "source": WRONG},
            {"identifier": "t2-b", "tier": 2, "description": "y",
             "source": WRONG}]}), encoding="utf-8")
    return str(path)


def kill_every_mutant(monkeypatch):
    executed = []

    def stand_in(source, language, stdin=""):
        executed.append(stdin)
        return {"stdout": "WRONG", "status_id": 3}

    monkeypatch.setattr("groups.coding_views._run_on_judge0", stand_in)
    return executed


@pytest.mark.django_db
def test_record_refuses_a_structural_only_run(question, reference, approver,
                                              tmp_path, monkeypatch):
    executed = kill_every_mutant(monkeypatch)
    message = refusal(call_command, "quality_gate", "--question",
                      str(question.pk), "--operator", approver.username,
                      "--spec", spec_for(tmp_path, question),
                      "--structural-only", "--record", stdout=StringIO())
    assert "structural-only" in message
    assert executed == [] and not QualityRun.objects.exists()


@pytest.mark.django_db
def test_record_refuses_without_a_canonical_reference_before_any_run(
        question, approver, tmp_path, monkeypatch):
    executed = kill_every_mutant(monkeypatch)
    message = refusal(call_command, "quality_gate", "--question",
                      str(question.pk), "--operator", approver.username,
                      "--spec", spec_for(tmp_path, question), "--record",
                      stdout=StringIO())
    assert "no canonical reference" in message
    assert executed == [] and not QualityRun.objects.exists()


@pytest.mark.django_db
def test_record_on_production_needs_the_oracle_role_before_any_run(
        question, reference, approver, tmp_path, monkeypatch):
    executed = kill_every_mutant(monkeypatch)
    monkeypatch.setattr(
        ops, "describe_target",
        lambda alias: {"database": "neondb", "role": "learnlm_approve_rw",
                       "server_version": "17", "is_production": True})
    message = refusal(call_command, "quality_gate", "--question",
                      str(question.pk), "--operator", approver.username,
                      "--spec", spec_for(tmp_path, question), "--record",
                      "--confirm", stdout=StringIO())
    assert "not an authorized role" in message
    assert executed == [] and not QualityRun.objects.exists()


def test_the_quality_run_contract_is_the_oracle_role_and_append_only():
    assert ops.QUALITY_RUN_PROBE == (("groups_qualityrun", None, "INSERT"),)
    forbidden = set(ops.QUALITY_RUN_FORBIDDEN)
    for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
        assert ("groups_qualityrun", None, privilege) in forbidden
    for privilege in ("INSERT", "UPDATE", "DELETE"):
        assert ("groups_questionreview", None, privilege) in forbidden
        # Neither the approver nor the promoter may write a quality run, and
        # the promoter may not write a review either.
        for deny_list in (ops.APPROVAL_FORBIDDEN, ops.PROMOTION_FORBIDDEN):
            assert ("groups_qualityrun", None, privilege) in set(deny_list)
        assert ("groups_questionreview", None, privilege) in set(
            ops.PROMOTION_FORBIDDEN)
    for privilege in ("UPDATE", "DELETE"):
        assert ("groups_questionreview", None, privilege) in set(
            ops.APPROVAL_FORBIDDEN)
    for column in ("quality_run_id", "review_id"):
        assert ("groups_questionapproval", column, "UPDATE") in set(
            ops.PROMOTION_FORBIDDEN)
    assert set(ops.ORACLE_FORBIDDEN) <= forbidden
    source = inspect.getsource(
        __import__("groups.management.commands.quality_gate",
                   fromlist=["x"]))
    assert "ALLOWED_ORACLE_ROLES" in source
    assert "QUALITY_RUN_FORBIDDEN" in source


UNTESTABLE = ("GRANT CONNECT", "GRANT USAGE ON SCHEMA")


def _record_through(alias, question, approver, tmp_path):
    call_command("quality_gate", "--question", str(question.pk),
                 "--operator", approver.username,
                 "--spec", spec_for(tmp_path, question), "--record",
                 "--alias", alias, stdout=StringIO())


@pytest.mark.django_db(transaction=True)
def test_the_quality_run_grant_list_is_sufficient(question, reference,
                                                  approver, tmp_path,
                                                  monkeypatch):
    kill_every_mutant(monkeypatch)
    with approval_connection(ops.QUALITY_RUN_ROLE_GRANTS,
                             name="learnlm_oracle_rw") as alias:
        _record_through(alias, question, approver, tmp_path)
    assert QualityRun.objects.filter(question=question).count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("dropped", [
    grant for grant in ops.QUALITY_RUN_ROLE_GRANTS
    if not grant.startswith(UNTESTABLE)])
def test_every_quality_run_grant_is_necessary(dropped, question, reference,
                                              approver, tmp_path,
                                              monkeypatch):
    kill_every_mutant(monkeypatch)
    remaining = [g for g in ops.QUALITY_RUN_ROLE_GRANTS if g != dropped]
    with approval_connection(remaining, name="learnlm_oracle_rw") as alias:
        with pytest.raises(Exception):
            _record_through(alias, question, approver, tmp_path)
    assert not QualityRun.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_the_quality_run_role_cannot_approve_review_or_rewrite(
        question, reference, approver, tmp_path, monkeypatch):
    kill_every_mutant(monkeypatch)
    with approval_connection(ops.QUALITY_RUN_ROLE_GRANTS,
                             name="learnlm_oracle_rw") as alias:
        _record_through(alias, question, approver, tmp_path)
        for statement in (
                "UPDATE groups_qualityrun SET verdict = 'PASS'",
                "DELETE FROM groups_qualityrun",
                "INSERT INTO groups_questionreview (id) VALUES (1)",
                "INSERT INTO groups_questionapproval (id) VALUES (1)",
                "UPDATE groups_question SET content = 'x'"):
            with pytest.raises(Exception):
                with transaction.atomic(using=alias):
                    with connections[alias].cursor() as cursor:
                        cursor.execute(statement)


# ═════════════════════════════════════════════════════════════
# GR-104 — a recorded, independent, still-current review
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_approval_refuses_without_a_recorded_review(question, reference, run,
                                                    approver):
    digest = digest_of(question, reference, run)
    message = refusal(call_command, "question_approve", "--question",
                      str(question.pk), "--operator", approver.username,
                      "--quality-run", str(run.pk), "--review", "987654",
                      "--digest", digest, "--confirm", stdout=StringIO())
    assert "no recorded review" in message
    assert not QuestionApproval.objects.exists()


@pytest.mark.django_db
def test_the_reviewer_cannot_approve_their_own_review(question, reference,
                                                      run, approver):
    """An approval does not substitute for a review (four-eyes)."""
    own = recorded_review(question, reference, run, reviewer=approver)
    message = refusal(approve, question, approver, run, own)
    assert "recorded by the approving account" in message
    assert not QuestionApproval.objects.exists()


@pytest.mark.django_db
def test_the_database_refuses_a_self_reviewed_approval(question, reference,
                                                       run, approver):
    """DB CONSTRAINT witness, separate from the command's own check."""
    own = recorded_review(question, reference, run, reviewer=approver)
    with pytest.raises(IntegrityError), transaction.atomic():
        QuestionApproval.objects.create(
            question=question, reference=reference,
            reference_source_hash=reference.source_hash,
            artifact_digest=own.artifact_digest, quality_run=run, review=own,
            reviewed_by_id=approver.pk, approved_by_id=approver.pk,
            approved_at=timezone.now())
    with pytest.raises(IntegrityError), transaction.atomic():
        QuestionApproval.objects.create(
            question=question, reference=reference,
            reference_source_hash=reference.source_hash,
            artifact_digest=own.artifact_digest, quality_run=run, review=own,
            reviewed_by_id=None, approved_by_id=approver.pk,
            approved_at=timezone.now())


@pytest.mark.django_db
def test_a_rejecting_review_cannot_support_an_approval(question, reference,
                                                       run, approver,
                                                       reviewer):
    rejected = recorded_review(question, reference, run, reviewer=reviewer,
                               decision="REJECT", findings="case 2 is wrong")
    message = refusal(approve, question, approver, run, rejected)
    assert "REJECTED this artifact: case 2 is wrong" in message


@pytest.mark.django_db
def test_a_review_goes_stale_when_the_artifact_changes(question, reference,
                                                       run, approver,
                                                       reviewer):
    review = recorded_review(question, reference, run, reviewer=reviewer)
    # Oracle evidence is part of the artifact: a third agreeing run for every
    # case changes it without changing the suite, the statement or the run.
    record_evidence(question, reference, approver)
    message = refusal(approve, question, approver, run, review)
    assert "STALE REVIEW" in message


@pytest.mark.django_db
def test_a_review_of_another_run_or_question_is_refused(
        topic, question, reference, run, approver, reviewer):
    second = recorded_quality_run(question, reference, recorded_by=approver)
    review = recorded_review(question, reference, second, reviewer=reviewer)
    message = refusal(approve, question, approver, run, review)
    assert f"rests on quality run {second.pk}, not {run.pk}" in message

    other = make_question(topic, pk=9872)
    other_ref = canonical(other, approver)
    other_review = recorded_review(
        other, other_ref,
        recorded_quality_run(other, other_ref, recorded_by=approver),
        reviewer=reviewer)
    message = refusal(approve, question, approver, run, other_review)
    assert f"is of question {other.pk}" in message


@pytest.mark.django_db
def test_promotion_refuses_a_review_swapped_in_after_approval(
        question, reference, evidence, approver, reviewer):
    approval = bound_approval(question, reference, approver=approver,
                              reviewer=reviewer)
    rejected = recorded_review(question, reference, approval.quality_run,
                               reviewer=reviewer, decision="REJECT",
                               findings="no")
    with bypassing_append_only():  # GR-110 test-only
        QuestionApproval.objects.filter(pk=approval.pk).update(review=rejected)
    message = refusal(call_command, "question_promote", "--question",
                      str(question.pk), "--operator", approver.username,
                      "--confirm", stdout=StringIO())
    assert "REJECTED this artifact" in message


# ── question_review_record ────────────────────────────────────────

def record_review(question, reviewer, run_row, digest, decision="accept",
                  *extra):
    call_command("question_review_record", "--question", str(question.pk),
                 "--operator", reviewer.username,
                 "--quality-run", str(run_row.pk), "--digest", digest,
                 "--decision", decision, *extra, stdout=StringIO())


@pytest.mark.django_db
def test_recording_a_review_writes_one_bound_row(question, reference, run,
                                                 reviewer):
    digest = digest_of(question, reference, run)
    record_review(question, reviewer, run, digest, "accept", "--confirm")
    review = QuestionReview.objects.get()
    assert review.artifact_digest == digest
    assert review.quality_run_id == run.pk
    assert review.reviewer_id == reviewer.pk
    assert review.decision == QuestionReview.DECISION_ACCEPT
    artifact = trust.build(question, reference,
                           authoring_evidence.outcome_of(run))
    assert review.oracle_evidence_digest == \
        authoring_evidence.oracle_evidence_digest(artifact)
    assert review.suite_digest == authoring_evidence.suite_digest(question)
    assert not QuestionApproval.objects.exists()
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_recording_a_review_requires_confirmation_and_the_real_digest(
        question, reference, run, reviewer):
    digest = digest_of(question, reference, run)
    assert "--confirm" in refusal(record_review, question, reviewer, run,
                                  digest)
    assert "digest mismatch" in refusal(record_review, question, reviewer,
                                        run, "a" * 64, "accept", "--confirm")
    assert not QuestionReview.objects.exists()


@pytest.mark.django_db
def test_an_accepting_review_of_an_unapprovable_artifact_is_refused(
        question, reference, approver, reviewer):
    """No Oracle evidence: nothing an approval could rest on."""
    row = recorded_quality_run(question, reference, recorded_by=approver)
    digest = digest_of(question, reference, row)
    message = refusal(record_review, question, reviewer, row, digest,
                      "accept", "--confirm")
    assert "no successful oracle execution" in message
    assert not QuestionReview.objects.exists()


@pytest.mark.django_db
def test_a_rejection_is_recorded_with_findings_even_when_blocked(
        question, reference, approver, reviewer):
    row = recorded_quality_run(question, reference, recorded_by=approver)
    digest = digest_of(question, reference, row)
    assert "--findings" in refusal(record_review, question, reviewer, row,
                                   digest, "reject", "--confirm")
    record_review(question, reviewer, row, digest, "reject", "--confirm",
                  "--findings", "no Oracle evidence yet")
    assert QuestionReview.objects.get().decision == "REJECT"


@pytest.mark.django_db
def test_a_review_names_a_run_of_its_own_question(topic, question, reference,
                                                  run, approver, reviewer):
    other = make_question(topic, pk=9873)
    other_run = recorded_quality_run(other, canonical(other, approver),
                                     recorded_by=approver)
    message = refusal(record_review, question, reviewer, other_run, "0" * 64,
                      "accept", "--confirm")
    assert "is not a recorded run of question" in message


@pytest.mark.django_db
def test_recording_a_review_on_production_needs_the_approval_role(
        question, reference, run, reviewer, monkeypatch):
    monkeypatch.setattr(
        ops, "describe_target",
        lambda alias: {"database": "neondb", "role": "learnlm_oracle_rw",
                       "server_version": "17", "is_production": True})
    message = refusal(record_review, question, reviewer, run, "0" * 64,
                      "accept", "--confirm")
    assert "not an authorized role" in message


def test_the_review_command_names_its_role_probe_and_deny_list():
    source = inspect.getsource(record_cmd)
    for name in ("ALLOWED_APPROVAL_ROLES", "REVIEW_RECORD_PROBE",
                 "REVIEW_RECORD_FORBIDDEN"):
        assert name in source
    assert ops.REVIEW_RECORD_PROBE == (
        ("groups_questionreview", None, "INSERT"),)
    for privilege in ("UPDATE", "DELETE"):
        assert ("groups_questionreview", None, privilege) in set(
            ops.REVIEW_RECORD_FORBIDDEN)
    assert ("groups_qualityrun", None, "INSERT") in set(
        ops.REVIEW_RECORD_FORBIDDEN)


def test_the_review_command_writes_only_its_own_row():
    tree = ast.parse(inspect.getsource(record_cmd))
    writes = [node for node in ast.walk(tree)
              if isinstance(node, ast.Call)
              and isinstance(node.func, ast.Attribute)
              and node.func.attr in ("save", "create", "update", "delete",
                                     "bulk_create", "get_or_create")]
    assert len(writes) == 1 and writes[0].func.attr == "save"
    assert any(k.arg == "using" for k in writes[0].keywords)
    assigned = {target.attr for node in ast.walk(tree)
                if isinstance(node, ast.Assign) for target in node.targets
                if isinstance(target, ast.Attribute)}
    assert not assigned & {"trust_state", "status", "content",
                           "hidden_test_cases", "boilerplate_code"}


def _review_through(alias, question, reviewer, run_row, digest):
    call_command("question_review_record", "--question", str(question.pk),
                 "--operator", reviewer.username,
                 "--quality-run", str(run_row.pk), "--digest", digest,
                 "--decision", "accept", "--confirm", "--alias", alias,
                 stdout=StringIO())


@pytest.mark.django_db(transaction=True)
def test_the_review_grant_list_is_sufficient(question, reference, run,
                                             reviewer):
    digest = digest_of(question, reference, run)
    with approval_connection(ops.REVIEW_RECORD_ROLE_GRANTS) as alias:
        _review_through(alias, question, reviewer, run, digest)
    assert QuestionReview.objects.count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("dropped", [
    grant for grant in ops.REVIEW_RECORD_ROLE_GRANTS
    if not grant.startswith(UNTESTABLE)])
def test_every_review_grant_is_necessary(dropped, question, reference, run,
                                         reviewer):
    digest = digest_of(question, reference, run)
    remaining = [g for g in ops.REVIEW_RECORD_ROLE_GRANTS if g != dropped]
    with approval_connection(remaining) as alias:
        with pytest.raises(Exception):
            _review_through(alias, question, reviewer, run, digest)
    assert not QuestionReview.objects.exists()


@pytest.mark.django_db
def test_runs_and_reviews_are_append_only(question, reference, run,
                                          reviewer):
    from django.core.exceptions import ValidationError
    review = recorded_review(question, reference, run, reviewer=reviewer)
    for row in (run, review):
        with pytest.raises(ValidationError, match="append-only"):
            row.save()


@pytest.mark.django_db
def test_the_database_refuses_a_rejection_without_findings(
        question, reference, run, reviewer):
    with pytest.raises(IntegrityError), transaction.atomic():
        recorded_review(question, reference, run, reviewer=reviewer,
                        decision="REJECT", findings="")


# ═════════════════════════════════════════════════════════════
# GR-105 — a suite is bound to a declared signature and contract
# ═════════════════════════════════════════════════════════════

REAL_PLACEHOLDER = {
    "python": "class Solution:\n    def solve(self, *args, **kwargs):\n"
              "        pass",
    "java": "class Solution {\n    public void solve() {\n    }\n}",
}
#: Illustrative stubs only: JavaScript, C and C++ have no real placeholder
#: template in this repository.
LANGUAGE_STUBS = dict(REAL_PLACEHOLDER, **{
    "javascript": "class Solution {\n  solve(...args) {\n  }\n}\n",
    "c": "#include <stdio.h>\nint main(void) {\n    return 0;\n}\n",
    "cpp": "#include <iostream>\nint main() {\n    return 0;\n}\n",
})
DECLARED = ("class Solution:\n    def solve(self, x: int) -> int:\n"
            "        pass\n")
STATEMENT_TEXT = "<p>Return x.</p>"


def placeholder(topic, pk, boilerplate, **overrides):
    fields = dict(id=pk, title="Placeholder", topic=topic,
                  base_difficulty=1200.0,
                  content=f"<p>{Question.PLACEHOLDER_MARKER} Placeholder</p>",
                  boilerplate_code=boilerplate, hidden_test_cases=[],
                  hidden_wrapper_code={}, execution_contract_version="v1",
                  status=Question.STATUS_DRAFT)
    fields.update(overrides)
    return Question.objects.create(**fields)


def frozen(question, staff, key):
    batch = RemediationBatch.objects.create(batch_key=key, purpose="g87",
                                            created_by=staff)
    pre_image.capture(batch, question, staff)
    pre_image.freeze(batch, staff)
    return batch


def expand(batch, question, staff, tmp_path, stdin="5\n", expected="5",
           *extra):
    plan = tmp_path / f"plan-{question.pk}.json"
    plan.write_text(json.dumps({
        "question": question.pk, "labels": {},
        "additions": [{"stdin": stdin, "expected_output": expected,
                       "category": "basic"}]}), encoding="utf-8")
    out = StringIO()
    call_command("expand_hidden_tests", "--batch", batch.batch_key,
                 "--question", str(question.pk), "--plan", str(plan),
                 "--reason", "g87", "--operator", staff.username, "--local",
                 *extra, stdout=out)
    return out.getvalue()


@pytest.fixture
def admit_everything(monkeypatch):
    """Every language's admission check says yes — Java included."""
    monkeypatch.setattr(expand_cmd.Command, "_check_executable",
                        lambda self, question, proposed, existing: None)


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_the_placeholder_is_refused_with_no_language_check_at_all(
        topic, approver, tmp_path, admit_everything, language):
    """GREEN of RED r105, one language at a time (E2 at test level)."""
    question = placeholder(topic, 9900 + LANGUAGES.index(language), {
        "python": REAL_PLACEHOLDER["python"],
        language: LANGUAGE_STUBS[language]})
    batch = frozen(question, approver, f"g87-lang-{language}")
    message = refusal(expand, batch, question, approver, tmp_path)
    assert "no signature is declared" in message
    assert "PENDING" in message
    question.refresh_from_db()
    assert question.hidden_test_cases == []


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_a_declared_question_admits_cases_in_every_language_it_carries(
        topic, approver, tmp_path, language):
    """
    The guard does not refuse a properly declared question, whatever other
    language it carries. Admission still runs per language afterwards; what
    each language does with the case is suite_admission's business.
    """
    from groups.test_qpg86b_legacy_reseed_retired import FIVE_STARTERS
    question = placeholder(topic, 9910 + LANGUAGES.index(language), {
        "python": DECLARED, language: FIVE_STARTERS[language]},
        content="<p>A real statement.</p>")
    batch = frozen(question, approver, f"g87-real-{language}")
    record = pre_image.require_pre_image(batch, question)
    assert reseed_authoring.suite_authoring_blockers(
        question, batch, record) == []


@pytest.mark.django_db
def test_a_signature_out_of_band_is_a_discrepancy_not_a_declaration(
        topic, approver, tmp_path, admit_everything):
    """A signature that appeared without SIGNATURE_DECLARATION is refused."""
    question = placeholder(topic, 9921, dict(REAL_PLACEHOLDER))
    batch = frozen(question, approver, "g87-oob")
    Question.objects.filter(pk=question.pk).update(
        boilerplate_code=dict(REAL_PLACEHOLDER, python=DECLARED))
    question.refresh_from_db()
    message = refusal(expand, batch, question, approver, tmp_path)
    assert "audit trail disagree" in message


@pytest.mark.django_db
def test_a_live_suite_refuses_a_signature_changed_since_the_freeze(
        topic, approver, tmp_path, admit_everything):
    question = placeholder(
        topic, 9922, {"python": DECLARED}, content="<p>Real.</p>",
        hidden_test_cases=[{"stdin": "1\n", "expected_output": "1"}])
    batch = frozen(question, approver, "g87-moved")
    Question.objects.filter(pk=question.pk).update(boilerplate_code={
        "python": "class Solution:\n    def solve(self, x: int, y: int):\n"
                  "        pass\n"})
    question.refresh_from_db()
    message = refusal(expand, batch, question, approver, tmp_path)
    assert "signature changed since batch" in message


@pytest.mark.django_db
def test_a_live_suite_refuses_an_unmigrated_contract_change(
        topic, approver, tmp_path, admit_everything):
    question = placeholder(
        topic, 9923, {"python": DECLARED}, content="<p>Real.</p>",
        hidden_test_cases=[{"stdin": "1\n", "expected_output": "1"}])
    batch = frozen(question, approver, "g87-contract")
    Question.objects.filter(pk=question.pk).update(
        execution_contract_version="v3")
    question.refresh_from_db()
    message = refusal(expand, batch, question, approver, tmp_path)
    assert "no CONTRACT_MIGRATION" in message


@pytest.mark.django_db
def test_an_unsupported_contract_is_refused(topic, approver, tmp_path,
                                            admit_everything):
    question = placeholder(topic, 9924, {"python": DECLARED},
                           content="<p>Real.</p>",
                           execution_contract_version="v9")
    batch = frozen(question, approver, "g87-v9")
    assert "not supported" in refusal(expand, batch, question, approver,
                                      tmp_path)


@pytest.mark.django_db
@pytest.mark.parametrize("language", ["c", "cpp"])
def test_no_c_or_cpp_signature_is_invented(topic, approver, tmp_path,
                                           admit_everything, language):
    """A question with only a C or C++ program declares no signature (GR-90)."""
    question = placeholder(topic, 9930 + (language == "cpp"),
                           {language: LANGUAGE_STUBS[language]},
                           content="<p>Real.</p>")
    batch = frozen(question, approver, f"g87-only-{language}")
    assert "no signature is declared" in refusal(expand, batch, question,
                                                 approver, tmp_path)


def declared_through_the_real_commands(topic, staff, tmp_path, pk, key):
    """A reseed candidate taken to CONTRACT_SET by the three real writers."""
    question = placeholder(topic, pk, dict(REAL_PLACEHOLDER))
    batch = frozen(question, staff, key)
    common = ("--batch", batch.batch_key, "--question", str(question.pk),
              "--reason", "g87", "--operator", staff.username, "--local",
              "--apply")
    # Both writers apply only a manifest-bound artifact (QP-G88, F-03).
    directory = pathlib.Path(write_slice(tmp_path / f"artifact-{pk}",
                                         question, STATEMENT_TEXT, DECLARED,
                                         batch=batch))
    manifest = str(directory / f"{pk}.manifest.json")
    call_command("reseed_statement", "--content-file",
                 str(directory / f"{pk}.statement.html"),
                 "--manifest", manifest,
                 "--expect-digest", pre_image.live_digest(question), *common,
                 stdout=StringIO())
    question.refresh_from_db()
    call_command("declare_signature", "--source-file",
                 str(directory / f"{pk}.starter.py"),
                 "--manifest", manifest,
                 "--expect-digest", pre_image.live_digest(question), *common,
                 stdout=StringIO())
    question.refresh_from_db()
    call_command("reseed_contract", "--expect-digest",
                 pre_image.live_digest(question), *common, stdout=StringIO())
    question.refresh_from_db()
    return question, batch


@pytest.mark.django_db
def test_a_signature_that_implies_no_contract_is_refused(
        topic, approver, tmp_path, admit_everything, monkeypatch):
    question, batch = declared_through_the_real_commands(
        topic, approver, tmp_path, 9925, "g87-no-target")
    assert "DRY RUN" in expand(batch, question, approver, tmp_path)
    monkeypatch.setattr(reseed_authoring, "contract_target",
                        lambda q: (None, "UNKNOWN"))
    assert "implies no supported contract" in refusal(
        expand, batch, question, approver, tmp_path)


@pytest.mark.django_db
def test_a_contract_moved_after_contract_set_is_a_discrepancy(
        topic, approver, tmp_path, admit_everything):
    """
    The case a separate "contract != intended" branch would cover. It is
    refused already, by `derive_stage`'s discrepancy, which is why that
    branch was removed rather than kept as a guard nothing could reach.
    """
    question, batch = declared_through_the_real_commands(
        topic, approver, tmp_path, 9926, "g87-moved-contract")
    other = "v3" if question.execution_contract_version != "v3" else "v1"
    Question.objects.filter(pk=question.pk).update(
        execution_contract_version=other)
    question.refresh_from_db()
    message = refusal(expand, batch, question, approver, tmp_path)
    assert "audit trail disagree" in message
    assert "CONTRACT_DECLARATION was recorded" in message


def test_the_guard_runs_before_the_plan_and_the_state_is_reproved_under_the_lock():  # noqa: E501
    """Since QP-G88 (F-08/F-09) the lock re-proves the WHOLE state instead of
    re-running the guard; the behaviour is tested in test_expand_hidden_tests
    (a signature flipped, and a suite written, between plan and lock)."""
    tree = ast.parse(inspect.getsource(expand_cmd.Command))
    functions = {node.name: node for node in ast.walk(tree)
                 if isinstance(node, ast.FunctionDef)}

    def calls(function):
        return [node for node in ast.walk(functions[function])
                if isinstance(node, ast.Call)
                and getattr(node.func, "attr", "") == "_require_declared"]

    assert calls("handle") and not calls("_apply")
    handle = inspect.getsource(expand_cmd.Command.handle)
    assert handle.index("_require_declared") < handle.index("_read_plan")
    atomic = next(node for node in ast.walk(functions["_apply"])
                  if isinstance(node, ast.With))
    assert "question_state(locked) != before_state" in ast.unparse(atomic)


def test_the_guard_consults_no_language_admission():
    source = inspect.getsource(reseed_authoring.suite_authoring_blockers)
    for name in ("suite_admission", "check_case", "language_contract",
                 "java"):
        assert name not in source.split('"""', 2)[-1], name


# ═════════════════════════════════════════════════════════════
# GR-103 — a generated artifact is bound to its question, batch, pre-image
# ═════════════════════════════════════════════════════════════

ORCHESTRATE_APPLY = ("--apply", "--confirm", "--statement-alias", "default",
                     "--signature-alias", "default")


def orchestrate(batch, staff, directory):
    call_command("reseed_orchestrate", "--batch", batch.batch_key,
                 "--operator", staff.username, "--local", "--content-dir",
                 directory, *ORCHESTRATE_APPLY, stdout=StringIO())


def untouched(question):
    question.refresh_from_db()
    assert Question.PLACEHOLDER_MARKER in question.content
    assert not RemediationAction.objects.filter(question=question).exists()
    row = ReseedLedger.objects.get(question=question)
    assert row.stage == ReseedLedger.STAGE_FAILED
    return row.last_error


@pytest.fixture
def stub(topic):
    return placeholder(topic, 9940, {"python": REAL_PLACEHOLDER["python"]})


@pytest.fixture
def stub_batch(stub, approver):
    return frozen(stub, approver, "g87-slice")


@pytest.mark.django_db
def test_a_bound_artifact_is_applied(tmp_path, stub, stub_batch, approver):
    orchestrate(stub_batch, approver,
                write_slice(tmp_path / "s", stub, STATEMENT_TEXT, DECLARED))
    stub.refresh_from_db()
    assert stub.content == STATEMENT_TEXT
    assert stub.boilerplate_code["python"] == DECLARED


@pytest.mark.django_db
def test_the_generators_own_output_is_applied_end_to_end(tmp_path, topic,
                                                         approver):
    """Real generation (fixed provider, no LLM) -> real orchestration."""
    from groups.test_reseed_generation import (
        GOOD_STARTER, GOOD_STATEMENT, SPECIFICATION, FixedProvider,
        make_candidate,
    )
    question = make_candidate(topic, question_id=9880)
    batch = frozen(question, approver, "g87-generated")
    spec = reseed_generation.build_spec(question, specification=SPECIFICATION,
                                        batch=batch)
    provider = FixedProvider()
    out_dir = tmp_path / "generated"
    manifest = reseed_generation.write_artifacts(
        out_dir, spec, reseed_generation.generate(spec, provider), provider)
    assert manifest["manifest_schema_version"] == 2
    assert manifest["language"] == "python"
    orchestrate(batch, approver, str(out_dir))
    question.refresh_from_db()
    assert question.content == GOOD_STATEMENT
    assert question.boilerplate_code["python"] == GOOD_STARTER


@pytest.mark.django_db
@pytest.mark.parametrize("override,fragment", [
    ({"batch_key": "another-batch"}, "generated for batch"),
    ({"question_id": 1}, "is for question 1"),
    ({"input_digest": "0" * 64}, "not the pre-image this batch froze"),
    ({"language": "java"}, "signature declaration writes 'python' only"),
    ({"execution_contract_version": "v3"}, "generated under contract"),
    ({"manifest_schema_version": 1}, "manifest schema v1"),
    ({"applicable": False}, "not applicable"),
    ({"frozen_batch": False}, "not applicable"),
    ({"status": "REJECTED"}, "manifest status is REJECTED"),
    ({"provider": " "}, "does not identify its provider"),
    ({"generator_version": ""}, "does not identify its generator_version"),
    ({"statement_sha256": "nothex"}, "is not a sha256"),
    ({"generated_at": "yesterday"}, "not a timezone-aware"),
    ({"generated_at": "2020-01-01T00:00:00+00:00"},
     "generated before the batch froze"),
    ({"generated_at": "2999-01-01T00:00:00+00:00"}, "in the future"),
    ({"outputs": {"statement": "../x.html", "starter": "y.py"}},
     "only {"),
    ({"input_digest": None}, "'input_digest' is missing"),
    ({"question_id": "9940"}, "'question_id' is missing or not a int"),
    ({"applicable": 1}, "'applicable' is missing or not a bool"),
    ({"artifact_digest": "a" * 64}, "the pair is stale or mixed"),
])
def test_an_unbound_manifest_is_never_applied(tmp_path, stub, stub_batch,
                                              approver, override, fragment):
    directory = write_slice(tmp_path / "s", stub, STATEMENT_TEXT, DECLARED,
                            **override)
    orchestrate(stub_batch, approver, directory)
    assert fragment in untouched(stub)


@pytest.mark.django_db
def test_no_manifest_and_a_broken_manifest_are_never_applied(
        tmp_path, stub, stub_batch, approver):
    directory = write_slice(tmp_path / "a", stub, STATEMENT_TEXT, DECLARED,
                            manifest=False)
    orchestrate(stub_batch, approver, directory)
    assert "no generation manifest" in untouched(stub)

    directory = write_slice(tmp_path / "b", stub, STATEMENT_TEXT, DECLARED)
    (tmp_path / "b" / f"{stub.pk}.manifest.json").write_text(
        "{not json", encoding="utf-8")
    orchestrate(stub_batch, approver, directory)
    assert "is not valid JSON" in untouched(stub)


@pytest.mark.django_db
@pytest.mark.parametrize("which", ["statement", "starter"])
def test_a_file_altered_after_generation_is_never_applied(
        tmp_path, stub, stub_batch, approver, which):
    directory = write_slice(tmp_path / "s", stub, STATEMENT_TEXT, DECLARED)
    name = (f"{stub.pk}.statement.html" if which == "statement"
            else f"{stub.pk}.starter.py")
    (tmp_path / "s" / name).write_text(
        "<p>Not generated.</p>" if which == "statement" else
        DECLARED.replace("x: int", "y: int"), encoding="utf-8")
    orchestrate(stub_batch, approver, directory)
    assert f"the {which} file is not the one" in untouched(stub)


@pytest.mark.django_db
def test_a_manifest_of_another_question_copied_beside_this_one_is_refused(
        tmp_path, topic, stub, stub_batch, approver):
    other = placeholder(topic, 9941, {"python": REAL_PLACEHOLDER["python"]})
    frozen(other, approver, "g87-other")
    foreign = bound_manifest(other, STATEMENT_TEXT, DECLARED)
    directory = write_slice(tmp_path / "s", stub, STATEMENT_TEXT, DECLARED,
                            manifest=False)
    (tmp_path / "s" / f"{stub.pk}.manifest.json").write_text(
        json.dumps(foreign), encoding="utf-8")
    orchestrate(stub_batch, approver, directory)
    message = untouched(stub)
    assert f"is for question {other.pk}" in message


#: Where the swap lands decides which check refuses it (QP-G88, F-03). On
#: disk, the writer's own manifest re-validation sees a file that is not the
#: one generated. Only in memory (the file read differs from the file
#: validated, then is restored), the final check on the text the writer
#: HOLDS refuses it — that check is the TOCTOU guard proper.
SWAP_REFUSALS = {
    True: "file is not the one that was generated",
    False: "not the {role} that was validated",
}


@pytest.mark.django_db
@pytest.mark.parametrize("on_disk", [True, False])
def test_toctou_a_statement_swapped_after_validation_is_refused_by_the_writer(
        tmp_path, stub, stub_batch, approver, monkeypatch, on_disk):
    """
    The orchestrator validates the manifest; then the statement the writer
    reads is not that one. The writer refuses either way, and writes nothing.
    """
    from groups.management.commands import reseed_statement as statement_cmd
    directory = write_slice(tmp_path / "s", stub, STATEMENT_TEXT, DECLARED)
    real = statement_cmd.Command._read_statement

    def swapped(self, path):
        if on_disk:
            pathlib.Path(path).write_text("<p>Swapped in.</p>",
                                          encoding="utf-8")
            return real(self, path)
        return "<p>Swapped in.</p>"

    monkeypatch.setattr(statement_cmd.Command, "_read_statement", swapped)
    orchestrate(stub_batch, approver, directory)
    assert SWAP_REFUSALS[on_disk].format(role="statement") in untouched(stub)


@pytest.mark.django_db
@pytest.mark.parametrize("on_disk", [True, False])
def test_toctou_a_starter_swapped_after_validation_is_refused_by_the_writer(
        tmp_path, stub, stub_batch, approver, monkeypatch, on_disk):
    from groups.management.commands import declare_signature as signature_cmd
    directory = write_slice(tmp_path / "s", stub, STATEMENT_TEXT, DECLARED)
    real = signature_cmd.Command._read_source
    other = DECLARED.replace("x: int", "z: int")

    def swapped(self, path):
        if on_disk:
            pathlib.Path(path).write_text(other, encoding="utf-8")
            return real(self, path)
        return other

    monkeypatch.setattr(signature_cmd.Command, "_read_source", swapped)
    orchestrate(stub_batch, approver, directory)
    stub.refresh_from_db()
    assert stub.content == STATEMENT_TEXT           # stage 1 landed
    assert stub.boilerplate_code["python"] == REAL_PLACEHOLDER["python"]
    row = ReseedLedger.objects.get(question=stub)
    assert row.stage == ReseedLedger.STAGE_FAILED
    assert SWAP_REFUSALS[on_disk].format(role="starter") in row.last_error


@pytest.mark.django_db
def test_the_writers_verify_the_manifest_digest_directly(tmp_path, stub,
                                                         stub_batch, approver):
    """
    A file that is not the one the manifest generated is refused by the
    writer itself, run directly (QP-G88, F-03 — was `--content-sha256`).
    """
    directory = pathlib.Path(write_slice(tmp_path / "s", stub,
                                         STATEMENT_TEXT, DECLARED))
    other = tmp_path / "other.html"
    other.write_text("<p>Not what was generated.</p>", encoding="utf-8")
    message = refusal(
        call_command, "reseed_statement", "--batch", stub_batch.batch_key,
        "--question", str(stub.pk), "--content-file", str(other),
        "--manifest", str(directory / f"{stub.pk}.manifest.json"),
        "--expect-digest", pre_image.live_digest(stub), "--reason", "x",
        "--operator", approver.username, "--local", stdout=StringIO())
    assert "not the statement that was validated" in message
    stub.refresh_from_db()
    assert Question.PLACEHOLDER_MARKER in stub.content


@pytest.mark.django_db
def test_stage_two_refuses_a_starter_generated_for_another_statement(
        tmp_path, stub, stub_batch, approver, monkeypatch):
    """
    Stage 1 lands, stage 2 fails; the operator then regenerates and resumes
    with a NEW pair. Its starter was generated for a statement that is not
    the one in the database, so stage 2 refuses it.
    """
    with monkeypatch.context() as patched:
        patched.setattr(reseed_authoring, "validate_signature",
                        lambda *a, **k: ["refused for the test"])
        orchestrate(stub_batch, approver,
                    write_slice(tmp_path / "first", stub, STATEMENT_TEXT,
                                DECLARED))
    stub.refresh_from_db()
    assert stub.content == STATEMENT_TEXT
    assert ReseedLedger.objects.get(question=stub).stage == \
        ReseedLedger.STAGE_FAILED

    orchestrate(stub_batch, approver,
                write_slice(tmp_path / "second", stub,
                            "<p>A regenerated statement.</p>", DECLARED))
    stub.refresh_from_db()
    assert stub.boilerplate_code["python"] == REAL_PLACEHOLDER["python"]
    row = ReseedLedger.objects.get(question=stub)
    assert row.stage == ReseedLedger.STAGE_FAILED
    assert "the starter belongs to another statement" in row.last_error


@pytest.mark.django_db
def test_a_question_that_moved_after_the_freeze_receives_nothing(
        tmp_path, stub, stub_batch, approver):
    """
    The manifest is bound to the FROZEN pre-image, and stage 1 hands the
    writer that digest — not one read from the live row. A question edited
    after the freeze is therefore refused by the writer, even though the
    manifest itself is perfectly valid.
    """
    directory = write_slice(tmp_path / "s", stub, STATEMENT_TEXT, DECLARED)
    Question.objects.filter(pk=stub.pk).update(
        hidden_wrapper_code={"python": "# edited after the freeze"})
    orchestrate(stub_batch, approver, directory)
    assert "has moved since" in untouched(stub)


def test_the_orchestrator_hands_the_validated_manifest_to_the_writers():
    """Since QP-G88 (F-03) the writers re-verify the manifest themselves, so
    the orchestrator hands them its path rather than two loose digests."""
    from groups.management.commands import reseed_orchestrate
    source = inspect.getsource(reseed_orchestrate.Command._run)
    assert source.count("manifest=str(plan[") == 2
    assert source.count("reseed_generation.manifest_filename(") == 2
    assert "content_sha256" not in source and "source_sha256" not in source
    assert 'expect_digest=manifest["input_digest"]' in source
    assert source.count("self._require_bound(") == 2


def test_the_writers_do_not_import_the_generator():
    from groups.management.commands import declare_signature, reseed_statement
    for module in (reseed_statement, declare_signature):
        assert "reseed_generation" not in inspect.getsource(module)


def test_the_manifest_records_what_the_writer_checks():
    source = inspect.getsource(reseed_generation.build_manifest)
    for key in ("statement_sha256", "starter_sha256", "language",
                "execution_contract_version", "input_digest", "batch_key",
                "generator_version", "prompt_template_version", "provider",
                "provider_version", "generated_at"):
        assert f'"{key}"' in source, key
    assert reseed_generation.MANIFEST_SCHEMA_VERSION == 2


def test_application_names_only_two_files_per_question():
    assert reseed_generation.expected_outputs(7) == {
        "statement": "7.statement.html", "starter": "7.starter.py"}


@pytest.mark.django_db
def test_application_problems_never_reads_a_file_before_the_manifest_passes(
        tmp_path, stub, stub_batch, monkeypatch):
    """A refused manifest returns before any artifact is opened."""
    opened = []
    real = type(tmp_path).read_text

    def spy(self, *args, **kwargs):
        opened.append(self.name)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(type(tmp_path), "read_text", spy)
    problems, texts = reseed_generation.application_problems(
        bound_manifest(stub, STATEMENT_TEXT, DECLARED, batch_key="x"),
        question=stub, batch=stub_batch,
        record=pre_image.require_pre_image(stub_batch, stub),
        content_dir=tmp_path)
    assert problems and texts == {} and opened == []


@pytest.mark.django_db
def test_a_manifest_generated_exactly_at_the_freeze_is_accepted(
        tmp_path, stub, stub_batch):
    write_slice(tmp_path / "s", stub, STATEMENT_TEXT, DECLARED)
    manifest = bound_manifest(
        stub, STATEMENT_TEXT, DECLARED,
        generated_at=stub_batch.frozen_at.isoformat())
    problems, texts = reseed_generation.application_problems(
        manifest, question=stub, batch=stub_batch,
        record=pre_image.require_pre_image(stub_batch, stub),
        content_dir=tmp_path / "s",
        now=stub_batch.frozen_at + datetime.timedelta(seconds=1))
    assert problems == [] and set(texts) == {"statement", "starter"}


# ═════════════════════════════════════════════════════════════
# Added after the first mutation campaign (QP-G87, run 1): each test below
# isolates a check that 10 surviving mutants showed no test isolated. The
# survivor ids are those in the QP-G87 report, section 11.
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_q06_a_run_recorded_against_another_reference_revision(
        question, reference, run):
    """Only the hash check can see a run whose recorded revision differs
    while the binding (computed from the live reference) still matches."""
    with bypassing_append_only():           # the database refuses it (0056)
        QualityRun.objects.filter(pk=run.pk).update(
            reference_source_hash="f" * 64)
    run.refresh_from_db()
    problems = authoring_evidence.quality_run_problems(run, question,
                                                       reference)
    assert any(f"has changed since quality run {run.pk}" in p
               for p in problems), problems


@pytest.mark.django_db
def test_q10_a_pass_below_the_thresholds_is_refused(question, reference,
                                                    evidence, approver):
    """Verdict PASS, no blockers, rates consistent with their results — and
    a Tier-2 rate of 1/3. Only the threshold re-check refuses it."""
    rows = digested([{"identifier": "t1", "tier": 1, "outcome": "KILLED",
                      "killed_by_case": 1},
                     {"identifier": "t2a", "tier": 2, "outcome": "KILLED",
                      "killed_by_case": 1},
                     {"identifier": "t2b", "tier": 2, "outcome": "SURVIVED",
                      "killed_by_case": None},
                     {"identifier": "t2c", "tier": 2, "outcome": "SURVIVED",
                      "killed_by_case": None}])
    weak = recorded_quality_run(question, reference, recorded_by=approver,
                                mutant_results=rows, tier1_kill_rate=1.0,
                                tier2_kill_rate=1 / 3, blockers=[],
                                verdict="PASS")
    problems = authoring_evidence.quality_run_problems(weak, question,
                                                       reference)
    assert problems == [f"quality run {weak.pk} says PASS but its rates do "
                        f"not meet the thresholds"]


@pytest.mark.django_db
def test_q14_an_unexecuted_mutant_is_never_a_pass(question, reference,
                                                  evidence, approver):
    rows = digested([
        {"identifier": "t1", "tier": 1, "outcome": "KILLED"},
        {"identifier": "t1x", "tier": 1, "outcome": "EXECUTION_ERROR"},
        {"identifier": "t2", "tier": 2, "outcome": "KILLED"}])
    errored = recorded_quality_run(question, reference, recorded_by=approver,
                                   mutant_results=rows, tier1_kill_rate=1.0,
                                   tier2_kill_rate=1.0, blockers=[],
                                   verdict="PASS")
    problems = authoring_evidence.quality_run_problems(errored, question,
                                                       reference)
    assert problems == ["1 mutant(s) could not be executed; an unmeasured "
                        "mutant is never a pass"]


@pytest.mark.django_db
def test_q21_a_changed_threshold_makes_every_run_stale(question, reference,
                                                       run, monkeypatch):
    from groups import hidden_test_quality
    assert authoring_evidence.quality_run_problems(run, question,
                                                   reference) == []
    monkeypatch.setattr(hidden_test_quality, "TIER1_REQUIRED_KILL_RATE", 0.9)
    problems = authoring_evidence.quality_run_problems(run, question,
                                                       reference)
    assert any("STALE QUALITY RUN" in p for p in problems), problems


@pytest.mark.django_db
def test_r02_a_review_under_another_artifact_schema_is_refused(
        question, reference, run, approver, reviewer):
    review = recorded_review(question, reference, run, reviewer=reviewer)
    with bypassing_append_only():           # the database refuses it (0056)
        QuestionReview.objects.filter(pk=review.pk).update(
            artifact_schema_version=2)
    message = refusal(approve, question, approver, run,
                      QuestionReview.objects.get(pk=review.pk))
    assert "was made under artifact schema v2" in message


@pytest.mark.django_db
def test_r06_a_review_naming_another_reference_is_refused(
        question, reference, run, approver, reviewer):
    """The digest still matches; only the reference check can see it."""
    other = canonical(question, approver, language="java",
                      source="class Solution {}")
    other.deactivate()
    reference.refresh_from_db()
    review = recorded_review(question, reference, run, reviewer=reviewer)
    with bypassing_append_only():           # the database refuses it (0056)
        QuestionReview.objects.filter(pk=review.pk).update(reference=other)
    message = refusal(approve, question, approver, run,
                      QuestionReview.objects.get(pk=review.pk))
    assert f"review {review.pk} covered reference {other.pk}" in message


@pytest.mark.django_db
def test_s09_the_guard_itself_refuses_an_unfrozen_batch(topic, approver):
    """The command's write-ahead check runs first; this proves the guard
    does not rely on it."""
    question = placeholder(topic, 9927, {"python": DECLARED},
                           content="<p>Real.</p>")
    batch = frozen(question, approver, "g87-thawed")
    record = pre_image.require_pre_image(batch, question)
    RemediationBatch.objects.filter(pk=batch.pk).update(frozen_at=None)
    batch.refresh_from_db()
    assert f"batch {batch.batch_key} is not frozen" in \
        reseed_authoring.suite_authoring_blockers(question, batch, record)


def test_s10_named_parameters_beside_a_variadic_are_not_a_declaration():
    declared = ("class Solution:\n"
                "    def solve(self, x: int, *args) -> int:\n        pass\n")
    assert reseed_authoring.declared_python_signature(declared) is None
    assert reseed_authoring.declared_python_signature(DECLARED) == (
        "solve", (("x", "int"),))


@pytest.mark.django_db
def test_g19_stage_two_revalidates_the_manifest_on_resume(
        tmp_path, stub, stub_batch, approver, monkeypatch):
    """
    Stage 1 lands, stage 2 fails. The resumed run carries the same two files
    but a manifest for ANOTHER batch: its statement digest matches what
    landed, so only stage 2's own re-validation can refuse it.
    """
    with monkeypatch.context() as patched:
        patched.setattr(reseed_authoring, "validate_signature",
                        lambda *a, **k: ["refused for the test"])
        orchestrate(stub_batch, approver,
                    write_slice(tmp_path / "first", stub, STATEMENT_TEXT,
                                DECLARED))
    stub.refresh_from_db()
    assert stub.content == STATEMENT_TEXT

    orchestrate(stub_batch, approver,
                write_slice(tmp_path / "second", stub, STATEMENT_TEXT,
                            DECLARED, batch_key="another-batch"))
    stub.refresh_from_db()
    assert stub.boilerplate_code["python"] == REAL_PLACEHOLDER["python"]
    row = ReseedLedger.objects.get(question=stub)
    assert row.stage == ReseedLedger.STAGE_FAILED
    assert "generated for batch 'another-batch'" in row.last_error
