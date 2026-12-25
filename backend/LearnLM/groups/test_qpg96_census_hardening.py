"""
QP-G96 Agent D: historical-census hardening (decision report D96-01..D96-04).

  D96-01  an explicit `census` alias (CENSUS_*, service role
          learnlm_census_ro); `--alias default` refused on production; the
          no-write gate runs on EVERY target, not only a database named
          `neondb`.
  D96-02  a census role that can read either Judge0 ledger table (or only
          its token column) is refused.
  D96-03  no write privilege of any kind on ANY relation in `public`, table-
          or column-level (held_writes-style), nor CREATE on the schema or
          the database.
  D96-04  the collection runs in ONE `REPEATABLE READ READ ONLY` transaction
          and is refused unless `transaction_read_only` is `on`.
  D96-06  `servable` follows the serving rule's status half: a RETIRED or
          BLOCKED question is not servable.
  D96-09  a schema below migration 0055 is refused by name, before any
          privilege probe could crash on a missing relation.

Local Docker PostgreSQL only (PG 15 and exact 17.11). Production is
SIMULATED by patching `describe_target`; nothing reaches Neon, Judge0 or any
provider. Real NOLOGIN service roles and NOINHERIT person logins are created
and dropped by `service_login`, so every privilege is PostgreSQL's own
answer, not a mock.
"""

import contextlib
import json
import uuid
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections, transaction
from django.test.utils import CaptureQueriesContext

from common import operator_aliases as oa
from groups import census_gates, historical_census
from groups.conftest import tainted
from groups.management.commands import _preimage_ops as ops
from groups.management.commands.historical_content_census import (
    CENSUS_FORBIDDEN,
)
from groups.models import CodingPortal, Question, Topic
from groups.test_qpg94_grants_support import _execute, service_login

pytestmark = pytest.mark.django_db(transaction=True)

CENSUS_TABLES = ("groups_question", "groups_referencesolution",
                 "groups_oracleexecution", "groups_questionapproval",
                 "groups_remediationaction")
READ = [f"GRANT SELECT ON {table} TO {{role}}" for table in CENSUS_TABLES]
CASES = [{"stdin": "1\n", "expected_output": "1"},
         {"stdin": "2\n", "expected_output": "2"}]

SECRET = "G96D-SECRET-pw-41aa"
HOST = "ep-g96d-sentinel-host.example.invalid"
PERSON = "op_g96d_sentinel_person"


# ═════════════════════════════════════════════════════════════
# Helpers
# ═════════════════════════════════════════════════════════════

@pytest.fixture
def bank():
    portal = CodingPortal.objects.create(name="G96D Portal")
    topic, _ = Topic.objects.get_or_create(
        name="G96DTopic", defaults={"structure_type": "flat",
                                    "portal": portal})
    rows = []
    for pk, cases in ((96101, CASES), (96102, tainted(CASES)), (96103, [])):
        rows.append(Question.objects.create(
            id=pk, title=f"G96D {pk}", content="<p>A statement.</p>",
            topic=topic, base_difficulty=1200.0,
            boilerplate_code={"python": "def f(x):\n    pass\n"},
            hidden_test_cases=json.loads(json.dumps(cases)),
            hidden_wrapper_code={}, execution_contract_version="v1"))
    return topic


def run_census(tmp_path, *argv):
    out = tmp_path / f"census-{uuid.uuid4().hex[:6]}.json"
    printed = StringIO()
    call_command("historical_content_census", "--json-out", str(out), *argv,
                 stdout=printed)
    return json.loads(out.read_text(encoding="utf-8")), printed.getvalue()


@contextlib.contextmanager
def production(monkeypatch):
    """`describe_target` reports production (database `neondb`); every
    other answer still comes from the real connection."""
    real = ops.describe_target
    monkeypatch.setattr(ops, "describe_target", lambda alias: {
        **real(alias), "database": "neondb", "is_production": True})
    try:
        yield
    finally:
        monkeypatch.setattr(ops, "describe_target", real)


def read_only_login(person):
    _execute(f'ALTER ROLE "{person}" SET default_transaction_read_only = on')


@contextlib.contextmanager
def default_as(service):
    """The `default` connection becomes `service` for the block (session
    authorization, so session_user is the service role too: the F-03 gate
    checks session_user)."""
    _execute(f'SET SESSION AUTHORIZATION "{service}"')
    try:
        yield
    finally:
        _execute("RESET SESSION AUTHORIZATION")


def census_env(**overrides):
    names = oa.env_names(oa.CENSUS_ALIAS)
    env = {names["USER"]: f"{PERSON}_census", names["PASSWORD"]: SECRET,
           names["HOST"]: HOST, names["ROLE"]: oa.CENSUS_SERVICE_ROLE}
    for suffix, value in overrides.items():
        if value is None:
            env.pop(names[suffix], None)
        else:
            env[names[suffix]] = value
    return env


def assert_no_leak(text):
    for sentinel in (SECRET, HOST, PERSON, "ep-g96d"):
        assert sentinel not in text, sentinel


# ═════════════════════════════════════════════════════════════
# D96-01a: the `census` alias (pure construction, no database)
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=False)
def test_the_census_alias_is_declared_but_is_not_a_writer_alias():
    assert oa.CENSUS_ALIAS == "census"
    assert oa.CENSUS_SERVICE_ROLE == "learnlm_census_ro"
    assert oa.CENSUS_ALIAS in oa.ALL_ALIASES
    # Not an operator (writer) alias: the writer catalogue, its production
    # allow-lists and the identity tooling keep their thirteen entries.
    assert oa.CENSUS_ALIAS not in oa.SERVICE_ROLES
    assert oa.CENSUS_ALIAS not in oa.OPERATOR_ALIASES
    for suffix in oa.SUFFIXES:
        assert f"CENSUS_{suffix}" in oa.ENVIRONMENT_VARIABLES


@pytest.mark.django_db(transaction=False)
@pytest.mark.parametrize("user", [None, "", "   "])
def test_no_census_user_means_no_census_alias(user):
    env = census_env(USER=user, PORT="not-a-port")
    assert oa.build_census_alias(env) is None
    assert oa.build_operator_aliases(env) == {}


@pytest.mark.django_db(transaction=False)
def test_a_personal_census_login_assumes_the_census_role():
    entry = oa.build_census_alias(census_env())
    assert dict(entry) == {
        "ENGINE": "django.db.backends.postgresql", "NAME": "neondb",
        "USER": f"{PERSON}_census", "PASSWORD": SECRET, "HOST": HOST,
        "PORT": "5432", "CONN_MAX_AGE": 0, "CONN_HEALTH_CHECKS": True,
        "ATOMIC_REQUESTS": False, "AUTOCOMMIT": True, "TIME_ZONE": None,
        "OPTIONS": {"options": "-c role=learnlm_census_ro",
                    "sslmode": "require"},
        "TEST": {"MIRROR": "default"},
    }
    assert oa.build_operator_aliases(census_env()) == {"census": entry}
    assert_no_leak(repr(entry))


@pytest.mark.django_db(transaction=False)
def test_the_shared_census_login_is_still_accepted_in_legacy_mode():
    env = {"CENSUS_USER": "learnlm_census_ro", "CENSUS_PASSWORD": SECRET,
           "CENSUS_HOST": HOST}
    entry = oa.build_census_alias(env)
    assert (entry["USER"], entry["OPTIONS"]) == ("learnlm_census_ro", {})


@pytest.mark.django_db(transaction=False)
@pytest.mark.parametrize("overrides, variable", [
    ({"ROLE": "learnlm_approve_rw"}, "CENSUS_ROLE"),
    ({"ROLE": "learnlm_census_ro -c default_transaction_read_only=off"},
     "CENSUS_ROLE"),
    ({"HOST": "ep-x-pooler.aws.neon.tech"}, "CENSUS_HOST"),
    ({"HOST": None}, "CENSUS_HOST"),
    ({"PASSWORD": None}, "CENSUS_PASSWORD"),
    ({"USER": "learnlm_census_ro"}, "CENSUS_USER"),
    ({"USER": "neondb_owner"}, "CENSUS_USER"),
    ({"USER": "postgres"}, "CENSUS_USER"),
    ({"PORT": "70000"}, "CENSUS_PORT"),
    ({"SSLMODE": "on"}, "CENSUS_SSLMODE"),
])
def test_an_invalid_census_configuration_refuses_to_load(overrides,
                                                         variable):
    with pytest.raises(oa.OperatorAliasError) as error:
        oa.build_operator_aliases(census_env(**overrides))
    text = str(error.value)
    assert variable in text and "census" in text
    assert_no_leak(text)


@pytest.mark.django_db(transaction=False)
def test_the_census_login_is_never_the_web_login_nor_another_functions():
    legacy = {"CENSUS_USER": "learnlm_census_ro", "CENSUS_PASSWORD": SECRET,
              "CENSUS_HOST": HOST}
    with pytest.raises(oa.OperatorAliasError, match="forbidden login"):
        oa.build_operator_aliases(legacy, default_user="learnlm_census_ro")
    env = {**census_env(), "APPROVE_USER": f"{PERSON}_census",
           "APPROVE_PASSWORD": SECRET, "APPROVE_HOST": HOST,
           "APPROVE_ROLE": "learnlm_approve_rw"}
    with pytest.raises(oa.OperatorAliasError,
                       match="APPROVE_USER, CENSUS_USER name the same") as e:
        oa.build_operator_aliases(env)
    assert_no_leak(str(e.value))


# ═════════════════════════════════════════════════════════════
# D96-01b: the gate runs on EVERY target; `default` refused on production
# ═════════════════════════════════════════════════════════════

def test_a_writable_role_is_refused_on_a_non_production_target(bank,
                                                               tmp_path):
    """The local superuser on a database NOT named `neondb` (a Neon branch
    with another name looks exactly like this) used to skip every check."""
    with pytest.raises(CommandError, match="no write privilege"):
        run_census(tmp_path)


def test_the_default_alias_is_refused_on_production(bank, tmp_path,
                                                    monkeypatch):
    with service_login(READ, "cdef") as (_alias, service, _person):
        with default_as(service), production(monkeypatch):
            with pytest.raises(CommandError, match="--alias census"):
                run_census(tmp_path, "--production-read-authorized")


def test_production_still_needs_the_owner_flag_first(bank, tmp_path,
                                                     monkeypatch):
    with service_login(READ, "cflag") as (alias, _service, person):
        read_only_login(person)
        with production(monkeypatch):
            with pytest.raises(CommandError, match="not authorized"):
                run_census(tmp_path, "--alias", alias)


def test_a_read_only_census_login_runs_on_a_local_target(bank, tmp_path):
    with service_login(READ, "cok") as (alias, _service, _person):
        doc, printed = run_census(tmp_path, "--alias", alias)
    assert historical_census.validate_evidence(doc) == []
    assert doc["summary"]["questions"] == 3
    assert doc["target"]["is_production"] is False
    assert "REPEATABLE READ" in printed and "READ ONLY" in printed


def test_a_read_only_census_login_runs_on_simulated_production(
        bank, tmp_path, monkeypatch):
    with service_login(READ, "cprod") as (alias, _service, person):
        read_only_login(person)
        with production(monkeypatch):
            doc, _ = run_census(tmp_path, "--alias", alias,
                                "--production-read-authorized")
    assert doc["target"]["is_production"] is True
    assert doc["summary"]["questions"] == 3


def test_production_requires_a_read_only_login(bank, tmp_path, monkeypatch):
    """`default_transaction_read_only = on` is part of the census role's
    contract (runbook §5); a login without it is refused on production."""
    with service_login(READ, "cnoro") as (alias, _service, _person):
        with production(monkeypatch):
            with pytest.raises(CommandError,
                               match="default_transaction_read_only"):
                run_census(tmp_path, "--alias", alias,
                           "--production-read-authorized")


# ═════════════════════════════════════════════════════════════
# D96-03: no write of any kind on any relation in `public`
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("grant, needle", [
    ("GRANT INSERT ON groups_codesubmission TO {role}",
     "INSERT on groups_codesubmission"),
    ("GRANT UPDATE (status) ON groups_codesubmission TO {role}",
     "UPDATE on groups_codesubmission"),
    ("GRANT DELETE ON groups_questionversion TO {role}",
     "DELETE on groups_questionversion"),
    ("GRANT TRUNCATE ON groups_topic TO {role}",
     "TRUNCATE on groups_topic"),
    ("GRANT TRIGGER ON groups_question TO {role}",
     "TRIGGER on groups_question"),
    ("GRANT REFERENCES (id) ON groups_user TO {role}",
     "REFERENCES on groups_user"),
    ("GRANT INSERT (decision) ON groups_educationalreview TO {role}",
     "INSERT on groups_educationalreview"),
    ("GRANT UPDATE ON groups_operatoridentitypolicy TO {role}",
     "UPDATE on groups_operatoridentitypolicy"),
    ("GRANT CREATE ON SCHEMA public TO {role}", "CREATE on schema public"),
    ("ALTER ROLE {role} CREATEDB", "the CREATEDB attribute"),
    # F-13b (Agent F, mutant M4i): the CREATEROLE row was untested.
    ("ALTER ROLE {role} CREATEROLE", "the CREATEROLE attribute"),
])
def test_any_write_anywhere_refuses_the_census(bank, tmp_path, grant,
                                               needle):
    with service_login(READ + [grant], "cw") as (alias, _service, _person):
        with pytest.raises(CommandError, match="no write privilege") as e:
            run_census(tmp_path, "--alias", alias)
    assert needle in str(e.value)


def test_a_write_on_one_partition_refuses_the_census(bank, tmp_path):
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "SELECT c.relname FROM pg_inherits i JOIN pg_class c "
            "ON c.oid = i.inhrelid WHERE i.inhparent = "
            "'groups_codesubmission'::regclass ORDER BY 1 LIMIT 1")
        partition = cursor.fetchone()[0]
    grant = f"GRANT UPDATE ON {partition} TO {{role}}"
    with service_login(READ + [grant], "cpart") as (alias, _s, _p):
        with pytest.raises(CommandError, match="no write privilege") as e:
            run_census(tmp_path, "--alias", alias)
    assert partition in str(e.value)


def test_a_sequence_usage_refuses_the_census(bank, tmp_path):
    with connections["default"].cursor() as cursor:
        cursor.execute("SELECT pg_get_serial_sequence('groups_question', "
                       "'id')")
        sequence = cursor.fetchone()[0]
    grant = f"GRANT USAGE ON SEQUENCE {sequence} TO {{role}}"
    with service_login(READ + [grant], "cseq") as (alias, _s, _p):
        with pytest.raises(CommandError, match="no write privilege") as e:
            run_census(tmp_path, "--alias", alias)
    assert "USAGE on" in str(e.value)


def test_a_write_inherited_through_membership_refuses_the_census(bank,
                                                                 tmp_path):
    writer = f"g96d_writer_{uuid.uuid4().hex[:8]}"
    _execute(f'CREATE ROLE "{writer}" NOLOGIN')
    try:
        _execute(f'GRANT UPDATE (status) ON groups_question TO "{writer}"')
        with service_login(READ + [f'GRANT "{writer}" TO {{role}}'],
                           "cinh") as (alias, _s, _p):
            with pytest.raises(CommandError, match="no write privilege"):
                run_census(tmp_path, "--alias", alias)
    finally:
        _execute(f'DROP OWNED BY "{writer}"')
        _execute(f'DROP ROLE "{writer}"')


# ═════════════════════════════════════════════════════════════
# D96-02: no read of the Judge0 ledger (provider tokens)
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("grant, table", [
    ("GRANT SELECT ON groups_judge0ledgerevent TO {role}",
     "groups_judge0ledgerevent"),
    ("GRANT SELECT (token) ON groups_judge0ledgerevent TO {role}",
     "groups_judge0ledgerevent"),
    ("GRANT SELECT (id) ON groups_judge0ledgerevent TO {role}",
     "groups_judge0ledgerevent"),
    ("GRANT SELECT ON groups_judge0ledgerrun TO {role}",
     "groups_judge0ledgerrun"),
])
def test_a_census_role_that_can_read_the_ledger_is_refused(bank, tmp_path,
                                                           grant, table):
    with service_login(READ + [grant], "cled") as (alias, _s, _p):
        with pytest.raises(CommandError, match="Judge0 ledger") as e:
            run_census(tmp_path, "--alias", alias)
    assert table in str(e.value)


# ═════════════════════════════════════════════════════════════
# D96-04: one REPEATABLE READ, READ ONLY transaction
# ═════════════════════════════════════════════════════════════

def test_the_collection_runs_in_one_read_only_repeatable_read_snapshot(
        bank, tmp_path, monkeypatch):
    """A question committed by another session in the MIDDLE of the
    collection is invisible to it: every statement shares one snapshot."""
    seen = {}
    real = historical_census.collect

    def collect(using, *, target):
        with connections[using].cursor() as cursor:
            cursor.execute(
                "SELECT current_setting('transaction_isolation'), "
                "current_setting('transaction_read_only'), "
                "(SELECT count(*) FROM groups_question)")
            seen["setting"] = cursor.fetchone()
        Question.objects.using("default").create(   # another session
            id=96199, title="G96D late", content="<p>late</p>",
            topic=bank, base_difficulty=1200.0, boilerplate_code={},
            hidden_test_cases=json.loads(json.dumps(CASES)),
            hidden_wrapper_code={}, execution_contract_version="v1")
        return real(using, target=target)

    monkeypatch.setattr(historical_census, "collect", collect)
    with service_login(READ, "csnap") as (alias, _s, _p):
        with CaptureQueriesContext(connections[alias]) as queries:
            doc, _ = run_census(tmp_path, "--alias", alias)
    assert seen["setting"] == ("repeatable read", "on", 3)
    assert doc["summary"]["questions"] == 3
    assert 96199 not in {row["question_id"] for row in doc["questions"]}
    statements = [q["sql"].strip().upper() for q in queries]
    assert ("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            in statements)
    # Nothing but reads and transaction control is sent.
    for sql in statements:
        assert sql.split()[0] in ("SELECT", "SET", "BEGIN", "ROLLBACK"), sql


def test_the_census_refuses_unless_the_transaction_is_read_only(
        bank, tmp_path, monkeypatch):
    monkeypatch.setattr(census_gates, "READ_ONLY_SNAPSHOT_SQL", "SELECT 1")
    with service_login(READ, "cnotro") as (alias, _s, _p):
        with pytest.raises(CommandError, match="transaction_read_only"):
            run_census(tmp_path, "--alias", alias)


def test_the_census_refuses_a_snapshot_that_is_not_repeatable_read(
        bank, tmp_path, monkeypatch):
    """F-13 (Agent F, mutant M4f): READ ONLY alone is not enough; the
    statements must share one REPEATABLE READ snapshot."""
    monkeypatch.setattr(census_gates, "READ_ONLY_SNAPSHOT_SQL",
                        "SET TRANSACTION READ ONLY")
    with service_login(READ, "cnorr") as (alias, _s, _p):
        with pytest.raises(CommandError, match="transaction_isolation"):
            run_census(tmp_path, "--alias", alias)


def test_production_refuses_a_caller_held_transaction(bank, tmp_path,
                                                      monkeypatch):
    """On production the census owns its transaction: inside a caller's
    transaction it could not set REPEATABLE READ, so it refuses."""
    with service_login(READ, "cnest") as (alias, _s, person):
        read_only_login(person)
        with production(monkeypatch):
            with transaction.atomic(using=alias):
                with pytest.raises(CommandError, match="its own transaction"):
                    run_census(tmp_path, "--alias", alias,
                               "--production-read-authorized")


def test_nothing_is_written_and_the_file_is_not_written_on_refusal(
        bank, tmp_path):
    before = list(Question.objects.order_by("pk").values_list(
        "pk", "status", "trust_state"))
    target = tmp_path / "refused.json"
    with pytest.raises(CommandError):
        call_command("historical_content_census", "--json-out", str(target),
                     stdout=StringIO())
    assert not target.exists()
    assert list(Question.objects.order_by("pk").values_list(
        "pk", "status", "trust_state")) == before


# ═════════════════════════════════════════════════════════════
# D96-06: `servable` is status-aware, like the serving rule
# ═════════════════════════════════════════════════════════════

def test_retired_and_blocked_questions_are_not_servable(bank, tmp_path):
    Question.objects.filter(pk=96101).update(status=Question.STATUS_RETIRED)
    Question.objects.filter(pk=96102).update(status=Question.STATUS_BLOCKED)
    late = Question.objects.create(
        id=96104, title="G96D draft", content="<p>A statement.</p>",
        topic=bank, base_difficulty=1200.0, boilerplate_code={},
        hidden_test_cases=json.loads(json.dumps(CASES)),
        hidden_wrapper_code={}, execution_contract_version="v1")
    with service_login(READ, "cserv") as (alias, _s, _p):
        doc, _ = run_census(tmp_path, "--alias", alias)
    by_id = {row["question_id"]: row for row in doc["questions"]}
    assert by_id[96101]["servable"] is False          # RETIRED
    assert by_id[96102]["servable"] is False          # BLOCKED
    assert by_id[late.pk]["servable"] is True         # deliverable DRAFT
    assert by_id[96103]["servable"] is False          # empty suite
    assert doc["summary"]["servable"] == 1
    assert doc["summary"]["servable_with_llm_unverified_cases"] == 0


@pytest.mark.django_db(transaction=False)
def test_the_census_status_rule_is_the_serving_rule():
    from groups import coding_views
    assert historical_census.NOT_SERVABLE_STATUSES == \
        coding_views.NOT_SERVABLE_STATUSES


# ═════════════════════════════════════════════════════════════
# D96-09: a pre-0055 schema is refused by name, not by a crash
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("ddl, missing", [
    (["ALTER TABLE groups_qualityrun RENAME TO groups_qualityrun_g96"],
     "groups_qualityrun"),
    (["ALTER TABLE groups_questionreview RENAME TO groups_questionreview_g96"],
     "groups_questionreview"),
    (["ALTER TABLE groups_questionapproval RENAME COLUMN quality_run_id "
      "TO quality_run_id_g96"], "groups_questionapproval.quality_run_id"),
    (["ALTER TABLE groups_questionapproval RENAME COLUMN review_id "
      "TO review_id_g96"], "groups_questionapproval.review_id"),
])
def test_a_schema_below_0055_is_refused_by_name(bank, tmp_path, ddl,
                                                missing):
    """The pre-0055 shape is rebuilt INSIDE a transaction that is rolled
    back (PostgreSQL DDL is transactional), and the census runs in that
    transaction as a read-only role, so it sees the old shape."""
    role = f"g96d_old_{uuid.uuid4().hex[:8]}"
    with transaction.atomic():
        with connections["default"].cursor() as cursor:
            for statement in ddl:
                cursor.execute(statement)
            cursor.execute(f'CREATE ROLE "{role}" NOLOGIN')
            for table in CENSUS_TABLES:
                cursor.execute(f'GRANT SELECT ON {table} TO "{role}"')
            cursor.execute(f'SET LOCAL ROLE "{role}"')
        with pytest.raises(CommandError,
                           match="below migration 0055") as refused:
            run_census(tmp_path)
        transaction.set_rollback(True)
    assert missing in str(refused.value)
    assert "runs only after the release migration" in str(refused.value)
    with connections["default"].cursor() as cursor:   # rolled back
        cursor.execute("SELECT to_regclass('groups_qualityrun') IS NOT NULL")
        assert cursor.fetchone()[0] is True


# ═════════════════════════════════════════════════════════════
# F-03 (Agent F): writes reachable with SET ROLE, and the login's own
# ═════════════════════════════════════════════════════════════

@contextlib.contextmanager
def throwaway_role(*grants):
    role = f"g96d_extra_{uuid.uuid4().hex[:8]}"
    _execute(f'CREATE ROLE "{role}" NOLOGIN')
    try:
        for grant in grants:
            _execute(grant.format(role=f'"{role}"'))
        yield role
    finally:
        _execute(f'DROP OWNED BY "{role}"')
        _execute(f'DROP ROLE "{role}"')


def test_a_writer_reachable_by_set_role_refuses_the_census(bank, tmp_path):
    """The census role is a NOINHERIT member of a writer: no inherited
    privilege, but `SET ROLE <writer>` would give the connection a write."""
    with throwaway_role("GRANT SELECT, UPDATE (status) ON groups_question "
                        "TO {role}") as writer:
        # NOINHERIT first: on PG 16+ a membership's INHERIT option defaults
        # to the member's attribute AT GRANT TIME.
        with service_login(READ + ["ALTER ROLE {role} NOINHERIT",
                                   f'GRANT "{writer}" TO {{role}}'],
                           "cset") as (alias, _service, _person):
            # Precondition: nothing is inherited, the old gates pass.
            assert census_gates.held_writes(alias) == []
            ops.gate_no_write_privilege(alias, forbidden=CENSUS_FORBIDDEN)
            with pytest.raises(CommandError,
                               match="no write privilege") as refused:
                run_census(tmp_path, "--alias", alias)
    assert writer in str(refused.value)
    assert "SET ROLE" in str(refused.value)


def test_any_membership_of_the_census_role_refuses_the_census(bank,
                                                              tmp_path):
    """Fail closed: the census role may be a member of nothing (any
    membership is a privilege path; on PG 16+ whatever its options)."""
    with throwaway_role("GRANT SELECT ON groups_topic TO {role}") as other:
        with service_login(READ + [f'GRANT "{other}" TO {{role}}'],
                           "cmem") as (alias, _service, _person):
            with pytest.raises(CommandError, match="member of"):
                run_census(tmp_path, "--alias", alias)


def test_the_person_logins_own_writes_refuse_the_census(bank, tmp_path):
    """`SET ROLE NONE` returns the connection to the person login: its own
    privileges count too."""
    with service_login(READ, "cown") as (alias, _service, person):
        _execute(f'GRANT SELECT, UPDATE ON groups_question TO "{person}"')
        with pytest.raises(CommandError, match="no write privilege") as e:
            run_census(tmp_path, "--alias", alias)
    assert "session login" in str(e.value)
    assert "UPDATE on groups_question" in str(e.value)


def test_the_person_login_may_belong_to_the_census_role_only(bank,
                                                             tmp_path):
    with throwaway_role() as other:
        with service_login(READ, "cpm") as (alias, _service, person):
            _execute(f'GRANT "{other}" TO "{person}"')
            with pytest.raises(CommandError, match="member of") as e:
                run_census(tmp_path, "--alias", alias)
    assert other in str(e.value)


def test_the_person_login_may_not_read_the_ledger(bank, tmp_path):
    with service_login(READ, "cpl") as (alias, _service, person):
        _execute(f'GRANT SELECT (token) ON groups_judge0ledgerevent '
                 f'TO "{person}"')
        with pytest.raises(CommandError, match="Judge0 ledger"):
            run_census(tmp_path, "--alias", alias)


# ═════════════════════════════════════════════════════════════
# F-04 (Agent F): `--alias default` refused before any query on production
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("key, value", [
    ("HOST", "ep-g96d-x.eu-central-1.aws.neon.tech"),
    ("NAME", "neondb"),
])
def test_default_alias_on_production_is_refused_before_any_query(
        bank, tmp_path, monkeypatch, key, value):
    default = connections["default"]
    default.ensure_connection()
    monkeypatch.setitem(default.settings_dict, key, value)
    with CaptureQueriesContext(default) as queries:
        with pytest.raises(CommandError, match="--alias census"):
            run_census(tmp_path, "--production-read-authorized")
    assert len(queries) == 0, [q["sql"] for q in queries]


# ═════════════════════════════════════════════════════════════
# F-07 (Agent F): the identity tooling knows the personal census login
# ═════════════════════════════════════════════════════════════

def _identity_check():
    import importlib.util
    import pathlib
    script = (pathlib.Path(__file__).resolve().parent.parent / "scripts"
              / "qpg96_identity_check.py")
    spec = importlib.util.spec_from_file_location("qpg96_identity_check_d",
                                                  script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.django_db(transaction=False)
def test_the_identity_check_accepts_the_census_alias():
    ic = _identity_check()
    assert ic.validate_alias("census") == oa.CENSUS_SERVICE_ROLE
    out = StringIO()
    assert ic.main(["--alias", "census"], out=out) == 2   # CENSUS_USER blank
    assert "not configured" in out.getvalue()


def test_the_identity_check_passes_a_read_only_personal_census_login():
    ic = _identity_check()
    with service_login(READ, "cid") as (alias, service, person):
        read_only_login(person)
        connections[alias].close()
        out = StringIO()
        rows = ic.check(alias, expected_role=service, census=True, out=out)
        got = {name: verdict for name, verdict, _d in rows}
        assert got["login read-only by default"] == "PASS", out.getvalue()
        assert got["person alone holds nothing"] == "PASS"
        assert got["mapped staff account"] == "INFO"
        assert out.getvalue().rstrip().endswith("RESULT: PASS"), \
            out.getvalue()


def test_the_identity_check_fails_a_census_login_that_can_write():
    ic = _identity_check()
    with service_login(READ, "cidw") as (alias, service, _person):
        out = StringIO()
        rows = ic.check(alias, expected_role=service, census=True, out=out)
        got = {name: verdict for name, verdict, _d in rows}
        assert got["login read-only by default"] == "FAIL"


@pytest.mark.django_db(transaction=False)
def test_the_identity_check_reports_the_legacy_census_login_as_info():
    ic = _identity_check()
    facts = {
        "server_version": "17.11", "server_version_num": 170011,
        "database": "neondb", "session_user": "op_alice_census",
        "current_user": "learnlm_census_ro",
        "role_setting": "learnlm_census_ro",
        "authenticated": "op_alice_census", "ssl": True,
        "person": dict(ic.PERSON_ATTRIBUTES),
        "service": (True, False),          # the shared census login exists
        "memberships": [("learnlm_census_ro", False, True, False)],
        "person_table_privileges": 0, "person_lock_execute": False,
        "identity_schema": True, "enforced": False, "mapped_user_id": None,
        "default_read_only": "on",
    }
    entry = {"HOST": "ep-x.eu-central-1.aws.neon.tech",
             "OPTIONS": {"options": "-c role=learnlm_census_ro",
                         "sslmode": "require"}}
    got = {n: v for n, v, _d in ic.evaluate(
        facts, expected_role="learnlm_census_ro", settings_entry=entry,
        census=True)}
    assert got["service role is NOLOGIN, not superuser"] == "INFO"
    assert got["mapped staff account"] == "INFO"
    assert "FAIL" not in got.values()
    got = {n: v for n, v, _d in ic.evaluate(
        {**facts, "service": (False, True)}, expected_role="learnlm_census_ro",
        settings_entry=entry, census=True)}
    assert got["service role is NOLOGIN, not superuser"] == "FAIL"


@pytest.mark.django_db(transaction=False)
def test_identity_02_accepts_a_census_login_and_derives_its_role():
    import pathlib
    import re as regex
    sql = (pathlib.Path(__file__).resolve().parents[3] / "docs" / "release"
           / "qpg96_sql" / "identity_02_person_logins.sql").read_text(
        encoding="utf-8")
    pattern = regex.search(r"~ '(\^op_[^']+)'", sql).group(1)
    case = regex.search(r"(CASE substring\(:'login'.*?END)", sql,
                        regex.S).group(1)
    with connections["default"].cursor() as cursor:
        for login, service in (("op_alice_census", "learnlm_census_ro"),
                               ("op_alice_approve", "learnlm_approve_rw"),
                               ("op_alice_hiddentest",
                                "learnlm_hidden_test_rw")):
            cursor.execute(f"SELECT %s ~ %s, "
                           f"{case.replace(chr(58) + chr(39) + 'login' + chr(39), '%s')}",
                           [login, pattern] + [login] * case.count(":'login'"))
            ok, derived = cursor.fetchone()
            assert ok is True and derived == service, (login, derived)
        cursor.execute("SELECT %s ~ %s", ["op_alice_censusx", pattern])
        assert cursor.fetchone()[0] is False
    assert "default_transaction_read_only" in sql
