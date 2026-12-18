"""
QP-G94 Agent A (GR-144): `activate_version`, the one writer of
`VersionActivation`, driven through the real command (`call_command`).

Every refusal asserts that nothing was written. The promotion/publication
tests run the canonical chain against Agent B's in-process FAKE of the
Judge0 HTTP API (a test double, not Judge0; no network).
"""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from groups import authoring_evidence, pre_image, question_versions
from groups import operator_identity as oi
from groups import trust_derivation as td
from groups.management.commands import activate_version as command_module
from groups.management.commands import _preimage_ops as ops
from groups.models import (
    Question, QuestionApproval, QuestionVersion, QuestionVersionArtifact,
    RemediationBatch, VersionActivation,
)
from groups import test_qpg90_canonical_lifecycle as _p5
from groups.test_qpg90_canonical_lifecycle import record, spec_json
from groups import test_qpg91_canonical_chain as chain
from groups import test_qpg91_judge0_certify as _j0c

# Fixtures, re-exported by attribute so pytest finds them here.
people = _p5.people
question = _p5.question
fake = _j0c.fake
judge0_env = _j0c.judge0_env
local = _j0c.local
no_network = _j0c.no_network


def activate(version, who, *extra, reason="g94 activation", apply=True,
             confirm=True, local=True, alias=None):
    args = ["--version", version.pk if hasattr(version, "pk") else version,
            "--reason", reason, "--operator",
            who.username if hasattr(who, "username") else who]
    if local:
        args.append("--local")
    if apply:
        args.append("--apply")
    if confirm:
        args.append("--confirm")
    if alias:
        args += ["--alias", alias]
    out = StringIO()
    call_command("activate_version", *[str(a) for a in args], *extra,
                 stdout=out)
    return out.getvalue()


def state():
    return {"activations": list(VersionActivation.objects.order_by("pk")
                                .values_list("question_id", "version_id",
                                             "activated_by_id")),
            "versions": QuestionVersion.objects.count(),
            "questions": list(Question.objects.order_by("pk").values_list(
                "status", "trust_state", "verified_language")),
            "approvals": list(QuestionApproval.objects.order_by("pk")
                              .values_list("pk", "promoted_at"))}


def refused(match, version, who, *extra, **kwargs):
    before = state()
    with pytest.raises(CommandError, match=match) as info:
        activate(version, who, *extra, **kwargs)
    assert state() == before, "a refusal left a state change"
    return str(info.value)


# ═════════════════════════════════════════════════════════════
# Happy path, dry run, confirmation
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_activation_writes_exactly_one_row_and_nothing_else(question, people,
                                                            tmp_path):
    version = record(question, people, tmp_path)
    assert authoring_evidence.canonical_activation_problems(
        version.pk, using="default")
    before = state()
    out = activate(version, people["approver"], apply=False, confirm=False)
    assert "DRY RUN" in out and "insert ONE VersionActivation" in out
    assert "WITHHELD from learners" in out
    assert state() == before

    out = activate(version, people["approver"])
    assert "Activated version" in out
    row = VersionActivation.objects.get()
    assert (row.question_id, row.version_id, row.activated_by_id,
            row.reason) == (question.pk, version.pk, people["approver"].pk,
                            "g94 activation")
    after = state()
    assert after["questions"] == before["questions"]
    assert after["approvals"] == before["approvals"]
    assert after["versions"] == before["versions"]
    assert authoring_evidence.canonical_activation_problems(
        version.pk, using="default") == []
    assert authoring_evidence.current_canonical_version(question).pk == \
        version.pk


@pytest.mark.django_db
def test_apply_without_confirm_and_a_blank_reason_are_refused(question,
                                                              people,
                                                              tmp_path):
    version = record(question, people, tmp_path)
    refused("without --confirm", version, people["approver"], confirm=False)
    refused("--reason is blank", version, people["approver"], reason="   ")


@pytest.mark.django_db
def test_without_local_the_target_must_be_production(question, people,
                                                     tmp_path):
    version = record(question, people, tmp_path)
    refused("not the documented production database", version,
            people["approver"], local=False)


# ═════════════════════════════════════════════════════════════
# Wrong ids, legacy, stale, incomplete, drift
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_unknown_version_wrong_pair_and_legacy_snapshot_are_refused(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    refused("no such version: 999999", 999999, people["approver"])
    refused(f"belongs to question {question.pk}, not --question 424242",
            version, people["approver"], "--question", "424242")
    legacy = QuestionVersion.objects.get(question=question, number=1)
    assert legacy.origin == QuestionVersion.ORIGIN_LEGACY_SNAPSHOT
    refused("never activates a legacy snapshot", legacy,
            people["approver"])
    # The right pair is accepted.
    activate(version, people["approver"], "--question", str(question.pk))
    assert VersionActivation.objects.count() == 1


@pytest.mark.django_db
def test_a_superseded_version_is_stale_and_the_newest_activates(
        question, people, tmp_path):
    v1 = record(question, people, tmp_path)
    v2 = record(question, people, tmp_path, name="v2",
                spec=spec_json(narrative="Reworded."))
    assert v2.number > v1.number
    refused("STALE VERSION", v1, people["approver"])
    activate(v2, people["approver"])
    assert VersionActivation.objects.get().version_id == v2.pk


def _forged_copy(version, *, digest=None, roles=None):
    """A NEW PIPELINE version row whose stored digest or links are wrong
    (rows are append-only, so a defect is modelled as a new row)."""
    forged = QuestionVersion.objects.create(
        question_id=version.question_id, number=version.number + 1,
        parent=version, digest=digest or version.digest,
        manifest=version.manifest, origin=QuestionVersion.ORIGIN_PIPELINE,
        created_by_label="g94-forged")
    links = QuestionVersionArtifact.objects.filter(version=version)
    if roles is not None:
        links = links.filter(role__in=roles)
    QuestionVersionArtifact.objects.bulk_create([
        QuestionVersionArtifact(version=forged, role=link.role,
                                language=link.language,
                                artifact_id=link.artifact_id)
        for link in links])
    return forged


@pytest.mark.django_db
def test_a_digest_mismatch_is_refused(question, people, tmp_path):
    version = record(question, people, tmp_path)
    forged = _forged_copy(version, digest="0" * 64)
    message = refused("DIGEST MISMATCH", forged, people["approver"])
    assert f"manifest hashes to {version.digest}, not its recorded " \
           f"digest {'0' * 64}" in message


@pytest.mark.django_db
def test_an_incomplete_version_is_refused(question, people, tmp_path):
    """The database cannot even COMMIT an incomplete version (deferred
    `groups_questionversion_complete`, D-core F6); the command's own check
    is the second line, seen here inside a savepoint that is rolled back."""
    version = record(question, people, tmp_path)

    class Rollback(Exception):
        pass

    with pytest.raises(Rollback):
        with transaction.atomic():
            forged = _forged_copy(version,
                                  roles=[question_versions.SPEC_ROLE])
            message = refused("INCOMPLETE VERSION", forged,
                              people["approver"])
            assert "does not link" in message
            no_spec = _forged_copy(forged, roles=["starter", "harness"])
            refused("no usable canonical spec", no_spec, people["approver"])
            raise Rollback
    with pytest.raises(DatabaseError, match="unlinked"):
        with transaction.atomic(), connection.cursor() as cursor:
            _forged_copy(version, roles=[question_versions.SPEC_ROLE])
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert not VersionActivation.objects.exists()


@pytest.mark.django_db
def test_generator_drift_since_recording_is_refused(question, people,
                                                    tmp_path, monkeypatch):
    from groups.canonical import bindings

    version = record(question, people, tmp_path)
    real = bindings.generator_digest
    monkeypatch.setattr(bindings, "generator_digest",
                        lambda *a, **k: "d" * 64 if a else real())
    refused("bindings .* changed since it was recorded", version,
            people["approver"])


# ═════════════════════════════════════════════════════════════
# Status (GR-124) and trust
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("status", [Question.STATUS_RETIRED,
                                    Question.STATUS_BLOCKED])
@pytest.mark.django_db
def test_retired_and_blocked_questions_are_refused(question, people,
                                                   tmp_path, status):
    version = record(question, people, tmp_path)
    Question.objects.filter(pk=question.pk).update(status=status)
    refused(f"is {status}.*GR-124", version, people["approver"])


@pytest.mark.django_db
def test_a_trusted_question_must_be_demoted_first(question, people,
                                                  tmp_path):
    version = record(question, people, tmp_path)
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_PENDING_REVIEW,
        trust_state=Question.TRUST_ORACLE_VERIFIED,
        verified_language="python")
    refused("Demote it first", version, people["approver"])


# ═════════════════════════════════════════════════════════════
# Operators and identity (GR-106)
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_unknown_inactive_and_non_staff_operators_are_refused(
        question, people, tmp_path, django_user_model):
    version = record(question, people, tmp_path)
    django_user_model.objects.create_user(
        username="g94-learner", email="g94-learner@example.test",
        password="pw", is_staff=False)
    django_user_model.objects.create_user(
        username="g94-gone", email="g94-gone@example.test", password="pw",
        is_staff=True, is_active=False)
    refused("no such user", version, "g94-nobody")
    refused("is not staff", version, "g94-learner")
    refused("is not an active account", version, "g94-gone")


@pytest.mark.django_db
def test_enforced_identity_refuses_the_shared_test_login(
        question, people, tmp_path, monkeypatch):
    """With enforcement on, the connection's login (the shared/superuser
    test login, mapped to nobody) cannot speak for a staff account."""
    version = record(question, people, tmp_path)
    monkeypatch.setenv(oi.ENV_FLAG, oi.ENFORCE)
    before = state()
    for kwargs in ({}, {"apply": False, "confirm": False}):
        with pytest.raises(CommandError, match="operator identity refused: "
                                               "login .* is a superuser"):
            activate(version, people["approver"], **kwargs)
    assert state() == before


@pytest.mark.django_db
def test_the_database_refuses_an_activation_under_another_identity(
        question, people, tmp_path):
    """The 0065 trigger on activated_by_id, with enforcement IN THE
    DATABASE: even a client that skips the command cannot write one."""
    from groups.models import OperatorIdentityPolicy

    version = record(question, people, tmp_path)
    OperatorIdentityPolicy.objects.update_or_create(
        id=1, defaults={"enforced": True})
    with pytest.raises(DatabaseError, match="may not record"):
        with transaction.atomic():
            VersionActivation.objects.create(
                question=question, version=version,
                activated_by=people["approver"], reason="forged")
    assert not VersionActivation.objects.exists()


# ═════════════════════════════════════════════════════════════
# Idempotency and supersession
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_duplicate_invocation_is_a_no_op(question, people, tmp_path):
    version = record(question, people, tmp_path)
    activate(version, people["approver"])
    out = activate(version, people["author"])
    assert "already the active content" in out and "nothing written" in out
    assert VersionActivation.objects.count() == 1


@pytest.mark.django_db
def test_a_newer_version_supersedes_and_an_older_never_returns(
        question, people, tmp_path):
    v1 = record(question, people, tmp_path)
    activate(v1, people["approver"])
    v2 = record(question, people, tmp_path, name="v2",
                spec=spec_json(narrative="Reworded."))
    activate(v2, people["approver"], reason="v2 supersedes v1")
    assert list(VersionActivation.objects.order_by("pk").values_list(
        "version_id", flat=True)) == [v1.pk, v2.pk]
    refused("STALE VERSION", v1, people["approver"])


@pytest.mark.django_db
def test_an_older_version_is_never_activated_over_a_newer_active_one(
        question, people, tmp_path):
    """The policy rule itself: the latest activation names a NEWER version
    (here a later legacy snapshot, recorded directly) — refused."""
    v2 = record(question, people, tmp_path)
    Question.objects.filter(pk=question.pk).update(content="<p>edited</p>")
    question.refresh_from_db()
    v3, created = question_versions.snapshot_legacy(question, label="g94")
    assert created and v3.number > v2.number
    VersionActivation.objects.create(question=question, version=v3,
                                     activated_by=people["approver"],
                                     reason="legacy snapshot current")
    decision, _latest, problems = authoring_evidence.activation_decision(
        v2, using="default")
    assert decision is None and "OLDER VERSION" in problems[0]
    refused("OLDER VERSION", v2, people["approver"])


@pytest.mark.django_db
def test_a_legacy_selection_may_be_superseded_by_the_newest_version(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    VersionActivation.objects.create(question=question, version=None,
                                     activated_by=people["approver"],
                                     reason="serve legacy")
    activate(version, people["approver"])
    assert authoring_evidence.latest_activation(
        question.pk, using="default").version_id == version.pk


# ═════════════════════════════════════════════════════════════
# Atomicity: content changed between validation and write
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_version_recorded_under_the_lock_is_seen_and_nothing_written(
        question, people, tmp_path, monkeypatch):
    """The preflight passes; then, holding the question lock, a newer
    canonical version appears (injected on the command's own connection,
    so it is visible to the re-check exactly as a committed concurrent
    write would be). The re-check refuses and the transaction — with the
    injected version — rolls back."""
    from groups.canonical import spec as canonical_spec

    version = record(question, people, tmp_path)
    real = command_module.Command._problems
    calls, injected = [], []

    def problems(v, q, alias):
        calls.append(v.pk)
        if len(calls) == 2:                       # the under-lock re-check
            assert connection.in_atomic_block
            newer, _created = question_versions.record_canonical(
                q, canonical_spec.parse_spec(
                    spec_json(narrative="Changed while locked.")),
                label="g94-race", using=alias)
            injected.append(newer.pk)
        return real(v, q, alias)

    monkeypatch.setattr(command_module.Command, "_problems",
                        staticmethod(problems))
    versions = QuestionVersion.objects.count()
    with pytest.raises(CommandError, match=r"stopped being activatable"
                                           r"(.|\n)*STALE VERSION"):
        activate(version, people["approver"])
    assert len(calls) == 2 and injected
    assert not VersionActivation.objects.exists()
    assert QuestionVersion.objects.count() == versions


# ═════════════════════════════════════════════════════════════
# Append-only evidence
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_an_activation_row_cannot_be_updated_or_deleted(question, people,
                                                        tmp_path):
    from django.core.exceptions import ValidationError

    version = record(question, people, tmp_path)
    activate(version, people["approver"])
    row = VersionActivation.objects.get()
    for sql in ("UPDATE groups_versionactivation SET reason = 'rewritten' "
                "WHERE id = %s",
                "UPDATE groups_versionactivation SET version_id = NULL "
                "WHERE id = %s",
                "DELETE FROM groups_versionactivation WHERE id = %s"):
        with pytest.raises(DatabaseError, match="append-only"):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(sql, [row.pk])
    with pytest.raises(DatabaseError, match="append-only"):
        with transaction.atomic():
            VersionActivation.objects.filter(pk=row.pk).delete()
    with pytest.raises(ValidationError, match="append-only"):
        row.reason = "edited"
        row.save()
    fresh = VersionActivation.objects.get()
    assert (fresh.reason, fresh.version_id) == ("g94 activation", version.pk)


def test_application_deny_lists_forbid_rewriting_activations():
    """Every operator role that reads canonical evidence is denied UPDATE,
    DELETE and TRUNCATE on activations; the activation role is denied
    everything but INSERT on it."""
    for name in ("ORACLE_FORBIDDEN", "APPROVAL_FORBIDDEN",
                 "PROMOTION_FORBIDDEN", "QUALITY_RUN_FORBIDDEN",
                 "REVIEW_RECORD_FORBIDDEN"):
        entries = set(getattr(ops, name))
        for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            assert ("groups_versionactivation", None, privilege) in entries, \
                (name, privilege)
    own = set(command_module.ACTIVATION_FORBIDDEN)
    assert ("groups_versionactivation", None, "INSERT") not in own
    for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
        assert ("groups_versionactivation", None, privilege) in own
    assert ("groups_question", None, "UPDATE") in own
    assert ("groups_questionapproval", None, "INSERT") in own
    assert set(ops.OPERATOR_IDENTITY_FORBIDDEN) <= own
    assert command_module.ACTIVATION_PROBE == (
        ("groups_versionactivation", None, "INSERT"),)


def test_only_activate_version_writes_activations_in_production_code():
    """Until the lead registers VersionActivation in EVIDENCE_WRITERS, the
    same scan, run here: exactly one production file inserts it."""
    import os

    from groups import question_writers as qw

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    writers = {}
    for rel in qw.python_files(root):
        if "/migrations/" in rel or "/test" in rel or \
                os.path.basename(rel).startswith("test_"):
            continue
        full = os.path.join(root, rel)
        if not os.path.isfile(full):
            continue
        with open(full, encoding="utf-8") as handle:
            source = handle.read()
        if "VersionActivation" not in source and \
                "groups_versionactivation" not in source:
            continue
        sites = qw.scan_model_writes(source, rel, "VersionActivation",
                                     "groups_versionactivation")
        if sites:
            writers[rel] = sites
    assert set(writers) == {
        "groups/management/commands/activate_version.py"}, writers


# ═════════════════════════════════════════════════════════════
# Promotion, publication and eligibility need the activation (E-01)
# ═════════════════════════════════════════════════════════════

def _approved_on_fake(question, people, tmp_path):
    version = chain._certified_on_fake(question, people, tmp_path)
    call_command("quality_gate", "--version", str(version.pk), "--spec",
                 str(chain.mutant_file(tmp_path, question, "python")),
                 "--operator", people["author"].username, "--runner",
                 "judge0", "--record", "--confirm", "--max-submissions",
                 str(chain.GATE_BUDGET), stdout=StringIO())
    run = chain.QualityRun.objects.get(question_version=version)
    digest, _ = chain.review_digest(version, people, run)
    review = chain.record_review(version, people, run, digest)
    chain.educate(version, people)
    chain.approve(version, people, run, review, digest)
    return version


@pytest.mark.django_db
def test_promotion_and_publication_without_activation_are_refused(
        question, people, tmp_path, fake):
    version = _approved_on_fake(question, people, tmp_path)
    before = state()
    with pytest.raises(CommandError, match="not ACTIVATED"):
        chain.promote(version, people)
    assert state() == before
    eligible, reasons = td.canonical_language_eligibility(
        version, "python", require_published=False)
    assert not eligible and any("not ACTIVATED" in r for r in reasons)

    # Publication, even with trust forced outside every command.
    batch = RemediationBatch.objects.create(batch_key="g94-pub",
                                            purpose="g94",
                                            created_by=people["author"])
    pre_image.capture(batch, question, people["author"])
    pre_image.freeze(batch, people["author"])
    Question.objects.filter(pk=question.pk).update(
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")
    QuestionApproval.objects.filter(question_version=version).update(
        promoted_at=timezone.now(), promoted_by=people["approver"])
    question.refresh_from_db()
    with pytest.raises(CommandError, match="not ACTIVATED"):
        chain.run_cmd("question_status", "--batch", batch.batch_key,
                      "--question", question.pk, "--to", "PUBLISHED",
                      "--digest", pre_image.live_digest(question),
                      "--reason", "g94", "--operator",
                      people["approver"].username, "--local", "--apply")
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW


@pytest.mark.django_db
def test_the_command_activation_lets_promotion_proceed(question, people,
                                                       tmp_path, fake):
    version = _approved_on_fake(question, people, tmp_path)
    activate(version, people["approver"])
    chain.promote(version, people)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
    eligible, reasons = td.canonical_language_eligibility(
        version, "python", require_published=False)
    assert eligible, reasons
    # Re-activating the promoted, active version stays a no-op.
    assert "already the active content" in activate(version,
                                                    people["approver"])
    assert VersionActivation.objects.count() == 1


@pytest.mark.django_db
def test_activation_then_new_content_refuses_promotion_and_eligibility(
        question, people, tmp_path, fake):
    version = _approved_on_fake(question, people, tmp_path)
    activate(version, people["approver"])
    v2 = record(question, people, tmp_path, name="v2",
                spec=spec_json(narrative="New content after activation."))
    activate(v2, people["approver"], reason="v2 is current")
    before = state()
    with pytest.raises(CommandError, match="not ACTIVATED"):
        chain.promote(version, people)
    assert state() == before
    eligible, reasons = td.canonical_language_eligibility(
        version, "python", require_published=False)
    assert not eligible
    assert any("not ACTIVATED" in r or "STALE" in r for r in reasons), reasons


# ═════════════════════════════════════════════════════════════
# Two connections: concurrent activations serialise on the question lock
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_two_concurrent_activations_write_one_row(question, people,
                                                  tmp_path, monkeypatch):
    """Activation A is paused INSIDE its transaction, after taking the
    question row lock. Activation B (its own connection) is observed
    waiting on that lock; when A commits, B re-checks under the lock, sees
    A's row and writes nothing. Exactly one activation exists."""
    from groups.test_qpg90_db_concurrency import (
        DEADLINE, Worker, hold_inside_transaction, wait_until_lock_wait,
    )

    version = record(question, people, tmp_path)
    holding, release = hold_inside_transaction(
        monkeypatch, authoring_evidence, "activation_decision")
    outputs = {}

    def run(name, who):
        def target():
            outputs[name] = activate(version, who, reason=f"g94 {name}")
        return target

    first = Worker(run("A", people["approver"]))
    first.start()
    assert holding.wait(DEADLINE), "activation A never reached its lock"
    second = Worker(run("B", people["author"]))
    second.start()
    try:
        waits = wait_until_lock_wait(
            second, lambda event, statement, locktype, mode:
            statement == "SELECT" and locktype in ("transactionid", "tuple"))
        assert waits is not None, (
            f"activation B finished while A held the question lock "
            f"(error: {second.error!r})")
    finally:
        release.set()
        first.join(DEADLINE)
        second.join(DEADLINE)
    assert first.error is None, first.error
    assert second.error is None, second.error
    assert second.finished_at >= first.finished_at
    rows = list(VersionActivation.objects.values_list("version_id",
                                                      "activated_by_id"))
    assert rows == [(version.pk, people["approver"].pk)]
    assert "Activated version" in outputs["A"]
    assert "became active while this command waited" in outputs["B"]
