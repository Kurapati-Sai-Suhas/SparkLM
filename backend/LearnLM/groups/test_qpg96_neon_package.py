"""
QP-G96 Agent B (review findings F-05, F-06): the Neon rehearsal package's
read-only verifier (`scripts/qpg96_neon_verify.py`) and branch migration
driver (`docs/release/qpg96_sql/qpg96_branch_migrate.py`) refuse what they
document refusing, and pass on a correct local database.

LOCAL ONLY. Every target is the local test database (127.0.0.1). The
"remote" host names below are never contacted: each case is refused before
any connection (the assertions check the refusal text and exit code 2).
Nothing here is Neon or production evidence.

The scripts run in a SUBPROCESS (their `main` neutralises the `default`
alias and blanks the environment, which must not happen inside the test
session); pure helpers and the read-only session are tested in-process.
"""

import contextlib
import copy
import importlib.util
import os
import pathlib
import subprocess
import sys
import uuid

import pytest
from django.db import connection, connections
from django.db.utils import load_backend

BACKEND = pathlib.Path(__file__).resolve().parents[1]
REPO = BACKEND.parents[1]
VERIFY = BACKEND / "scripts" / "qpg96_neon_verify.py"
DRIVER = REPO / "docs" / "release" / "qpg96_sql" / "qpg96_branch_migrate.py"
SQL_DIR = REPO / "docs" / "release" / "qpg96_sql"
LEAF = "0069_qpg96_operator_identity_multi_login"

#: Roles 10_roles_and_grants.sql expects to exist already (production has
#: them) and the four it creates.
EXISTING_ROLES = ("learnlm_approve_rw", "learnlm_census_ro",
                  "learnlm_oracle_rw", "learnlm_promote_rw",
                  "learnlm_status_rw")
NEW_ROLES = ("learnlm_version_rw", "learnlm_certify_rw",
             "learnlm_educate_rw", "learnlm_activate_rw")
OPERATOR_ALIAS_PREFIXES = (
    "REMEDIATE", "PREIMAGE", "HIDDENTEST", "CONTRACT", "BOILERPLATE",
    "ORACLE", "APPROVE", "PROMOTE", "STATUS", "VERSION", "CERTIFY",
    "EDUCATE", "ACTIVATE", "CANARY", "CENSUS")

pytestmark = pytest.mark.django_db


def _load(path, name):
    """Import a script without writing __pycache__ next to it (F-11)."""
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


verify = _load(VERIFY, "qpg96_neon_verify_under_test")
driver = _load(DRIVER, "qpg96_branch_migrate_under_test")


# ── helpers ──────────────────────────────────────────────────────────────

def db_name():
    return connection.settings_dict["NAME"]


def target_env(prefix, **override):
    s = connection.settings_dict
    env = {f"{prefix}_USER": s["USER"], f"{prefix}_PASSWORD": s["PASSWORD"],
           f"{prefix}_HOST": s["HOST"], f"{prefix}_PORT": str(s["PORT"]),
           f"{prefix}_DB": db_name(), f"{prefix}_SSLMODE": "disable"}
    env.update({f"{prefix}_{k}": v for k, v in override.items()})
    return env


def run(script, *args, env=None):
    """Run a script in a clean subprocess: no PG*/QPG96_* inherited, no
    operator alias, no bytecode written."""
    base = {k: v for k, v in os.environ.items()
            if not k.startswith(("PG", "QPG96_"))}
    for prefix in OPERATOR_ALIAS_PREFIXES:
        base[f"{prefix}_USER"] = ""
    base["PYTHONDONTWRITEBYTECODE"] = "1"
    base.update(env or {})
    done = subprocess.run([sys.executable, str(script), *args], cwd=BACKEND,
                          env=base, capture_output=True, text=True,
                          timeout=300)
    return done.returncode, done.stdout + done.stderr


def verify_args(*extra, alias="t_rehearsal", prefix="QPG96_T"):
    return ("--alias", alias, "--from-env", prefix,
            "--expect-database", db_name(), *extra)


def driver_args(*extra, owner=None):
    if owner is None:
        owner = connection.settings_dict["USER"]
    return ("--alias", "t_branch", "--from-env", "QPG96_T",
            "--expect-database", db_name(), "--expect-owner", owner, *extra)


def scalar(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params or [])
        return cursor.fetchone()[0]


def execute(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


REMOTE = "ep-qpg96-test-0000.example.invalid"


# ── pure helpers (F-05) ──────────────────────────────────────────────────

@pytest.mark.parametrize("module", [verify, driver], ids=["verify", "driver"])
@pytest.mark.parametrize("host,expected", [
    ("127.0.0.1", True), ("::1", True), ("localhost", True),
    ("", False), (None, False), ("/var/run/postgresql", False),
    (REMOTE, False), ("10.0.0.5", False),
])
def test_only_a_loopback_address_counts_as_loopback(module, host, expected):
    check = getattr(module, "_is_loopback", None) or module.is_loopback
    assert bool(check(host)) is expected


@pytest.mark.parametrize("module", [verify, driver], ids=["verify", "driver"])
def test_every_libpq_redirection_variable_is_cleared(module):
    names = ("PGHOST", "PGHOSTADDR", "PGPORT", "PGSERVICE", "PGSERVICEFILE",
             "PGOPTIONS", "PGSSLMODE", "PGDATABASE", "PGUSER", "PGPASSFILE",
             "PGSYSCONFDIR")
    environ = {name: "x" for name in names}
    environ["PATH"] = "keep"
    cleared = module.clear_libpq_environment(environ)
    assert sorted(cleared) == sorted(names)
    assert environ == {"PATH": "keep"}


@pytest.mark.parametrize("module", [verify, driver], ids=["verify", "driver"])
@pytest.mark.parametrize("configured,host,hostaddr,ok", [
    ("127.0.0.1", "127.0.0.1", "127.0.0.1", True),
    ("localhost", "localhost", "::1", True),
    ("127.0.0.1", "127.0.0.1", "192.0.2.10", False),    # PGHOSTADDR-style
    ("127.0.0.1", "127.0.0.1", "", False),              # unknown address
    (REMOTE, REMOTE, "192.0.2.10", True),
    (REMOTE, "ep-other.example.invalid", "192.0.2.10", False),
])
def test_the_connected_address_must_be_the_configured_target(
        module, configured, host, hostaddr, ok):
    problem = module.connected_target_problem(host, hostaddr, configured)
    assert (problem is None) is ok, problem


# ── verifier: refusals (exit 2, nothing queried) ─────────────────────────

def test_verifier_refuses_the_default_alias():
    code, out = run(VERIFY, "--alias", "default", "--expect-database", "x")
    assert code == 2 and "default" in out


@pytest.mark.parametrize("override,extra,needle", [
    ({"HOST": "ep-qpg96-test-0000-pooler.example.invalid"},
     ("--expect-host-prefix", "ep-qpg96-test"), "pooled endpoint"),
    ({"HOST": REMOTE}, (), "--expect-host-prefix is required"),
    ({"HOST": REMOTE}, ("--expect-host-prefix", "ep-other"),
     "does not start with"),
    ({"DB": "neondb"}, (), "not --expect-database"),
    ({"HOST": ""}, (), "missing QPG96_T_HOST"),
])
def test_verifier_refuses_an_unsafe_target(override, extra, needle):
    code, out = run(VERIFY, *verify_args(*extra),
                    env=target_env("QPG96_T", **override))
    assert code == 2, out
    assert needle in out, out


def test_verifier_refuses_a_settings_alias_with_no_host():
    """F-05: a legacy operator alias with an empty HOST used to pass as
    loopback; libpq would then follow PGHOST. Now it is non-loopback and
    needs (and fails) --expect-host-prefix."""
    env = {"STATUS_USER": "qpg96_nobody", "STATUS_PASSWORD": "x",
           "STATUS_DB": db_name(), "STATUS_HOST": "",
           "PGHOST": "127.0.0.1", "PGPORT": "1"}
    code, out = run(VERIFY, "--alias", "status", "--expect-database",
                    db_name(), env=env)
    assert code == 2, out
    assert "non-loopback" in out, out


def test_verifier_ignores_libpq_environment_variables():
    """F-05: PGSERVICE/PGHOSTADDR/PGOPTIONS cannot redirect or alter the
    connection: they are cleared before Django loads."""
    env = target_env("QPG96_T")
    env.update(PGSERVICE="qpg96_no_such_service", PGHOSTADDR="192.0.2.10",
               PGOPTIONS="-c default_transaction_read_only=off")
    code, out = run(VERIFY, *verify_args("--stage", "migrations"), env=env)
    assert code == 0, out
    assert "ALL PASS (6/6)" in out


# ── verifier: positive and failing checks ───────────────────────────────

def test_verifier_passes_the_schema_of_a_database_at_0069():
    code, out = run(VERIFY, *verify_args("--stage", "migrations"),
                    env=target_env("QPG96_T"))
    assert code == 0, out
    assert "ALL PASS (6/6)" in out


def test_the_verifier_session_is_read_only():
    alias = f"g96b_ro_{uuid.uuid4().hex[:8]}"
    configuration = copy.deepcopy(connections["default"].settings_dict)
    configuration.update(CONN_MAX_AGE=0, TEST={
        "MIRROR": None, "NAME": None, "CHARSET": None, "COLLATION": None,
        "MIGRATE": True})
    configuration["OPTIONS"] = {k: v for k, v in
                                (configuration.get("OPTIONS") or {}).items()
                                if k != "pool"}
    wrapper = load_backend(configuration["ENGINE"]).DatabaseWrapper(
        configuration, alias)
    setattr(connections._connections, alias, wrapper)
    try:
        session = verify.Verifier(wrapper, "migrations").make_read_only(
            db_name())
        assert session["transaction_read_only"] == "on"
        with pytest.raises(Exception) as caught:
            with wrapper.cursor() as cursor:
                cursor.execute("CREATE TEMP TABLE g96b_probe (x int)")
        assert "read-only" in str(caught.value)
    finally:
        wrapper.close()
        delattr(connections._connections, alias)


@contextlib.contextmanager
def committed(sql_do, sql_undo):
    execute(sql_do)
    try:
        yield
    finally:
        execute(sql_undo)


@pytest.mark.django_db(transaction=True)
def test_verifier_fails_when_the_lock_function_has_another_owner():
    role = f"g96b_owner_{uuid.uuid4().hex[:8]}"
    owner = scalar("SELECT pg_get_userbyid(proowner) FROM pg_proc WHERE oid = "
                   "'groups_lock_question_for_activation(bigint)'::regprocedure")
    execute(f'CREATE ROLE "{role}" NOLOGIN')
    try:
        with committed(
                f'ALTER FUNCTION groups_lock_question_for_activation(bigint) '
                f'OWNER TO "{role}"',
                f'ALTER FUNCTION groups_lock_question_for_activation(bigint) '
                f'OWNER TO "{owner}"'):
            code, out = run(VERIFY, *verify_args("--stage", "migrations"),
                            env=target_env("QPG96_T"))
    finally:
        execute(f'DROP ROLE "{role}"')
    assert code == 1, out
    assert "[FAIL] 0067: lock function owned by the table owner" in out
    assert "[FAIL] functions: every groups_* function owned" in out


@pytest.mark.django_db(transaction=True)
def test_an_unreviewed_applied_migration_fails_the_verifier_and_the_driver():
    name = "0070_qpg96_unreviewed_probe"
    with committed(
            f"INSERT INTO django_migrations (app, name, applied) "
            f"VALUES ('groups', '{name}', now())",
            f"DELETE FROM django_migrations WHERE app = 'groups' "
            f"AND name = '{name}'"):
        v_code, v_out = run(VERIFY, *verify_args("--stage", "migrations"),
                            env=target_env("QPG96_T"))
        d_code, d_out = run(DRIVER, *driver_args("--resume"),
                            env=target_env("QPG96_T"))
    assert v_code == 1 and name in v_out, v_out
    assert d_code == 2 and "unexpected applied migrations" in d_out, d_out


@contextlib.contextmanager
def production_roles_applied():
    """10_roles_and_grants.sql + 20_census_revokes.sql on the test
    database, committed; undone afterwards (privileges revoked in this
    database, roles this test created dropped)."""
    created = []
    for role in EXISTING_ROLES + NEW_ROLES:
        if not scalar("SELECT count(*) FROM pg_roles WHERE rolname = %s",
                      [role]):
            if role in EXISTING_ROLES:
                execute(f'CREATE ROLE "{role}" NOLOGIN')
            created.append(role)
    try:
        for name in ("10_roles_and_grants.sql", "20_census_revokes.sql"):
            execute((SQL_DIR / name).read_text(encoding="utf-8"))
        yield
    finally:
        for role in EXISTING_ROLES + NEW_ROLES:
            if scalar("SELECT count(*) FROM pg_roles WHERE rolname = %s",
                      [role]):
                execute(f'DROP OWNED BY "{role}"')
        for role in created:
            if scalar("SELECT count(*) FROM pg_roles WHERE rolname = %s",
                      [role]):
                execute(f'DROP ROLE "{role}"')


@pytest.mark.django_db(transaction=True)
def test_verifier_passes_every_grant_check_after_the_grant_files():
    with production_roles_applied():
        code, out = run(VERIFY, *verify_args("--stage", "grants"),
                        env=target_env("QPG96_T"))
    assert code == 0, out
    assert "ALL PASS (20/20)" in out


# ── driver ───────────────────────────────────────────────────────────────

def test_driver_refuses_the_default_alias():
    code, out = run(DRIVER, "--alias", "default", "--from-env", "QPG96_T",
                    "--expect-database", "x", "--expect-owner", "y")
    assert code == 2 and "default" in out


@pytest.mark.parametrize("override,extra,needle", [
    ({"HOST": "ep-qpg96-br-pooler.example.invalid"},
     ("--expect-host-prefix", "ep-qpg96-br", "--refuse-host-prefix",
      "ep-qpg96-prod"), "pooled endpoint"),
    ({"HOST": "ep-qpg96-br-1.example.invalid"},
     ("--expect-host-prefix", "ep-qpg96-br"), "are both required"),
    ({"HOST": "ep-qpg96-prod-1.example.invalid"},
     ("--expect-host-prefix", "ep-qpg96-prod-1", "--refuse-host-prefix",
      "ep-qpg96-prod"), "--refuse-host-prefix (production)"),
    ({"HOST": "ep-qpg96-br-1.example.invalid"},
     ("--expect-host-prefix", "ep-qpg96-x", "--refuse-host-prefix",
      "ep-qpg96-prod"), "does not start with --expect-host-prefix"),
    ({"HOST": ""}, (), "missing QPG96_T_HOST"),
    ({"DB": "neondb"}, (), "not --expect-database"),
])
def test_driver_refuses_an_unsafe_target(override, extra, needle):
    code, out = run(DRIVER, *driver_args(*extra),
                    env=target_env("QPG96_T", **override))
    assert code == 2, out
    assert needle in out, out


def test_driver_refuses_when_the_owner_is_not_the_expected_owner():
    code, out = run(DRIVER, *driver_args("--resume", owner="neondb_owner"),
                    env=target_env("QPG96_T"))
    assert code == 2 and "differ" in out, out


def test_driver_refuses_without_resume_when_the_plan_is_already_applied():
    code, out = run(DRIVER, *driver_args(), env=target_env("QPG96_T"))
    assert code == 2 and "already applied" in out, out


def test_driver_refuses_a_plan_that_differs_from_the_reviewed_plan():
    code, out = run(DRIVER, *driver_args(
        "--resume", "--extra-migration", "0070_qpg96_not_in_the_graph"),
        env=target_env("QPG96_T"))
    assert code == 2 and "differs from the reviewed plan" in out, out


def test_driver_plan_only_on_a_database_at_0069_writes_nothing():
    before = scalar("SELECT count(*) FROM django_migrations")
    env = target_env("QPG96_T")
    env.update(PGSERVICE="qpg96_no_such_service", PGHOSTADDR="192.0.2.10")
    code, out = run(DRIVER, *driver_args("--resume"), env=env)
    assert code == 0, out
    assert "PLAN ONLY" in out and LEAF in out
    assert scalar("SELECT count(*) FROM django_migrations") == before


def test_the_reviewed_plan_ends_at_the_current_leaf():
    assert driver.EXPECTED_PLAN[-1] == LEAF
    assert verify.LEAF == LEAF
    applied = scalar("SELECT max(name) FROM django_migrations "
                     "WHERE app = 'groups'")
    assert applied == LEAF
