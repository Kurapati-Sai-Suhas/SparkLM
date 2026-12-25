"""
QP-G95 Judge0 canary campaign (Agent F): NON-PRODUCTION, owner-driven.

Prepares, plans and (only when the owner authorises it) executes the QP-G94
canary on a LOCAL, NON-PRODUCTION database: the `countMatches` question
(`quality/canary/qpg94_countmatches_spec.json`, 12 cases), one reference per
language (`qpg94_countmatches_references.json`) and the reviewed 5-mutant
gate file (`qpg94_countmatches_mutants_python.json`).

Whatever it records lives in that local database. It is NOT production
certification and never makes a production question eligible.

Subcommands
-----------
  prepare   (no network) guards; CREATE a fresh local database (never an
            existing one; nothing is ever dropped); migrate; four local
            staff accounts (author, technical reviewer, educational
            reviewer, approver: no real names or e-mails); the canary
            question (DRAFT); the canonical version from the spec
            (`version_record_canonical`); the five references through
            `reference_create` + `reference_review submit/approve/activate`;
            a COPY of the mutant file with the question id set, in the run
            directory. Prints a JSON summary.
  plan      (no network) `certify_language --plan-only` per language, the
            Oracle dry run, the gate's structural-only run (a Judge0 gate
            preview would BILL), all with `--alias canary`; asserts the
            plans fit the caps; prints the exact live commands, caps, stop
            conditions and cost.
  execute   (LIVE: only for the owner) one stage: `--stage certify
            --language L`, `--stage oracle`, `--stage gate`. Refused unless
            `--owner-authorized-campaign "QP-G95 canary 298"` is given AND
            SPARKLM_CANARY_LIVE=1 is set. The Judge0 key is read from the
            process environment only (never `.env`, never printed). Network
            is allowed ONLY to the configured Judge0 host. Every stage
            passes `--alias canary` and its exact `--max-submissions`; the
            campaign ceiling (298 possibly-billed submissions over every
            ledger run, unfinished runs counted at their full budget) is
            checked before each stage. On INCOMPLETE it prints the exact
            `--resume RUN_ID` command; it never starts a new run in place
            of an unfinished one, and never reconciles or abandons on its
            own.
  metadata  (LIVE but UNBILLED: only for the owner, QP-G96) the GR-158
            check `runtime_identity --check --json` (7 GETs, no submission,
            never --record: nothing written to any database). Refused
            unless `--owner-authorized-metadata "QP-G96 unbilled metadata
            check"` AND SPARKLM_CANARY_LIVE=1; same network allow-list and
            Judge0 pinning as `execute` (CE host, default limits).
  status    (no network) ledger summary (no token) and certification state
            per language, labelled LIVE / INJECTED-HTTP (test) / LOCAL
            STAND-IN / UNATTRIBUTED.
  decide    (no network) the owner's explicit `judge0_ledger reconcile` or
            `abandon` for ONE run, through the same guards, `--alias canary`
            and `--confirm`. Never called by the script itself.

Where it may run (refused otherwise, before any write)
------------------------------------------------------
  * database name matches NAME_PATTERN (e.g. `learnlm_g95_canary`); never
    `neondb`, never a neon.tech host; host is loopback, re-checked after
    Django resolved its settings;
  * `.env` is NEVER read (python-dotenv is replaced by a no-op before
    `LearnLM.settings` is imported); POSTGRES_* (the `default` alias) AND
    CANARY_* (the `canary` alias, common/operator_aliases.py) are both set
    to the same local database, because `resolve_operator` reads `default`;
    every operator alias USER is blanked, so only `default` and `canary`
    exist; `assert_non_production(settings.DATABASES)` must pass;
  * both live connections report the same `current_database()`, carrying
    this script's marker comment (prepare writes it on CREATE);
  * Python-level network connections go to loopback only (and, for
    `execute`, to the configured Judge0 host only);
  * `manage.py` is never run.

Exit codes: 0 done, 2 refused by a guard (nothing written), 3 unexpected
error, 4 a live stage is INCOMPLETE (resume or decide; see the output).
"""

import argparse
import hashlib
import ipaddress
import json
import os
import pathlib
import re
import socket
import sys
import traceback
from io import StringIO

HERE = pathlib.Path(__file__).resolve().parent
BACKEND = HERE.parent                                   # backend/LearnLM
CANARY_DIR = BACKEND / "quality" / "canary"
SPEC_FILE = CANARY_DIR / "qpg94_countmatches_spec.json"
REFERENCES_FILE = CANARY_DIR / "qpg94_countmatches_references.json"
MUTANTS_FILE = CANARY_DIR / "qpg94_countmatches_mutants_python.json"

#: A `learnlm_g95` database whose name says `canary`; an optional short
#: namespace (e.g. `f_`) lets a test database be told apart. Never neondb.
NAME_PATTERN = re.compile(
    r"^(test_)?learnlm_g95_([a-z0-9]{1,8}_)?canary[a-z0-9_]{0,30}$")
DEFAULT_DB = "learnlm_g95_canary"
MARKER = "sparklm-qpg95-canary-campaign (non-production, disposable)"
PRODUCTION_DATABASE = "neondb"            # = _preimage_ops.PRODUCTION_DATABASE
PRODUCTION_HOST_MARKER = "neon.tech"
LOOPBACK_NAMES = frozenset({"127.0.0.1", "::1", "localhost"})
CAMPAIGN_ALIAS = "canary"
LANGUAGES = ("python", "javascript", "java", "c", "cpp")
SUMMARY_SCHEMA = "sparklm.qpg95.canary_campaign.v1"

QUESTION_TITLE = "[QP-G95 CANARY] Count matches (non-production)"
PEOPLE = {"author": "canary-author",
          "technical_reviewer": "canary-tech-reviewer",
          "educational_reviewer": "canary-edu-reviewer",
          "approver": "canary-approver"}

#: The owner's two authorisations for `execute` (both required).
AUTHORIZATION_PHRASE = "QP-G95 canary 298"
LIVE_FLAG = "SPARKLM_CANARY_LIVE"
#: QP-G96: the owner's authorisation of the UNBILLED metadata check
#: (`metadata`: 7 GETs, no submission, nothing recorded), plus LIVE_FLAG.
METADATA_PHRASE = "QP-G96 unbilled metadata check"
METADATA_FILE = "runtime_identity_check.json"
#: Subcommands that reach the Judge0 host (everything else: loopback only).
LIVE_COMMANDS = ("execute", "metadata")
#: QP-G96 A-1: the Judge0 CE ids learner grading uses (EXPECTED_RUNTIMES:
#: Python 3.11.2, Java OpenJDK 13.0.1, C++/C GCC 9.2.0, Node.js 12.14.0).
#: JUDGE0_PYTHON_LANGUAGE_ID=71 (Python 3.8.1, also pinned) is refused.
CANARY_LANGUAGE_IDS = {"python": 92, "java": 62, "cpp": 54, "c": 50,
                       "javascript": 63}

#: Budget (docs/JUDGE0_RUNNER.md, QP-G94 task 5). Caps are the exact
#: `--max-submissions` of each stage; the ceiling is their sum.
CAPS = {"certify": 40, "oracle": 28, "gate": 70}
PLANNED = {"certify": 36, "oracle": 24, "gate_worst": 65}
EXPECTED = {"certify": 36, "oracle": 24, "gate": 16}
CAMPAIGN_CEILING = 5 * CAPS["certify"] + CAPS["oracle"] + CAPS["gate"]  # 298
PRICE_PER_SUBMISSION = 0.0017
PURPOSES = {"certify": "CERTIFY", "oracle": "ORACLE",
            "gate": "QUALITY_GATE"}
ORACLE_LANGUAGE = "python"                # the spec's reference language
DEADLINE_SECONDS = 900

#: Provider credentials and production markers (names only are reported).
_BLANKED = ("GEMINI_API_KEY", "GROQ_API_KEY", "NIM_API_KEY", "SENTRY_DSN",
            "REDIS_URL", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
            "EMAIL_HOST_PASSWORD")
_LEGACY_ALIAS_USERS = ("REMEDIATE_USER", "PREIMAGE_USER", "HIDDENTEST_USER",
                       "CONTRACT_USER", "BOILERPLATE_USER", "ORACLE_USER",
                       "APPROVE_USER", "PROMOTE_USER", "STATUS_USER",
                       "VERSION_USER", "CERTIFY_USER", "EDUCATE_USER",
                       "ACTIVATE_USER", "CENSUS_USER")
_PRODUCTION_MARKERS = ("RENDER", "RENDER_SERVICE_ID", "RENDER_EXTERNAL_URL",
                       "DATABASE_URL")

#: Same value as groups/conftest.py::AUTO_QUESTION_ID_FLOOR (shipped code
#: may not import test support).
AUTO_QUESTION_ID_FLOOR = 1_000_000

EXIT_OK, EXIT_REFUSED, EXIT_ERROR, EXIT_INCOMPLETE = 0, 2, 3, 4


class Refused(Exception):
    """A guard refused. Nothing has been written past this point."""


class Incomplete(Exception):
    """A live stage stopped without recording evidence (resume / decide)."""


class MetadataNoGo(Refused):
    """QP-G96 review F-01: the metadata check CONTACTED Judge0 (up to 7
    unbilled GETs) and the answer is NO-GO. Still a refusal (exit 2), but
    never reported as "nothing happened"."""


def refusal_result(exc):
    """The `result` line for a refusal: a metadata NO-GO is distinguished
    from a guard that refused before any request (F-01)."""
    if isinstance(exc, MetadataNoGo):
        return ("METADATA NO-GO - Judge0 was contacted (at most 7 unbilled "
                "metadata GETs, 0 submissions); nothing recorded in any "
                "database; do not start the canary")
    return "REFUSED by a guard - nothing written past this point"


def _is_local(host):
    """The suite's locality predicate (conftest.py::_is_local), restated."""
    if not host:
        return False                      # B's helper refuses empty too
    if str(host).lower() in ("127.0.0.1", "::1", "localhost",
                             "localhost.localdomain"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _production_reasons(name, host):
    reasons = []
    if (name or "").strip().lower() == PRODUCTION_DATABASE:
        reasons.append(f"database name is the production name "
                       f"{PRODUCTION_DATABASE!r}")
    if PRODUCTION_HOST_MARKER in (host or "").lower():
        reasons.append(f"host is a {PRODUCTION_HOST_MARKER} endpoint")
    return reasons


def cost(submissions):
    return f"${submissions * PRICE_PER_SUBMISSION:.2f}"


# ═══════════════════════════════════════════════════════════════════════
# Guards that run BEFORE Django is configured
# ═══════════════════════════════════════════════════════════════════════

def check_arguments(args, environ=None):
    env = os.environ if environ is None else environ
    reasons = _production_reasons(args.db, args.host)
    if reasons:
        raise Refused("production-looking target refused: "
                      + "; ".join(reasons))
    if not NAME_PATTERN.match(args.db or ""):
        raise Refused(f"database name {args.db!r} does not match "
                      f"{NAME_PATTERN.pattern}: this script only touches its "
                      f"own non-production canary databases")
    if args.host not in LOOPBACK_NAMES:
        raise Refused(f"host {args.host!r} is not loopback "
                      f"({sorted(LOOPBACK_NAMES)})")
    if not 1 <= args.port <= 65535:
        raise Refused(f"port {args.port} is out of range")
    settings_module = env.get("DJANGO_SETTINGS_MODULE")
    if settings_module not in (None, "", "LearnLM.settings"):
        raise Refused(f"DJANGO_SETTINGS_MODULE={settings_module!r}: only "
                      f"LearnLM.settings is allowed")
    present = [name for name in _PRODUCTION_MARKERS if env.get(name)]
    if present:
        raise Refused(f"production environment markers are set: {present}")
    if (env.get("DJANGO_DEBUG") or "").strip().lower() == "false":
        raise Refused("DJANGO_DEBUG=false: this shell is configured for a "
                      "production deployment")
    if args.command in LIVE_COMMANDS:
        check_live_authorisation(args, env)


def check_live_authorisation(args, environ=None):
    """Both owner authorisations, before anything else happens."""
    env = os.environ if environ is None else environ
    problems = []
    if getattr(args, "command", None) == "metadata":
        if getattr(args, "owner_authorized_metadata", None) != \
                METADATA_PHRASE:
            problems.append(f'--owner-authorized-metadata "{METADATA_PHRASE}"'
                            f" is required (the owner's authorisation of the "
                            f"unbilled metadata check: 7 GETs, no submission)")
    elif getattr(args, "owner_authorized_campaign", None) != \
            AUTHORIZATION_PHRASE:
        problems.append(f'--owner-authorized-campaign "{AUTHORIZATION_PHRASE}"'
                        f" is required (the owner's written authorisation of "
                        f"the <= {CAMPAIGN_CEILING}-submission campaign)")
    if (env.get(LIVE_FLAG) or "").strip() != "1":
        problems.append(f"{LIVE_FLAG}=1 must be set in this shell (a second, "
                        f"separate switch)")
    if problems:
        raise Refused("live execution refused: " + "; ".join(problems))


def live_judge0_config():
    """
    QP-G96 (A-1). The Judge0 configuration a live subcommand may use, or
    Refused before any request. Beyond `host_problems` (which also allows a
    self-hosted JUDGE0_URL), the canary measures exactly what learner
    grading uses: Judge0 CE on RapidAPI, under the DEFAULT limits
    (5.0 s / 256000 KB). A stray JUDGE0_URL, JUDGE0_API_HOST,
    JUDGE0_CPU_TIME_LIMIT or JUDGE0_MEMORY_LIMIT in the shell is refused,
    never silently certified as "LIVE Judge0".
    """
    from common import execution_config as ec
    from groups import judge0_certification as j0

    try:
        config = ec.judge0_config()
        limits = ec.judge0_limits()
    except ec.ExecutionConfigError as exc:
        raise Refused(f"Judge0 configuration refused (nothing sent): "
                      f"{exc}") from None
    problems = list(j0.host_problems(config))
    if config.provider != ec.PROVIDER_JUDGE0_RAPIDAPI:
        problems.append(f"provider {config.provider!r} is not "
                        f"{ec.PROVIDER_JUDGE0_RAPIDAPI!r} (unset JUDGE0_URL)")
    if (config.host or "").strip().lower() != ec.DEFAULT_JUDGE0_HOST:
        problems.append(f"X-RapidAPI-Host is not {ec.DEFAULT_JUDGE0_HOST!r} "
                        f"(unset JUDGE0_API_HOST)")
    if config.result_mode != ec.RESULT_MODE_POLL:
        # QP-G96 review F-02: the canary measures the POLL path learner
        # grading uses; refuse before any request instead of a NO-GO after.
        problems.append(f"result mode {config.result_mode!r} is not "
                        f"{ec.RESULT_MODE_POLL!r} (unset JUDGE0_RESULT_MODE)")
    if limits != ec.default_judge0_limits():
        problems.append(f"limits {limits} are not the defaults "
                        f"{ec.default_judge0_limits()} (unset "
                        f"JUDGE0_CPU_TIME_LIMIT and JUDGE0_MEMORY_LIMIT)")
    from common import languages
    ids = {lang.key: lang.judge0_id for lang in languages.REGISTRY}
    if ids != CANARY_LANGUAGE_IDS:
        problems.append(f"Judge0 language ids {ids} are not the grading "
                        f"ids {CANARY_LANGUAGE_IDS} (unset "
                        f"JUDGE0_PYTHON_LANGUAGE_ID)")
    if problems:
        raise Refused("Judge0 configuration refused (nothing sent): "
                      + "; ".join(problems))
    return config


def _db_password():
    # The local Docker default is not a secret (docker-compose.yml).
    return (os.environ.get("CANARY_PASSWORD")
            or os.environ.get("TEST_POSTGRES_PASSWORD") or "yourpassword")


#: libpq variables that could redirect or reconfigure a connection behind
#: the argument guard (QP-G95 review M-4).
_LIBPQ_ENVIRONMENT = ("PGHOSTADDR", "PGHOST", "PGSERVICE", "PGSERVICEFILE",
                      "PGOPTIONS", "PGSSLMODE", "PGDATABASE", "PGUSER",
                      "PGPORT", "PGPASSFILE", "PGSYSCONFDIR")


def isolate_environment(args, *, live):
    """No .env; `default` and `canary` on the same local database; no
    operator alias; provider keys blank (the Judge0 key survives only for a
    live `execute`, and only if the shell exported it)."""
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    try:
        from common.operator_aliases import OPERATOR_ALIASES
        alias_users = tuple(f"{a.upper()}_USER" for a in OPERATOR_ALIASES)
    except Exception:                                    # noqa: BLE001
        alias_users = ()
    blanked = sorted(n for n in (*_BLANKED, *_LEGACY_ALIAS_USERS,
                                 *alias_users) if os.environ.get(n))
    for name in (*_BLANKED, *_LEGACY_ALIAS_USERS, *alias_users):
        os.environ[name] = ""
    # QP-G95 review M-4: libpq reads its own environment, and PGHOSTADDR
    # wins over the host name every Python check sees. None of it may steer
    # the canary connections.
    for name in _LIBPQ_ENVIRONMENT:
        if os.environ.pop(name, None) is not None:
            blanked.append(name)
    if not live:
        if os.environ.get("JUDGE0_API_KEY"):
            blanked.append("JUDGE0_API_KEY")
        os.environ["JUDGE0_API_KEY"] = ""
    password = _db_password()
    for prefix, extra in (("POSTGRES", {"DB": args.db}),
                          ("CANARY", {"DB": args.db, "ROLE": "",
                                      "SSLMODE": ""})):
        os.environ[f"{prefix}_HOST"] = args.host
        os.environ[f"{prefix}_PORT"] = str(args.port)
        os.environ[f"{prefix}_USER"] = args.user
        os.environ[f"{prefix}_PASSWORD"] = password
        for suffix, value in extra.items():
            os.environ[f"{prefix}_{suffix}"] = value
    os.environ["DJANGO_SETTINGS_MODULE"] = "LearnLM.settings"
    os.environ["DJANGO_DEBUG"] = "true"
    import dotenv
    import dotenv.main

    def no_dotenv(*_args, **_kwargs):
        return False

    dotenv.load_dotenv = no_dotenv
    dotenv.main.load_dotenv = no_dotenv
    return sorted(set(blanked))


# ═══════════════════════════════════════════════════════════════════════
# The network guard
# ═══════════════════════════════════════════════════════════════════════

class NetworkGuard:
    """
    Python-level allow-list: loopback always; named hosts only when added
    (the configured Judge0 host, for `execute`). Name resolution of any
    other host is refused BEFORE any DNS query, and a connect() to an
    address that did not come from resolving an allowed name is refused
    before the socket connects. libpq connects outside Python; its host is
    pinned to loopback by the argument guard.
    """

    def __init__(self):
        self.hosts = set()
        self.addresses = set()
        self.refused = []
        self._saved = None

    def allow_host(self, host):
        self.hosts.add(host.lower())

    def _is_loopback(self, host):
        if host in LOOPBACK_NAMES:
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def _check_address(self, address):
        if not isinstance(address, tuple):
            return                                   # unix socket path
        host = str(address[0]).split("%")[0]
        if self._is_loopback(host) or host in self.addresses:
            return
        self.refused.append(host)
        raise ConnectionRefusedError(
            f"canary network guard: {host!r} is not an allowed address")

    def __enter__(self):
        real_connect = socket.socket.connect
        real_connect_ex = socket.socket.connect_ex
        real_getaddrinfo = socket.getaddrinfo
        guard = self

        def connect(sock, address):
            guard._check_address(address)
            return real_connect(sock, address)

        def connect_ex(sock, address):
            guard._check_address(address)
            return real_connect_ex(sock, address)

        def getaddrinfo(host, *args, **kwargs):
            name = (host.decode() if isinstance(host, bytes) else
                    str(host or "")).lower()
            if not (self._is_loopback(name) or name in guard.hosts
                    or name == ""):
                guard.refused.append(name)
                raise socket.gaierror(
                    f"canary network guard: {name!r} is not an allowed host")
            result = real_getaddrinfo(host, *args, **kwargs)
            if name in guard.hosts:
                for *_rest, sockaddr in result:
                    guard.addresses.add(str(sockaddr[0]).split("%")[0])
            return result

        self._saved = (real_connect, real_connect_ex, real_getaddrinfo)
        socket.socket.connect = connect
        socket.socket.connect_ex = connect_ex
        socket.getaddrinfo = getaddrinfo
        return self

    def __exit__(self, *exc):
        real_connect, real_connect_ex, real_getaddrinfo = self._saved
        socket.socket.connect = real_connect
        socket.socket.connect_ex = real_connect_ex
        socket.getaddrinfo = real_getaddrinfo
        return False


# ═══════════════════════════════════════════════════════════════════════
# The server, the database, Django
# ═══════════════════════════════════════════════════════════════════════

def _maintenance(args):
    import psycopg
    return psycopg.connect(host=args.host, port=args.port, user=args.user,
                           password=_db_password(), dbname="postgres",
                           autocommit=True, connect_timeout=5)


def server_state(args):
    with _maintenance(args) as conn:
        version = conn.execute("SELECT version()").fetchone()[0]
        row = conn.execute(
            "SELECT shobj_description(oid, 'pg_database') FROM pg_database "
            "WHERE datname = %s", [args.db]).fetchone()
    return {"server_version": version.split(" on ")[0],
            "exists": row is not None, "marker": row[0] if row else None}


def create_fresh_database(args):
    """CREATE + marker. Refuses an existing name: nothing is ever dropped."""
    if not NAME_PATTERN.match(args.db):                  # belt and braces
        raise Refused(f"refusing to create {args.db!r}")
    import psycopg.sql as sql
    state = server_state(args)
    if state["exists"]:
        raise Refused(f"database {args.db!r} already exists; `prepare` needs "
                      f"a NEW database (choose another name, e.g. "
                      f"{args.db}2). This script never drops a database.")
    with _maintenance(args) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(
            sql.Identifier(args.db)))
        conn.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(
            sql.Identifier(args.db), sql.Literal(MARKER)))
    return state


def setup_django(args):
    import django
    django.setup()
    from django.conf import settings

    if not settings.DEBUG:
        raise Refused("settings.DEBUG is False: production settings")
    return settings


def _databases():
    """Django's resolved DATABASES (a test seam: pytest registers the
    campaign alias on its own, already configured, connection handler)."""
    from django.conf import settings
    return settings.DATABASES


def _connected_address(connection):
    """The address libpq actually connected to (psycopg 3
    `ConnectionInfo.hostaddr`; psycopg 2 `info.host`), or None."""
    connection.ensure_connection()
    info = getattr(connection.connection, "info", None)
    return (getattr(info, "hostaddr", None) or getattr(info, "host", None)
            or None)


def _address_is_local(address):
    """True for a loopback IP, `localhost`, or a Unix-socket path."""
    if not address:
        return False
    text = str(address).strip()
    if text.startswith("/") or text.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


def verify_campaign_target(args, *, alias=CAMPAIGN_ALIAS):
    """
    After Django resolved its settings, and again through both LIVE
    connections: only `default` and the campaign alias exist; both are the
    same non-production, loopback database named `args.db`, carrying the
    marker. Raises Refused; reads only.
    """
    from django.db import connections

    databases = _databases()
    aliases = sorted(databases)
    if aliases != sorted({"default", alias}):
        raise Refused(f"Django resolved database aliases {aliases}; exactly "
                      f"'default' and '{alias}' may exist in the campaign")
    try:
        from common.operator_aliases import assert_non_production
    except ImportError:                                   # pragma: no cover
        assert_non_production = None
    if assert_non_production is not None:
        try:
            assert_non_production(databases, ("default", alias))
        except Exception as exc:                          # noqa: BLE001
            raise Refused(str(exc)) from None
    targets = set()
    for name in ("default", alias):
        entry = databases[name]
        reasons = _production_reasons(entry.get("NAME"), entry.get("HOST"))
        if reasons:
            raise Refused(f"alias '{name}': " + "; ".join(reasons))
        if not _is_local(entry.get("HOST")):
            raise Refused(f"alias '{name}' resolved to a non-loopback host")
        if entry.get("NAME") != args.db or \
                str(entry.get("PORT")) != str(args.port):
            raise Refused(f"alias '{name}' did not resolve to the requested "
                          f"canary database")
        targets.add((str(entry.get("HOST")).lower(), str(entry.get("PORT")),
                     entry.get("NAME")))
    if len(targets) != 1:
        raise Refused("'default' and the campaign alias resolve to different "
                      "databases (operator lookup reads 'default')")
    seen = set()
    for name in ("default", alias):
        with connections[name].cursor() as cursor:
            cursor.execute(
                "SELECT current_database(), "
                "shobj_description(d.oid, 'pg_database') FROM pg_database d "
                "WHERE d.datname = current_database()")
            database, marker = cursor.fetchone()
        if database != args.db or not NAME_PATTERN.match(database or "") \
                or database == PRODUCTION_DATABASE:
            raise Refused(f"alias '{name}' is connected to {database!r}, not "
                          f"the canary database")
        if marker != MARKER:
            raise Refused(f"database {database!r} does not carry the canary "
                          f"marker (only a database `prepare` created may be "
                          f"used)")
        # QP-G95 review M-4: the address the CLIENT actually connected to,
        # as libpq resolved it (PGHOSTADDR and friends included), not the
        # host name the checks above saw. (`inet_server_addr()` is no use:
        # behind Docker's port mapping it is the container's own address.)
        address = _connected_address(connections[name])
        if not _address_is_local(address):
            raise Refused(f"alias '{name}' is connected to a non-loopback "
                          f"server")
        seen.add(database)
    if len(seen) != 1:
        raise Refused("the live connections disagree about the database")
    from groups.management.commands import _preimage_ops as ops
    if ops.describe_target(alias)["is_production"]:
        raise Refused("the campaign alias is the production database")
    return {"database": args.db, "aliases": aliases}


# Test seam: tests run the post-bootstrap steps inside pytest's own
# (already configured) Django, where the alias is registered by a fixture.
def _call(command, *argv, stdout=None):
    from django.core.management import call_command
    out = stdout or StringIO()
    call_command(command, *[str(a) for a in argv], stdout=out, stderr=out)
    return out.getvalue()


def _first_lines(text, limit=8):
    lines = [line for line in str(text).splitlines() if line.strip()]
    return "\n".join(lines[:limit])


# ═══════════════════════════════════════════════════════════════════════
# The canary in the database
# ═══════════════════════════════════════════════════════════════════════

def _load(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))


def run_dir_for(args):
    path = pathlib.Path(args.run_dir) if args.run_dir else \
        pathlib.Path.home() / "sparklm_canary_runs" / args.db
    return path


def find_canary(alias=CAMPAIGN_ALIAS, *, required=True):
    """(question, version) of the canary, or Refused."""
    from groups.models import Question, QuestionVersion

    questions = list(Question.objects.using(alias)
                     .filter(title=QUESTION_TITLE).order_by("pk"))
    if not questions:
        if required:
            raise Refused("no canary question in this database; run "
                          "`prepare` first")
        return None, None
    if len(questions) > 1:
        raise Refused(f"{len(questions)} canary questions exist; expected 1")
    question = questions[0]
    version = (QuestionVersion.objects.using(alias).filter(question=question)
               .order_by("-number").first())
    if version is None and required:
        raise Refused("the canary question has no recorded version")
    return question, version


def people(alias="default"):
    from django.contrib.auth import get_user_model
    User = get_user_model()
    found = {role: User.objects.using(alias).filter(username=name).first()
             for role, name in PEOPLE.items()}
    missing = [PEOPLE[r] for r, u in found.items() if u is None]
    if missing:
        raise Refused(f"campaign accounts missing: {missing}; run `prepare`")
    return found


def seed(args, alias=CAMPAIGN_ALIAS):
    """`prepare` after the database exists and is migrated."""
    from django.contrib.auth import get_user_model
    from django.db import connections

    from groups.models import (
        CodingPortal, Question, ReferenceSolution,
    )

    verify_campaign_target(args, alias=alias)
    question, _version = find_canary(alias, required=False)
    if question is not None:
        raise Refused(f"the canary question already exists (id "
                      f"{question.pk}); `prepare` runs once per database")
    run_dir = run_dir_for(args)
    run_dir.mkdir(parents=True, exist_ok=True)
    summary = {"run_dir": str(run_dir)}

    User = get_user_model()
    accounts = {}
    for role, username in PEOPLE.items():
        user, created = User.objects.using(alias).get_or_create(
            username=username,
            defaults={"email": f"{username}@sparklm.invalid",
                      "is_staff": True, "is_active": True})
        if not user.is_staff or not user.is_active:
            raise Refused(f"account {username} exists but is not active "
                          f"staff")
        accounts[role] = username
    if len(set(accounts.values())) != 4:
        raise Refused("author and three distinct reviewers are required")
    summary["accounts"] = accounts

    # Question ids start at the suite's floor (never a production id).
    if not Question.objects.using(alias).exists():
        with connections[alias].cursor() as cursor:
            cursor.execute("SELECT pg_get_serial_sequence('groups_question', "
                           "'id')")
            sequence = cursor.fetchone()[0]
            cursor.execute("SELECT setval(%s, %s, false)",
                           [sequence, AUTO_QUESTION_ID_FLOOR])

    # The ONE direct Question write: a DRAFT on the verified canary
    # database. Everything after it is a gated command.
    verify_campaign_target(args, alias=alias)
    from groups.models import Topic
    portal, _ = CodingPortal.objects.using(alias).get_or_create(
        name="QP-G95 CANARY PORTAL")
    topic, _ = Topic.objects.using(alias).get_or_create(
        name="QPG95CanaryTopic",
        defaults={"structure_type": "flat", "portal": portal})
    question = Question.objects.using(alias).create(
        title=QUESTION_TITLE,
        content="<p>[QP-G95 CANARY, non-production] Count how many entries "
                "equal target.</p>",
        topic=topic, base_difficulty=1200.0, boilerplate_code={},
        hidden_test_cases=[], hidden_wrapper_code={},
        status=Question.STATUS_DRAFT)
    summary["question_id"] = question.pk

    author = accounts["author"]
    reviewer = accounts["technical_reviewer"]
    _call("version_record_canonical", "--question", question.pk, "--spec",
          SPEC_FILE, "--operator", author, "--reference-language",
          ORACLE_LANGUAGE, "--alias", alias, "--apply")
    _q, version = find_canary(alias)
    summary["version_id"] = version.pk

    references = _load(REFERENCES_FILE)["references"]
    summary["references"] = {}
    for language in LANGUAGES:
        source = run_dir / f"reference-{language}.txt"
        source.write_text(references[language], encoding="utf-8")
        _call("reference_create", "--question", question.pk, "--language",
              language, "--source-file", source, "--origin",
              ReferenceSolution.ORIGIN_HUMAN, "--operator", author,
              "--alias", alias, "--confirm")
        source.unlink()                       # the answer key does not linger
        row = (ReferenceSolution.objects.using(alias)
               .filter(question=question, language=language)
               .order_by("-pk").first())
        for action, extra in (("submit", []), ("approve", ["--confirm"]),
                              ("activate", [])):
            _call("reference_review", action, row.pk, "--operator", reviewer,
                  "--alias", alias, *extra)
        row.refresh_from_db(using=alias)
        summary["references"][language] = {
            "id": row.pk, "state": getattr(row, "review_state", None),
            "active": getattr(row, "is_active", None)}

    mutants = write_mutant_copy(run_dir, question.pk)
    summary["mutant_file"] = str(mutants)
    summary["mutant_file_sha256"] = hashlib.sha256(
        mutants.read_bytes()).hexdigest()
    return summary


def mutant_copy_path(run_dir):
    return pathlib.Path(run_dir) / "qpg95_countmatches_mutants_python.json"


def write_mutant_copy(run_dir, question_id):
    data = _load(MUTANTS_FILE)
    data["question"] = question_id
    body = json.dumps(data, indent=2, sort_keys=True) + "\n"
    path = mutant_copy_path(run_dir)
    if path.exists() and path.read_text(encoding="utf-8") != body:
        raise Refused(f"{path} exists with different content; a gate resume "
                      f"must present exactly the same file")
    path.write_text(body, encoding="utf-8")
    return path


# ═══════════════════════════════════════════════════════════════════════
# The ledger: campaign exposure and stages
# ═══════════════════════════════════════════════════════════════════════

def _ledger(run, alias):
    from groups import judge0_ledger as jl
    try:
        return jl.Ledger(run, alias, tokens=False)      # GR-159 read-only
    except TypeError:                                   # pre-GR-159 ledger
        return jl.Ledger(run, alias)


def _terminal_kind(run, alias):
    from groups import judge0_ledger as jl
    event = (jl.Judge0LedgerEvent.objects.using(alias)
             .filter(run=run, kind__in=jl.Judge0LedgerEvent.TERMINAL_KINDS)
             .only("kind").order_by("pk").first())
    return event.kind if event else None


def ledger_runs(alias=CAMPAIGN_ALIAS):
    """Every ledger run of this database, with token-free counts."""
    from groups import judge0_ledger as jl

    out = []
    for run in jl.Judge0LedgerRun.objects.using(alias).order_by("pk"):
        counts = _ledger(run, alias).counts()
        out.append({"run_id": str(run.run_id), "purpose": run.purpose,
                    "version": run.version_id, "language": run.language,
                    "provider_host": run.provider_host,
                    "max_submissions": run.max_submissions,
                    "planned_submissions": run.planned_submissions,
                    "possibly_billed": counts["possibly_billed"],
                    "done": counts["done"],
                    "pending_tokens": counts["pending_tokens"],
                    "unknown": counts["unknown"],
                    "terminal": _terminal_kind(run, alias) or "UNFINISHED"})
    return out


def exposure(runs):
    """Possibly billed so far, plus the unspent budget every UNFINISHED run
    may still spend on a resume. A finished run releases its reserve."""
    billed = sum(r["possibly_billed"] for r in runs)
    reserved = sum(max(0, r["max_submissions"] - r["possibly_billed"])
                   for r in runs if r["terminal"] == "UNFINISHED")
    return {"possibly_billed": billed, "reserved_unfinished": reserved,
            "exposure": billed + reserved, "ceiling": CAMPAIGN_CEILING,
            "remaining": CAMPAIGN_CEILING - billed - reserved}


def stage_language(args):
    if args.stage == "certify":
        if args.language not in LANGUAGES:
            raise Refused(f"--stage certify needs --language one of "
                          f"{LANGUAGES}")
        return args.language
    if args.language not in (None, ORACLE_LANGUAGE):
        raise Refused(f"--stage {args.stage} runs on the reference language "
                      f"{ORACLE_LANGUAGE} only")
    return ORACLE_LANGUAGE


def stage_runs(runs, stage, language, version_id):
    return [r for r in runs if r["purpose"] == PURPOSES[stage]
            and r["language"] == language and r["version"] == version_id]


def script_command(args, stage, language, resume=None):
    parts = ["python", "scripts/qpg95_canary_campaign.py", "execute",
             "--db", args.db, "--port", str(args.port), "--stage", stage]
    if stage == "certify":
        parts += ["--language", language]
    if args.run_dir:
        parts += ["--run-dir", f'"{args.run_dir}"']
    parts += ["--owner-authorized-campaign", f'"{AUTHORIZATION_PHRASE}"']
    if resume:
        parts += ["--resume", str(resume)]
    return " ".join(parts)


def underlying_command(stage, language, version_id, operator, run_dir,
                       resume=None, alias=CAMPAIGN_ALIAS):
    """The exact management command the stage runs (never via manage.py)."""
    if stage == "certify":
        argv = ["certify_language", "--version", version_id, "--language",
                language, "--operator", operator, "--runner", "judge0",
                "--max-submissions", CAPS["certify"], "--deadline-seconds",
                DEADLINE_SECONDS, "--record", "--alias", alias]
    elif stage == "oracle":
        argv = ["oracle_execute", "--version", version_id, "--runner",
                "judge0", "--execute", "--operator", operator,
                "--max-submissions", CAPS["oracle"], "--alias", alias]
    else:
        argv = ["quality_gate", "--version", version_id, "--spec",
                mutant_copy_path(run_dir), "--operator", operator,
                "--runner", "judge0", "--record", "--confirm",
                "--max-submissions", CAPS["gate"], "--alias", alias]
    if resume:
        argv += ["--resume", str(resume)]
    return [str(a) for a in argv]


def check_stage_admissible(args, stage, language, version, runs):
    """Every campaign rule, before any request. Returns the run being
    resumed (or None for a new run)."""
    mine = stage_runs(runs, stage, language, version.pk)
    unfinished = [r for r in mine if r["terminal"] == "UNFINISHED"]
    if args.resume:
        match = [r for r in unfinished if r["run_id"] == str(args.resume)]
        if not match:
            raise Refused(f"--resume {args.resume} is not an unfinished "
                          f"{PURPOSES[stage]} run of version {version.pk} "
                          f"{language} in this database")
    else:
        if unfinished:
            run = unfinished[-1]
            raise Refused(
                f"an unfinished {PURPOSES[stage]} run {run['run_id']} exists "
                f"({run['possibly_billed']} possibly billed of "
                f"{run['max_submissions']}); never start a new run in its "
                f"place. Resume it:\n  "
                + script_command(args, stage, language, run["run_id"]))
        if any(r["terminal"] == "COMPLETED" for r in mine):
            raise Refused(f"{stage} {language} is already COMPLETED in this "
                          f"campaign; nothing to do")
        if any(r["terminal"] == "ABANDONED" for r in mine):
            raise Refused(f"{stage} {language} has an ABANDONED run: a new "
                          f"run needs a NEW owner authorisation (budget) "
                          f"outside this {CAMPAIGN_CEILING}-submission "
                          f"campaign")
        done = {(r["purpose"], r["language"]) for r in runs
                if r["terminal"] == "COMPLETED" and r["version"] == version.pk}
        if stage == "oracle" and ("CERTIFY", ORACLE_LANGUAGE) not in done:
            raise Refused("the Oracle needs the python certification "
                          "COMPLETED first (--stage certify --language "
                          "python)")
        if stage == "gate" and ("ORACLE", ORACLE_LANGUAGE) not in done:
            raise Refused("the gate runs after the Oracle is COMPLETED "
                          "(--stage oracle)")
    current = exposure(runs)
    added = 0 if args.resume else CAPS[stage]
    if current["exposure"] + added > CAMPAIGN_CEILING:
        raise Refused(
            f"campaign ceiling: {current['possibly_billed']} possibly billed "
            f"+ {current['reserved_unfinished']} reserved by unfinished runs "
            f"+ {added} for this stage > {CAMPAIGN_CEILING}; nothing sent. "
            f"Stop and report to the lead.")
    return current


# ═══════════════════════════════════════════════════════════════════════
# Provenance journal (local file; no token, no key)
# ═══════════════════════════════════════════════════════════════════════

def journal_path(args):
    return run_dir_for(args) / "campaign_journal.jsonl"


def provenance():
    from groups import judge0_certification as j0
    if j0._http is None:
        return "LIVE Judge0 (requests)"
    return "INJECTED-HTTP (test/mock) - NOT Judge0 evidence"


def append_journal(args, entry):
    from django.utils import timezone
    path = journal_path(args)
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"at": timezone.now().isoformat(), **entry}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True, default=str) + "\n")


def read_journal(args):
    path = journal_path(args)
    if not path.exists():
        return []
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ═══════════════════════════════════════════════════════════════════════
# Subcommands (post-bootstrap; each re-verifies the target)
# ═══════════════════════════════════════════════════════════════════════

def cmd_plan(args, alias=CAMPAIGN_ALIAS):
    from django.core.management.base import CommandError

    from groups import certification
    from groups import judge0_certification as j0
    from groups import question_versions

    verify_campaign_target(args, alias=alias)
    question, version = find_canary(alias)
    who = people()
    author = who["author"].username
    spec, problem = question_versions.spec_for(version, alias)
    if spec is None:
        raise Refused(f"version {version.pk} is not canonical: {problem}")
    run_dir = run_dir_for(args)
    mutants_path = mutant_copy_path(run_dir)
    if not mutants_path.exists():
        raise Refused(f"the mutant copy {mutants_path} is missing; the run "
                      f"directory must be the one `prepare` used")
    mutants = _load(mutants_path)
    if mutants.get("question") != question.pk:
        raise Refused("the mutant copy names another question")

    out = {"question_id": question.pk, "version_id": version.pk,
           "certify": {}, "problems": []}
    for language in LANGUAGES:
        plan = j0.planned_submissions(version, language, spec, alias)
        text = _call("certify_language", "--version", version.pk,
                     "--language", language, "--operator", author,
                     "--runner", "judge0", "--plan-only", "--alias", alias)
        out["certify"][language] = {
            "planned": plan["submissions"], "cap": CAPS["certify"],
            "probes": plan["probes"], "problems": plan["problems"],
            "poll_requests": [plan["poll_requests_min"],
                              plan["poll_requests_max"]],
            "metadata_requests": plan["metadata_requests"],
            "plan_only_said_no_request": "PLAN ONLY" in text}
        if plan["problems"] or plan["submissions"] != PLANNED["certify"]:
            out["problems"].append(f"certify {language}: planned "
                                   f"{plan['submissions']} (expected "
                                   f"{PLANNED['certify']}) "
                                   f"{plan['problems']}")

    oracle_planned = len(spec.cases) * certification.ORACLE_REQUIRED_RUNS
    try:
        text = _call("oracle_execute", "--version", version.pk, "--runner",
                     "judge0", "--operator", author, "--max-submissions",
                     CAPS["oracle"], "--alias", alias)
        oracle_dry = "DRY RUN OK: " + _first_lines(text, 3)
    except CommandError as exc:
        oracle_dry = ("PENDING until python is CERTIFIED on Judge0 (refused "
                      "before any request): " + _first_lines(str(exc), 2))
    out["oracle"] = {"planned": oracle_planned, "cap": CAPS["oracle"],
                     "dry_run": oracle_dry}

    gate_worst = len(mutants["mutants"]) * (len(spec.cases) + 1)
    try:
        text = _call("quality_gate", "--version", version.pk, "--spec",
                     mutants_path, "--operator", author, "--structural-only",
                     "--alias", alias)
        gate_check = "STRUCTURAL OK (no runner, no request): " + \
            _first_lines(text, 2)
    except CommandError as exc:
        gate_check = "STRUCTURAL REFUSED: " + _first_lines(str(exc), 3)
        out["problems"].append("gate structural check refused")
    out["gate"] = {"planned_worst": gate_worst,
                   "expected": EXPECTED["gate"], "cap": CAPS["gate"],
                   "structural_check": gate_check,
                   "note": "a --runner judge0 gate preview BILLS mutant "
                           "runs; there is no Judge0 dry run of the gate"}

    if oracle_planned != PLANNED["oracle"]:
        out["problems"].append(f"oracle planned {oracle_planned}")
    if gate_worst != PLANNED["gate_worst"]:
        out["problems"].append(f"gate worst case {gate_worst}")
    planned_total = sum(v["planned"] for v in out["certify"].values()) + \
        oracle_planned + gate_worst
    caps_total = 5 * CAPS["certify"] + CAPS["oracle"] + CAPS["gate"]
    for language, entry in out["certify"].items():
        if entry["planned"] > entry["cap"]:
            out["problems"].append(f"certify {language} exceeds its cap")
    if oracle_planned > CAPS["oracle"] or gate_worst > CAPS["gate"] or \
            caps_total > CAMPAIGN_CEILING or planned_total > caps_total:
        out["problems"].append("a plan exceeds its cap")
    expected_total = 5 * EXPECTED["certify"] + EXPECTED["oracle"] + \
        EXPECTED["gate"]
    out["budget"] = {
        "expected_submissions": expected_total,
        "expected_cost": cost(expected_total),
        "worst_case_plan": planned_total,
        "worst_case_plan_cost": cost(planned_total),
        "cap_total": caps_total, "cap_cost": cost(caps_total),
        "ceiling": CAMPAIGN_CEILING,
        "price_per_submission": PRICE_PER_SUBMISSION,
        "metadata_gets": "3 per stage run (unbilled)",
        "poll_gets": "1..20 per submission (unbilled)"}
    out["exposure_now"] = exposure(ledger_runs(alias))
    out["live_commands"] = (
        [script_command(args, "certify", language) for language in LANGUAGES]
        + [script_command(args, "oracle", ORACLE_LANGUAGE),
           script_command(args, "gate", ORACLE_LANGUAGE)])
    out["underlying_commands"] = [
        " ".join(underlying_command("certify", lang, version.pk, author,
                                    run_dir, alias=alias))
        for lang in LANGUAGES] + [
        " ".join(underlying_command("oracle", ORACLE_LANGUAGE, version.pk,
                                    author, run_dir, alias=alias)),
        " ".join(underlying_command("gate", ORACLE_LANGUAGE, version.pk,
                                    author, run_dir, alias=alias))]
    out["stop_conditions"] = STOP_CONDITIONS
    out["result"] = ("PLAN OK - no request made, nothing written"
                     if not out["problems"] else
                     "PLAN PROBLEMS - do not execute")
    return out


STOP_CONDITIONS = [
    "any stage prints INCOMPLETE, SAFE STOP or WRITE FAILED: stop; resume "
    "ONLY with the printed --resume command; never start a new run",
    "a runtime/identity mismatch, 401/403/404/429 or 5xx: stop and report "
    "(nothing recorded)",
    "a certification verdict FAIL, an Oracle disagreement or a gate FAIL: "
    "stop and report (evidence is recorded locally, do not retry)",
    f"the campaign ceiling ({CAMPAIGN_CEILING}) would be exceeded: refused "
    f"by the script; stop and report",
    "anything asks for --accept-identity-change: stop (not authorised)",
]


def cmd_execute(args, alias=CAMPAIGN_ALIAS):
    """One LIVE stage. The caller has checked both authorisations and the
    network allow-list; this re-verifies the target and the campaign."""
    from django.core.management.base import CommandError

    check_live_authorisation(args)
    verify_campaign_target(args, alias=alias)
    stage = args.stage
    language = stage_language(args)
    question, version = find_canary(alias)
    who = people()
    operator = who["author"].username
    live_judge0_config()                       # QP-G96 A-1, before any request
    runs = ledger_runs(alias)
    before = check_stage_admissible(args, stage, language, version, runs)
    run_dir = run_dir_for(args)
    if stage == "gate":
        write_mutant_copy(run_dir, question.pk)          # verifies identity
    argv = underlying_command(stage, language, version.pk, operator, run_dir,
                              args.resume, alias=alias)
    origin = provenance()
    result = {"stage": stage, "language": language,
              "version_id": version.pk, "command": " ".join(argv),
              "cap": CAPS[stage], "provenance": origin,
              "exposure_before": before}
    try:
        text = _call(*argv)
        outcome, detail = "COMPLETED", _first_lines(text, 12)
    except CommandError as exc:
        message = str(exc)
        detail = _first_lines(message, 12)
        outcome = ("INCOMPLETE" if any(s in message for s in (
            "INCOMPLETE", "SAFE STOP", "WRITE FAILED")) else "REFUSED")
    after_runs = ledger_runs(alias)
    mine = stage_runs(after_runs, stage, language, version.pk)
    new_ids = {r["run_id"] for r in mine} - {r["run_id"] for r in runs}
    run = next((r for r in reversed(mine)
                if r["run_id"] in new_ids or
                r["run_id"] == str(args.resume or "")), None)
    if outcome == "REFUSED" and run is not None and \
            run["terminal"] == "UNFINISHED":
        # QP-G96 A-2: the command refused AFTER this stage's ledger run was
        # opened (e.g. "refusing to record ... the ledger keeps the
        # results"). Submissions may have been billed and the run holds its
        # reserve: never report "nothing written"; print the resume line.
        outcome = "INCOMPLETE"
    result.update({"outcome": outcome, "detail": detail,
                   "ledger_run": run, "exposure_after":
                   exposure(after_runs)})
    append_journal(args, {"stage": stage, "language": language,
                          "version_id": version.pk, "outcome": outcome,
                          "run_id": run["run_id"] if run else None,
                          "provenance": origin,
                          "resumed": bool(args.resume)})
    if outcome == "INCOMPLETE":
        if run is not None and run["terminal"] == "UNFINISHED":
            result["next"] = {
                "resume": script_command(args, stage, language,
                                         run["run_id"]),
                "if_safe_stop": (
                    "UNKNOWN submissions need YOUR decision first "
                    "(the script never decides): "
                    f"python scripts/qpg95_canary_campaign.py decide --db "
                    f"{args.db} --run {run['run_id']} --decision "
                    f"resubmit|abandon --reason \"...\" --confirm")
                if run["unknown"] else None}
        raise Incomplete(json.dumps(result, indent=2, default=str))
    if outcome == "REFUSED":
        raise Refused(json.dumps(result, indent=2, default=str))
    return result


def cmd_metadata(args, alias=CAMPAIGN_ALIAS):
    """
    QP-G96: the owner-authorised UNBILLED metadata check (GR-158), with the
    same guards as `execute`: `runtime_identity --check --json` = GET
    /about, /config_info and /languages/{id} x 5 (7 GETs, no submission),
    NEVER `--record`, so nothing is written to any database. The only file
    written is the observed-identity JSON in the run directory (no key, no
    token). NO-GO (any policy, maxima or D-02 problem) is a refusal.
    """
    from django.core.management.base import CommandError

    check_live_authorisation(args)
    verify_campaign_target(args, alias=alias)
    config = live_judge0_config()
    path = run_dir_for(args) / METADATA_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    out = StringIO()
    try:
        _call("runtime_identity", "--check", "--json", path, stdout=out)
        verdict, error = "GO", None
    except CommandError as exc:
        verdict, error = "NO-GO", _first_lines(exc, 4)
    from urllib.parse import urlparse
    result = {"verdict": verdict, "error": error,
              "host": urlparse(config.base_url).hostname,
              "output": [line.rstrip() for line in out.getvalue().splitlines()
                         if line.strip()],
              "json": str(path) if path.exists() else None,
              "provenance": provenance(),
              "requests": "at most 7 metadata GETs; 0 submissions (unbilled)",
              "recorded": "nothing (runtime_identity without --record)"}
    append_journal(args, {"metadata_check": verdict,
                          "provenance": result["provenance"]})
    if verdict != "GO":
        raise MetadataNoGo("metadata check NO-GO: "
                      + json.dumps(result, indent=2, default=str))
    return result


def cmd_status(args, alias=CAMPAIGN_ALIAS):
    from groups import certification
    from groups import judge0_ledger as jl
    from groups.models import LanguageCertification

    verify_campaign_target(args, alias=alias)
    question, version = find_canary(alias, required=False)
    runs = ledger_runs(alias)
    journal = read_journal(args)
    origin = {}
    for entry in journal:
        if entry.get("run_id"):
            origin[entry["run_id"]] = entry.get("provenance")
    for run in runs:
        run["provenance"] = origin.get(run["run_id"],
                                       "UNATTRIBUTED (not run by this "
                                       "script)")
    cert_runs = {}
    for event in jl.Judge0LedgerEvent.objects.using(alias).filter(
            kind=jl.Judge0LedgerEvent.COMPLETED).only("run_id", "detail"):
        pk = (event.detail or {}).get("certification")
        if pk:
            cert_runs[pk] = str(jl.Judge0LedgerRun.objects.using(alias)
                                .get(pk=event.run_id).run_id)
    languages = {}
    for language in LANGUAGES:
        rows = [] if version is None else list(
            LanguageCertification.objects.using(alias)
            .filter(version=version, language=language)
            .select_related("runtime_identity").order_by("pk"))
        entries = []
        for row in rows:
            runtime = row.runtime_identity
            if runtime is None:
                label = "NO RUNTIME"
            elif runtime.provider == certification.STANDIN_PROVIDER:
                label = "LOCAL STAND-IN - NOT ELIGIBLE"
            else:
                run_id = cert_runs.get(row.pk)
                label = origin.get(run_id, "UNATTRIBUTED") if run_id else \
                    "UNATTRIBUTED"
            entries.append({"certification": row.pk,
                            "verdict": row.verdict,
                            "provider": getattr(runtime, "provider", None),
                            "provider_host": getattr(runtime,
                                                     "provider_host", None),
                            "provenance": label,
                            "ledger_run": cert_runs.get(row.pk)})
        languages[language] = entries or [{"verdict": "NOT CERTIFIED"}]
    return {"question_id": getattr(question, "pk", None),
            "version_id": getattr(version, "pk", None),
            "ledger_runs": runs, "exposure": exposure(runs),
            "certifications": languages, "journal_entries": len(journal),
            "scope": "LOCAL NON-PRODUCTION database: not production "
                     "certification; no production question becomes "
                     "eligible"}


def cmd_decide(args, alias=CAMPAIGN_ALIAS):
    """The owner's explicit decision about ONE run (never automatic)."""
    verify_campaign_target(args, alias=alias)
    if not args.confirm:
        raise Refused("`decide` needs --confirm (an attributed, permanent "
                      "ledger event)")
    if not (args.reason or "").strip():
        raise Refused("`decide` needs --reason")
    operator = args.operator or PEOPLE["author"]
    people()
    if args.decision == "abandon":
        argv = ["judge0_ledger", "abandon", "--run", args.run, "--operator",
                operator, "--reason", args.reason, "--confirm", "--alias",
                alias]
    else:
        argv = ["judge0_ledger", "reconcile", "--run", args.run,
                "--decision", args.decision, "--operator", operator,
                "--reason", args.reason, "--confirm", "--alias", alias]
    text = _call(*argv)
    append_journal(args, {"decision": args.decision, "run_id": args.run,
                          "operator": operator})
    return {"decision": args.decision, "run_id": args.run,
            "output": _first_lines(text, 8),
            "exposure": exposure(ledger_runs(alias))}


def run(args, alias=CAMPAIGN_ALIAS):
    """Every post-bootstrap subcommand. `prepare`'s database creation and
    migration happen in `main` before this."""
    if args.command == "prepare":
        return seed(args, alias)
    if args.command == "plan":
        return cmd_plan(args, alias)
    if args.command == "execute":
        return cmd_execute(args, alias)
    if args.command == "metadata":
        return cmd_metadata(args, alias)
    if args.command == "status":
        return cmd_status(args, alias)
    if args.command == "decide":
        return cmd_decide(args, alias)
    raise Refused(f"unknown subcommand {args.command!r}")


# ═══════════════════════════════════════════════════════════════════════
# Entry point
# ═══════════════════════════════════════════════════════════════════════

def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--db", default=DEFAULT_DB)
        p.add_argument("--host", default="127.0.0.1")
        p.add_argument("--port", type=int, default=5432)
        p.add_argument("--user", default="postgres")
        p.add_argument("--run-dir", default=None,
                       help="Where the mutant copy and the provenance "
                            "journal live (default: "
                            "~/sparklm_canary_runs/<db>).")
        return p

    common(sub.add_parser("prepare", help="Fresh DB + canary (no network)."))
    common(sub.add_parser("plan", help="Plans and caps (no network)."))
    ex = common(sub.add_parser("execute", help="ONE live stage (owner)."))
    ex.add_argument("--stage", required=True,
                    choices=("certify", "oracle", "gate"))
    ex.add_argument("--language", choices=LANGUAGES, default=None)
    ex.add_argument("--resume", metavar="RUN_ID", default=None)
    ex.add_argument("--owner-authorized-campaign",
                    dest="owner_authorized_campaign", default=None)
    me = common(sub.add_parser(
        "metadata", help="Unbilled runtime_identity --check (owner)."))
    me.add_argument("--owner-authorized-metadata",
                    dest="owner_authorized_metadata", default=None)
    common(sub.add_parser("status", help="Ledger + certification state."))
    de = common(sub.add_parser("decide", help="Owner's ledger decision."))
    de.add_argument("--run", required=True, metavar="RUN_ID")
    de.add_argument("--decision", required=True,
                    choices=("resubmit", "abandon"))
    de.add_argument("--reason", required=True)
    de.add_argument("--operator", default=None)
    de.add_argument("--confirm", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args(argv)
    summary = {"schema": SUMMARY_SCHEMA, "command": args.command,
               "database": args.db, "host": args.host, "port": args.port,
               "scope": "NON-PRODUCTION canary; not production "
                        "certification"}
    live = args.command in LIVE_COMMANDS
    try:
        check_arguments(args)
        summary["blanked_environment"] = isolate_environment(args, live=live)
        with NetworkGuard() as guard:
            if args.command == "prepare":
                summary["server"] = create_fresh_database(args)[
                    "server_version"]
            setup_django(args)
            if args.command == "prepare":
                from django.core.management import call_command
                verify_campaign_target(args)
                call_command("migrate", interactive=False, verbosity=0,
                             stdout=StringIO())
            if live:
                config = live_judge0_config()          # QP-G96 A-1
                from urllib.parse import urlparse
                guard.allow_host(urlparse(config.base_url).hostname)
                summary["network_allowed"] = sorted(guard.hosts)
            summary["result"] = run(args)
        print(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
        return EXIT_OK
    except Refused as exc:
        summary["refused"] = str(exc)
        summary["result"] = refusal_result(exc)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return EXIT_REFUSED
    except Incomplete as exc:
        summary["incomplete"] = json.loads(str(exc))
        summary["result"] = ("INCOMPLETE - nothing recorded for this stage; "
                             "resume ONLY with the printed command")
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return EXIT_INCOMPLETE
    except Exception as exc:                               # noqa: BLE001
        summary["error"] = f"{type(exc).__name__}: {_first_lines(exc, 4)}"
        summary["traceback"] = traceback.format_exc().splitlines()[-8:]
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
