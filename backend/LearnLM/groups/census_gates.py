"""
Production connection gates for the census (M2 P2.7e).

The census's real safety mechanism. Python being read-only is a property of
code that can be edited; a database role without INSERT is a property of the
server that cannot.

Every gate ABORTS. None degrades, none warns-and-continues, and none has an
override that keeps the "production" label — because the failure this guards
against is not a crash, it is a report that says PRODUCTION at the top and
contains development numbers.

Gates, in order:

    1. exactly one intended alias, resolved
    2. the host is not loopback or private
    3. the alias is the one the operator named
    4. the role identity is readable
    5. the role has NO INSERT/UPDATE/DELETE/DDL privilege
    6. required migrations are applied

Nothing here prints a password, host, or connection string.
"""

import contextlib
import ipaddress

from django.db import connections, transaction

#: Tables whose write privileges are checked. Grading truth and learner state —
#: if the role can write to these, the census is running with credentials that
#: could destroy the thing it is measuring.
GUARDED_TABLES = (
    "groups_question",
    "groups_codesubmission",
    "groups_referencesolution",
    "groups_oracleexecution",
    "groups_questionapproval",
)

WRITE_PRIVILEGES = ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES")

#: Migrations the census's queries depend on. Below these, columns the report
#: needs do not exist and a census would silently describe an older schema.
REQUIRED_MIGRATIONS = (
    "0038_codesubmission_adaptive_eligible_question_status_and_more",
    "0039_reference_solution_lifecycle",
    "0041_output_provenance",
    "0042_question_approval",
)


class GateFailure(Exception):
    """A gate refused. The census must not run."""


def classify_host(host):
    """A host's network class, without disclosing the host itself."""
    if not host:
        return "EMPTY"
    if host.lower() in ("localhost", "localhost.localdomain"):
        return "LOOPBACK"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "REMOTE_HOSTNAME"
    if address.is_loopback:
        return "LOOPBACK"
    if address.is_private:
        return "PRIVATE"
    return "PUBLIC_IP"


def gate_alias(alias):
    """Gate 1 + 3: the named alias exists and is configured."""
    if alias not in connections.databases:
        raise GateFailure(
            f"no database alias named {alias!r}; configured aliases are "
            f"{sorted(connections.databases)}")
    config = connections.databases[alias]
    if not config.get("HOST"):
        raise GateFailure(
            f"alias {alias!r} has no HOST configured — it would connect to a "
            f"local socket, not production")
    return config


def gate_not_local(config, *, allow_non_production):
    """
    Gate 2: refuse loopback and private addresses.

    `allow_non_production` exists only so the census can be exercised against
    a synthetic database in tests. It does NOT relax any other gate, and the
    report is stamped `is_production=false` when it is used, so a
    non-production run can never be mistaken for a production one.
    """
    host_class = classify_host(config.get("HOST"))
    if host_class in ("LOOPBACK", "PRIVATE", "EMPTY"):
        if not allow_non_production:
            raise GateFailure(
                f"the configured database is {host_class} — this is a "
                f"development database, not production. A census that reports "
                f"development numbers under a production heading is worse "
                f"than no census. Configure production credentials, or pass "
                f"--allow-non-production to run against synthetic data (the "
                f"report will be stamped non-production).")
        return host_class, False
    return host_class, True


def gate_identity(alias):
    """Gate 4 + 6: read the server's own account of itself."""
    with connections[alias].cursor() as cursor:
        cursor.execute(
            "SELECT current_database(), current_user, "
            "       COALESCE(host(inet_server_addr()), 'local'), version()")
        database, user, server, version = cursor.fetchone()
    return {
        "database": database,
        "role": user,
        "server_address_class": classify_host(
            None if server == "local" else server),
        "server_version": version.split(" on ")[0],
    }


def gate_read_only(alias):
    """
    Gate 5: the role must hold NO write privilege on any guarded table.

    Asked of PostgreSQL via `has_table_privilege`, not inferred from a
    username or a connection option. `default_transaction_read_only` is
    deliberately NOT accepted as evidence: it is a session setting a later
    statement can reset, whereas a missing GRANT cannot be talked around.

    No write is attempted. Testing read-only-ness by trying an INSERT would
    mean attempting a production mutation to find out whether production
    mutations are possible.
    """
    findings, violations = {}, []
    with connections[alias].cursor() as cursor:
        for table in GUARDED_TABLES:
            cursor.execute("SELECT to_regclass(%s) IS NOT NULL", [table])
            if not cursor.fetchone()[0]:
                findings[table] = "ABSENT"
                continue
            granted = []
            for privilege in WRITE_PRIVILEGES:
                cursor.execute(
                    "SELECT has_table_privilege(current_user, %s, %s)",
                    [table, privilege])
                if cursor.fetchone()[0]:
                    granted.append(privilege)
            findings[table] = granted or ["read-only"]
            if granted:
                violations.append(f"{table}: {'/'.join(granted)}")

        cursor.execute(
            "SELECT has_database_privilege(current_user, current_database(), "
            "'CREATE')")
        can_create = cursor.fetchone()[0]
        if can_create:
            violations.append("database: CREATE (DDL)")
        findings["__database_create__"] = bool(can_create)

    return findings, violations


def gate_schema(alias):
    """Gate 6: the migrations the census's columns depend on are applied."""
    with connections[alias].cursor() as cursor:
        cursor.execute(
            "SELECT name FROM django_migrations WHERE app = 'groups'")
        applied = {row[0] for row in cursor.fetchall()}
    missing = [name for name in REQUIRED_MIGRATIONS if name not in applied]
    return sorted(applied)[-1] if applied else None, missing


def run_all(alias, *, allow_non_production=False, require_read_only=True):
    """
    Every gate, in order. Returns the identity dict, or raises `GateFailure`.

    Ordered so the cheapest and most decisive checks run first: an alias that
    points at localhost is rejected before a connection is opened at all.
    """
    config = gate_alias(alias)
    host_class, is_production = gate_not_local(
        config, allow_non_production=allow_non_production)

    identity = gate_identity(alias)
    identity["alias"] = alias
    identity["host_class"] = host_class
    identity["is_production"] = is_production

    findings, violations = gate_read_only(alias)
    identity["privileges"] = findings
    identity["read_only"] = not violations

    if violations and require_read_only:
        raise GateFailure(
            "the database role holds WRITE privileges and this census refuses "
            "to run with credentials that could damage what it measures:\n  "
            + "\n  ".join(violations)
            + "\n\nCreate a role with SELECT only:\n"
              "  CREATE ROLE census_ro LOGIN PASSWORD '...';\n"
              "  GRANT CONNECT ON DATABASE <db> TO census_ro;\n"
              "  GRANT USAGE ON SCHEMA public TO census_ro;\n"
              "  GRANT SELECT ON ALL TABLES IN SCHEMA public TO census_ro;")

    latest, missing = gate_schema(alias)
    identity["latest_migration"] = latest
    identity["missing_migrations"] = missing

    if missing:
        raise GateFailure(
            f"the database is missing migrations the census depends on: "
            f"{missing}. Columns the report needs do not exist there, and "
            f"adapting the census to an older schema would produce a report "
            f"that looks complete and is not. Migrations are NOT applied by "
            f"this command.")

    return identity


# ═════════════════════════════════════════════════════════════
# QP-G96 (Agent D, decision report D96-01..D96-04, D96-09): the gates of
# the GR-97 historical content census (`historical_content_census`).
# ═════════════════════════════════════════════════════════════
#
# The census is read-only by intent; these gates make it read-only by what the
# database answers, on EVERY target — not only on a database named `neondb`
# (a Neon branch, or production reached under another name, looks like any
# local database to a name check).
#
#   * `held_writes` (D96-03): every write the connected role holds on ANY
#     relation in schema `public` — tables, partitions, views, materialised
#     views, foreign tables (INSERT, UPDATE, DELETE, TRUNCATE, TRIGGER,
#     REFERENCES at table level; INSERT, UPDATE, REFERENCES at column level),
#     USAGE/UPDATE on any sequence (nextval writes), CREATE on the schema or
#     the database, and the CREATEROLE/CREATEDB attributes. One catalog query
#     each, so a production run costs a handful of round trips, not hundreds.
#     `has_table_privilege` and friends answer for the role INCLUDING what it
#     inherits, so a write held through membership is seen too. Since Agent
#     F's review (F-03) the census role must also be a member of NO role (a
#     NOINHERIT membership is still reachable with SET ROLE), and in personal
#     mode the session login is checked too (SET ROLE NONE reaches it).
#
#   * `ledger_reads` (D96-02): any SELECT, table- or column-level, on either
#     Judge0 ledger table. The event table holds provider tokens that recover
#     paid results (GR-159); the census needs neither table. Default
#     privileges on production hand new tables to the census role, so the
#     REVOKE (GR-183) is enforced here instead of only documented.
#
#   * `gate_census_schema` (D96-09): the census reads columns and probes
#     tables that migration 0055 adds. Below it, PostgreSQL would answer the
#     first privilege probe with "relation does not exist"; the census refuses
#     first, naming what is missing, using only catalog reads (no grant on
#     `django_migrations` is needed). It runs after the release migration.
#
#   * `read_only_snapshot` (D96-04): the collection runs in ONE transaction,
#     `REPEATABLE READ READ ONLY`, so every statement sees the same snapshot
#     and the server itself refuses any write. Refused unless the server
#     reports `transaction_read_only = on`. A caller already inside a
#     transaction cannot change its isolation: on production that is refused
#     (`require_own_transaction`); elsewhere (the test suite) the census runs
#     in a savepoint marked READ ONLY and rolled back, so the caller's
#     transaction is left exactly as it was.
#
# Every statement here is a SELECT or a SET TRANSACTION; nothing is written.

#: What the historical census needs that a pre-0055 schema lacks: the tables
#: its privilege probes name, and the approval columns its S7 statement
#: reads (`0055_quality_run_question_review`). (table, column-or-None).
CENSUS_REQUIRED_STRUCTURE = (
    ("groups_qualityrun", None),
    ("groups_questionreview", None),
    ("groups_questionapproval", "quality_run_id"),
    ("groups_questionapproval", "review_id"),
)

_STRUCTURE_PRESENT = """
SELECT to_regclass('public.' || %s) IS NOT NULL
       AND (%s::text IS NULL OR EXISTS (
            SELECT 1 FROM pg_catalog.pg_attribute a
             WHERE a.attrelid = to_regclass('public.' || %s)
               AND a.attname = %s::text AND a.attnum > 0
               AND NOT a.attisdropped))
"""


def missing_census_structure(alias):
    """Every required table/column absent from the connected schema."""
    missing = []
    with connections[alias].cursor() as cursor:
        for table, column in CENSUS_REQUIRED_STRUCTURE:
            cursor.execute(_STRUCTURE_PRESENT, [table, column, table, column])
            if not cursor.fetchone()[0]:
                missing.append(f"{table}.{column}" if column else table)
    return missing


def gate_census_schema(alias):
    """Refuse, clearly and before any privilege probe, a schema below the
    migration the census depends on (0055)."""
    missing = missing_census_structure(alias)
    if missing:
        raise GateFailure(
            "the connected schema is below migration "
            "0055_quality_run_question_review: missing "
            + ", ".join(missing) + ". The census runs only after the "
            "release migration is applied (first on the Neon branch); it "
            "applies no migration itself.")


#: Both Judge0 ledger tables (migration 0068).
LEDGER_TABLES = ("groups_judge0ledgerrun", "groups_judge0ledgerevent")

#: The statement that opens the census snapshot. A module constant so a test
#: can prove the read-only check after it is real (it must refuse when this
#: does not take effect).
READ_ONLY_SNAPSHOT_SQL = ("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ "
                          "READ ONLY")

#: Inside a caller's transaction (non-production only) the isolation level
#: can no longer be chosen; READ ONLY still can, and is undone with the
#: savepoint.
NESTED_READ_ONLY_SQL = "SET TRANSACTION READ ONLY"

_RELATION_WRITES = """
SELECT c.relname, p.privilege
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
 CROSS JOIN unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE',
                         'TRIGGER', 'REFERENCES']) AS p(privilege)
 WHERE n.nspname = 'public'
   AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
   AND (has_table_privilege(%(role)s, c.oid, p.privilege)
        OR (p.privilege IN ('INSERT', 'UPDATE', 'REFERENCES')
            AND has_any_column_privilege(%(role)s, c.oid, p.privilege)))
UNION ALL
SELECT c.relname, p.privilege
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
 CROSS JOIN unnest(ARRAY['USAGE', 'UPDATE']) AS p(privilege)
 WHERE n.nspname = 'public' AND c.relkind = 'S'
   AND has_sequence_privilege(%(role)s, c.oid, p.privilege)
 ORDER BY 1, 2
"""

_SCOPE_WRITES = """
SELECT has_schema_privilege(%(role)s, 'public', 'CREATE'),
       has_database_privilege(%(role)s, current_database(), 'CREATE'),
       r.rolcreaterole, r.rolcreatedb
  FROM pg_catalog.pg_roles r
 WHERE r.rolname = %(role)s
"""

_LEDGER_READS = """
SELECT t.name
  FROM unnest(%(tables)s::text[]) AS t(name)
 WHERE to_regclass('public.' || t.name) IS NOT NULL
   AND has_any_column_privilege(%(role)s,
                                to_regclass('public.' || t.name), 'SELECT')
 ORDER BY 1
"""

#: Every role `role` is a member of, WHATEVER the grant's options: on
#: PG 16+ a membership with INHERIT FALSE still allows `SET ROLE` when SET
#: is true, and on PG 15 every membership allows it (Agent F, F-03).
_MEMBERSHIPS = """
SELECT g.rolname
  FROM pg_catalog.pg_auth_members m
  JOIN pg_catalog.pg_roles g ON g.oid = m.roleid
  JOIN pg_catalog.pg_roles u ON u.oid = m.member
 WHERE u.rolname = %(role)s
 ORDER BY 1
"""


def connected_roles(alias):
    """(current_user, session_user) of the connection."""
    with connections[alias].cursor() as cursor:
        cursor.execute("SELECT current_user, session_user")
        return cursor.fetchone()


def held_writes(alias, role=None):
    """Every write `role` (default: the connected current_user) can
    perform, as readable strings. Inherited privileges included."""
    if role is None:
        role = connected_roles(alias)[0]
    held = []
    with connections[alias].cursor() as cursor:
        cursor.execute(_RELATION_WRITES, {"role": role})
        held.extend(f"{privilege} on {relation}"
                    for relation, privilege in cursor.fetchall())
        cursor.execute(_SCOPE_WRITES, {"role": role})
        row = cursor.fetchone()
    if row is None:                      # role not in pg_roles
        return held + ["an unknown role"]
    schema_create, database_create, create_role, create_db = row
    if schema_create:
        held.append("CREATE on schema public")
    if database_create:
        held.append("CREATE on the database")
    if create_role:
        held.append("the CREATEROLE attribute")
    if create_db:
        held.append("the CREATEDB attribute")
    return held


def ledger_reads(alias, role=None):
    """The Judge0 ledger tables `role` (default: current_user) can read,
    at table or any column level."""
    if role is None:
        role = connected_roles(alias)[0]
    with connections[alias].cursor() as cursor:
        cursor.execute(_LEDGER_READS, {"tables": list(LEDGER_TABLES),
                                       "role": role})
        return [row[0] for row in cursor.fetchall()]


def memberships(alias, role):
    """Every role `role` is a member of (any grant option)."""
    with connections[alias].cursor() as cursor:
        cursor.execute(_MEMBERSHIPS, {"role": role})
        return [row[0] for row in cursor.fetchall()]


def gate_census_role(alias):
    """
    Refuse (GateFailure, nothing written) unless NOTHING reachable from the
    connection can write anywhere in `public` or read the Judge0 ledger:

      * current_user (the census service role), including what it inherits;
      * every role current_user could `SET ROLE` to: it must be a member of
        no role at all (Agent F, F-03a);
      * the session login itself, when it differs (personal mode: `SET ROLE
        NONE` returns to it): its own privileges, and it may be a member of
        the census service role only (F-03b).

    Known residual: a connection that authenticated as a superuser and then
    ran `SET SESSION AUTHORIZATION` reports the new role as session_user;
    PostgreSQL offers no SQL view of the authenticated role. Census logins
    are never superusers (Neon offers none).
    """
    current, session = connected_roles(alias)
    held = held_writes(alias, current)
    if held:
        raise GateFailure(
            "the census must hold no write privilege anywhere, but the "
            "connected role holds: " + ", ".join(held))
    reachable = memberships(alias, current)
    if reachable:
        raise GateFailure(
            f"the census must hold no write privilege anywhere, but the "
            f"connected role {current} is a member of "
            f"{', '.join(reachable)}, reachable with SET ROLE. The census "
            f"service role must be a member of no role.")
    if session != current:
        held = held_writes(alias, session)
        if held:
            raise GateFailure(
                f"the census must hold no write privilege anywhere, but the "
                f"session login {session} itself holds (reachable with SET "
                f"ROLE NONE): " + ", ".join(held))
        extra = [name for name in memberships(alias, session)
                 if name != current]
        if extra:
            raise GateFailure(
                f"the census must hold no write privilege anywhere, but the "
                f"session login {session} is also a member of "
                f"{', '.join(extra)}; a personal census login belongs to the "
                f"census service role only.")
    readable = ledger_reads(alias, current)
    if session != current:
        readable += [f"{name} (session login)"
                     for name in ledger_reads(alias, session)]
    if readable:
        raise GateFailure(
            "the census role can read the Judge0 ledger ("
            + ", ".join(readable) + "), which holds provider tokens "
            "(GR-159/GR-183). REVOKE ALL on both ledger tables from the "
            "census role before running it.")


def require_read_only_login(alias):
    """Production: the login itself defaults every transaction to READ
    ONLY (`ALTER ROLE <login> SET default_transaction_read_only = on`)."""
    with connections[alias].cursor() as cursor:
        cursor.execute(
            "SELECT current_setting('default_transaction_read_only')")
        value = cursor.fetchone()[0]
    if value != "on":
        raise GateFailure(
            f"the census login's default_transaction_read_only is {value!r}; "
            f"on production it must be 'on' (ALTER ROLE <census login> SET "
            f"default_transaction_read_only = on).")


@contextlib.contextmanager
def read_only_snapshot(alias, *, require_own_transaction):
    """
    One READ ONLY transaction for the whole collection, always rolled back.
    Yields {"isolation", "read_only", "own_transaction"}.
    """
    connection = connections[alias]
    nested = connection.in_atomic_block
    if nested and require_own_transaction:
        raise GateFailure(
            "the census must run in its own transaction: inside a caller's "
            "transaction it cannot set REPEATABLE READ, so its statements "
            "would not share one snapshot.")
    with transaction.atomic(using=alias):
        try:
            with connection.cursor() as cursor:
                cursor.execute(NESTED_READ_ONLY_SQL if nested
                               else READ_ONLY_SNAPSHOT_SQL)
                cursor.execute(
                    "SELECT current_setting('transaction_read_only'), "
                    "current_setting('transaction_isolation')")
                read_only, isolation = cursor.fetchone()
            if read_only != "on":
                raise GateFailure(
                    f"transaction_read_only is {read_only!r}, not 'on': the "
                    f"census refuses to read outside a READ ONLY "
                    f"transaction.")
            if not nested and isolation != "repeatable read":
                raise GateFailure(
                    f"transaction_isolation is {isolation!r}, not "
                    f"'repeatable read': the census needs one snapshot.")
            yield {"isolation": isolation, "read_only": read_only,
                   "own_transaction": not nested}
        finally:
            # Nothing to keep: a read-only transaction is rolled back, and a
            # savepoint's rollback also undoes its SET TRANSACTION READ ONLY.
            transaction.set_rollback(True, using=alias)
