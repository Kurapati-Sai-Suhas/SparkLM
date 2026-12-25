"""
QP-G96 Agent C, lead decision (option A of finding C-01): ONE staff account
may hold SEVERAL active personal logins, one per function (migration
`0069_qpg96_operator_identity_multi_login`).

Before 0069, `operator_identity_one_active_login_per_user` (0062) allowed
one active login per staff account, while the alias settings demand one
login per function (GR-156). The approver needs approve, activate, promote
and status logins, so all but one were refused once enforcement was on.

Everything else must hold, and is proved here on REAL non-superuser
PostgreSQL logins (PG 15 and exact 17.11):

  * both logins of one account verify as THAT account; neither as another;
  * `db_role` stays unique for all time: a name is never mapped twice,
    and a revoked name is never reused;
  * a mapping is never re-pointed, renamed, re-activated or deleted (the
    0069 append-only trigger: only the one-time revocation and appending
    to the note are allowed);
  * the three-person rule still compares STAFF ACCOUNTS: one person with
    two logins cannot review and then approve the same question;
  * the 0062 trigger still binds every guarded actor to the login's
    account, through every login;
  * the reverse of 0069 refuses while any account holds two active logins.

Nothing here touches Neon, production or Judge0 (TESTED LOCALLY only).
"""

import importlib
import types
import uuid
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from groups import operator_identity as oi
from groups import question_versions
from groups.conftest import staff_account
from groups.management.commands import _preimage_ops as ops
from groups.models import (
    CodingPortal, EducationalReview, OperatorIdentity, OperatorIdentityPolicy,
    Question, QuestionApproval, QuestionReview, Topic,
)
from groups.test_qpg88_evidence_integrity import SHOPPED, chain, gate
from groups import test_qpg88_evidence_integrity as evidence_tests
from groups.test_qpg90_operator_identity import (  # noqa: F401 (fixtures)
    DBS, approve_args, login_aliases, logins, review_args,
)
from groups.test_qpg94_grants_support import service_login

topic = evidence_tests.topic

MIGRATION = "groups.migrations.0069_qpg96_operator_identity_multi_login"
OLD_CONSTRAINT = "operator_identity_one_active_login_per_user"
RUBRIC = {key: True for key in EducationalReview.RUBRIC_KEYS}


@pytest.fixture
def people():
    make = get_user_model().objects.create_user
    return {name: make(username=f"g96ml-{name}-{uuid.uuid4().hex[:6]}",
                       email=f"g96ml-{name}@example.test", password="pw",
                       is_staff=True)
            for name in ("alice", "bob")}


@pytest.fixture
def version():
    portal = CodingPortal.objects.create(name="G96 multi-login portal")
    topic_ = Topic.objects.create(name="G96MultiLogin",
                                  structure_type="flat", portal=portal)
    question = Question.objects.create(
        title="multi-login", content="<p>x</p>", topic=topic_,
        base_difficulty=1200.0, boilerplate_code={},
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={})
    snapshot, _created = question_versions.snapshot_legacy(question,
                                                           label="g96ml")
    return snapshot


def enforce():
    OperatorIdentityPolicy.objects.update_or_create(
        id=1, defaults={"enforced": True})


def refused(match):
    """A database refusal, inside its own savepoint."""
    return pytest.raises((DatabaseError, IntegrityError), match=match)


# ── 1. several active logins for one account ──────────────────────────────

@pytest.mark.django_db(transaction=True)
def test_one_staff_account_holds_two_active_logins_and_both_verify(people):
    alice, bob = people["alice"], people["bob"]
    with service_login(ops.EDUCATIONAL_ROLE_GRANTS, "mle") as (
            alias_1, service_1, login_1), \
         service_login(ops.APPROVAL_ROLE_GRANTS, "mla") as (
            alias_2, service_2, login_2):
        OperatorIdentity.objects.create(db_role=login_1, user=alice)
        # Before 0069 this second ACTIVE mapping was refused by
        # operator_identity_one_active_login_per_user.
        OperatorIdentity.objects.create(db_role=login_2, user=alice)
        assert OperatorIdentity.objects.filter(
            user=alice, revoked_at__isnull=True).count() == 2
        enforce()

        for alias, login, service in ((alias_1, login_1, service_1),
                                      (alias_2, login_2, service_2)):
            assert oi.connected_login(alias)["current_user"] == service
            proof = oi.verify(alice, alias)
            assert (proof.db_role, proof.user_id) == (login, alice.pk)
            with pytest.raises(oi.IdentityRefused,
                               match=f"belongs to staff account "
                                     f"{alice.username}"):
                oi.verify(bob, alias)

        # Revoking one login leaves the other one working.
        OperatorIdentity.objects.filter(db_role=login_1).update(
            revoked_at=timezone.now())
        with pytest.raises(oi.IdentityRefused, match="is not mapped"):
            oi.verify(alice, alias_1)
        assert oi.verify(alice, alias_2).db_role == login_2


def test_the_old_constraint_is_gone_from_the_model():
    names = {c.name for c in OperatorIdentity._meta.constraints}
    assert OLD_CONSTRAINT not in names
    assert "operator_identity_role_is_named" in names
    assert OperatorIdentity._meta.get_field("db_role").unique


@pytest.mark.django_db
def test_the_old_constraint_is_gone_from_the_database():
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM pg_indexes WHERE indexname = %s",
                       [OLD_CONSTRAINT])
        assert cursor.fetchone() == (0,)
        cursor.execute("SELECT count(*) FROM pg_constraint WHERE conname = %s",
                       [OLD_CONSTRAINT])
        assert cursor.fetchone() == (0,)


# ── 2. db_role unique for all time ────────────────────────────────────────

@pytest.mark.django_db(transaction=True)
def test_a_login_name_is_mapped_once_for_all_time(people):
    alice, bob = people["alice"], people["bob"]
    name = f"op_g96ml{uuid.uuid4().hex[:6]}_approve"
    OperatorIdentity.objects.create(db_role=name, user=alice)
    for user in (bob, alice):
        with refused("groups_operatoridentity_db_role_key|unique"):
            with transaction.atomic():
                OperatorIdentity.objects.create(db_role=name, user=user)
    OperatorIdentity.objects.filter(db_role=name).update(
        revoked_at=timezone.now())
    # A revoked name is never reused, for anyone.
    for user in (bob, alice):
        with refused("groups_operatoridentity_db_role_key|unique"):
            with transaction.atomic():
                OperatorIdentity.objects.create(db_role=name, user=user)
    assert OperatorIdentity.objects.filter(db_role=name).count() == 1


# ── 3. append-only: never re-pointed, renamed, re-activated or deleted ────

@pytest.mark.django_db(transaction=True)
def test_a_mapping_is_never_repointed_renamed_reactivated_or_deleted(people):
    alice, bob = people["alice"], people["bob"]
    name = f"op_g96ml{uuid.uuid4().hex[:6]}_status"
    row = OperatorIdentity.objects.create(db_role=name, user=alice,
                                          note="ticket 1")
    rows = OperatorIdentity.objects.filter(pk=row.pk)

    with refused("never re-pointed"):
        with transaction.atomic():
            rows.update(user=bob)
    with refused("never re-pointed"):
        with transaction.atomic():
            rows.update(db_role=name + "x")
    with refused("never re-pointed"):
        with transaction.atomic():
            rows.update(created_at=timezone.now())
    with refused("note may only be extended"):
        with transaction.atomic():
            rows.update(note="rewritten")
    with refused("cannot be deleted"):
        with transaction.atomic():
            rows.delete()

    # Allowed: extending the note, and revoking once.
    rows.update(note="ticket 1 | reviewed")
    rows.update(revoked_at=timezone.now())
    revoked = rows.get()
    assert revoked.user_id == alice.pk and revoked.revoked_at is not None

    with refused("revoked once and never re-activated"):
        with transaction.atomic():
            rows.update(revoked_at=None)
    with refused("revoked once and never re-activated"):
        with transaction.atomic():
            rows.update(revoked_at=timezone.now())
    with refused("cannot be deleted"):
        with transaction.atomic():
            rows.delete()
    assert rows.get().user_id == alice.pk


# ── 4. the three-person rule still compares staff accounts ────────────────

@pytest.mark.django_db(transaction=True, databases=DBS)
def test_one_person_with_two_logins_cannot_review_and_approve(
        tmp_path, topic, monkeypatch, logins):
    """Alice holds two `approve`-function logins, both mapped to her
    account. Through the first she records the technical review; through
    the second she can approve neither as herself (reviewer != approver
    compares ACCOUNTS) nor as Bob (the login is hers)."""
    alice = staff_account(f"g96ml-alice-{uuid.uuid4().hex[:4]}")
    bob = staff_account(f"g96ml-bob-{uuid.uuid4().hex[:4]}")
    question, _batch, _reference = chain(topic, bob, monkeypatch, "g96-ml")
    run = gate(tmp_path, question, bob, "s", SHOPPED)
    alice_review_alias, alice_review_login = logins("rev")
    alice_approve_alias, alice_approve_login = logins("app")
    bob_alias, bob_login = logins("a")
    OperatorIdentity.objects.create(db_role=alice_review_login, user=alice)
    OperatorIdentity.objects.create(db_role=alice_approve_login, user=alice)
    OperatorIdentity.objects.create(db_role=bob_login, user=bob)
    monkeypatch.setenv(oi.ENV_FLAG, oi.ENFORCE)

    call_command("question_review_record",
                 *review_args(question, run, alice, alice_review_alias),
                 stdout=StringIO())
    review = QuestionReview.objects.get(question=question)
    assert review.reviewer_id == alice.pk

    # Her second login: approving as herself is the same ACCOUNT.
    with pytest.raises(CommandError) as as_herself:
        call_command("question_approve",
                     *approve_args(question, run, review, alice,
                                   alice_approve_alias), stdout=StringIO())
    assert "identity refused" not in str(as_herself.value)
    # ... and it cannot speak for Bob.
    with pytest.raises(CommandError,
                       match=f"belongs to staff account {alice.username}"):
        call_command("question_approve",
                     *approve_args(question, run, review, bob,
                                   alice_approve_alias), stdout=StringIO())
    assert not QuestionApproval.objects.filter(question=question).exists()

    # Bob, through his own login, approves.
    call_command("question_approve",
                 *approve_args(question, run, review, bob, bob_alias),
                 stdout=StringIO())
    assert QuestionApproval.objects.get(
        question=question).approved_by_id == bob.pk


# ── 5. the 0062 trigger binds the actor through every login ───────────────

@pytest.mark.django_db(transaction=True)
def test_the_trigger_binds_the_actor_through_each_login(people, version):
    alice, bob = people["alice"], people["bob"]
    with service_login(ops.EDUCATIONAL_ROLE_GRANTS, "mlt1") as (
            alias_1, _s1, login_1), \
         service_login(ops.EDUCATIONAL_ROLE_GRANTS, "mlt2") as (
            alias_2, _s2, login_2):
        OperatorIdentity.objects.create(db_role=login_1, user=alice)
        OperatorIdentity.objects.create(db_role=login_2, user=alice)
        enforce()

        def educate(alias, reviewer):
            with transaction.atomic(using=alias):
                return EducationalReview.objects.using(alias).create(
                    version_id=version.pk, reviewer_id=reviewer.pk,
                    decision="ACCEPT", rubric=RUBRIC)

        for alias in (alias_1, alias_2):
            with refused("may not record"):
                educate(alias, bob)
        educate(alias_2, alice)
        assert list(EducationalReview.objects.values_list(
            "reviewer_id", flat=True)) == [alice.pk]

        OperatorIdentity.objects.filter(db_role=login_2).update(
            revoked_at=timezone.now())
        with refused("may not record"):
            educate(alias_2, alice)


# ── 6. migration 0069: structure and reverse guard ────────────────────────

def _migration():
    return importlib.import_module(MIGRATION)


def test_0069_depends_on_0068_and_its_guard_is_last():
    from django.db import migrations
    module = _migration()
    assert ("groups", "0068_qpg94_judge0_ledger") in \
        module.Migration.dependencies
    operations = module.Migration.operations
    assert isinstance(operations[0], migrations.RemoveConstraint)
    assert operations[0].name == OLD_CONSTRAINT
    assert isinstance(operations[-1], migrations.RunPython)
    assert operations[-1].reverse_code is \
        module.refuse_reversal_while_an_account_has_several_logins
    assert not any(isinstance(op, migrations.RunPython)
                   for op in operations[:-1])


@pytest.mark.django_db
def test_0069_reversal_is_refused_while_an_account_has_two_active_logins(
        people):
    from django.apps import apps as django_apps
    from django.db.migrations.exceptions import IrreversibleError

    alice, bob = people["alice"], people["bob"]
    editor = types.SimpleNamespace(
        connection=types.SimpleNamespace(alias="default"))
    guard = _migration().refuse_reversal_while_an_account_has_several_logins
    tag = uuid.uuid4().hex[:6]
    OperatorIdentity.objects.create(db_role=f"op_a{tag}_approve", user=alice)
    OperatorIdentity.objects.create(db_role=f"op_b{tag}_approve", user=bob)
    guard(django_apps, editor)                     # one each: reversible
    second = OperatorIdentity.objects.create(db_role=f"op_a{tag}_status",
                                             user=alice)
    with pytest.raises(IrreversibleError, match="several active"):
        guard(django_apps, editor)
    # A revoked second login no longer counts.
    OperatorIdentity.objects.filter(pk=second.pk).update(
        revoked_at=timezone.now())
    guard(django_apps, editor)
