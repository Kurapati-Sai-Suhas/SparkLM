"""
QP-G89 — what only appears once QP-G88 and D-core are one codebase.

Each test pins a defect or a contradiction the integration exposed (agents
B, C and D, and the merged test run), through the real commands where a
command is involved. Local test database only; Judge0 is replaced by the
in-process stand-in of `test_qpg88_evidence_integrity` (never a socket) and
no LLM provider is constructed.
"""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from groups import pre_image
from groups.conftest import staff_account
from groups.models import Question, RemediationAction, RemediationBatch
from groups import test_qpg88_evidence_integrity as evidence_tests
from groups.test_qpg88_evidence_integrity import (
    SHOPPED, approve, chain, gate, record_review, status,
)

# The same fixtures as the QP-G88 evidence tests (one topic, one approver).
topic = evidence_tests.topic
staff = evidence_tests.staff


def promote(question, staff, *extra):
    out = StringIO()
    call_command("question_promote", "--question", str(question.pk),
                 "--operator", staff.username, *(extra or ("--confirm",)),
                 stdout=out)
    return out.getvalue()


def approved(tmp_path, topic, staff, monkeypatch, key):
    """A question one step from promotion: run, ACCEPT review, approval,
    PENDING_REVIEW — every link real."""
    question, batch, _reference = chain(topic, staff, monkeypatch, key)
    run = gate(tmp_path, question, staff, "s", SHOPPED)
    approve(question, staff, run,
            record_review(question, run, staff_account(f"{key}-reviewer")))
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    question.refresh_from_db()
    return question, batch


# ═════════════════════════════════════════════════════════════
# Promotion respects D-core's final statuses (Agent D)
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("final", [Question.STATUS_RETIRED,
                                   Question.STATUS_BLOCKED])
def test_a_retired_or_blocked_question_is_never_promoted(
        tmp_path, topic, staff, monkeypatch, final):
    """`question_promote` refused only DRAFT, so a RETIRED (withdrawn for
    good, D-core Phase 0) or BLOCKED question with a valid approval became
    ORACLE_VERIFIED."""
    question, _batch = approved(tmp_path, topic, staff, monkeypatch,
                                f"g89-final-{final.lower()}")
    Question.objects.filter(pk=question.pk).update(status=final)
    # The PREFLIGHT refusal (its own wording), not the under-lock one:
    # each check is pinned on its own.
    with pytest.raises(CommandError, match=f"is {final}\\. .*never"):
        promote(question, staff)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_a_question_retired_between_plan_and_lock_is_not_promoted(
        tmp_path, topic, staff, monkeypatch):
    from groups import authoring_evidence

    question, _batch = approved(tmp_path, topic, staff, monkeypatch,
                                "g89-final-race")
    real = authoring_evidence.approval_evidence_problems

    def checked_then_retired(*args, **kwargs):
        # The last check before the lock passes; then another writer retires
        # the question. Only the re-check under the lock can see it.
        result = real(*args, **kwargs)
        Question.objects.filter(pk=question.pk).update(
            status=Question.STATUS_RETIRED)
        return result

    monkeypatch.setattr(authoring_evidence, "approval_evidence_problems",
                        checked_then_retired)
    with pytest.raises(CommandError, match="RETIRED"):
        promote(question, staff)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_promotion_from_pending_review_still_works(tmp_path, topic, staff,
                                                   monkeypatch):
    question, _batch = approved(tmp_path, topic, staff, monkeypatch,
                                "g89-final-ok")
    promote(question, staff)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED


# ═════════════════════════════════════════════════════════════
# Rollback under D-core's trusted-content trigger (Agent C, finding 1)
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_rollback_that_would_edit_trusted_content_is_refused_cleanly(
        tmp_path, topic, staff, monkeypatch):
    """Captured while trusted, repaired and re-trusted, then rolled back:
    the restore would change graded content while the question stays
    ORACLE_VERIFIED. D-core's trigger refuses that with an IntegrityError
    halfway through; the rollback now refuses first, with the remedy, and
    writes nothing."""
    question, batch = approved(tmp_path, topic, staff, monkeypatch,
                               "g89-rollback")
    promote(question, staff)
    question.refresh_from_db()
    later = RemediationBatch.objects.create(
        batch_key="g89-rollback-later", purpose="g89", created_by=staff)
    pre_image.capture(later, question, staff)
    pre_image.freeze(later, staff)
    # The legitimate repair: demote, edit, re-trust (raw, as a fixture).
    rows = Question.objects.filter(pk=question.pk)
    language = question.verified_language
    rows.update(trust_state=Question.TRUST_UNVERIFIED, verified_language=None)
    rows.update(content="<p>Edited after capture.</p>")
    rows.update(trust_state=Question.TRUST_ORACLE_VERIFIED,
                verified_language=language)
    question.refresh_from_db()
    before = pre_image.question_state(question)

    with pytest.raises(pre_image.ContentWriteRefused,
                       match="ORACLE_VERIFIED.*Demote it first"):
        pre_image.rollback(later, staff, allow_divergence=True)
    question.refresh_from_db()
    assert pre_image.question_state(question) == before
    assert not RemediationAction.objects.filter(
        batch=later,
        action_class=RemediationAction.CLASS_ROLLBACK).exists()


def captured_published(tmp_path, topic, staff, monkeypatch, key):
    """A PUBLISHED, ORACLE_VERIFIED question and a frozen batch that captured
    it in that state."""
    question, _batch = approved(tmp_path, topic, staff, monkeypatch, key)
    promote(question, staff)
    rows = Question.objects.filter(pk=question.pk)
    rows.update(status=Question.STATUS_PUBLISHED)
    question.refresh_from_db()
    later = RemediationBatch.objects.create(
        batch_key=f"{key}-later", purpose="g89", created_by=staff)
    pre_image.capture(later, question, staff)
    pre_image.freeze(later, staff)
    return question, later, rows


def assert_refused_and_unchanged(question, batch, staff, match):
    before = pre_image.question_state(question)
    with pytest.raises(pre_image.ContentWriteRefused, match=match):
        pre_image.rollback(batch, staff, allow_divergence=True)
    question.refresh_from_db()
    assert pre_image.question_state(question) == before
    assert not RemediationAction.objects.filter(
        batch=batch,
        action_class=RemediationAction.CLASS_ROLLBACK).exists()


@pytest.mark.django_db
def test_a_rollback_never_brings_a_retired_question_back(
        tmp_path, topic, staff, monkeypatch):
    """Agent E, M1: RETIRED is final (D-core Phase 0). Restoring a capture
    taken while PUBLISHED used to make it PUBLISHED, trusted and served
    again."""
    question, later, rows = captured_published(
        tmp_path, topic, staff, monkeypatch, "g89-rb-retired")
    rows.update(status=Question.STATUS_RETIRED)
    question.refresh_from_db()
    assert_refused_and_unchanged(question, later, staff,
                                 "is RETIRED .*PUBLISHED again")
    assert question.status == Question.STATUS_RETIRED


@pytest.mark.django_db
def test_a_rollback_never_restores_trust_without_the_promotion_chain(
        tmp_path, topic, staff, monkeypatch):
    """Agent E, M1 / GR-117: rolling back over a demotion used to restore
    ORACLE_VERIFIED verbatim, skipping promotion's re-check of the reviews
    (a REJECT recorded after the demotion was never seen)."""
    question, later, rows = captured_published(
        tmp_path, topic, staff, monkeypatch, "g89-rb-retrust")
    rows.update(trust_state=Question.TRUST_UNVERIFIED, verified_language=None,
                status=Question.STATUS_PENDING_REVIEW)
    question.refresh_from_db()
    assert_refused_and_unchanged(question, later, staff,
                                 "not ORACLE_VERIFIED.*promotion chain")
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_a_rollback_that_ends_the_trust_is_still_allowed(
        tmp_path, topic, staff, monkeypatch):
    """Captured UNVERIFIED, trusted since: restoring the capture also ends
    the trust, which D-core's trigger allows — so the rollback does too."""
    question, batch = approved(tmp_path, topic, staff, monkeypatch,
                               "g89-rollback-ok")
    promote(question, staff)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
    # `batch` captured the question while it was UNVERIFIED (in DRAFT).
    pre_image.rollback(batch, staff, allow_divergence=True)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED
    assert question.status == Question.STATUS_DRAFT


@pytest.mark.parametrize("captured, expected", [
    (Question.TRUST_ORACLE_VERIFIED, ("content",)),
    (Question.TRUST_UNVERIFIED, ()),
])
def test_only_a_trusted_to_trusted_restore_of_graded_content_is_refused(
        monkeypatch, captured, expected):
    """The rollback refusal mirrors the trigger: live AND captured trusted,
    graded content differs. Graded content differing while the capture ends
    the trust is allowed (the end-to-end test above has no graded change)."""
    class Record:
        def captured_state(self):
            return {"trust_state": captured}

    class Live:
        trust_state = Question.TRUST_ORACLE_VERIFIED

    monkeypatch.setattr(pre_image, "differing_fields",
                        lambda record, question: ("content", "title"))
    assert pre_image.trusted_restore_fields(Record(), Live()) == expected


# ═════════════════════════════════════════════════════════════
# One REJECT rule for both review stages (Agent D; QP-G88 F-02)
# ═════════════════════════════════════════════════════════════

def test_a_later_educational_accept_does_not_override_a_rejection():
    """`QuestionReview` (the answer key) and `EducationalReview` (the
    educational judgement of a version) are different evidence stages, kept
    apart. They now share F-02's rule: a REJECT or REVISE of the exact thing
    reviewed blocks it, and is resolved by changing it (a new version), not by
    finding another reviewer. D-core's own test pins ACCEPT-then-REVISE."""
    import datetime

    from groups import trust_derivation as td

    keys = ("clarity", "objective_alignment")
    full = {key: True for key in keys}
    now = datetime.datetime(2026, 12, 6, tzinfo=datetime.timezone.utc)
    later = now + datetime.timedelta(days=1)
    for first in ("REJECT", "REVISE"):
        derived = td.educational_readiness([
            {"decision": first, "rubric": full, "created_at": now},
            {"decision": "ACCEPT", "rubric": full, "created_at": later}],
            keys)
        assert derived.state == td.NOT_READY, first
        assert any(first in reason for reason in derived.reasons), first
    assert td.educational_readiness(
        [{"decision": "ACCEPT", "rubric": full, "created_at": now}],
        keys).state == td.READY


# ═════════════════════════════════════════════════════════════
# Privileges D-core's triggers add to the Oracle role (Agent C, finding 2)
# ═════════════════════════════════════════════════════════════

PROBE_ROLE = "g89_oracle_probe"


def _probe_role(extra_tables):
    """A throwaway role (created inside the test's transaction, so it is
    rolled back with it) holding what recording an execution obviously
    needs, plus `extra_tables`."""
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute(f"CREATE ROLE {PROBE_ROLE} NOLOGIN")
        cursor.execute(f"GRANT USAGE ON SCHEMA public TO {PROBE_ROLE}")
        for table in ("groups_question", "groups_referencesolution",
                      *extra_tables):
            cursor.execute(f"GRANT SELECT ON {table} TO {PROBE_ROLE}")
        cursor.execute(f"GRANT SELECT, INSERT ON groups_oracleexecution "
                       f"TO {PROBE_ROLE}")
        cursor.execute("SELECT pg_get_serial_sequence("
                       "'groups_oracleexecution', 'id')")
        sequence = cursor.fetchone()[0]
        cursor.execute(f"GRANT USAGE ON SEQUENCE {sequence} TO {PROBE_ROLE}")


def _record_as_probe(question, reference):
    from django.db import connection, transaction

    from groups import provenance
    from groups.models import OracleExecution

    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"SET LOCAL ROLE {PROBE_ROLE}")
            # QP-G96 (Agent P): pin the CUSTOM plan this test documents.
            # `DISCARD PLANS` alone is not enough: it invalidates cached
            # plans but keeps the plan cache's custom-plan statistics, so
            # after many Oracle inserts earlier in the session (e.g. the
            # QP-G94 canary tests run first) the trigger expression was
            # re-planned GENERIC and the privilege check fired — an
            # order-dependent failure, reproduced on the QP-G95 code too.
            # The GENERIC case is proved separately:
            # test_qpg96_pipeline_versions::
            # test_gr200_generic_plan_needs_exactly_the_select.
            cursor.execute("SET LOCAL plan_cache_mode = force_custom_plan")
        provenance.record_execution(
            question=question, reference=reference, stdin="1\n",
            produced_output="2", status=OracleExecution.STATUS_SUCCESS,
            execution_contract_version="v1", executor={"operator": "probe"})
    with connection.cursor() as cursor:
        cursor.execute("RESET ROLE")


@pytest.mark.django_db
def test_an_unversioned_oracle_execution_needs_no_question_version_grant(
        topic, staff):
    """
    D-core's `groups_oracleexecution_version_question_trg` queries
    `groups_questionversion`, so Agent C predicted that an Oracle role
    without SELECT on it could record no execution at all once 0058 runs.
    OBSERVED instead (local PostgreSQL 15): the role is really in effect —
    a direct SELECT is denied — and an execution with NO linked version, the
    only kind any command records today, is recorded anyway, because the
    trigger's subquery is never reached. An execution that links a version
    (D-core Phase 5) runs that subquery and is expected to need the grant:
    predicted, untested (GR-107). Production runs PostgreSQL 17.
    """
    from django.db import ProgrammingError, connection, transaction

    from groups.conftest import approved_reference
    from groups.models import OracleExecution

    question = Question.objects.create(
        title="Probe", content="<p>Probe.</p>", topic=topic,
        base_difficulty=1200.0, hidden_test_cases=[{"stdin": "1\n",
                                                    "expected_output": "2"}],
        boilerplate_code={}, hidden_wrapper_code={})
    reference = approved_reference(question, approver=staff)
    _probe_role(extra_tables=())

    with pytest.raises(ProgrammingError,
                       match="permission denied for table "
                             "groups_questionversion"):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(f"SET LOCAL ROLE {PROBE_ROLE}")
                cursor.execute("SELECT count(*) FROM groups_questionversion")

    # QP-G95: the observation above holds for a CUSTOM plan of the trigger's
    # expression (the NULL version is folded away). After ~5 executions in
    # one session PL/pgSQL may switch to a cached GENERIC plan, which checks
    # SELECT on groups_questionversion regardless (GR-200). Pin the
    # documented first-execution case; production Oracle roles hold that
    # SELECT (CANONICAL_ORACLE_EXECUTE_GRANTS), asserted below.
    with connection.cursor() as cursor:
        cursor.execute("DISCARD PLANS")
    _record_as_probe(question, reference)
    execution = OracleExecution.objects.get(question=question)
    assert execution.question_version_id is None
    from groups.management.commands import _preimage_ops as ops
    assert "GRANT SELECT ON groups_questionversion TO {role}" in \
        ops.production_role_grants("learnlm_oracle_rw")


# ═════════════════════════════════════════════════════════════
# EducationalReview: the guarantees QuestionReview already had (0060)
# ═════════════════════════════════════════════════════════════

def _version(topic):
    from groups import question_versions

    question = Question.objects.create(
        title="Edu", content="<p>Edu.</p>", topic=topic,
        base_difficulty=1200.0, hidden_test_cases=[], boilerplate_code={},
        hidden_wrapper_code={})
    version, _created = question_versions.snapshot_legacy(question,
                                                          label="g89")
    return version


@pytest.mark.django_db
@pytest.mark.parametrize("decision,notes,constraint", [
    ("MAYBE", "x", "educational_review_decision_is_known"),
    ("REJECT", "", "educational_review_revise_or_reject_has_notes"),
    ("REJECT", "  \n\t", "educational_review_revise_or_reject_has_notes"),
    ("REVISE", "   ", "educational_review_revise_or_reject_has_notes"),
], ids=["unknown-decision", "reject-empty", "reject-whitespace",
        "revise-whitespace"])
def test_an_educational_review_without_a_real_reason_is_not_storable(
        topic, staff, decision, notes, constraint):
    from django.db import IntegrityError, transaction

    from groups.models import EducationalReview

    version = _version(topic)
    with pytest.raises(IntegrityError, match=constraint):
        with transaction.atomic():
            EducationalReview.objects.create(
                version=version, reviewer=staff, decision=decision,
                rubric={}, notes=notes)


@pytest.mark.django_db
def test_an_educational_review_is_append_only(topic, staff):
    from django.core.exceptions import ValidationError
    from django.db import IntegrityError, transaction

    from groups.models import EducationalReview

    version = _version(topic)
    rejection = EducationalReview.objects.create(
        version=version, reviewer=staff, decision="REJECT", rubric={},
        notes="the objective is unclear")
    EducationalReview.objects.create(version=version, reviewer=staff,
                                     decision="ACCEPT", rubric={}, notes="")
    rejection.decision = "ACCEPT"
    with pytest.raises(ValidationError, match="append-only"):
        rejection.save()
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            EducationalReview.objects.filter(pk=rejection.pk).update(
                decision="ACCEPT")


def test_no_technical_role_may_record_an_educational_review():
    from groups.management.commands import _preimage_ops as ops

    for name in ("STATUS_TRANSITION_FORBIDDEN", "APPROVAL_FORBIDDEN",
                 "REVIEW_RECORD_FORBIDDEN", "PROMOTION_FORBIDDEN"):
        entries = getattr(ops, name)
        for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            assert ("groups_educationalreview", None, privilege) in \
                entries, (name, privilege)
