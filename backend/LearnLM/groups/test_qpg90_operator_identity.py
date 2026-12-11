"""
GR-106 (QP-G90): an operator is the person behind the database LOGIN of the
connection the command writes through — not whatever `--operator` says.

Every test here uses REAL PostgreSQL login roles and separate connections
(one Django alias per login). Roles are created per test with a random suffix
and dropped afterwards; their password is a throwaway for this local cluster.
"""
import uuid
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections
from django.utils import timezone

from groups import operator_identity as oi
from groups.conftest import staff_account
from groups.models import OperatorIdentity, QuestionApproval, QuestionReview
from groups import test_qpg88_evidence_integrity as evidence_tests
from groups.test_qpg88_evidence_integrity import SHOPPED, chain, digest_for, gate

topic = evidence_tests.topic
staff = evidence_tests.staff

PASSWORD = "g90-identity-local-test"   # throwaway: local test roles only


@pytest.fixture
def enforce(monkeypatch):
    monkeypatch.setenv(oi.ENV_FLAG, oi.ENFORCE)


#: One alias per login the tests use, registered as MIRRORS of `default` for
#: THIS MODULE ONLY: Django only lets a test use aliases it was told about
#: before the test case is built, and a mirror needs no database of its own.
#: They are removed again when the module finishes, so tests elsewhere that
#: walk every configured alias never meet them. Each test swaps in its own
#: throwaway role as the alias's USER.
LOGIN_ALIASES = ("g90op_a", "g90op_su", "g90op_rev", "g90op_app", "g90op_w")
DBS = ["default", *LOGIN_ALIASES]


@pytest.fixture(scope="module", autouse=True)
def login_aliases(django_db_setup):
    # Module scope runs before each test's database helper is built, and after
    # the test database exists, so `default` already names the test database.
    base = dict(connections["default"].settings_dict)
    options = dict(base.get("OPTIONS") or {})
    options.pop("pool", None)
    added = [alias for alias in LOGIN_ALIASES
             if alias not in connections.settings]
    for alias in added:
        connections.settings[alias] = {
            **base, "OPTIONS": options,
            "TEST": {**(base.get("TEST") or {}), "MIRROR": "default"}}
    yield
    for alias in added:
        try:
            connections[alias].close()
            del connections[alias]
        except AttributeError:      # never opened in this thread
            pass
        connections.settings.pop(alias, None)


@pytest.fixture
def logins():
    """make(tag, superuser=False, member_of=None) -> (alias, role)."""
    suffix = uuid.uuid4().hex[:8]
    created, service, originals = [], [], {}

    def make(tag, *, superuser=False, member_of=None):
        role = f"g90op_{tag}_{suffix}"
        with connection.cursor() as cursor:
            cursor.execute(
                f'CREATE ROLE "{role}" LOGIN {"SUPERUSER" if superuser else ""} '
                f"PASSWORD '{PASSWORD}'")
            cursor.execute(
                f'GRANT ALL ON ALL TABLES IN SCHEMA public TO "{role}"')
            cursor.execute(
                f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public '
                f'TO "{role}"')
            if member_of:
                cursor.execute(f'GRANT "{member_of}" TO "{role}"')
        alias = f"g90op_{tag}"
        assert alias in LOGIN_ALIASES, alias
        wrapper = connections[alias]
        wrapper.close()
        originals.setdefault(alias, wrapper.settings_dict)
        # REPLACE, never mutate: a mirror shares `default`'s settings dict.
        options = dict(wrapper.settings_dict.get("OPTIONS") or {})
        options.pop("pool", None)
        wrapper.settings_dict = {**wrapper.settings_dict, "USER": role,
                                 "PASSWORD": PASSWORD, "OPTIONS": options}
        created.append((alias, role))
        return alias, role

    def make_service(tag):
        role = f"g90svc_{tag}_{suffix}"
        with connection.cursor() as cursor:
            cursor.execute(f'CREATE ROLE "{role}" NOLOGIN')
            cursor.execute(
                f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "{role}"')
        service.append(role)
        return role

    make.service = make_service
    yield make

    for alias, original in originals.items():
        connections[alias].close()
        connections[alias].settings_dict = original
    with connection.cursor() as cursor:
        for role in [r for _a, r in created] + service:
            cursor.execute(f'DROP OWNED BY "{role}"')
            cursor.execute(f'DROP ROLE "{role}"')


def mapped(role, user):
    return OperatorIdentity.objects.create(db_role=role, user=user)


# ═════════════════════════════════════════════════════════════
# The check itself, one refusal at a time
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True, databases=DBS)
def test_without_enforcement_the_name_is_taken_on_trust(staff, monkeypatch):
    monkeypatch.delenv(oi.ENV_FLAG, raising=False)
    assert oi.verify(staff, "default") is None
    assert "NOT VERIFIED" in oi.describe(None)


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_a_mapped_personal_login_proves_its_own_staff_account(
        enforce, logins, staff):
    alias, role = logins("a")
    mapped(role, staff)
    mapping = oi.verify(staff, alias)
    assert mapping.db_role == role
    assert oi.describe(mapping) == f"verified: login {role}"


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_a_login_cannot_act_for_another_staff_account(enforce, logins, staff):
    other = staff_account("g90-other-operator")
    alias, role = logins("a")
    mapped(role, staff)
    with pytest.raises(oi.IdentityRefused,
                       match=f"belongs to staff account {staff.username}, "
                             f"not {other.username}"):
        oi.verify(other, alias)


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_an_unmapped_login_is_refused(enforce, logins, staff):
    alias, role = logins("a")
    with pytest.raises(oi.IdentityRefused, match=f"{role} is not mapped"):
        oi.verify(staff, alias)


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_a_revoked_mapping_proves_nothing(enforce, logins, staff):
    alias, role = logins("a")
    OperatorIdentity.objects.create(db_role=role, user=staff,
                                    revoked_at=timezone.now())
    with pytest.raises(oi.IdentityRefused, match="is not mapped"):
        oi.verify(staff, alias)


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_a_shared_role_is_refused_even_when_mapped(enforce, logins, staff,
                                                   monkeypatch):
    alias, role = logins("a")
    mapped(role, staff)
    monkeypatch.setattr(oi, "ALWAYS_SHARED", oi.ALWAYS_SHARED | {role})
    with pytest.raises(oi.IdentityRefused, match="is a shared role"):
        oi.verify(staff, alias)


def test_the_service_roles_and_the_application_login_are_shared():
    shared = oi.shared_roles()
    for role in ("learnlm_approve_rw", "learnlm_promote_rw",
                 "learnlm_oracle_rw", "learnlm_preimage_rw", "neondb_owner",
                 "learnlm_census_ro", "postgres"):
        assert role in shared, role


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_a_superuser_login_is_refused(enforce, logins, staff):
    alias, role = logins("su", superuser=True)
    mapped(role, staff)
    with pytest.raises(oi.IdentityRefused, match="is a superuser"):
        oi.verify(staff, alias)


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_session_authorization_impersonation_is_refused(enforce, logins,
                                                        staff):
    """A superuser can make `session_user` report another login; the login
    that authenticated still shows in pg_stat_activity (observed on PG 15 and
    17.11), so the mismatch is refused."""
    su_alias, _su = logins("su", superuser=True)
    _alias, victim = logins("a")
    mapped(victim, staff)
    with connections[su_alias].cursor() as cursor:
        cursor.execute(f'SET SESSION AUTHORIZATION "{victim}"')
    try:
        assert oi.connected_login(su_alias)["session_user"] == victim
        with pytest.raises(oi.IdentityRefused, match="impersonation"):
            oi.verify(staff, su_alias)
    finally:
        with connections[su_alias].cursor() as cursor:
            cursor.execute("RESET SESSION AUTHORIZATION")


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_set_role_borrows_privileges_but_keeps_the_personal_login(
        enforce, logins, staff):
    """How production would work: a personal login assumes the shared
    service role's privileges with SET ROLE (or options='-c role=...')."""
    service = logins.service("approve")
    alias, role = logins("a", member_of=service)
    mapped(role, staff)
    with connections[alias].cursor() as cursor:
        cursor.execute(f'SET ROLE "{service}"')
    login = oi.connected_login(alias)
    assert (login["session_user"], login["current_user"]) == (role, service)
    assert oi.verify(staff, alias).db_role == role


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_no_connection_means_no_identity(enforce, staff):
    with pytest.raises(oi.IdentityRefused, match="did not say which connection"):
        oi.verify(staff, None)


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_an_unreadable_login_is_refused(enforce, staff, monkeypatch):
    def broken(alias):
        raise RuntimeError("connection reset")
    monkeypatch.setattr(oi, "connected_login", broken)
    with pytest.raises(oi.IdentityRefused, match="could not be read"):
        oi.verify(staff, "default")


# ═════════════════════════════════════════════════════════════
# Through the real commands: two people, two logins, four eyes
# ═════════════════════════════════════════════════════════════

def review_args(question, run, who, alias):
    reference = question.reference_solutions.get(is_active=True)
    return ["--question", str(question.pk), "--operator", who.username,
            "--quality-run", str(run.pk),
            "--digest", digest_for(question, reference, run),
            "--decision", "accept", "--confirm", "--alias", alias]


def approve_args(question, run, review, who, alias):
    reference = question.reference_solutions.get(is_active=True)
    return ["--question", str(question.pk), "--operator", who.username,
            "--quality-run", str(run.pk), "--review", str(review.pk),
            "--digest", digest_for(question, reference, run),
            "--confirm", "--alias", alias]


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_two_operators_cannot_record_under_each_others_identity(
        tmp_path, topic, staff, monkeypatch, logins):
    # The chain is built before enforcement, as the test fixture it is.
    question, _batch, _reference = chain(topic, staff, monkeypatch, "g90-id")
    run = gate(tmp_path, question, staff, "s", SHOPPED)
    reviewer = staff_account("g90-reviewer")
    reviewer_alias, reviewer_login = logins("rev")
    approver_alias, approver_login = logins("app")
    mapped(reviewer_login, reviewer)
    mapped(approver_login, staff)
    monkeypatch.setenv(oi.ENV_FLAG, oi.ENFORCE)

    # The reviewer's login cannot record a review as the approver ...
    with pytest.raises(CommandError, match="belongs to staff account "
                                           "g90-reviewer"):
        call_command("question_review_record",
                     *review_args(question, run, staff, reviewer_alias),
                     stdout=StringIO())
    assert not QuestionReview.objects.filter(question=question).exists()

    # ... but records its own.
    call_command("question_review_record",
                 *review_args(question, run, reviewer, reviewer_alias),
                 stdout=StringIO())
    review = QuestionReview.objects.get(question=question)
    assert review.reviewer_id == reviewer.pk

    # The reviewer's login cannot approve as the approver (identity) ...
    with pytest.raises(CommandError, match="belongs to staff account "
                                           "g90-reviewer"):
        call_command("question_approve",
                     *approve_args(question, run, review, staff,
                                   reviewer_alias), stdout=StringIO())
    # ... nor as itself (four eyes, unchanged).
    with pytest.raises(CommandError):
        call_command("question_approve",
                     *approve_args(question, run, review, reviewer,
                                   reviewer_alias), stdout=StringIO())
    assert not QuestionApproval.objects.filter(question=question).exists()

    # The approver's own login approves.
    call_command("question_approve",
                 *approve_args(question, run, review, staff, approver_alias),
                 stdout=StringIO())
    approval = QuestionApproval.objects.get(question=question)
    assert approval.approved_by_id == staff.pk


# ═════════════════════════════════════════════════════════════
# Least privilege: no technical role may write the mapping
# ═════════════════════════════════════════════════════════════

def test_every_technical_deny_list_forbids_writing_the_identity_mapping():
    from groups.management.commands import _preimage_ops as ops

    lists = [name for name in dir(ops) if name.endswith("_FORBIDDEN")
             and isinstance(getattr(ops, name), tuple)]
    assert len(lists) >= 10
    for name in lists:
        entries = set(getattr(ops, name))
        # Both tables: the mapping AND the policy row that switches
        # enforcement (a role able to write the policy could turn it off).
        for table in ("groups_operatoridentity",
                      "groups_operatoridentitypolicy"):
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert (table, None, privilege) in entries, \
                    (name, table, privilege)


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_a_role_that_could_rewrite_the_mapping_is_refused_by_the_gate(
        logins):
    """The deny-list is enforced, not decorative: a login holding INSERT on
    the mapping fails the privilege gate before anything is written."""
    from groups.management.commands import _preimage_ops as ops

    alias, _role = logins("w")      # holds ALL, so INSERT on the mapping
    with pytest.raises(ops.GateFailure, match="groups_operatoridentity"):
        ops.gate_write_privilege(alias, required=ops.APPROVAL_PROBE
                                 if hasattr(ops, "APPROVAL_PROBE") else None,
                                 forbidden=ops.OPERATOR_IDENTITY_FORBIDDEN)


# ═════════════════════════════════════════════════════════════
# Enforcement lives in the DATABASE (Agent C review of the first design)
# ═════════════════════════════════════════════════════════════

def enforce_in_database():
    from groups.models import OperatorIdentityPolicy

    OperatorIdentityPolicy.objects.update_or_create(
        id=1, defaults={"enforced": True})


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_the_environment_cannot_switch_database_enforcement_off(
        logins, staff, monkeypatch):
    other = staff_account("g90-other-operator")
    alias, role = logins("a")
    mapped(role, staff)
    enforce_in_database()
    monkeypatch.setenv(oi.ENV_FLAG, "off")
    assert oi.enforced(alias) is True
    with pytest.raises(oi.IdentityRefused, match="belongs to staff account"):
        oi.verify(other, alias)


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_the_database_refuses_an_act_recorded_under_another_account(
        logins, staff):
    """Even a client that skips `verify` (an edited command, a shell) cannot
    record an act under another staff account: the 0062 trigger refuses."""
    from django.db import DatabaseError
    from groups.models import RemediationBatch

    other = staff_account("g90-other-operator")
    alias, role = logins("a")
    mapped(role, staff)
    enforce_in_database()
    with pytest.raises(DatabaseError, match="may not record"):
        RemediationBatch.objects.using(alias).create(
            batch_key="g90-id-forged", purpose="g90", created_by=other)
    assert not RemediationBatch.objects.filter(batch_key="g90-id-forged").exists()
    RemediationBatch.objects.using(alias).create(
        batch_key="g90-id-own", purpose="g90", created_by=staff)
    assert RemediationBatch.objects.filter(batch_key="g90-id-own").exists()


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_the_database_refuses_an_unmapped_login_while_enforced(logins, staff):
    from django.db import DatabaseError
    from groups.models import RemediationBatch

    alias, _role = logins("a")
    enforce_in_database()
    with pytest.raises(DatabaseError, match="may not record"):
        RemediationBatch.objects.using(alias).create(
            batch_key="g90-id-unmapped", purpose="g90", created_by=staff)


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_without_enforcement_the_database_records_as_before(logins, staff):
    from groups.models import RemediationBatch

    alias, _role = logins("a")                  # unmapped, policy absent
    RemediationBatch.objects.using(alias).create(
        batch_key="g90-id-legacy", purpose="g90", created_by=staff)
    assert RemediationBatch.objects.filter(batch_key="g90-id-legacy").exists()


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_reversing_0062_is_refused_while_identity_is_configured(staff):
    import importlib

    from django.apps import apps as live_apps
    from django.db.migrations.exceptions import IrreversibleError

    migration = importlib.import_module(
        "groups.migrations.0062_operator_identity")

    class Editor:
        connection = connection

    migration.refuse_reversal_while_configured(live_apps, Editor())  # empty
    mapped("g90-some-login", staff)
    with pytest.raises(IrreversibleError, match="operator identity is configured"):
        migration.refuse_reversal_while_configured(live_apps, Editor())


# ═════════════════════════════════════════════════════════════
# Independent review (Agent D) findings D-07, D-08, D-09 and gaps
# ═════════════════════════════════════════════════════════════

def _question(topic, title):
    from groups.models import Question

    return Question.objects.create(
        title=title, content="<p>a</p>", topic=topic, base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        boilerplate_code={"python": "class Solution:\n    def f(self, x: int)"
                                    " -> int: pass\n"},
        hidden_wrapper_code={})


@pytest.mark.django_db(transaction=True, databases=DBS)
def test_the_database_guards_the_educational_and_version_actors_too(
        logins, staff, topic):
    """D-08 and the D-M07 gap: not only RemediationBatch is guarded."""
    from django.contrib.auth import get_user_model
    from django.db import DatabaseError
    from groups import question_versions
    from groups.models import EducationalReview, Question, QuestionVersion

    other = staff_account("g90-other-educator")
    question = _question(topic, "g90-id-edu")
    version, _ = question_versions.snapshot_legacy(question, label="t")
    alias, role = logins("a")
    mapped(role, staff)
    enforce_in_database()
    # Rows written through the login's own connection, so objects are read
    # through it as well (Django's router keeps relations on one alias).
    users = get_user_model().objects.using(alias)
    other_there, staff_there = users.get(pk=other.pk), users.get(pk=staff.pk)
    rubric = {key: True for key in EducationalReview.RUBRIC_KEYS}
    with pytest.raises(DatabaseError, match="may not record"):
        EducationalReview.objects.using(alias).create(
            version_id=version.pk, reviewer_id=other.pk, decision="ACCEPT",
            rubric=rubric)
    EducationalReview.objects.using(alias).create(
        version_id=version.pk, reviewer_id=staff.pk, decision="ACCEPT",
        rubric=rubric)
    assert list(EducationalReview.objects.values_list("reviewer_id", flat=True)
                ) == [staff.pk]

    Question.objects.filter(pk=question.pk).update(content="<p>b</p>")
    there = Question.objects.using(alias).get(pk=question.pk)
    with pytest.raises(DatabaseError, match="may not record"):
        question_versions.snapshot_legacy(there, label="t",
                                          created_by=other_there, using=alias)
    own, created = question_versions.snapshot_legacy(
        there, label="t", created_by=staff_there, using=alias)
    assert created and QuestionVersion.objects.get(pk=own.pk).created_by_id \
        == staff.pk


@pytest.mark.django_db(transaction=True)
def test_an_identity_trigger_on_a_missing_column_fails_loudly():
    """D-07: a renamed or misspelt guarded column must not switch the
    guard off — the trigger raises even with enforcement off."""
    from django.db import DatabaseError

    with connection.cursor() as cursor:
        cursor.execute("CREATE TABLE g90_identity_probe (id int)")
        try:
            cursor.execute(
                "CREATE TRIGGER g90_identity_probe_trg BEFORE INSERT ON "
                "g90_identity_probe FOR EACH ROW EXECUTE FUNCTION "
                "groups_operator_identity_check('reviewer_id')")
            with pytest.raises(DatabaseError, match="does not have"):
                cursor.execute("INSERT INTO g90_identity_probe VALUES (1)")
        finally:
            cursor.execute("DROP TABLE g90_identity_probe")


@pytest.mark.django_db
def test_every_guarded_actor_column_exists():
    """D-07: each (table, column) a migration guards is a real column."""
    import importlib

    guarded = list(importlib.import_module(
        "groups.migrations.0062_operator_identity").GUARDED)
    # Written out here, independently of GUARDED, so dropping an entry from
    # the migration is caught (mutation D-M07).
    expected = {
        ("groups_questionreview", "reviewer_id"),
        ("groups_questionapproval", "approved_by_id"),
        ("groups_questionapproval", "promoted_by_id"),
        ("groups_educationalreview", "reviewer_id"),
        ("groups_qualityrun", "recorded_by_id"),
        ("groups_remediationaction", "applied_by_id"),
        ("groups_remediationbatch", "created_by_id"),
        ("groups_remediationbatch", "frozen_by_id"),
        ("groups_referencesolution", "approved_by_id"),
        ("groups_questionversion", "created_by_id"),
        ("groups_questionpreimage", "captured_by_id"),
        ("groups_languagecertification", "recorded_by_id"),
        ("groups_versionactivation", "activated_by_id"),
    }
    assert expected <= {(t, c) for t, c, _e in guarded} | {
        (t, c) for t, c in importlib.import_module(
            "groups.migrations.0065_phase5_certification_guards"
        ).IDENTITY_GUARDED}
    guarded += [(t, c, "INSERT") for t, c in expected]
    guarded += [(table, column, "INSERT") for table, column in
                importlib.import_module(
                    "groups.migrations.0065_phase5_certification_guards"
                ).IDENTITY_GUARDED]
    with connection.cursor() as cursor:
        for table, column, _event in guarded:
            cursor.execute(
                "SELECT 1 FROM information_schema.columns WHERE "
                "table_name = %s AND column_name = %s", [table, column])
            assert cursor.fetchone(), f"{table}.{column} does not exist"
            cursor.execute(
                "SELECT 1 FROM pg_trigger t JOIN pg_class c ON c.oid = "
                "t.tgrelid WHERE c.relname = %s AND t.tgname LIKE %s",
                [table, f"%{column}%identity_trg"])
            assert cursor.fetchone(), f"no identity trigger on {table}.{column}"


@pytest.mark.django_db(transaction=True)
def test_without_an_alias_database_enforcement_still_refuses(
        staff, monkeypatch):
    """D-09: the DB policy alone (no env flag) refuses a caller that names
    no connection, instead of returning NOT VERIFIED."""
    monkeypatch.delenv(oi.ENV_FLAG, raising=False)
    assert oi.verify(staff, None) is None          # policy off: legacy
    enforce_in_database()
    assert oi.enforced(None) is True
    with pytest.raises(oi.IdentityRefused, match="did not say which connection"):
        oi.verify(staff, None)


def test_enforcement_is_assumed_when_the_database_cannot_answer(monkeypatch):
    """The D-M04 gap: an unreadable policy means enforced (fail closed)."""
    monkeypatch.delenv(oi.ENV_FLAG, raising=False)
    assert oi.enforced("no_such_alias") is True
