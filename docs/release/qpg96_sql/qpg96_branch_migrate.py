"""
QP-G96 (Agent B): step-by-step `migrate groups` driver for the Neon BRANCH
rehearsal. DRAFT FOR LEAD REVIEW — kept under docs/release/qpg96_sql/ (not
importable, not on the app path). The lead may move it to backend/LearnLM/
scripts/ after review.

NEON BRANCH = NOT RUN. PRODUCTION = NOT RUN. OWNER APPROVAL REQUIRED.

It migrates ONE explicitly named, NON-default alias from main's leaf
(groups.0054) to groups.0069 (0068 + Agent C's 0069), one migration at a time, in exactly the order
Django's own `migrate` (and therefore Render's start command) applies them,
with `SET lock_timeout` / `SET statement_timeout` before each, and times
each step. A lock wait longer than lock_timeout cancels that migration's
statement; the migration's transaction rolls back whole and the driver stops.

── Safety ───────────────────────────────────────────────────────────────
  * `--alias default` refused; the `default` alias is neutralised to
    127.0.0.1:1 (closed port) before Django loads; `.env` is never read;
    libpq redirection variables (PGHOST, PGHOSTADDR, PGSERVICE, PGOPTIONS,
    ...) are removed; the connected address is checked client-side before
    any statement; an empty host is not loopback (QP-G96 F-05).
  * Tested by backend/LearnLM/groups/test_qpg96_neon_package.py (F-06).
  * The alias is built ONLY from this shell's <PREFIX>_USER / _PASSWORD /
    _HOST / _PORT / _DB / _SSLMODE / _ROLE (`--from-env PREFIX`; _ROLE, if
    set, is assumed with `-c role=`, used by the local rehearsal). No value
    is printed.
  * A migration added after review (e.g. Agent C's 0069) is NOT applied
    unless named with `--extra-migration NAME` (repeatable, appended to the
    reviewed plan in order); otherwise Django's plan differs and it refuses.
  * A non-loopback host requires BOTH `--expect-host-prefix` (the branch
    endpoint id, which the host must start with) and `--refuse-host-prefix`
    (the PRODUCTION endpoint id, which it must not start with). `-pooler`
    hosts are refused (session settings must stick; DDL through a
    transaction pooler is not supported).
  * Before any write: current_database() == --expect-database; current_user
    == --expect-owner == owner of groups_question; the last applied groups
    migration == --start-leaf and none at/after 0055 is applied (unless
    --resume, which only allows a prefix of the expected plan).
  * Without `--apply` it prints the plan and the checks and writes nothing.

Usage (from the repository root, project venv python):
  python docs/release/qpg96_sql/qpg96_branch_migrate.py --alias branch \
      --from-env QPG96_BRANCH --expect-database neondb \
      --expect-host-prefix ep-<branch-endpoint> \
      --refuse-host-prefix ep-<production-endpoint> \
      --expect-owner neondb_owner [--apply] [--json-out timings.json]

Exit: 0 done (or plan printed); 1 a migration failed (stopped, nothing
after it applied); 2 refused before any write; 3 unexpected error.
"""
import argparse
import ipaddress
import json
import os
import pathlib
import sys
import time

REPO = pathlib.Path(__file__).resolve().parents[3]
BACKEND = REPO / "backend" / "LearnLM"

START_LEAF = "0054_contract_migration_action_class"
#: Django's forward plan from 0054 to 0069 (TESTED LOCALLY: this exact order
#: was produced by MigrationExecutor.migration_plan on PG 17.11).
EXPECTED_PLAN = (
    "0055_dcore_phase0_safety", "0056_dcore_phase1_execution_provenance",
    "0057_dcore_phase3_versions_and_evidence",
    "0058_dcore_audit_integrity_guards", "0055_quality_run_question_review",
    "0056_qpg88_evidence_guards", "0059_merge_qpg88_dcore",
    "0060_educational_review_checks", "0061_dcore_reverse_guard",
    "0062_operator_identity", "0063_questionapproval_append_only",
    "0064_phase5_certification_schema", "0065_phase5_certification_guards",
    "0066_qpg91_canonical_chain", "0067_qpg94_activation",
    "0068_qpg94_judge0_ledger",
    # QP-G96 Agent C (finding C-01): appended after 0068 by Django's plan.
    "0069_qpg96_operator_identity_multi_login",
)
_BLANKED = ("GEMINI_API_KEY", "GROQ_API_KEY", "NIM_API_KEY", "SENTRY_DSN",
            "JUDGE0_API_KEY", "REDIS_URL", "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY", "EMAIL_HOST_PASSWORD")


class Refused(Exception):
    pass


def is_loopback(host):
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
    if is_loopback(configured_host):
        if not hostaddr or not is_loopback(hostaddr):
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
    p = argparse.ArgumentParser()
    p.add_argument("--alias", required=True)
    p.add_argument("--from-env", required=True)
    p.add_argument("--expect-database", required=True)
    p.add_argument("--expect-owner", required=True)
    p.add_argument("--expect-host-prefix", default="")
    p.add_argument("--refuse-host-prefix", default="")
    p.add_argument("--start-leaf", default=START_LEAF)
    p.add_argument("--extra-migration", action="append", default=[],
                   help="reviewed groups migration after 0068 (repeatable)")
    p.add_argument("--resume", action="store_true",
                   help="allow a prefix of the plan to be applied already")
    p.add_argument("--lock-timeout", default="5s")
    p.add_argument("--statement-timeout", default="15min")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--json-out", default="")
    return p.parse_args(argv)


def prepare_environment():
    clear_libpq_environment()
    for name in _BLANKED:
        os.environ[name] = ""
    os.environ.update({
        "POSTGRES_HOST": "127.0.0.1", "POSTGRES_PORT": "1",
        "POSTGRES_DB": "qpg96_migrate_default_disabled",
        "POSTGRES_USER": "qpg96_migrate_default_disabled",
        "POSTGRES_PASSWORD": ""})
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "LearnLM.settings")
    sys.path.insert(0, str(BACKEND))
    os.chdir(BACKEND)
    import dotenv
    import dotenv.main
    dotenv.load_dotenv = dotenv.main.load_dotenv = lambda *a, **k: False


def build_alias(args):
    if args.alias == "default":
        raise Refused("--alias default is refused")
    if not args.from_env.replace("_", "").isalnum():
        raise Refused("--from-env must be an environment-variable prefix")
    from django.conf import settings
    from django.db import connections
    from common.operator_aliases import OperatorAliasSettings
    if args.alias in settings.DATABASES:
        raise Refused(f"--alias {args.alias} already exists in settings")
    env = {s: (os.environ.get(f"{args.from_env}_{s}") or "").strip()
           for s in ("USER", "HOST", "PORT", "DB", "SSLMODE", "ROLE")}
    missing = [f"{args.from_env}_{s}" for s in ("USER", "HOST", "DB")
               if not env[s]]
    if missing:
        raise Refused(f"missing {', '.join(missing)}")
    host = env["HOST"]
    if "-pooler" in host:
        raise Refused("pooled endpoint refused: use the direct endpoint")
    if not is_loopback(host):
        if not (args.expect_host_prefix and args.refuse_host_prefix):
            raise Refused("non-loopback host: --expect-host-prefix AND "
                          "--refuse-host-prefix are both required")
        if not host.startswith(args.expect_host_prefix):
            raise Refused("host does not start with --expect-host-prefix")
        if host.startswith(args.refuse_host_prefix):
            raise Refused("host starts with --refuse-host-prefix (production)")
        if args.expect_host_prefix.startswith(args.refuse_host_prefix):
            raise Refused("the branch and production prefixes overlap")
    if env["DB"] != args.expect_database:
        raise Refused("configured database is not --expect-database")
    options = {"sslmode": env["SSLMODE"] or
               ("disable" if is_loopback(host) else "require")}
    if env["ROLE"]:
        from common.operator_aliases import IDENTIFIER
        if not IDENTIFIER.match(env["ROLE"]):
            raise Refused(f"{args.from_env}_ROLE is not a valid role name")
        options["options"] = f"-c role={env['ROLE']}"
    entry = OperatorAliasSettings({
        "ENGINE": "django.db.backends.postgresql", "NAME": env["DB"],
        "USER": env["USER"],
        "PASSWORD": os.environ.get(f"{args.from_env}_PASSWORD", ""),
        "HOST": host, "PORT": env["PORT"] or "5432", "CONN_MAX_AGE": 0,
        "CONN_HEALTH_CHECKS": False, "ATOMIC_REQUESTS": False,
        "AUTOCOMMIT": True, "TIME_ZONE": None, "OPTIONS": options,
        "TEST": {"MIRROR": None}})
    settings.DATABASES[args.alias] = entry
    connections.settings[args.alias] = entry
    return connections[args.alias]


def reviewed_plan(args):
    return tuple(EXPECTED_PLAN) + tuple(args.extra_migration)


def preflight(connection, args):
    assert_connected_target(connection)
    with connection.cursor() as c:
        c.execute("SELECT current_database(), current_user, "
                  "current_setting('server_version'), pg_get_userbyid(relowner) "
                  "FROM pg_class WHERE oid = 'public.groups_question'::regclass")
        database, user, version, owner = c.fetchone()
        c.execute("SELECT name FROM django_migrations WHERE app = 'groups'")
        applied = {name for (name,) in c.fetchall()}
    if database != args.expect_database:
        raise Refused("current_database() is not --expect-database")
    if not (user == args.expect_owner == owner):
        raise Refused(f"current_user / --expect-owner / owner of "
                      f"groups_question differ ({user!r}, "
                      f"{args.expect_owner!r}, {owner!r})")
    if args.start_leaf not in applied:
        raise Refused(f"{args.start_leaf} is not applied")
    plan = reviewed_plan(args)
    done = [m for m in plan if m in applied]
    stray = sorted(n for n in applied if n >= "0055" and n not in plan)
    if stray:
        raise Refused(f"unexpected applied migrations: {stray}")
    if done and not args.resume:
        raise Refused(f"already applied: {done} (use --resume)")
    if done != list(plan[:len(done)]):
        raise Refused("applied migrations are not a prefix of the plan")
    return {"database": database, "current_user": user,
            "server_version": version, "table_owner": owner,
            "already_applied": done}


def django_plan(connection):
    from django.db.migrations.executor import MigrationExecutor
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return [(m.app_label, m.name) for m, backwards in plan if not backwards]


def main(argv=None):
    args = parse_args(argv)
    if args.alias == "default":
        print("REFUSED: --alias default", file=sys.stderr)
        return 2
    if args.json_out:
        args.json_out = str(pathlib.Path(args.json_out).resolve())
    prepare_environment()
    import django
    django.setup()
    from django.core.management import call_command
    try:
        connection = build_alias(args)
        info = preflight(connection, args)
        plan = django_plan(connection)
        names = [n for a, n in plan if a == "groups"]
        others = [f"{a}.{n}" for a, n in plan if a != "groups"]
        if others:
            raise Refused(f"non-groups migrations pending: {others}")
        if names != list(reviewed_plan(args)[len(info["already_applied"]):]):
            raise Refused(f"Django's plan differs from the reviewed plan: "
                          f"{names}")
    except Refused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"preflight": info, "plan": names}, indent=2))
    if not args.apply:
        print("PLAN ONLY (no --apply): nothing written.")
        return 0
    results, status = [], 0
    for name in names:
        connection.ensure_connection()
        with connection.cursor() as c:
            c.execute("SELECT set_config('lock_timeout', %s, false), "
                      "set_config('statement_timeout', %s, false)",
                      [args.lock_timeout, args.statement_timeout])
        t0 = time.perf_counter()
        error = None
        try:
            call_command("migrate", "groups", name, database=args.alias,
                         interactive=False, verbosity=1)
        except Exception as exc:  # noqa: BLE001 — recorded, then stop
            error = f"{type(exc).__name__}: {str(exc).splitlines()[0]}"
        seconds = round(time.perf_counter() - t0, 3)
        results.append({"migration": f"groups.{name}", "seconds": seconds,
                        "error": error})
        print(f"groups.{name}: {seconds:.3f}s"
              f"{'  FAILED: ' + error if error else ''}", flush=True)
        if error:
            status = 1
            connection.close()
            break
    summary = {"schema": "sparklm.qpg96.branch_migrate.v1",
               "preflight": info, "lock_timeout": args.lock_timeout,
               "statement_timeout": args.statement_timeout,
               "results": results, "ok": status == 0}
    if args.json_out:
        pathlib.Path(args.json_out).write_text(
            json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print("RESULT:", "ALL APPLIED" if status == 0 else "STOPPED ON FAILURE")
    return status


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(3)
