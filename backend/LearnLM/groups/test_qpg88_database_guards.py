"""
QP-G88 — the evidence guards migration 0056 adds at the DATABASE layer.

Each test is a reviewer probe turned around (scratchpad g88/review/probes/
test_zz_review_chain.py, all PASSING at 0bed227, i.e. the defect was there):

    P03 / F-05  a self-reviewed approval row was storable
    P04 / F-06  QuerySet.update() rewrote a review's decision and a run's
                numbers; Model.delete() removed an unreferenced run
    P05 / F-07  a whitespace-only stdin edit kept the quality-run binding
    P06 / F-14  a REJECT with findings "   " was storable

These go through the ORM and raw SQL directly, never through the commands:
the point is that the DATABASE refuses, whatever the write path.
Local test database only.
"""

import contextlib

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from groups import authoring_evidence
from groups.conftest import (
    approved_reference, bound_approval, recorded_quality_run, recorded_review,
    staff_account,
)
from groups.models import (
    QUALITY_BINDING_VERSION, CodingPortal, QualityRun, Question,
    QuestionApproval, QuestionReview, Topic,
)

SOLUTION = ("class Solution:\n"
            "    def solve(self, s: str) -> str:\n"
            "        return s\n")


@pytest.fixture
def topic(db):
    portal = CodingPortal.objects.create(name="G88 Guard Portal")
    row, _ = Topic.objects.get_or_create(
        name="G88GuardTopic", defaults={"structure_type": "flat",
                                        "portal": portal})
    return row


def make_question(topic, pk, cases=None):
    return Question.objects.create(
        id=pk, title=f"Echo {pk}", content="<p>Echo the word.</p>",
        topic=topic, base_difficulty=1200.0,
        boilerplate_code={"python": "class Solution:\n"
                                    "    def solve(self, s: str) -> str: "
                                    "pass\n"},
        hidden_test_cases=cases or [
            {"stdin": f"word{n}\n", "expected_output": f"word{n}",
             "category": "typical"} for n in range(12)],
        hidden_wrapper_code={}, execution_contract_version="v1",
        status=Question.STATUS_DRAFT)


@pytest.fixture
def approver(db):
    return staff_account("g88-db-approver")


@pytest.fixture
def reviewer(db):
    return staff_account("g88-db-reviewer")


@pytest.fixture
def question(topic):
    return make_question(topic, 9960)


@pytest.fixture
def reference(question, approver):
    return approved_reference(question, source_code=SOLUTION,
                              approver=approver)


@pytest.fixture
def run(question, reference, approver):
    return recorded_quality_run(question, reference, recorded_by=approver)


@contextlib.contextmanager
def refused(match):
    """The database refuses the write; the savepoint keeps the test's own
    transaction usable afterwards."""
    with pytest.raises(IntegrityError, match=match):
        with transaction.atomic():
            yield


# ═════════════════════════════════════════════════════════════
# F-06 — append-only in the database, not only in save()
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("change", [
    {"verdict": "FAIL"}, {"tier1_kill_rate": 0.5},
    {"mutant_results": []}, {"binding_digest": "0" * 64},
], ids=["verdict", "rate", "results", "binding"])
def test_f06_a_quality_run_cannot_be_rewritten(run, change):
    with refused("groups_qualityrun is append-only"):
        QualityRun.objects.filter(pk=run.pk).update(**change)
    run.refresh_from_db()
    assert run.verdict == "PASS" and run.mutant_results


@pytest.mark.django_db
def test_f06_an_unreferenced_quality_run_cannot_be_deleted(run):
    with refused("groups_qualityrun is append-only"):
        QualityRun.objects.filter(pk=run.pk).delete()
    assert QualityRun.objects.filter(pk=run.pk).exists()


@pytest.mark.django_db
def test_f06_a_rejection_cannot_be_turned_into_an_acceptance(
        question, reference, run, reviewer):
    review = recorded_review(question, reference, run, reviewer=reviewer,
                             decision="REJECT", findings="case 3 is wrong")
    with refused("groups_questionreview is append-only"):
        QuestionReview.objects.filter(pk=review.pk).update(decision="ACCEPT")
    with refused("groups_questionreview is append-only"):
        QuestionReview.objects.filter(pk=review.pk).delete()
    review.refresh_from_db()
    assert review.decision == "REJECT"


@pytest.mark.django_db
def test_f06_raw_sql_is_refused_too(run):
    with refused("append-only"):
        with connection.cursor() as cursor:
            cursor.execute("UPDATE groups_qualityrun SET verdict = 'FAIL' "
                           "WHERE id = %s", [run.pk])


# ═════════════════════════════════════════════════════════════
# F-05 — an approval's evidence is consistent when it is created
# ═════════════════════════════════════════════════════════════

def approval_row(question, reference, run, review, *, approver, **overrides):
    """An approval exactly as `question_approve` writes it, then altered."""
    fields = dict(
        question=question, reference=reference,
        reference_source_hash=reference.source_hash,
        artifact_digest=review.artifact_digest,
        quality_outcome=authoring_evidence.outcome_of(run).as_dict(),
        quality_run=run, review=review, reviewed_by_id=review.reviewer_id,
        reviewed_at=review.reviewed_at, approved_by_id=approver.pk,
        approved_at=timezone.now())
    fields.update(overrides)
    return QuestionApproval.objects.create(**fields)


@pytest.mark.django_db
def test_f05_a_consistent_approval_is_stored(question, reference, run,
                                             approver, reviewer):
    approval = bound_approval(question, reference, approver=approver,
                              reviewer=reviewer, run=run)
    assert approval.reviewed_by_id == reviewer.pk != approver.pk


@pytest.mark.django_db
def test_f05_a_self_reviewed_approval_is_not_storable(
        question, reference, run, approver, reviewer):
    """Probe P03: the approver reviewed their own artifact, and a third
    account is written into `reviewed_by` to satisfy the CHECK."""
    own_review = recorded_review(question, reference, run, reviewer=approver)
    with refused(f"was recorded by user {approver.pk}"):
        approval_row(question, reference, run, own_review,
                     approver=approver, reviewed_by_id=reviewer.pk)
    assert not QuestionApproval.objects.exists()


@pytest.mark.django_db
def test_f05_an_approval_naming_a_rejection_is_not_storable(
        question, reference, run, approver, reviewer):
    rejection = recorded_review(question, reference, run, reviewer=reviewer,
                                decision="REJECT", findings="wrong answer")
    with refused("which is a REJECT"):
        approval_row(question, reference, run, rejection, approver=approver)


@pytest.mark.django_db
def test_f05_an_approval_of_another_artifact_is_not_storable(
        question, reference, run, approver, reviewer):
    review = recorded_review(question, reference, run, reviewer=reviewer)
    with refused("which reviewed artifact"):
        approval_row(question, reference, run, review, approver=approver,
                     artifact_digest="f" * 64)


@pytest.mark.django_db
def test_f05_an_approval_citing_a_run_the_review_did_not_review(
        question, reference, run, approver, reviewer):
    review = recorded_review(question, reference, run, reviewer=reviewer)
    other_run = recorded_quality_run(question, reference,
                                     recorded_by=approver)
    with refused("reviewed quality run"):
        approval_row(question, reference, other_run, review,
                     approver=approver)


@pytest.mark.django_db
def test_f05_evidence_of_another_question_is_not_storable(
        topic, question, reference, run, approver, reviewer):
    other = make_question(topic, 9961)
    other_reference = approved_reference(other, source_code=SOLUTION,
                                         approver=approver)
    other_run = recorded_quality_run(other, other_reference,
                                     recorded_by=approver)
    other_review = recorded_review(other, other_reference, other_run,
                                   reviewer=reviewer)
    # An approval of THIS question resting on the other question's run...
    with refused(f"which measured question {other.pk}"):
        approval_row(question, reference, other_run, other_review,
                     approver=approver)
    # ...and a review of THIS question citing the other question's run.
    with refused(f"which measured question {other.pk}"):
        recorded_review(question, reference, other_run, reviewer=reviewer)


# ═════════════════════════════════════════════════════════════
# F-14 — a rejection must give a reason, and whitespace is not one
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("findings", ["", "   ", "\n\t  \n"],
                         ids=["empty", "spaces", "mixed-whitespace"])
def test_f14_a_rejection_without_a_reason_is_not_storable(
        question, reference, run, reviewer, findings):
    with refused("review_rejection_has_findings"):
        recorded_review(question, reference, run, reviewer=reviewer,
                        decision="REJECT", findings=findings)


@pytest.mark.django_db
def test_f14_a_rejection_with_a_reason_and_a_bare_acceptance_are_stored(
        question, reference, run, reviewer, approver):
    recorded_review(question, reference, run, reviewer=reviewer,
                    decision="REJECT", findings="  case 3 is wrong  ")
    recorded_review(question, reference, run, reviewer=approver,
                    decision="ACCEPT", findings="")
    assert QuestionReview.objects.count() == 2


# ═════════════════════════════════════════════════════════════
# F-07 — the binding covers the stdin the gate actually executes
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_f07_a_whitespace_only_stdin_edit_invalidates_the_run(
        question, reference, run):
    """Probe P05: under binding v1 this edit kept the binding."""
    cases = [dict(case) for case in question.hidden_test_cases]
    cases[0]["stdin"] = "   word0   \n\n"
    Question.objects.filter(pk=question.pk).update(hidden_test_cases=cases)
    question.refresh_from_db()
    assert authoring_evidence.binding_digest(question, reference) \
        != run.binding_digest
    problems = authoring_evidence.quality_run_problems(run, question,
                                                       reference)
    assert any("STALE QUALITY RUN" in p for p in problems), problems


@pytest.mark.django_db
def test_f07_a_run_bound_under_version_1_is_refused(question, reference,
                                                    approver):
    # 3 since QP-G90 (GR-112); a v1 run stays refused.
    assert QUALITY_BINDING_VERSION == 3
    assert QualityRun._meta.get_field("binding_version").default == 3
    old = recorded_quality_run(question, reference, recorded_by=approver,
                               binding_version=1)
    problems = authoring_evidence.quality_run_problems(old, question,
                                                       reference)
    assert any("binding v1" in p and "Re-run the gate" in p
               for p in problems), problems


# ═════════════════════════════════════════════════════════════
# F-15 — the production self-checks forbid the same things everywhere
# ═════════════════════════════════════════════════════════════

EVIDENCE_TABLES = ("groups_qualityrun", "groups_questionreview")


def _deny_lists():
    from groups.management.commands import _preimage_ops as ops
    return {name: value for name, value in vars(ops).items()
            if name.endswith("_FORBIDDEN") and isinstance(value, tuple)}


def test_f15_every_deny_list_naming_the_evidence_forbids_destroying_it():
    """A role that may not write the evidence may not rewrite or remove it
    either. Asserted as a property over every list, so a new deny-list (or
    an entry dropped from an old one) cannot reopen the asymmetry."""
    naming = {name: entries for name, entries in _deny_lists().items()
              if any(entry[0] in EVIDENCE_TABLES for entry in entries)}
    assert {"STATUS_TRANSITION_FORBIDDEN", "APPROVAL_FORBIDDEN",
            "QUALITY_RUN_FORBIDDEN", "REVIEW_RECORD_FORBIDDEN",
            "PROMOTION_FORBIDDEN"} <= set(naming)
    for name, entries in naming.items():
        for table in EVIDENCE_TABLES:
            for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
                assert (table, None, privilege) in entries, \
                    (name, table, privilege)


# ═════════════════════════════════════════════════════════════
# F-11 — a reversal may not silently destroy recorded evidence
# ═════════════════════════════════════════════════════════════

def _migration_0056():
    import importlib
    return importlib.import_module(
        "groups.migrations.0056_qpg88_evidence_guards")


@pytest.mark.django_db
def test_f11_reversal_is_refused_while_evidence_exists(run):
    """The reverse step itself, called as `migrate` would call it. (A full
    backward migration of the shared test database is exercised on a
    throwaway database in the reconciliation probe instead.)"""
    from types import SimpleNamespace

    from django.apps import apps
    from django.db.migrations.exceptions import IrreversibleError

    guard = _migration_0056().refuse_reversal_while_evidence_exists
    with pytest.raises(IrreversibleError, match="1 quality run"):
        guard(apps, SimpleNamespace(connection=connection))


@pytest.mark.django_db
def test_f11_an_empty_database_still_reverses():
    from types import SimpleNamespace

    from django.apps import apps

    assert not QualityRun.objects.exists()
    assert not QuestionReview.objects.exists()
    guard = _migration_0056().refuse_reversal_while_evidence_exists
    assert guard(apps, SimpleNamespace(connection=connection)) is None


def test_f11_the_guard_is_the_first_thing_a_reversal_runs():
    from django.db import migrations

    last = _migration_0056().Migration.operations[-1]
    assert isinstance(last, migrations.RunPython)
    assert last.reverse_code is \
        _migration_0056().refuse_reversal_while_evidence_exists


# ═════════════════════════════════════════════════════════════
# Test isolation (GR-114)
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_auto_numbered_test_questions_never_take_a_production_id(topic):
    """q98 is quarantined and q121/q132/q516 are the M18 pilot: a test
    question that drew one of those ids by sequence luck was refused for the
    wrong reason, in some orderings only."""
    from groups.conftest import AUTO_QUESTION_ID_FLOOR

    question = Question.objects.create(
        title="auto", content="x", topic=topic, base_difficulty=1200.0,
        hidden_test_cases=[], boilerplate_code={}, hidden_wrapper_code={})
    assert question.pk >= AUTO_QUESTION_ID_FLOOR


# ═════════════════════════════════════════════════════════════
# The migration installed what it says
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_guards_are_installed():
    with connection.cursor() as cursor:
        cursor.execute("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
                       "AND tgname LIKE 'groups_%%'")
        triggers = {row[0] for row in cursor.fetchall()}
    assert {"groups_qualityrun_append_only_trg",
            "groups_questionreview_append_only_trg",
            "groups_questionreview_run_owner_trg",
            "groups_questionapproval_evidence_trg"} <= triggers
