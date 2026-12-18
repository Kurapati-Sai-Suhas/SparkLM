"""
QP-G94 Agent D: the row-lock privilege question raised by Agent A for
`activate_version` (GR-144), answered against real non-superuser roles.

Facts proved here, on every server the suite runs on (PG 15, exact 17.11):

  1. a role holding only SELECT can take NO row lock on a table (FOR UPDATE,
     FOR NO KEY UPDATE, FOR SHARE, FOR KEY SHARE): each needs UPDATE on at
     least one column — and one column-level UPDATE grant is enough;
  2. a SECURITY DEFINER function owned by the table owner takes the same
     FOR UPDATE lock for a role holding NO write privilege, the lock is held
     until that role's transaction ends, and only roles granted EXECUTE can
     call it (PUBLIC revoked);
  3. an INSERT whose foreign key references the question takes KEY SHARE on
     the question row with no UPDATE privilege (the RI check runs as the
     owner) — but Django's FKs are DEFERRABLE INITIALLY DEFERRED, so only at
     COMMIT; and even then it blocks a concurrent FOR UPDATE, never a plain
     UPDATE. The FK lock does not serialise activation;
  4. transaction-level advisory locks need no privilege at all.

Decision recorded in docs/PRODUCTION_ROLES_AND_GRANTS.md (section "Row
locks"): `learnlm_activate_rw` gets NO UPDATE on groups_question.
"""

import uuid

import pytest
from django.db import (
    DEFAULT_DB_ALIAS, DatabaseError, ProgrammingError, connections,
    transaction,
)

from groups.models import CodingPortal, Question, Topic
from groups.test_qpg94_grants_support import held_writes, service_login

pytestmark = pytest.mark.django_db(transaction=True)

LOCKS = ("FOR UPDATE", "FOR NO KEY UPDATE", "FOR SHARE", "FOR KEY SHARE")


@pytest.fixture
def question_row():
    portal = CodingPortal.objects.create(name="G94D lock portal")
    topic = Topic.objects.create(name="G94DLock", structure_type="flat",
                                 portal=portal)
    return Question.objects.create(
        title="lock", content="<p>x</p>", topic=topic, base_difficulty=1200.0,
        boilerplate_code={}, hidden_test_cases=[], hidden_wrapper_code={})


def run(alias, sql, params=None):
    with connections[alias].cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else None


def blocked_on_default(sql, params):
    """True if `sql ... NOWAIT` cannot get its lock on `default` now."""
    try:
        with transaction.atomic(using=DEFAULT_DB_ALIAS):
            run(DEFAULT_DB_ALIAS, sql + " NOWAIT", params)
        return False
    except DatabaseError as exc:
        assert "could not obtain lock" in str(exc), exc
        return True


def test_select_alone_takes_no_row_lock_and_one_column_update_takes_all(
        question_row):
    with service_login(["GRANT SELECT ON groups_question TO {role}"],
                       "lk_sel") as (alias, _service, _person):
        for lock in LOCKS:
            with pytest.raises(ProgrammingError, match="permission denied"):
                with transaction.atomic(using=alias):
                    run(alias, f"SELECT id FROM groups_question WHERE id = "
                               f"%s {lock}", [question_row.pk])
    with service_login(["GRANT SELECT ON groups_question TO {role}",
                        "GRANT UPDATE (trust_state) ON groups_question "
                        "TO {role}"], "lk_col") as (alias, _service, _p):
        for lock in LOCKS:
            with transaction.atomic(using=alias):
                assert run(alias, f"SELECT id FROM groups_question WHERE "
                                  f"id = %s {lock}", [question_row.pk])


@pytest.fixture
def lock_function():
    name = f"g94d_lock_question_{uuid.uuid4().hex[:8]}"
    run(DEFAULT_DB_ALIAS,
        f"CREATE FUNCTION {name}(qid bigint) RETURNS void LANGUAGE plpgsql "
        f"SECURITY DEFINER SET search_path = pg_catalog, public AS $$ "
        f"BEGIN PERFORM 1 FROM public.groups_question WHERE id = qid "
        f"FOR UPDATE; IF NOT FOUND THEN RAISE EXCEPTION "
        f"'no such question: %', qid; END IF; END $$")
    run(DEFAULT_DB_ALIAS, f"REVOKE ALL ON FUNCTION {name}(bigint) FROM PUBLIC")
    yield name
    run(DEFAULT_DB_ALIAS, f"DROP FUNCTION {name}(bigint)")


def test_a_security_definer_function_locks_without_any_write_grant(
        question_row, lock_function):
    grants = ["GRANT SELECT ON groups_question TO {role}",
              f"GRANT EXECUTE ON FUNCTION {lock_function}(bigint) TO {{role}}"]
    with service_login(grants, "lk_fn") as (alias, service, _person):
        assert held_writes(service) == set()
        probe = "SELECT id FROM groups_question WHERE id = %s FOR UPDATE"
        assert not blocked_on_default(probe, [question_row.pk])
        with transaction.atomic(using=alias):
            run(alias, f"SELECT {lock_function}(%s)", [question_row.pk])
            # Held by the ROLE's transaction, after the function returned.
            assert blocked_on_default(probe, [question_row.pk])
            with pytest.raises(DatabaseError, match="no such question"):
                with transaction.atomic(using=alias):
                    run(alias, f"SELECT {lock_function}(%s)", [-1])
        assert not blocked_on_default(probe, [question_row.pk])

    # PUBLIC was revoked: a role without the EXECUTE grant cannot lock.
    with service_login(["GRANT SELECT ON groups_question TO {role}"],
                       "lk_nofn") as (alias, _service, _person):
        with pytest.raises(ProgrammingError, match="permission denied"):
            with transaction.atomic(using=alias):
                run(alias, f"SELECT {lock_function}(%s)", [question_row.pk])


def test_an_fk_insert_takes_key_share_which_blocks_for_update_only(
        question_row, staff):
    grants = ["GRANT SELECT ON groups_question TO {role}",
              "GRANT SELECT, INSERT ON groups_versionactivation TO {role}"]
    with service_login(grants, "lk_fk") as (alias, service, _person):
        assert held_writes(service) == {("groups_versionactivation",
                                         "INSERT")}
        with transaction.atomic(using=alias):
            run(alias, "INSERT INTO groups_versionactivation (question_id, "
                       "version_id, activated_by_id, reason, created_at) "
                       "VALUES (%s, NULL, %s, 'g94d lock probe', now())",
                [question_row.pk, staff.pk])
            # Django creates every FK DEFERRABLE INITIALLY DEFERRED: the RI
            # check (and its KEY SHARE) happens only at COMMIT, so the insert
            # alone holds no lock on the question at all.
            assert not blocked_on_default(
                "SELECT id FROM groups_question WHERE id = %s FOR UPDATE",
                [question_row.pk])
            run(alias, "SET CONSTRAINTS ALL IMMEDIATE")
            assert blocked_on_default(
                "SELECT id FROM groups_question WHERE id = %s FOR UPDATE",
                [question_row.pk])
            # A plain UPDATE's FOR NO KEY UPDATE does not conflict with the
            # FK's KEY SHARE: the FK lock alone cannot serialise activation
            # against a writer that does not use FOR UPDATE.
            assert not blocked_on_default(
                "SELECT id FROM groups_question WHERE id = %s "
                "FOR NO KEY UPDATE", [question_row.pk])
            transaction.set_rollback(True, using=alias)


@pytest.fixture
def staff(django_user_model):
    return django_user_model.objects.create_user(
        username="g94d-lock-staff", email="g94d-lock@example.test",
        password="pw", is_staff=True)


def test_advisory_locks_need_no_privilege(question_row):
    with service_login([], "lk_adv") as (alias, service, _person):
        assert held_writes(service) == set()
        with transaction.atomic(using=alias):
            run(alias, "SELECT pg_advisory_xact_lock(47031, %s)",
                [question_row.pk])
            assert run(DEFAULT_DB_ALIAS,
                       "SELECT pg_try_advisory_xact_lock(47031, %s)",
                       [question_row.pk]) == [(False,)]
