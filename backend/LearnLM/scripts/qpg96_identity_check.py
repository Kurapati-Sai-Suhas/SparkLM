"""
QP-G96 Agent C: READ-ONLY operator-identity check for ONE operator alias.

Run on an OPERATOR MACHINE (never on Render), from `backend/LearnLM`:

    python scripts/qpg96_identity_check.py --alias approve [--expect-user-id N]

It answers, for the connection Django builds for `--alias` (common/
operator_aliases.py), the questions of docs/release/
SPARKLM_QPG96_OPERATOR_IDENTITY_PRODUCTION_PLAN.md §5:

  * server_version, current_database();
  * session_user (the person who authenticated), current_user (the privilege
    set in force), pg_stat_activity.usename (no impersonation);
  * whether the service role was applied at connect (`-c role=`, or the
    fallbacks `assume_role` / a per-role server default), i.e. current_user
    is exactly the alias's service role and differs from session_user;
  * the person login's own attributes (LOGIN, NOINHERIT, not superuser,
    no CREATEROLE/CREATEDB/REPLICATION/BYPASSRLS) and memberships (exactly
    the one service role; on PG 16+ the grant has INHERIT FALSE);
  * whether the person ALONE holds nothing (no table privilege in `public`,
    no EXECUTE on the activation lock function);
  * the service role is NOLOGIN;
  * the staff account id mapped to session_user (through the SECURITY
    DEFINER lookup; the person needs no privilege on the mapping), and
    whether identity enforcement is on (the owner's policy row);
  * whether TLS is in use and whether the configured host is a `-pooler`
    endpoint (the host itself is never printed).

It prints NO secret: never a password, host, connection string or `.env`
value. Role names, the database name and the server version are printed:
they are what the owner must check.

Guards (exit 2, nothing connected):
  * `--alias` is required; `default` (the web application's login) and
    `canary` (non-production) are refused; any name that is not one of the
    thirteen operator aliases or the read-only `census` alias (QP-G96 Agent
    D, F-07) is refused;
  * the alias must be configured in this process's settings (no fallback
    to `default`, which this script never opens).

Read-only: every query runs inside one transaction declared READ ONLY and
calls only STABLE lookups; nothing is written, nothing is SET for the
session. Exit codes: 0 every check PASS, 1 at least one FAIL, 2 refused,
3 could not connect / unexpected error (the exception TYPE only is shown).

This script does not switch anything on, create anything, or contact
Judge0. Running it against Neon or production is an owner step
(OWNER APPROVAL REQUIRED); QP-G96 ran it only against local PostgreSQL.
"""

import argparse
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
BACKEND = HERE.parent                                   # backend/LearnLM

REFUSED_ALIASES = {
    "default": "the web application's own (shared) login is never an "
               "operator identity",
    "canary": "the canary alias is non-production by construction; this "
              "check is for the thirteen operator aliases",
}

#: Attributes a personal operator login must have (rolname aside).
PERSON_ATTRIBUTES = {
    "rolcanlogin": True, "rolinherit": False, "rolsuper": False,
    "rolcreaterole": False, "rolcreatedb": False, "rolreplication": False,
    "rolbypassrls": False,
}
TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE",
                    "REFERENCES", "TRIGGER")
LOCK_FUNCTION = "groups_lock_question_for_activation(bigint)"
POOLER_MARKER = "-pooler"


class Refused(Exception):
    """A guard refused before anything was connected."""


def _on_path():
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))


def operator_aliases():
    """The aliases this check accepts and each one's service role: the
    thirteen writer aliases plus the read-only `census` alias (F-07)."""
    _on_path()
    from common.operator_aliases import (
        CENSUS_ALIAS, CENSUS_SERVICE_ROLE, OPERATOR_ALIASES, SERVICE_ROLES,
    )
    return (OPERATOR_ALIASES + (CENSUS_ALIAS,),
            {**SERVICE_ROLES, CENSUS_ALIAS: CENSUS_SERVICE_ROLE})


def validate_alias(alias):
    """The alias's service role, or Refused. Needs no Django setup."""
    if not alias:
        raise Refused("--alias is required (one of the operator aliases)")
    if alias in REFUSED_ALIASES:
        raise Refused(f"alias '{alias}' refused: {REFUSED_ALIASES[alias]}")
    aliases, roles = operator_aliases()
    if alias not in aliases:
        raise Refused(f"'{alias}' is not an operator alias; expected one of "
                      f"{', '.join(aliases)}")
    return roles[alias]


def _mechanism(options):
    """How the alias asks for the service role. Values are role names."""
    options = options or {}
    found = []
    if "-c role=" in str(options.get("options", "")):
        found.append("startup option -c role=")
    if options.get("assume_role"):
        found.append("assume_role (SET ROLE after connect)")
    return ", ".join(found) or "none configured (legacy or server default)"


def collect(alias):
    """Every fact, read through `alias` in one READ ONLY transaction."""
    from django.db import connections, transaction

    facts = {}
    with transaction.atomic(using=alias):
        with connections[alias].cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            # The LOGIN's session default (ALTER ROLE <login> SET ...), not
            # this transaction's mode: the census requires it on (F-07).
            cursor.execute(
                "SELECT current_setting('default_transaction_read_only')")
            facts["default_read_only"] = cursor.fetchone()[0]
            cursor.execute(
                "SELECT current_setting('server_version'), "
                "       current_setting('server_version_num')::int, "
                "       current_database(), session_user, current_user, "
                "       current_setting('role'), "
                "       (SELECT usename FROM pg_stat_activity "
                "         WHERE pid = pg_backend_pid()), "
                "       (SELECT ssl FROM pg_stat_ssl "
                "         WHERE pid = pg_backend_pid())")
            (facts["server_version"], facts["server_version_num"],
             facts["database"], facts["session_user"],
             facts["current_user"], facts["role_setting"],
             facts["authenticated"], facts["ssl"]) = cursor.fetchone()

            columns = ", ".join(PERSON_ATTRIBUTES)
            cursor.execute(f"SELECT {columns} FROM pg_roles "
                           f"WHERE rolname = session_user")
            row = cursor.fetchone()
            facts["person"] = (dict(zip(PERSON_ATTRIBUTES, row))
                               if row else None)
            cursor.execute("SELECT rolcanlogin, rolsuper FROM pg_roles "
                           "WHERE rolname = current_user")
            facts["service"] = cursor.fetchone()

            if facts["server_version_num"] >= 160000:
                cursor.execute(
                    "SELECT r.rolname, m.inherit_option, m.set_option, "
                    "       m.admin_option "
                    "FROM pg_auth_members m "
                    "JOIN pg_roles r ON r.oid = m.roleid "
                    "JOIN pg_roles p ON p.oid = m.member "
                    "WHERE p.rolname = session_user ORDER BY 1")
            else:
                cursor.execute(
                    "SELECT r.rolname, NULL, NULL, m.admin_option "
                    "FROM pg_auth_members m "
                    "JOIN pg_roles r ON r.oid = m.roleid "
                    "JOIN pg_roles p ON p.oid = m.member "
                    "WHERE p.rolname = session_user ORDER BY 1")
            facts["memberships"] = cursor.fetchall()

            privileges = "', '".join(TABLE_PRIVILEGES)
            cursor.execute(
                "SELECT count(*) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                f"CROSS JOIN unnest(ARRAY['{privileges}']) AS p(priv) "
                "WHERE n.nspname = 'public' "
                "  AND c.relkind IN ('r', 'p', 'v', 'm') "
                "  AND has_table_privilege(session_user, c.oid, p.priv)")
            facts["person_table_privileges"] = cursor.fetchone()[0]
            cursor.execute(
                "SELECT CASE WHEN to_regprocedure(%s) IS NULL THEN NULL "
                "ELSE has_function_privilege(session_user, "
                "to_regprocedure(%s), 'EXECUTE') END",
                [LOCK_FUNCTION, LOCK_FUNCTION])
            facts["person_lock_execute"] = cursor.fetchone()[0]

            cursor.execute(
                "SELECT to_regprocedure("
                "'groups_operator_identity_enforced()') IS NOT NULL")
            facts["identity_schema"] = cursor.fetchone()[0]
            if facts["identity_schema"]:
                cursor.execute(
                    "SELECT groups_operator_identity_enforced(), "
                    "       groups_operator_identity_session_user_id()")
                facts["enforced"], facts["mapped_user_id"] = \
                    cursor.fetchone()
            else:
                facts["enforced"] = facts["mapped_user_id"] = None
    return facts


def evaluate(facts, *, expected_role, settings_entry,
             expect_user_id=None, production_database="neondb",
             census=False):
    """[(check, PASS|FAIL|INFO, detail)] from `facts`. Pure.

    `census` (F-07): the read-only census login. Its login must default to
    READ ONLY; it records no attributable act, so the staff mapping is INFO;
    and the legacy shared census login may still exist (identity_07 keeps
    it), so a LOGIN service role is INFO for it (a superuser still FAILS).
    """
    rows = []

    def add(name, ok, detail, info=False):
        rows.append((name, "INFO" if info else ("PASS" if ok else "FAIL"),
                     detail))

    session, current = facts["session_user"], facts["current_user"]
    add("server", True, f"server_version={facts['server_version']} "
        f"database={facts['database']}", info=True)
    add("session_user", bool(session), f"session_user={session}")
    add("current_user", True, f"current_user={current}", info=True)
    add("no impersonation", facts["authenticated"] == session,
        f"pg_stat_activity.usename={facts['authenticated']}")
    add("service role applied", current == expected_role and
        session != current,
        f"current_user must be {expected_role} and differ from "
        f"session_user; role setting={facts['role_setting']}; alias asks "
        f"via: {_mechanism((settings_entry or {}).get('OPTIONS'))}")
    add("login is not a service role",
        not str(session).startswith("learnlm_") and session != expected_role,
        "personal logins are op_<person>_<function>, never learnlm_*")

    person = facts["person"]
    if person is None:
        add("person attributes", False, "session_user not found in pg_roles")
    else:
        wrong = {k: v for k, v in person.items()
                 if PERSON_ATTRIBUTES[k] != v}
        add("person attributes", not wrong,
            "LOGIN NOINHERIT, no superuser/createrole/createdb/replication/"
            "bypassrls" + (f"; wrong: {sorted(wrong)}" if wrong else ""))

    memberships = facts["memberships"]
    names = [m[0] for m in memberships]
    add("exactly one membership", names == [expected_role],
        f"member of: {', '.join(names) or 'nothing'}")
    if facts["server_version_num"] >= 160000:
        bad = [m[0] for m in memberships
               if m[1] is not False or m[2] is not True or m[3]]
        add("membership grant options", not bad,
            "PG16+: INHERIT FALSE, SET TRUE, no ADMIN"
            + (f"; wrong on: {', '.join(bad)}" if bad else ""))
    add("person alone holds nothing",
        facts["person_table_privileges"] == 0
        and not facts["person_lock_execute"],
        f"table privileges held by session_user itself: "
        f"{facts['person_table_privileges']}; EXECUTE on "
        f"{LOCK_FUNCTION}: {facts['person_lock_execute']}")
    service = facts["service"]
    if census and bool(service) and service[0] is True \
            and service[1] is False:
        add("service role is NOLOGIN, not superuser", True,
            f"rolcanlogin/rolsuper of current_user: {service}; the legacy "
            f"shared census login still exists (identity_07 keeps it)",
            info=True)
    else:
        add("service role is NOLOGIN, not superuser",
            bool(service) and service[0] is False and service[1] is False,
            f"rolcanlogin/rolsuper of current_user: {service}")
    if census:
        value = facts.get("default_read_only")
        add("login read-only by default", value == "on",
            f"default_transaction_read_only={value}; the census requires "
            f"ALTER ROLE <login> SET default_transaction_read_only = on")

    if not facts["identity_schema"]:
        add("identity mechanism present", False,
            "migration 0062 functions not found")
    else:
        mapped = facts["mapped_user_id"]
        if census and expect_user_id is None:
            add("mapped staff account", True,
                f"staff user id mapped to session_user: "
                f"{mapped if mapped is not None else 'NONE (unmapped)'}; the "
                f"census records no attributable act", info=True)
        elif expect_user_id is None:
            add("mapped staff account", mapped is not None,
                f"staff user id mapped to session_user: "
                f"{mapped if mapped is not None else 'NONE (unmapped)'}")
        else:
            add("mapped staff account", mapped == expect_user_id,
                f"mapped={mapped if mapped is not None else 'NONE'} "
                f"expected={expect_user_id}")
        add("identity enforcement", True,
            f"policy enforced={facts['enforced']}; "
            f"SPARKLM_OPERATOR_IDENTITY "
            f"{'set' if os.environ.get('SPARKLM_OPERATOR_IDENTITY') else 'unset'}",
            info=True)

    host = str((settings_entry or {}).get("HOST") or "")
    add("direct endpoint", POOLER_MARKER not in host.lower(),
        "configured host is " + ("a -pooler endpoint" if POOLER_MARKER in
                                 host.lower() else "not a -pooler endpoint")
        + " (host not printed)")
    sslmode = ((settings_entry or {}).get("OPTIONS") or {}).get("sslmode")
    on_production = facts["database"] == production_database
    add("TLS", bool(facts["ssl"]) or not on_production,
        f"ssl in use={facts['ssl']}; sslmode={sslmode or 'libpq default'}"
        + ("" if on_production else " (not required off production)"))
    return rows


def check(alias, *, expected_role, expect_user_id=None, out=None,
          census=False):
    """Collect, evaluate and print. Returns the rows."""
    from django.db import connections

    from groups.management.commands import _preimage_ops as ops

    facts = collect(alias)
    rows = evaluate(facts, expected_role=expected_role,
                    settings_entry=connections[alias].settings_dict,
                    expect_user_id=expect_user_id,
                    production_database=ops.PRODUCTION_DATABASE,
                    census=census)
    out = out or sys.stdout
    out.write(f"QP-G96 identity check, alias '{alias}' (read-only)\n")
    for name, verdict, detail in rows:
        out.write(f"  {verdict:4}  {name}: {detail}\n")
    failed = sum(1 for r in rows if r[1] == "FAIL")
    out.write(f"RESULT: {'PASS' if not failed else f'FAIL ({failed})'}\n")
    return rows


def main(argv=None, out=None):
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--alias", help="operator alias (required)")
    parser.add_argument("--expect-user-id", type=int, default=None,
                        help="staff user id the login must be mapped to")
    args = parser.parse_args(argv)
    try:
        expected_role = validate_alias(args.alias)
    except Refused as error:
        out.write(f"REFUSED: {error}\n")
        return 2

    _on_path()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "LearnLM.settings")
    import django
    django.setup()
    from django.conf import settings

    if args.alias not in settings.DATABASES:
        out.write(f"REFUSED: alias '{args.alias}' is not configured in this "
                  f"environment ({args.alias.upper()}_USER unset); nothing "
                  f"falls back to 'default'.\n")
        return 2
    try:
        rows = check(args.alias, expected_role=expected_role,
                     expect_user_id=args.expect_user_id, out=out,
                     census=args.alias == "census")
    except Exception as error:      # never echo a message: it may hold a DSN
        out.write(f"ERROR: could not complete the check through alias "
                  f"'{args.alias}' ({type(error).__name__}).\n")
        return 3
    return 1 if any(r[1] == "FAIL" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
