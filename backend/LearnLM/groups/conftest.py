"""
Shared test support for the groups suite.

Exists because of one P2.7d change: `ReferenceSolution.is_active` no longer
defaults to True, and an active row must now be APPROVED with intact
provenance — enforced by database constraints, so there is no way to
shortcut it with a single `objects.create(...)` any more.

That is deliberate. It also means every test that wants a usable oracle has to
walk the real lifecycle, which is exactly the property we want: if the
lifecycle ever becomes awkward enough that tests want to bypass it, that is a
signal about the production API, not a reason for a back door.
"""

import pytest
from django.contrib.auth import get_user_model

from groups.models import ReferenceSolution

#: Where auto-numbered test questions start (QP-G88). Production question
#: ids are hard-coded in places — the content quarantine (q98) and the M18
#: pilot (q121/q132/q516) — and every explicit-id fixture sits below 10,000.
#: A question created WITHOUT an id used to take the next sequence value,
#: which depends on which tests ran before it: in one ordering
#: `PromoteCommandTests` drew id 98 and its approval was refused as
#: quarantined. Starting the sequence here makes that impossible.
AUTO_QUESTION_ID_FLOOR = 1_000_000

_id_floor = {"set": False}


@pytest.fixture(autouse=True)
def _auto_question_ids_clear_of_production_ids(request):
    """
    Once per session, before the first test that USES the database. Not a
    session fixture that requests `django_db_setup` itself: that forced a
    database for runs with no database test at all, and failed when the
    configured test database did not exist yet.
    """
    if _id_floor["set"] or "django_db_setup" not in request.fixturenames:
        return
    from django.db import connection

    request.getfixturevalue("django_db_setup")
    with request.getfixturevalue("django_db_blocker").unblock():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_get_serial_sequence('groups_question', "
                           "'id')")
            sequence = cursor.fetchone()[0]
            cursor.execute(f"SELECT last_value FROM {sequence}")
            if cursor.fetchone()[0] < AUTO_QUESTION_ID_FLOOR:
                cursor.execute("SELECT setval(%s, %s, false)",
                               [sequence, AUTO_QUESTION_ID_FLOOR])
    _id_floor["set"] = True


def approved_reference(question, language="python", source_code="print(input())",
                       *, active=True, approver=None):
    """
    A reference solution driven through DRAFT → IN_REVIEW → APPROVED (→ ACTIVE).

    `active=False` yields the APPROVED-but-not-canonical state, which is a
    legitimate resting place: a reviewed implementation that has been
    superseded, or one approved in a language that is not this problem's
    canonical oracle language.
    """
    User = get_user_model()
    if approver is None:
        approver, _ = User.objects.get_or_create(
            username="reference-approver",
            defaults={"email": "reference-approver@sparklm.test"},
        )

    reference = ReferenceSolution.objects.create(
        question=question, language=language, source_code=source_code
    )
    reference.submit_for_review()
    reference.approve(by=approver)
    if active:
        reference.activate()
    return reference


# ═════════════════════════════════════════════════════════════
# Bound authoring evidence (QP-G87)
#
# The approval chain now rests on two recorded rows instead of a typed JSON
# file: a QualityRun (GR-102) and an independent QuestionReview (GR-104).
# These helpers build both through the SAME library functions the commands
# use, so a test cannot satisfy the chain with a row the commands could not
# have produced.
# ═════════════════════════════════════════════════════════════

def staff_account(username):
    """An active staff account — an operator. A second one is a reviewer."""
    User = get_user_model()
    user, _ = User.objects.get_or_create(
        username=username,
        defaults={"email": f"{username}@sparklm.test", "is_staff": True})
    return user


def gate_report(tier1=("t1-a",), tier2=("t2-b",), outcome="KILLED"):
    """
    A `QualityReport` whose mutant section is summarised by the gate's OWN
    rules (`_summarise_tier` and the two tier rules).

    The structural half of `evaluate_suite` (floor, duplicates, categories) is
    deliberately not simulated: these runs stand for "the gate measured a
    suite that met them". The real command, structural checks included, is
    exercised end to end in `test_qpg87_authoring_integrity`.
    """
    from groups import hidden_test_quality as gate

    report = gate.QualityReport(total_cases=0, duplicate_count=0,
                                malformed_count=0)
    results = (
        [gate.MutantResult(identifier, 1, "curated", outcome,
                           killed_by_case=1 if outcome == gate.KILLED else None)
         for identifier in tier1]
        + [gate.MutantResult(identifier, 2, "mechanical", outcome,
                             killed_by_case=1 if outcome == gate.KILLED
                             else None)
           for identifier in tier2])
    report.results = results
    gate._summarise_tier(report, results, tier=1)
    gate._summarise_tier(report, results, tier=2)
    gate._apply_tier1_rule(report)
    gate._apply_tier2_rule(report)
    report.blockers = sorted(report.blockers)
    report.verdict = gate.FAIL if report.blockers else gate.PASS
    return report


def recorded_quality_run(question, reference, *, recorded_by, report=None,
                         using="default", bind_version=True, **overrides):
    """A QualityRun as `quality_gate --record` would write it.

    `bind_version=False` builds a HISTORICAL run as QP-G88 recorded it,
    before GR-115 (QP-G90): no QuestionVersion is created or named.
    """
    from django.utils import timezone

    from groups import authoring_evidence, question_versions

    report = report or gate_report()
    # GR-115: `quality_gate --record` binds the recorded version of the
    # content it measured; the fixture records that version first.
    version = None
    if bind_version:
        version, _ = question_versions.snapshot_legacy(
            question, label="test-fixture", using=using)
    run = authoring_evidence.build_quality_run(
        question, reference, report, spec_bytes=b"{}",
        question_version=version,
        recorded_by_id=recorded_by.pk, recorded_at=timezone.now(),
        # One synthetic source per mutant, so each has a stable content
        # digest across runs (QP-G88, F-01). `mutant_sources` overrides.
        mutant_sources=overrides.pop("mutant_sources", None) or {
            result.identifier: ("python", f"# synthetic mutant "
                                          f"{result.identifier}\n")
            for result in report.results})
    for name, value in overrides.items():
        setattr(run, name, value)
    run.save(using=using)
    return run


def recorded_review(question, reference, run, *, reviewer, decision="ACCEPT",
                    findings="", digest=None, using="default"):
    """A QuestionReview as `question_review_record` would write it."""
    from django.utils import timezone

    from groups import authoring_evidence, question_artifact
    from groups.models import QuestionReview

    artifact = question_artifact.build_artifact(
        question, reference, authoring_evidence.outcome_of(run), using=using)
    review = QuestionReview(
        question_version=authoring_evidence.live_version(question,
                                                         using=using),
        question_id=question.pk,
        artifact_digest=digest or artifact.digest(),
        artifact_schema_version=artifact.schema_version,
        quality_run_id=run.pk, reference_id=reference.pk,
        reference_source_hash=reference.source_hash or "",
        reviewer_id=reviewer.pk, decision=decision, findings=findings,
        reviewed_at=timezone.now(),
        **authoring_evidence.review_identity(question, artifact))
    review.save(using=using)
    return review


#: The append-only triggers migration 0056 puts on the evidence tables.
APPEND_ONLY_TRIGGERS = (
    ("groups_qualityrun", "groups_qualityrun_append_only_trg"),
    ("groups_questionreview", "groups_questionreview_append_only_trg"),
    # 0063 (GR-110, QP-G90): approvals, except the one-time promotion stamp.
    ("groups_questionapproval", "groups_questionapproval_append_only_trg"),
)


def bypassing_append_only(using="default"):
    """
    Rewrite an evidence row the way only a TABLE OWNER still could.

    Since 0056 the database refuses UPDATE and DELETE on QualityRun and
    QuestionReview (QP-G88, F-06). The code-level checks that detect a
    rewritten row stay as a second line of defence, and their tests need a
    rewritten row to detect — so this disables the two triggers for the
    duration of the block. `ALTER TABLE` is transactional in PostgreSQL:
    inside a test's transaction the triggers are back however the block
    exits. No application role owns these tables, so none can do this.
    """
    import contextlib

    from django.db import connections

    def toggle(action):
        with connections[using].cursor() as cursor:
            # Django's foreign keys are DEFERRABLE INITIALLY DEFERRED, and
            # PostgreSQL refuses ALTER TABLE while their checks are pending
            # in the transaction: run them now, then defer again.
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            for table, trigger in APPEND_ONLY_TRIGGERS:
                cursor.execute(f"ALTER TABLE {table} {action} TRIGGER "
                               f"{trigger}")
            cursor.execute("SET CONSTRAINTS ALL DEFERRED")

    @contextlib.contextmanager
    def disabled():
        toggle("DISABLE")
        try:
            yield
        finally:
            toggle("ENABLE")

    return disabled()


# ═════════════════════════════════════════════════════════════
# Writer protection (QP-G88)
# ═════════════════════════════════════════════════════════════

def make_verified(question, language="python"):
    """
    Put `question` in the state promotion leaves it in: ORACLE_VERIFIED,
    with a verified language and out of DRAFT (both required by database
    CHECKs). A raw update on purpose — these tests are about what the
    WRITERS do to a question that is already trusted, not about promotion.
    """
    from groups.models import Question

    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED,
        verified_language=language)
    question.refresh_from_db()
    return question


def tainted(cases, index=0):
    """A copy of `cases` with case `index` tagged as LLM-proposed."""
    import json

    # The literal, not an import: the tag predates QP-G88 (the retired
    # reseed_questions wrote it), and a test pins every definition of it to
    # this one value.
    copied = json.loads(json.dumps(cases))
    copied[index]["source"] = "llm_unverified"
    return copied


def bound_manifest(question, statement, starter, *, batch=None, **overrides):
    """
    A generation manifest bound to `question`'s pre-image in `batch` (by
    default the batch that most recently captured it), in exactly the shape
    `reseed_generation.build_manifest` writes (QP-G87, GR-103).
    """
    import datetime

    from groups import reseed_generation as gen
    from groups.models import QuestionPreImage

    records = QuestionPreImage.objects.filter(question=question)
    if batch is not None:
        records = records.filter(batch=batch)
    record = records.select_related("batch").order_by("-pk").first()
    # No pre-image at all: a manifest the writers must refuse, but still a
    # well-formed one, so the refusal under test is the pre-image's.
    if record is None:
        from types import SimpleNamespace
        record = SimpleNamespace(
            state_digest="0" * 64, execution_contract_version="v1",
            batch=SimpleNamespace(batch_key=(batch.batch_key if batch
                                             else "no-pre-image")))
    manifest = {
        "manifest_schema_version": gen.MANIFEST_SCHEMA_VERSION,
        "question_id": question.pk, "title": question.title,
        "topic": None, "difficulty_band": "medium",
        "input_digest": record.state_digest,
        "specification_digest": "0" * 64,
        "specification_provenance": "test",
        "batch_key": record.batch.batch_key, "frozen_batch": True,
        "generator_version": gen.GENERATOR_VERSION,
        "prompt_template_version": gen.PROMPT_TEMPLATE_VERSION,
        "provider": "stub", "provider_version": "test",
        "generated_at": datetime.datetime.now(
            datetime.timezone.utc).isoformat(),
        "outputs": gen.expected_outputs(question.pk),
        "status": gen.STATUS_READY, "attempts": 1, "regeneration_count": 0,
        "refusals": [], "attempt_history": [{"attempt": 1, "refusals": []}],
        "artifact_digest": gen.artifact_digest(statement, starter),
        "statement_sha256": gen.text_sha256(statement),
        "starter_sha256": gen.text_sha256(starter),
        "language": gen.GENERATED_LANGUAGE,
        "execution_contract_version": (
            (record.execution_contract_version or "").strip() or "v1"),
        "applicable": True,
    }
    manifest.update(overrides)
    return manifest


def write_slice(directory, question, statement, starter, *, batch=None,
                manifest=True, **overrides):
    """The three files `reseed_orchestrate` reads for one question."""
    import json

    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{question.pk}.statement.html").write_text(
        statement, encoding="utf-8")
    (directory / f"{question.pk}.starter.py").write_text(
        starter, encoding="utf-8")
    if manifest:
        (directory / f"{question.pk}.manifest.json").write_text(
            json.dumps(bound_manifest(question, statement, starter,
                                      batch=batch, **overrides)),
            encoding="utf-8")
    return str(directory)


def bound_approval(question, reference, *, approver, reviewer, run=None,
                   review=None, using="default"):
    """
    A QuestionApproval resting on a bound run and an independent review —
    the row `question_approve` writes, built without the command for tests
    that exercise what comes AFTER approval.
    """
    from django.utils import timezone

    from groups import authoring_evidence, question_artifact
    from groups.models import QuestionApproval

    run = run or recorded_quality_run(question, reference,
                                      recorded_by=approver, using=using)
    review = review or recorded_review(question, reference, run,
                                       reviewer=reviewer, using=using)
    quality = authoring_evidence.outcome_of(run)
    artifact = question_artifact.build_artifact(question, reference, quality,
                                                using=using)
    return QuestionApproval.objects.using(using).create(
        question_version=authoring_evidence.live_version(question,
                                                         using=using),
        question=question, reference=reference,
        reference_source_hash=reference.source_hash,
        artifact_digest=artifact.digest(),
        quality_outcome=quality.as_dict(), quality_run=run, review=review,
        reviewed_by_id=review.reviewer_id, reviewed_at=review.reviewed_at,
        approved_by_id=approver.pk, approved_at=timezone.now())
