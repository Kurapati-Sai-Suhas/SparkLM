"""
QP-G94 Agent D (GR-152, GR-134): shared support for the grant tests.

Real NON-SUPERUSER roles, built inside the test, connected to exactly as
production connects (docs/PRODUCTION_ROLES_AND_GRANTS.md):

    service role   NOLOGIN, holds EXACTLY the grant list under test
    person login   LOGIN NOINHERIT NOSUPERUSER ..., member of the service
                   role, connecting with OPTIONS={'options': '-c role=<service>'}

so `session_user` is the person and `current_user` is the service role, and
every privilege the command uses is the service role's. Role names carry a
random suffix: roles are cluster-wide and other agents' suites run against
the same clusters, so no fixed production name is ever created here (the
production allow-lists are pointed at the test role for the duration of a
test instead).

No tests here: helpers only.
"""

import contextlib
import copy
import uuid

from django.db import DEFAULT_DB_ALIAS, connections
from django.db.utils import load_backend

PASSWORD = "g94d-local-test-only"     # throwaway, local test clusters only

#: Prerequisites a test connection cannot exercise: PUBLIC holds CONNECT on
#: the test database and USAGE on `public` by default, so dropping either
#: changes nothing a test can observe (same convention as
#: test_approval_write_path.UNTESTABLE_GRANTS). Production grants them.
UNTESTABLE = ("GRANT CONNECT", "GRANT USAGE ON SCHEMA")


def database_name():
    return connections[DEFAULT_DB_ALIAS].settings_dict["NAME"]


def render(grant, role):
    return grant.replace("{database}", database_name()).replace(
        "{role}", role)


def _execute(sql, params=None):
    with connections[DEFAULT_DB_ALIAS].cursor() as cursor:
        cursor.execute(sql, params)


def _wrapper(alias, user, options):
    template = connections[DEFAULT_DB_ALIAS].settings_dict
    configuration = copy.deepcopy(template)
    configuration.update(
        USER=user, PASSWORD=PASSWORD, CONN_MAX_AGE=0,
        CONN_HEALTH_CHECKS=True, OPTIONS=options,
        TEST={"MIRROR": None, "NAME": None, "CHARSET": None,
              "COLLATION": None, "MIGRATE": True})
    backend = load_backend(configuration["ENGINE"])
    wrapper = backend.DatabaseWrapper(configuration, alias)
    # Dynamically registered, as test_approval_write_path does: Django's
    # test guard allows connections it was not told about in advance.
    setattr(connections._connections, alias, wrapper)
    return wrapper


@contextlib.contextmanager
def service_login(grants, tag, *, set_role=True):
    """
    Yield (alias, service_role, person_login).

    `grants` are the templates under test, applied to the NOLOGIN service
    role and nothing else. The person login holds no privilege of its own.
    `set_role=False` connects as the person WITHOUT `-c role=`, to prove
    NOINHERIT means the person alone can do nothing.
    """
    suffix = uuid.uuid4().hex[:8]
    service = f"g94d_{tag}_{suffix}"
    person = f"g94d_op_{tag}_{suffix}"
    alias = f"g94d_{tag}_{suffix}"
    _execute(f'CREATE ROLE "{service}" NOLOGIN NOSUPERUSER NOCREATEDB '
             f'NOCREATEROLE NOREPLICATION NOBYPASSRLS')
    _execute(f'CREATE ROLE "{person}" LOGIN PASSWORD \'{PASSWORD}\' '
             f'NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION '
             f'NOBYPASSRLS NOINHERIT')
    wrapper = None
    try:
        for grant in grants:
            _execute(render(grant, f'"{service}"'))
        _execute(f'GRANT "{service}" TO "{person}"')
        options = {"options": f"-c role={service}"} if set_role else {}
        wrapper = _wrapper(alias, person, options)
        yield alias, service, person
    finally:
        if wrapper is not None:
            wrapper.close()
            delattr(connections._connections, alias)
        for role in (person, service):
            _execute(f'DROP OWNED BY "{role}"')
            _execute(f'DROP ROLE "{role}"')


def all_tables():
    """Every ordinary/partitioned table in `public` (not partitions)."""
    with connections[DEFAULT_DB_ALIAS].cursor() as cursor:
        cursor.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n "
            "ON n.oid = c.relnamespace WHERE n.nspname = 'public' "
            "AND c.relkind IN ('r', 'p') AND NOT c.relispartition "
            "ORDER BY 1")
        return [row[0] for row in cursor.fetchall()]


def held_writes(role):
    """
    Every write `role` holds anywhere in `public`, per PostgreSQL:
    ("table", PRIV) for a table-level INSERT/UPDATE/DELETE/TRUNCATE, and
    ("table.column", PRIV) for a column-level INSERT/UPDATE that is not
    also table-level. Exhaustive, so "no unnecessary write" is proved
    rather than sampled.
    """
    held = set()
    with connections[DEFAULT_DB_ALIAS].cursor() as cursor:
        for table in all_tables():
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE",
                              "TRIGGER", "REFERENCES"):
                cursor.execute("SELECT has_table_privilege(%s, %s, %s)",
                               [role, f"public.{table}", privilege])
                if cursor.fetchone()[0]:
                    held.add((table, privilege))
            for privilege in ("INSERT", "UPDATE"):
                if (table, privilege) in held:
                    continue
                cursor.execute(
                    "SELECT a.attname FROM pg_attribute a WHERE "
                    "a.attrelid = %s::regclass AND a.attnum > 0 AND NOT "
                    "a.attisdropped AND has_column_privilege(%s, "
                    "a.attrelid, a.attnum, %s) ORDER BY 1",
                    [f"public.{table}", role, privilege])
                held.update((f"{table}.{column}", privilege)
                            for (column,) in cursor.fetchall())
    return held


def state_fingerprint():
    """A digest of the full content of every table: equal before and after
    means nothing at all was written."""
    digest = {}
    with connections[DEFAULT_DB_ALIAS].cursor() as cursor:
        for table in all_tables():
            cursor.execute(
                f'SELECT count(*), md5(coalesce(string_agg(t::text, \'|\' '
                f'ORDER BY t::text), \'\')) FROM public."{table}" t')
            digest[table] = cursor.fetchone()
    return digest
