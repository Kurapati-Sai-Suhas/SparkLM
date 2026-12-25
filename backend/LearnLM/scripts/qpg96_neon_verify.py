"""
QP-G96 (Agent B): READ-ONLY verifier for a migrated + granted database.

Checks, on ONE explicitly named, NON-default database alias, that the schema
is at `groups.0069_qpg96_operator_identity_multi_login` (0068 + Agent C's 0069) with the expected triggers and
functions, and (stage `grants`) that every production role holds exactly its
proved privileges (`_preimage_ops.production_role_grants`), the Judge0 token
is readable only by the two ledger roles, and nobody holds anything on the
operator-identity tables.

It is meant for the Neon BRANCH rehearsal (docs/release/
SPARKLM_QPG96_NEON_REHEARSAL_PLAN.md). It has been run LOCALLY ONLY.
NEON BRANCH = NOT RUN. PRODUCTION = NOT RUN.

── What makes it safe ───────────────────────────────────────────────────
  * `--alias default` is refused. The `default` alias is neutralised before
    Django loads (pointed at 127.0.0.1:1, a closed port), so nothing in this
    process can reach the database `default` normally names.
  * `.env` is never read (python-dotenv is replaced by a no-op): the target
    comes only from this shell's environment. Every libpq variable that can
    redirect a connection (PGHOST, PGHOSTADDR, PGSERVICE, PGOPTIONS, ...) is
    removed first, and the connected address is checked client-side
    (ConnectionInfo.host/hostaddr) before any statement (QP-G96 F-05). An
    EMPTY host is not loopback.
  * The alias is either an existing non-default alias of the settings
    (operator aliases, built from the shell environment) or, with
    `--from-env PREFIX`, one built here from PREFIX_USER / PREFIX_PASSWORD /
    PREFIX_HOST / PREFIX_PORT / PREFIX_DB / PREFIX_SSLMODE / PREFIX_ROLE.
    Values are never printed; only variable NAMES are reported.
  * `--expect-database` is required and must equal current_database().
    A non-loopback host additionally requires `--expect-host-prefix`
    (e.g. the Neon branch endpoint id `ep-...`), and a pooled endpoint
    (`-pooler`) is refused: the session settings below must stick.
  * The session is made read-only (`SET SESSION CHARACTERISTICS AS
    TRANSACTION READ ONLY`, verified with SHOW) before the first check, with
    statement_timeout 60 s and lock_timeout 2 s. Only catalog reads and
    `django_migrations` are queried. No table row is read.

Usage (from backend/LearnLM, with the project venv's python):
  python scripts/qpg96_neon_verify.py --alias rehearsal --from-env QPG96_VERIFY \
      --expect-database neondb --expect-host-prefix ep-xxxx --stage grants \
      --json-out qpg96_verify.json

Exit codes: 0 every check passed; 1 at least one check failed; 2 refused
(nothing was queried); 3 unexpected error.
"""
import argparse
import ipaddress
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
BACKEND = HERE.parent

LEAF = "0069_qpg96_operator_identity_multi_login"

#: groups.0055..0069 — every one must be applied (two 0055s, two 0056s).
EXPECTED_MIGRATIONS = (
    "0055_dcore_phase0_safety", "0055_quality_run_question_review",
    "0056_dcore_phase1_execution_provenance", "0056_qpg88_evidence_guards",
    "0057_dcore_phase3_versions_and_evidence",
    "0058_dcore_audit_integrity_guards", "0059_merge_qpg88_dcore",
    "0060_educational_review_checks", "0061_dcore_reverse_guard",
    "0062_operator_identity", "0063_questionapproval_append_only",
    "0064_phase5_certification_schema", "0065_phase5_certification_guards",
    "0066_qpg91_canonical_chain", "0067_qpg94_activation",
    "0068_qpg94_judge0_ledger", LEAF,
)

#: Parent-level user triggers in `public` after 0069 (TESTED LOCALLY, QP-G96
#: Agent B rehearsal on PG 17.11: 49 after 0068, +1 from 0069 = 50).
EXPECTED_TRIGGERS = frozenset({
    ("groups_adequacyreport", "groups_adequacyreport_append_only_trg"),
    ("groups_artifact", "groups_artifact_append_only_trg"),
    ("groups_certificationevidence", "groups_certificationevidence_append_only_trg"),
    ("groups_certificationevidence", "groups_certificationevidence_runtime_language_trg"),
    ("groups_codesubmission", "groups_codesubmission_version_question_trg"),
    ("groups_educationalreview", "groups_educationalreview_append_only_trg"),
    ("groups_educationalreview", "groups_educationalreview_reviewer_id_insert_identity_trg"),
    ("groups_educationalreview", "groups_educationalreview_version_lock_trg"),
    ("groups_judge0ledgerevent", "groups_judge0ledgerevent_append_only_trg"),
    ("groups_judge0ledgerevent", "groups_judge0ledgerevent_recorded_by_id_insert_identity_trg"),
    ("groups_judge0ledgerrun", "groups_judge0ledgerrun_append_only_trg"),
    ("groups_judge0ledgerrun", "groups_judge0ledgerrun_recorded_by_id_insert_identity_trg"),
    ("groups_languagecertification", "groups_languagecertification_append_only_trg"),
    ("groups_languagecertification", "groups_languagecertification_recorded_by_id_insert_identity_trg"),
    ("groups_languagecertification", "groups_languagecertification_runtime_language_trg"),
    ("groups_operatoridentity", "groups_operatoridentity_append_only_trg"),
    ("groups_oracleexecution", "groups_oracleexecution_append_only_trg"),
    ("groups_oracleexecution", "groups_oracleexecution_ownership_trg"),
    ("groups_oracleexecution", "groups_oracleexecution_version_question_trg"),
    ("groups_qualityrun", "groups_qualityrun_append_only_trg"),
    ("groups_qualityrun", "groups_qualityrun_recorded_by_id_insert_identity_trg"),
    ("groups_qualityrun", "groups_qualityrun_version_question_trg"),
    ("groups_question", "groups_question_no_delete_trg"),
    ("groups_question", "groups_question_trusted_content_trg"),
    ("groups_questionapproval", "groups_questionapproval_append_only_trg"),
    ("groups_questionapproval", "groups_questionapproval_approved_by_id_insert_identity_trg"),
    ("groups_questionapproval", "groups_questionapproval_evidence_trg"),
    ("groups_questionapproval", "groups_questionapproval_promoted_by_id_update_identity_trg"),
    ("groups_questionapproval", "groups_questionapproval_version_question_trg"),
    ("groups_questionpreimage", "groups_questionpreimage_captured_by_id_insert_identity_trg"),
    ("groups_questionreview", "groups_questionreview_append_only_trg"),
    ("groups_questionreview", "groups_questionreview_reviewer_id_insert_identity_trg"),
    ("groups_questionreview", "groups_questionreview_run_owner_trg"),
    ("groups_questionreview", "groups_questionreview_version_question_trg"),
    ("groups_questionversion", "groups_questionversion_append_only_trg"),
    ("groups_questionversion", "groups_questionversion_complete_trg"),
    ("groups_questionversion", "groups_questionversion_created_by_id_insert_identity_trg"),
    ("groups_questionversion", "groups_questionversion_lineage_trg"),
    ("groups_questionversionartifact", "groups_questionversionartifact_append_only_trg"),
    ("groups_questionversionartifact", "groups_questionversionartifact_declared_trg"),
    ("groups_referencesolution", "groups_referencesolution_approved_by_id_insert_identity_trg"),
    ("groups_referencesolution", "groups_referencesolution_approved_by_id_update_identity_trg"),
    ("groups_remediationaction", "groups_remediationaction_applied_by_id_insert_identity_trg"),
    ("groups_remediationbatch", "groups_remediationbatch_created_by_id_insert_identity_trg"),
    ("groups_remediationbatch", "groups_remediationbatch_frozen_by_id_update_identity_trg"),
    ("groups_runtimeidentity", "groups_runtimeidentity_append_only_trg"),
    ("groups_runtimeobservation", "groups_runtimeobservation_append_only_trg"),
    ("groups_versionactivation", "groups_versionactivation_activated_by_id_insert_identity_trg"),
    ("groups_versionactivation", "groups_versionactivation_append_only_trg"),
    ("groups_versionactivation", "groups_versionactivation_question_link_trg"),
})

#: groups_* functions in `public` after 0068, and the SECURITY DEFINER ones
#: with their pinned search_path.
EXPECTED_FUNCTIONS = frozenset({
    "groups_certification_runtime_language", "groups_dcore_append_only",
    "groups_educationalreview_version_lock", "groups_evidence_append_only",
    "groups_lock_question_for_activation", "groups_operator_identity_check",
    "groups_operator_identity_enforced",
    "groups_operator_identity_session_user_id",
    "groups_operatoridentity_guard",
    "groups_oracleexecution_append_only", "groups_oracleexecution_ownership",
    "groups_question_no_delete", "groups_question_trusted_content_guard",
    "groups_questionapproval_evidence", "groups_questionapproval_guard",
    "groups_questionreview_run_owner", "groups_questionversion_complete",
    "groups_questionversion_lineage", "groups_questionversionartifact_declared",
    "groups_version_of_same_question", "groups_versionactivation_question_link",
})
SECURITY_DEFINER = {
    "groups_lock_question_for_activation": "search_path=pg_catalog, public",
    "groups_operator_identity_check": "search_path=public, pg_temp",
    "groups_operator_identity_enforced": "search_path=public, pg_temp",
    "groups_operator_identity_session_user_id": "search_path=public, pg_temp",
}
LOCK_FUNCTION = "groups_lock_question_for_activation(bigint)"
IDENTITY_TABLES = ("groups_operatoridentity", "groups_operatoridentitypolicy")
WRITE_PRIVILEGES = ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "TRIGGER",
                    "REFERENCES")
ENV_SUFFIXES = ("USER", "PASSWORD", "HOST", "PORT", "DB", "SSLMODE", "ROLE")

#: Variables that would give this process a provider credential or a second
#: way out; blanked before Django loads.
_BLANKED = ("GEMINI_API_KEY", "GROQ_API_KEY", "NIM_API_KEY", "SENTRY_DSN",
            "JUDGE0_API_KEY", "REDIS_URL", "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY", "EMAIL_HOST_PASSWORD")


class Refused(Exception):
    """A guard refused before any query."""


def _is_loopback(host):
    # An EMPTY host is NOT loopback (F-05): libpq would then fall back to
    # PGHOST or its compiled-in default, which this script does not control.
    if not host:
        return False
    if host in ("localhost", "localhost.localdomain"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


#: libpq reads these from the environment and they can redirect or alter a
#: connection (PGHOSTADDR overrides the host's address, PGSERVICE swaps the
#: whole target, PGOPTIONS changes session settings). Cleared before Django
#: loads, as the QP-G95 canary does (M-4). Names only are ever reported.
LIBPQ_ENVIRONMENT = ("PGHOSTADDR", "PGHOST", "PGSERVICE", "PGSERVICEFILE",
                     "PGOPTIONS", "PGSSLMODE", "PGDATABASE", "PGUSER",
                     "PGPORT", "PGPASSFILE", "PGSYSCONFDIR")


def clear_libpq_environment(environ=None):
    """Remove every LIBPQ_ENVIRONMENT variable; return the names removed."""
    environ = os.environ if environ is None else environ
    return [name for name in LIBPQ_ENVIRONMENT
            if environ.pop(name, None) is not None]


def connected_target_problem(host, hostaddr, configured_host):
    """None when the live connection is the configured target, else why not.

    `host`/`hostaddr` come from the client side (psycopg ConnectionInfo,
    i.e. libpq PQhost/PQhostaddr). A loopback target must have connected to
    a loopback ADDRESS (a PGHOSTADDR-style redirect is caught); a remote
    target must report exactly the configured host name."""
    if _is_loopback(configured_host):
        if not hostaddr or not _is_loopback(hostaddr):
            return ("the connection did not reach a loopback address although "
                    "a loopback host was configured")
        return None
    if host != configured_host:
        return "the connection reached a different host than configured"
    return None


def assert_connected_target(connection):
    """Open the connection and refuse unless it reached the configured
    target (checked client-side, before any statement is sent)."""
    connection.ensure_connection()
    info = connection.connection.info
    problem = connected_target_problem(
        info.host, getattr(info, "hostaddr", ""),
        connection.settings_dict.get("HOST") or "")
    if problem:
        connection.close()
        raise Refused(problem)


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--alias", required=True,
                   help="non-default database alias to verify")
    p.add_argument("--expect-database", required=True,
                   help="must equal current_database() on that alias")
    p.add_argument("--expect-host-prefix", default="",
                   help="required for a non-loopback host (e.g. ep-...)")
    p.add_argument("--from-env", default="",
                   help="build the alias from <PREFIX>_USER/PASSWORD/HOST/"
                        "PORT/DB/SSLMODE/ROLE in this shell")
    p.add_argument("--stage", choices=("migrations", "grants"),
                   default="grants",
                   help="migrations: schema checks only; grants: + roles")
    p.add_argument("--extra-migration", action="append", default=[],
                   help="reviewed groups migration after 0068 that must also "
                        "be applied (repeatable; the last one is the leaf). "
                        "Its triggers/functions are NOT in the expected "
                        "inventory: review those by hand.")
    p.add_argument("--json-out", default="")
    return p.parse_args(argv)


def prepare_environment():
    """No .env, no libpq redirection, no provider keys, and a `default`
    alias that cannot connect."""
    clear_libpq_environment()
    for name in _BLANKED:
        os.environ[name] = ""
    os.environ["POSTGRES_HOST"] = "127.0.0.1"
    os.environ["POSTGRES_PORT"] = "1"
    os.environ["POSTGRES_DB"] = "qpg96_verify_default_disabled"
    os.environ["POSTGRES_USER"] = "qpg96_verify_default_disabled"
    os.environ["POSTGRES_PASSWORD"] = ""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "LearnLM.settings")
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    import dotenv
    import dotenv.main

    def no_dotenv(*_args, **_kwargs):
        return False

    dotenv.load_dotenv = no_dotenv
    dotenv.main.load_dotenv = no_dotenv


def alias_from_env(prefix):
    """A DATABASES entry from <PREFIX>_* (names only ever reported)."""
    from common.operator_aliases import IDENTIFIER, OperatorAliasSettings
    names = {s: f"{prefix}_{s}" for s in ENV_SUFFIXES}
    get = {s: (os.environ.get(n) or "").strip() for s, n in names.items()}
    missing = [names[s] for s in ("USER", "HOST", "DB") if not get[s]]
    if missing:
        raise Refused(f"--from-env {prefix}: missing {', '.join(missing)}")
    options = {}
    if get["SSLMODE"]:
        options["sslmode"] = get["SSLMODE"]
    elif not _is_loopback(get["HOST"]):
        options["sslmode"] = "require"
    if get["ROLE"]:
        if not IDENTIFIER.match(get["ROLE"]):
            raise Refused(f"{names['ROLE']} is not a valid role name")
        options["options"] = f"-c role={get['ROLE']}"
    return OperatorAliasSettings({
        "ENGINE": "django.db.backends.postgresql", "NAME": get["DB"],
        "USER": get["USER"], "PASSWORD": os.environ.get(names["PASSWORD"], ""),
        "HOST": get["HOST"], "PORT": get["PORT"] or "5432",
        "CONN_MAX_AGE": 0, "CONN_HEALTH_CHECKS": False,
        "ATOMIC_REQUESTS": False, "AUTOCOMMIT": True, "TIME_ZONE": None,
        "OPTIONS": options, "TEST": {"MIRROR": None}})


def resolve_alias(args):
    if args.alias == "default":
        raise Refused("--alias default is refused: the default alias names "
                      "production in this repository. Name a dedicated alias.")
    from django.conf import settings
    from django.db import connections
    if args.from_env:
        if args.alias in settings.DATABASES:
            raise Refused(f"--alias {args.alias} already exists in settings; "
                          f"choose a new name for --from-env")
        if not args.from_env.replace("_", "").isalnum():
            raise Refused("--from-env must be an environment-variable prefix")
        entry = alias_from_env(args.from_env)
        settings.DATABASES[args.alias] = entry
        connections.settings[args.alias] = entry
    elif args.alias not in settings.DATABASES:
        raise Refused(f"--alias {args.alias} is not configured (give "
                      f"--from-env PREFIX to build it from the shell)")
    cfg = connections[args.alias].settings_dict
    host = cfg.get("HOST") or ""
    if "-pooler" in host:
        raise Refused("pooled endpoint refused: use the direct endpoint so "
                      "the read-only session setting sticks")
    if not _is_loopback(host):
        if not args.expect_host_prefix:
            raise Refused("non-loopback host: --expect-host-prefix is required")
        if not host.startswith(args.expect_host_prefix):
            raise Refused("host does not start with --expect-host-prefix")
    if (cfg.get("NAME") or "") != args.expect_database:
        raise Refused("the alias's configured database is not "
                      "--expect-database")
    return connections[args.alias]


class Verifier:
    def __init__(self, connection, stage, extra_migrations=()):
        self.connection = connection
        self.stage = stage
        self.extra = tuple(extra_migrations)
        self.checks = []

    def q(self, sql, params=None):
        with self.connection.cursor() as cursor:
            cursor.execute(sql, params or [])
            return cursor.fetchall()

    def record(self, name, ok, detail):
        self.checks.append({"check": name, "ok": bool(ok), "detail": detail})

    def make_read_only(self, expect_database):
        assert_connected_target(self.connection)
        with self.connection.cursor() as cursor:
            cursor.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
            cursor.execute("SET statement_timeout = '60s'")
            cursor.execute("SET lock_timeout = '2s'")
            cursor.execute("SHOW transaction_read_only")
            read_only = cursor.fetchone()[0]
            cursor.execute("SELECT current_database(), current_user, "
                           "session_user, current_setting('server_version')")
            database, current, session, version = cursor.fetchone()
        if read_only != "on":
            raise Refused("could not make the session read-only")
        if database != expect_database:
            raise Refused("current_database() is not --expect-database")
        return {"database": database, "current_user": current,
                "session_user": session, "server_version": version,
                "transaction_read_only": read_only}

    # ── schema ─────────────────────────────────────────────────────────
    def check_migrations(self):
        rows = self.q("SELECT name FROM django_migrations WHERE app = 'groups'")
        applied = {name for (name,) in rows}
        expected = EXPECTED_MIGRATIONS + self.extra
        missing = [m for m in expected if m not in applied]
        beyond = sorted(n for n in applied if n > LEAF and n not in self.extra)
        self.record(f"migrations: groups 0055..{expected[-1][:4]} applied, "
                    f"nothing unreviewed beyond",
                    not missing and not beyond,
                    {"missing": missing, "beyond_leaf": beyond,
                     "groups_applied": len(applied)})

    def check_triggers(self):
        rows = self.q("""
            SELECT c.relname, t.tgname, t.tgenabled
              FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE NOT t.tgisinternal AND t.tgparentid = 0
               AND n.nspname = 'public' AND c.relname LIKE 'groups\\_%%'""")
        found = {(r, t) for r, t, _e in rows}
        disabled = sorted(t for _r, t, e in rows if e != "O")
        self.record("triggers: the 50 expected, all enabled",
                    found == EXPECTED_TRIGGERS and not disabled,
                    {"count": len(found),
                     "missing": sorted(map(list, EXPECTED_TRIGGERS - found)),
                     "unexpected": sorted(map(list, found - EXPECTED_TRIGGERS)),
                     "not_enabled": disabled})
        (parts, clones), = self.q("""
            SELECT (SELECT count(*) FROM pg_inherits
                     WHERE inhparent = 'public.groups_codesubmission'::regclass),
                   (SELECT count(*) FROM pg_trigger t
                      JOIN pg_inherits i ON i.inhrelid = t.tgrelid
                     WHERE i.inhparent = 'public.groups_codesubmission'::regclass
                       AND t.tgname = 'groups_codesubmission_version_question_trg')""")
        self.record("triggers: 0058 cross-link cloned onto every submissions "
                    "partition", parts == clones and parts > 0,
                    {"partitions": parts, "clones": clones})

    def check_functions(self):
        rows = self.q("""
            SELECT p.proname, pg_get_userbyid(p.proowner), p.prosecdef,
                   p.proconfig, p.proacl::text
              FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
             WHERE n.nspname = 'public' AND p.proname LIKE 'groups\\_%%'""")
        names = {r[0] for r in rows}
        definers = {r[0]: (r[3] or []) for r in rows if r[2]}
        bad_paths = sorted(name for name, path in SECURITY_DEFINER.items()
                           if path not in definers.get(name, []))
        self.record("functions: the 21 expected; SECURITY DEFINER exactly the "
                    "4 with pinned search_path",
                    names == EXPECTED_FUNCTIONS
                    and set(definers) == set(SECURITY_DEFINER)
                    and not bad_paths,
                    {"missing": sorted(EXPECTED_FUNCTIONS - names),
                     "unexpected": sorted(names - EXPECTED_FUNCTIONS),
                     "security_definer": sorted(definers),
                     "search_path_mismatch": bad_paths})
        (table_owner,), = self.q(
            "SELECT pg_get_userbyid(relowner) FROM pg_class "
            "WHERE oid = 'public.groups_question'::regclass")
        owners = {r[0]: r[1] for r in rows}
        lock = [r for r in rows if r[0] == "groups_lock_question_for_activation"]
        public_execute = self.q(
            "SELECT count(*) FROM pg_proc p, aclexplode(p.proacl) a "
            "WHERE p.oid = %s::regprocedure AND a.grantee = 0 "
            "AND a.privilege_type = 'EXECUTE'", [LOCK_FUNCTION])[0][0]
        acl_null = bool(lock) and lock[0][4] is None
        self.record("0067: lock function owned by the table owner, PUBLIC "
                    "EXECUTE revoked",
                    bool(lock) and owners.get(
                        "groups_lock_question_for_activation") == table_owner
                    and not acl_null and public_execute == 0,
                    {"function_owner": owners.get(
                        "groups_lock_question_for_activation"),
                     "table_owner": table_owner,
                     "acl_is_default_public": acl_null,
                     "public_execute_entries": public_execute})
        foreign = sorted(n for n, o in owners.items() if o != table_owner)
        self.record("functions: every groups_* function owned by the table "
                    "owner", not foreign, {"other_owner": foreign})

    # ── grants ─────────────────────────────────────────────────────────
    def check_roles(self):
        from groups.management.commands import _preimage_ops as ops
        roles = sorted({r for r, _g, _w in ops.CANONICAL_COMMAND_GRANTS.values()}
                       | set(ops.LEGACY_ROLE_GRANTS))
        present = {r for (r,) in self.q(
            "SELECT rolname FROM pg_roles WHERE rolname = ANY(%s)", [roles])}
        self.record("roles: every production role exists",
                    present == set(roles),
                    {"missing": sorted(set(roles) - present)})
        supers = self.q("SELECT rolname FROM pg_roles WHERE rolname LIKE "
                        "'learnlm\\_%%' AND (rolsuper OR rolbypassrls)")
        owns = self.q("SELECT relname, pg_get_userbyid(relowner) FROM pg_class "
                      "WHERE relname LIKE 'groups\\_%%' AND relkind IN ('r','p') "
                      "AND pg_get_userbyid(relowner) LIKE 'learnlm\\_%%'")
        self.record("roles: no learnlm_* superuser/bypassrls, no learnlm_* "
                    "table owner", not supers and not owns,
                    {"superuser_or_bypassrls": [r for (r,) in supers],
                     "owns": [list(r) for r in owns]})
        for role in sorted(present):
            self.check_role(ops, role)

    def check_role(self, ops, role):
        probe = ops.privilege_probe(ops.production_role_grants(role))
        expected_writes = {(t, c, p) for t, c, p in probe
                           if p in WRITE_PRIVILEGES}
        missing = []
        for table, column, privilege in probe:
            if column is None:
                held = self.q("SELECT has_table_privilege(%s, %s, %s)",
                              [role, table, privilege])[0][0]
            else:
                held = self.q("SELECT has_column_privilege(%s, %s, %s, %s)",
                              [role, table, column, privilege])[0][0]
            if not held:
                missing.append([table, column, privilege])
        table_writes = {(t, None, p) for t, p in self.q("""
            SELECT c.relname, p.priv
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             CROSS JOIN unnest(%s::text[]) AS p(priv)
             WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
               AND NOT c.relispartition
               AND has_table_privilege(%s, c.oid, p.priv)""",
                                                      [list(WRITE_PRIVILEGES), role])}
        column_writes = {(t, a, p) for t, a, p in self.q("""
            SELECT c.relname, a.attname, p.priv
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
              JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0
                                 AND NOT a.attisdropped
             CROSS JOIN unnest(ARRAY['INSERT','UPDATE']) AS p(priv)
             WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
               AND NOT c.relispartition
               AND has_column_privilege(%s, c.oid, a.attnum, p.priv)
               AND NOT has_table_privilege(%s, c.oid, p.priv)""",
                                                         [role, role])}
        held_writes = table_writes | column_writes
        extra = sorted(map(list, held_writes - expected_writes),
                       key=lambda x: [str(v) for v in x])
        self.record(f"grants: {role} holds its full proved list and writes "
                    f"exactly its declared set",
                    not missing and not extra,
                    {"missing": missing, "unexpected_writes": extra,
                     "probe_lines": len(probe)})

    def check_ledger_and_identity(self):
        from groups.management.commands import _preimage_ops as ops
        rows = self.q("""
            SELECT r.rolname,
                   has_column_privilege(r.oid, 'groups_judge0ledgerevent',
                                        'token', 'SELECT'),
                   has_any_column_privilege(r.oid, 'groups_judge0ledgerevent',
                                            'SELECT'),
                   has_table_privilege(r.oid, 'groups_judge0ledgerrun', 'SELECT')
              FROM pg_roles r WHERE r.rolname LIKE 'learnlm\\_%%'""")
        token = sorted(r for r, t, _e, _u in rows if t)
        other_ledger = sorted(r for r, _t, e, u in rows
                              if (e or u) and r not in ops.LEDGER_TOKEN_ROLES)
        census = {r: t for r, t, _e, _u in rows}.get("learnlm_census_ro")
        self.record("ledger: token readable only by learnlm_certify_rw and "
                    "learnlm_oracle_rw; census token access = false",
                    set(token) == set(ops.LEDGER_TOKEN_ROLES)
                    and not other_ledger and census is False,
                    {"token_readers": token, "other_ledger_readers": other_ledger,
                     "census_token": census})
        identity = self.q("""
            SELECT r.rolname, t.tbl, p.priv FROM pg_roles r
             CROSS JOIN unnest(%s::text[]) AS t(tbl)
             CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE',
                                     'TRUNCATE']) AS p(priv)
             WHERE (r.rolname LIKE 'learnlm\\_%%' OR r.rolname LIKE 'op\\_%%')
               AND has_table_privilege(r.oid, t.tbl, p.priv)""",
                          [list(IDENTITY_TABLES)])
        self.record("identity tables: no learnlm_*/op_* privilege (§6.2)",
                    not identity, {"held": [list(r) for r in identity]})
        executors = sorted(r for (r,) in self.q(
            "SELECT rolname FROM pg_roles WHERE rolname LIKE 'learnlm\\_%%' "
            "AND has_function_privilege(oid, %s, 'EXECUTE')", [LOCK_FUNCTION]))
        self.record("0067: EXECUTE among learnlm_* roles = learnlm_activate_rw "
                    "only (§6.3)", executors == ["learnlm_activate_rw"],
                    {"executors": executors})

    def run(self):
        self.check_migrations()
        self.check_triggers()
        self.check_functions()
        if self.stage == "grants":
            self.check_roles()
            self.check_ledger_and_identity()
        return all(c["ok"] for c in self.checks)


def main(argv=None):
    args = parse_args(argv)
    if args.alias == "default":
        print("REFUSED: --alias default is refused (production).",
              file=sys.stderr)
        return 2
    prepare_environment()
    try:
        import django
        django.setup()
        connection = resolve_alias(args)
        verifier = Verifier(connection, args.stage, args.extra_migration)
        session = verifier.make_read_only(args.expect_database)
    except Refused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    try:
        ok = verifier.run()
    except Exception as exc:  # noqa: BLE001 — reported, never hidden
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    finally:
        connection.close()
    summary = {"schema": "sparklm.qpg96.neon_verify.v1", "alias": args.alias,
               "stage": args.stage, "session": session, "ok": ok,
               "checks": verifier.checks,
               "evidence_label": "whatever database this alias names; "
                                 "label it (NEON BRANCH / PRODUCTION / "
                                 "TESTED LOCALLY) from the run, not from "
                                 "this script"}
    for check in verifier.checks:
        print(f"[{'PASS' if check['ok'] else 'FAIL'}] {check['check']}")
        if not check["ok"]:
            print(f"       {json.dumps(check['detail'], default=str)}")
    print(f"RESULT: {'ALL PASS' if ok else 'FAILED'} "
          f"({sum(c['ok'] for c in verifier.checks)}/{len(verifier.checks)})")
    if args.json_out:
        pathlib.Path(args.json_out).write_text(
            json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
