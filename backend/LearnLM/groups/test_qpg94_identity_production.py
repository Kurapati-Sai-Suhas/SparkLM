"""
QP-G94 Agent D (GR-134): the PRODUCTION operator-identity arrangement,
proved on real non-superuser roles (run on PG 15 and exact 17.11).

QP-G90 proved `verify()` with logins holding broad grants and `SET ROLE`
issued after connecting. Production will connect differently, and this file
proves THAT arrangement (docs/OPERATOR_IDENTITY.md section 4):

    person login   LOGIN NOINHERIT, no privilege of its own, member of ONE
                   service role, connecting with
                   OPTIONS={'options': '-c role=<service role>'}
    service role   NOLOGIN, holding exactly a `_preimage_ops` grant list

Checked: `session_user` is the person and `current_user` the service role
from the first statement; `verify()` accepts the mapped person and refuses
the unmapped, the revoked, a mismatched `--operator`, and a shared login;
a login cannot assume a service role it is not a member of; and with the
owner's policy row enforced, the 0062 trigger refuses a forged actor
written through this exact connection even though the Python check is
bypassed. Enforcement is switched on only inside the test database.
"""

import uuid

import pytest
from django.contrib.auth import get_user_model
from django.db import DatabaseError, connections, transaction
from django.utils import timezone

from groups import operator_identity as oi
from groups import question_versions
from groups.management.commands import _preimage_ops as ops
from groups.models import (
    CodingPortal, EducationalReview, OperatorIdentity, OperatorIdentityPolicy,
    Question, Topic,
)
from groups.test_qpg94_grants_support import service_login

pytestmark = pytest.mark.django_db(transaction=True)

RUBRIC = {key: True for key in EducationalReview.RUBRIC_KEYS}


@pytest.fixture
def staff():
    make = get_user_model().objects.create_user
    return {name: make(username=f"g94id-{name}-{uuid.uuid4().hex[:6]}",
                       email=f"g94id-{name}@example.test", password="pw",
                       is_staff=True)
            for name in ("educator", "other")}


@pytest.fixture
def version():
    portal = CodingPortal.objects.create(name="G94 identity portal")
    topic = Topic.objects.create(name="G94Identity", structure_type="flat",
                                 portal=portal)
    question = Question.objects.create(
        title="identity", content="<p>x</p>", topic=topic,
        base_difficulty=1200.0, boilerplate_code={},
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={})
    snapshot, _created = question_versions.snapshot_legacy(question,
                                                           label="g94id")
    return snapshot


def enforce():
    OperatorIdentityPolicy.objects.update_or_create(
        id=1, defaults={"enforced": True})


def educate_through(alias, version, reviewer):
    with transaction.atomic(using=alias):
        return EducationalReview.objects.using(alias).create(
            version_id=version.pk, reviewer_id=reviewer.pk, decision="ACCEPT",
            rubric=RUBRIC)


def test_c_role_sets_the_service_role_and_keeps_the_person(staff):
    with service_login(ops.EDUCATIONAL_ROLE_GRANTS, "idr") as (
            alias, service, person):
        login = oi.connected_login(alias)
        assert login == {"session_user": person, "current_user": service,
                         "authenticated": person, "superuser": False}
        with connections[alias].cursor() as cursor:
            cursor.execute("SELECT rolinherit FROM pg_roles WHERE rolname = "
                           "session_user")
            assert cursor.fetchone() == (False,)
            cursor.execute("SELECT current_setting('server_version')")
            print(f"\nserver_version={cursor.fetchone()[0]}")


def test_verify_accepts_the_mapped_person_and_refuses_everyone_else(
        staff, monkeypatch):
    enforce()
    with service_login(ops.EDUCATIONAL_ROLE_GRANTS, "idv") as (
            alias, _service, person):
        # Unmapped.
        with pytest.raises(oi.IdentityRefused, match="is not mapped"):
            oi.verify(staff["educator"], alias)
        mapping = OperatorIdentity.objects.create(db_role=person,
                                                  user=staff["educator"])
        # Mapped: the person, not the service role, is proved.
        assert oi.verify(staff["educator"], alias).db_role == person
        # Mismatch: this login is not the other staff account.
        with pytest.raises(oi.IdentityRefused,
                           match=f"belongs to staff account "
                                 f"{staff['educator'].username}"):
            oi.verify(staff["other"], alias)
        # Shared: a login known to be shared is never a person.
        monkeypatch.setattr(oi, "ALWAYS_SHARED", oi.ALWAYS_SHARED | {person})
        with pytest.raises(oi.IdentityRefused, match="is a shared role"):
            oi.verify(staff["educator"], alias)
        monkeypatch.setattr(oi, "ALWAYS_SHARED",
                            oi.ALWAYS_SHARED - {person})
        # Revoked: the mapping is never re-pointed or deleted, only revoked.
        OperatorIdentity.objects.filter(pk=mapping.pk).update(
            revoked_at=timezone.now())
        with pytest.raises(oi.IdentityRefused, match="is not mapped"):
            oi.verify(staff["educator"], alias)


def test_a_login_cannot_assume_a_service_role_it_does_not_hold(staff):
    with service_login(ops.EDUCATIONAL_ROLE_GRANTS, "idm") as (
            alias, _service, _person):
        with service_login(ops.APPROVAL_ROLE_GRANTS, "idm2") as (
                _alias2, other_service, _person2):
            with pytest.raises(DatabaseError, match="permission denied"):
                with transaction.atomic(using=alias):
                    with connections[alias].cursor() as cursor:
                        cursor.execute(f'SET ROLE "{other_service}"')


def test_the_trigger_refuses_a_forged_actor_through_the_production_login(
        staff, version):
    """The Python check is bypassed (rows are inserted directly): only the
    0062 trigger stands between this login and a forged educational
    review."""
    with service_login(ops.EDUCATIONAL_ROLE_GRANTS, "idt") as (
            alias, _service, person):
        OperatorIdentity.objects.create(db_role=person, user=staff["educator"])
        # Policy off: legacy behaviour, any actor is recorded as named.
        before = EducationalReview.objects.count()
        enforce()
        with pytest.raises(DatabaseError, match="may not record"):
            educate_through(alias, version, staff["other"])
        assert EducationalReview.objects.count() == before
        educate_through(alias, version, staff["educator"])
        assert EducationalReview.objects.filter(
            reviewer=staff["educator"]).count() == 1


def test_the_trigger_refuses_an_unmapped_or_revoked_production_login(
        staff, version):
    with service_login(ops.EDUCATIONAL_ROLE_GRANTS, "idu") as (
            alias, _service, person):
        enforce()
        with pytest.raises(DatabaseError, match="may not record"):
            educate_through(alias, version, staff["educator"])
        OperatorIdentity.objects.create(db_role=person, user=staff["educator"],
                                        revoked_at=timezone.now())
        with pytest.raises(DatabaseError, match="may not record"):
            educate_through(alias, version, staff["educator"])
        assert not EducationalReview.objects.exists()


def test_no_production_role_can_write_the_mapping_or_the_policy():
    """Every production role (union of its lists) holds no privilege on the
    mapping or the policy; the person logins hold none of their own."""
    roles = sorted({role for role, _g, _w in
                    ops.CANONICAL_COMMAND_GRANTS.values()})
    for role in roles:
        with service_login(ops.production_role_grants(role), "idp") as (
                alias, service, person):
            with connections["default"].cursor() as cursor:
                for table in ("groups_operatoridentity",
                              "groups_operatoridentitypolicy"):
                    for who in (service, person):
                        for privilege in ("SELECT", "INSERT", "UPDATE",
                                          "DELETE", "TRUNCATE"):
                            cursor.execute(
                                "SELECT has_table_privilege(%s, %s, %s)",
                                [who, table, privilege])
                            assert cursor.fetchone() == (False,), (
                                role, who, table, privilege)
            # ... and the SECURITY DEFINER lookups still answer for it.
            with connections[alias].cursor() as cursor:
                cursor.execute("SELECT groups_operator_identity_enforced(), "
                               "groups_operator_identity_session_user_id()")
                assert cursor.fetchone() == (False, None)
