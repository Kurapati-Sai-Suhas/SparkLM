"""
QP-G96 Agent C: `scripts/qpg96_identity_check.py`, the owner's READ-ONLY
per-alias operator-identity check, run against REAL local non-superuser
roles built the production way (groups/test_qpg94_grants_support.py):

    service role  NOLOGIN, holding a `_preimage_ops` grant list
    person login  LOGIN NOINHERIT, member of that one service role

It also proves, locally only, the two fallbacks the production plan
(docs/release/SPARKLM_QPG96_OPERATOR_IDENTITY_PRODUCTION_PLAN.md §4.3)
offers in case Neon's direct endpoint drops or rejects the startup option
`-c role=`:

  F1  Django's OPTIONS['assume_role'] (SET ROLE right after connect);
  F2  a per-login server default, ALTER ROLE ... IN DATABASE ... SET role;

and the PG 16+ grant form `GRANT <service> TO <person> WITH INHERIT FALSE,
SET TRUE` used by docs/release/qpg96_sql/identity_02_person_logins.sql.

Nothing here touches Neon, production or Judge0. These are local results
(TESTED LOCALLY), not Neon evidence.
"""

import contextlib
import importlib.util
import io
import pathlib
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.db import DatabaseError, connections, transaction

from groups import question_versions
from groups.management.commands import _preimage_ops as ops
from groups.models import (
    CodingPortal, EducationalReview, OperatorIdentity, OperatorIdentityPolicy,
    Question, Topic,
)
from groups.test_qpg94_grants_support import (
    PASSWORD, _execute, _wrapper, database_name, render, service_login,
)

pytestmark = pytest.mark.django_db(transaction=True)

SCRIPT = (pathlib.Path(__file__).resolve().parent.parent / "scripts"
          / "qpg96_identity_check.py")
RUBRIC = {key: True for key in EducationalReview.RUBRIC_KEYS}


def _load():
    spec = importlib.util.spec_from_file_location("qpg96_identity_check",
                                                  SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ic = _load()


def server_version_num():
    with connections["default"].cursor() as cursor:
        cursor.execute("SELECT current_setting('server_version_num')::int")
        return cursor.fetchone()[0]


def verdicts(rows):
    return {name: verdict for name, verdict, _detail in rows}


def run_check(alias, role, **kwargs):
    out = io.StringIO()
    rows = ic.check(alias, expected_role=role, out=out, **kwargs)
    return rows, out.getvalue()


@pytest.fixture
def staff():
    make = get_user_model().objects.create_user
    return {name: make(username=f"g96c-{name}-{uuid.uuid4().hex[:6]}",
                       email=f"g96c-{name}@example.test", password="pw",
                       is_staff=True)
            for name in ("educator", "other")}


@pytest.fixture
def version():
    portal = CodingPortal.objects.create(name="G96 identity portal")
    topic = Topic.objects.create(name="G96Identity", structure_type="flat",
                                 portal=portal)
    question = Question.objects.create(
        title="identity", content="<p>x</p>", topic=topic,
        base_difficulty=1200.0, boilerplate_code={},
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={})
    snapshot, _created = question_versions.snapshot_legacy(question,
                                                           label="g96c")
    return snapshot


@contextlib.contextmanager
def custom_login(grants, tag, *, options=None, person_inherit=False,
                 grant_sql=None, role_default=False):
    """Like service_login, with the fallback knobs this file proves."""
    suffix = uuid.uuid4().hex[:8]
    service = f"g96c_{tag}_{suffix}"
    person = f"g96c_op_{tag}_{suffix}"
    alias = f"g96c_{tag}_{suffix}"
    inherit = "INHERIT" if person_inherit else "NOINHERIT"
    _execute(f'CREATE ROLE "{service}" NOLOGIN NOSUPERUSER NOCREATEDB '
             f'NOCREATEROLE NOREPLICATION NOBYPASSRLS')
    _execute(f'CREATE ROLE "{person}" LOGIN PASSWORD \'{PASSWORD}\' '
             f'NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION '
             f'NOBYPASSRLS {inherit}')
    wrapper = None
    try:
        for grant in grants:
            _execute(render(grant, f'"{service}"'))
        _execute((grant_sql or 'GRANT "{service}" TO "{person}"').format(
            service=service, person=person))
        if role_default:
            _execute(f'ALTER ROLE "{person}" IN DATABASE "{database_name()}" '
                     f'SET role = \'{service}\'')
        wrapper = _wrapper(alias, person,
                           (options or {}) if not callable(options)
                           else options(service))
        yield alias, service, person
    finally:
        if wrapper is not None:
            wrapper.close()
            delattr(connections._connections, alias)
        for role in (person, service):
            _execute(f'DROP OWNED BY "{role}"')
            _execute(f'DROP ROLE "{role}"')


def educate_through(alias, version, reviewer):
    with transaction.atomic(using=alias):
        return EducationalReview.objects.using(alias).create(
            version_id=version.pk, reviewer_id=reviewer.pk, decision="ACCEPT",
            rubric=RUBRIC)


# ── guards: refused before Django touches any connection ──────────────────

@pytest.mark.parametrize("argv, why", [
    ([], "--alias is required"),
    (["--alias", "default"], "web application"),
    (["--alias", "canary"], "non-production"),
    (["--alias", "approvex"], "not an operator alias"),
    (["--alias", "reseed"], "not an operator alias"),
    (["--alias", "approve"], "not configured"),      # pytest blanks *_USER
])
def test_refusals(argv, why):
    out = io.StringIO()
    assert ic.main(argv, out=out) == 2
    assert "REFUSED" in out.getvalue() and why in out.getvalue()


def test_every_operator_alias_is_accepted_by_the_guard():
    from common.operator_aliases import SERVICE_ROLES
    assert len(SERVICE_ROLES) == 13
    for alias, role in SERVICE_ROLES.items():
        assert ic.validate_alias(alias) == role


def test_an_error_never_echoes_its_message(monkeypatch):
    from django.conf import settings

    def boom(*_a, **_k):
        raise RuntimeError("postgresql://op_x:SECRETPW@ep-x.neon.tech/neondb")
    monkeypatch.setitem(settings.DATABASES, "approve", {"ENGINE": "x"})
    monkeypatch.setattr(ic, "check", boom)
    out = io.StringIO()
    assert ic.main(["--alias", "approve"], out=out) == 3
    text = out.getvalue()
    assert "RuntimeError" in text
    assert "SECRETPW" not in text and "neon.tech" not in text


# ── the production arrangement (-c role=) ─────────────────────────────────

def test_production_arrangement_unmapped_then_mapped(staff):
    with service_login(ops.EDUCATIONAL_ROLE_GRANTS, "c96") as (
            alias, service, person):
        rows, text = run_check(alias, service)
        got = verdicts(rows)
        assert f"session_user={person}" in text
        assert f"current_user={service}" in text
        for name in ("session_user", "no impersonation",
                     "service role applied", "login is not a service role",
                     "person attributes", "exactly one membership",
                     "person alone holds nothing",
                     "service role is NOLOGIN, not superuser",
                     "direct endpoint", "TLS"):
            assert got[name] == "PASS", (name, text)
        if server_version_num() >= 160000:
            assert got["membership grant options"] == "PASS", text
        assert got["mapped staff account"] == "FAIL"          # not mapped
        assert "NONE (unmapped)" in text
        assert "policy enforced=False" in text
        assert text.rstrip().endswith("RESULT: FAIL (1)")

        OperatorIdentity.objects.create(db_role=person, user=staff["educator"])
        rows, text = run_check(alias, service)
        assert verdicts(rows)["mapped staff account"] == "PASS"
        assert f"mapped to session_user: {staff['educator'].pk}" in text
        assert text.rstrip().endswith("RESULT: PASS")
        rows, _ = run_check(alias, service,
                            expect_user_id=staff["educator"].pk)
        assert verdicts(rows)["mapped staff account"] == "PASS"
        rows, _ = run_check(alias, service, expect_user_id=staff["other"].pk)
        assert verdicts(rows)["mapped staff account"] == "FAIL"

        OperatorIdentityPolicy.objects.update_or_create(
            id=1, defaults={"enforced": True})
        _rows, text = run_check(alias, service)
        assert "policy enforced=True" in text

        # No secret, no endpoint in the output.
        assert PASSWORD not in text
        assert connections[alias].settings_dict["HOST"] not in text


def test_without_the_role_option_the_person_holds_nothing():
    with service_login(ops.EDUCATIONAL_ROLE_GRANTS, "c96n",
                       set_role=False) as (alias, service, person):
        rows, text = run_check(alias, service)
        got = verdicts(rows)
        assert got["service role applied"] == "FAIL"
        assert f"current_user={person}" in text
        assert got["person alone holds nothing"] == "PASS"
        # The read-only lookups still answer for an unprivileged login.
        assert "NONE (unmapped)" in text


def test_a_wrong_expected_role_fails():
    with service_login(ops.EDUCATIONAL_ROLE_GRANTS, "c96w") as (
            alias, _service, _person):
        rows, _ = run_check(alias, "learnlm_approve_rw")
        got = verdicts(rows)
        assert got["service role applied"] == "FAIL"
        assert got["exactly one membership"] == "FAIL"


def test_an_inheriting_login_is_reported():
    """A login created INHERIT (e.g. by a console default) holds the
    service role's privileges by itself: two checks fail."""
    with custom_login(ops.EDUCATIONAL_ROLE_GRANTS, "c96i",
                      options=lambda s: {"options": f"-c role={s}"},
                      person_inherit=True) as (alias, service, _person):
        rows, _ = run_check(alias, service)
        got = verdicts(rows)
        assert got["person attributes"] == "FAIL"
        assert got["person alone holds nothing"] == "FAIL"


# ── fallbacks if Neon's direct endpoint drops `-c role=` ──────────────────

def test_f1_assume_role_keeps_the_person_and_the_trigger_holds(
        staff, version):
    """Django's OPTIONS['assume_role'] runs SET ROLE after connecting:
    session_user stays the person, so verify() and the 0062 trigger see the
    same login as with `-c role=`. RESET ROLE gives back nothing."""
    with custom_login(ops.EDUCATIONAL_ROLE_GRANTS, "c96f1",
                      options=lambda s: {"assume_role": s}) as (
            alias, service, person):
        rows, text = run_check(alias, service)
        assert verdicts(rows)["service role applied"] == "PASS", text
        assert "assume_role (SET ROLE after connect)" in text
        assert f"session_user={person}" in text

        OperatorIdentity.objects.create(db_role=person, user=staff["educator"])
        OperatorIdentityPolicy.objects.update_or_create(
            id=1, defaults={"enforced": True})
        with pytest.raises(DatabaseError, match="may not record"):
            educate_through(alias, version, staff["other"])
        educate_through(alias, version, staff["educator"])
        assert EducationalReview.objects.filter(
            reviewer=staff["educator"]).count() == 1

        with pytest.raises(DatabaseError, match="permission denied"):
            with transaction.atomic(using=alias):
                with connections[alias].cursor() as cursor:
                    cursor.execute("RESET ROLE")
                    cursor.execute("SELECT count(*) FROM groups_question")


def test_f2_a_server_side_role_default_applies_without_any_option():
    """ALTER ROLE <person> IN DATABASE <db> SET role = <service>: the server
    applies it at session start, independent of the startup packet."""
    with custom_login(ops.EDUCATIONAL_ROLE_GRANTS, "c96f2",
                      options={}, role_default=True) as (
            alias, service, person):
        rows, text = run_check(alias, service)
        got = verdicts(rows)
        assert got["service role applied"] == "PASS", text
        assert f"session_user={person}" in text
        assert got["person alone holds nothing"] == "PASS"


def test_pg16_grant_with_inherit_false_set_true():
    """The exact grant form of identity_02_person_logins.sql (PG 16+):
    even an INHERIT login then holds nothing by itself."""
    if server_version_num() < 160000:
        pytest.skip("GRANT ... WITH INHERIT/SET needs PostgreSQL 16+")
    with custom_login(
            ops.EDUCATIONAL_ROLE_GRANTS, "c96g",
            options=lambda s: {"options": f"-c role={s}"},
            person_inherit=True,
            grant_sql='GRANT "{service}" TO "{person}" '
                      'WITH INHERIT FALSE, SET TRUE') as (
            alias, service, _person):
        rows, text = run_check(alias, service)
        got = verdicts(rows)
        assert got["membership grant options"] == "PASS", text
        assert got["person alone holds nothing"] == "PASS", text
        assert got["service role applied"] == "PASS", text
        assert got["person attributes"] == "FAIL"     # rolinherit = true


# ── pure evaluation: endpoint and TLS ─────────────────────────────────────

def _facts(**overrides):
    facts = {
        "server_version": "17.11", "server_version_num": 170011,
        "database": "neondb", "session_user": "op_a_approve",
        "current_user": "learnlm_approve_rw",
        "role_setting": "learnlm_approve_rw",
        "authenticated": "op_a_approve", "ssl": True,
        "person": dict(ic.PERSON_ATTRIBUTES),
        "service": (False, False),
        "memberships": [("learnlm_approve_rw", False, True, False)],
        "person_table_privileges": 0, "person_lock_execute": False,
        "identity_schema": True, "enforced": False, "mapped_user_id": 7,
    }
    facts.update(overrides)
    return facts


def _entry(host="ep-x-123.eu-central-1.aws.neon.tech", sslmode="require"):
    return {"HOST": host, "OPTIONS": {"options": "-c role=learnlm_approve_rw",
                                      "sslmode": sslmode}}


def test_evaluate_all_pass_on_a_clean_production_shape():
    rows = ic.evaluate(_facts(), expected_role="learnlm_approve_rw",
                       settings_entry=_entry())
    assert all(v != "FAIL" for _n, v, _d in rows), rows
    assert not any("neon.tech" in d for _n, _v, d in rows)


@pytest.mark.parametrize("facts, entry, failing", [
    ({}, _entry(host="ep-x-123-pooler.eu.aws.neon.tech"), "direct endpoint"),
    ({"ssl": False}, _entry(), "TLS"),
    ({"authenticated": "postgres"}, _entry(), "no impersonation"),
    ({"current_user": "op_a_approve"}, _entry(), "service role applied"),
    ({"memberships": [("learnlm_approve_rw", True, True, False)]}, _entry(),
     "membership grant options"),
    ({"memberships": [("learnlm_approve_rw", False, True, False),
                      ("learnlm_promote_rw", False, True, False)]}, _entry(),
     "exactly one membership"),
    ({"person_table_privileges": 3}, _entry(), "person alone holds nothing"),
    ({"person_lock_execute": True}, _entry(), "person alone holds nothing"),
    ({"service": (True, False)}, _entry(),
     "service role is NOLOGIN, not superuser"),
    ({"session_user": "learnlm_approve_rw",
      "authenticated": "learnlm_approve_rw"}, _entry(),
     "login is not a service role"),
    ({"mapped_user_id": None}, _entry(), "mapped staff account"),
    ({"identity_schema": False}, _entry(), "identity mechanism present"),
])
def test_evaluate_fails_each_unsafe_shape(facts, entry, failing):
    rows = ic.evaluate(_facts(**facts), expected_role="learnlm_approve_rw",
                       settings_entry=entry)
    assert verdicts(rows)[failing] == "FAIL", rows
