"""
QP-G92 local reseed rehearsal (Agent D) — SYNTHETIC content, LOCAL ONLY.

Drives the canonical question lifecycle end to end through the REAL
management commands (`call_command`), on a FRESH local database, for
deterministic synthetic questions only:

  migrate -> synthetic question (DRAFT) -> batch capture/freeze ->
  PENDING_REVIEW -> canonical version -> references in all five languages ->
  local stand-in certification per language -> Oracle -> quality gate ->
  technical review -> educational review -> approval -> promotion attempt ->
  publication attempt -> trust report

and prints ONE machine-readable JSON summary (states per language; every
stand-in result is labelled `LOCAL STAND-IN — ASSURANCE UNKNOWN — NOT
ELIGIBLE`). Nothing here is Judge0 certification, and nothing here is
eligible for adaptive serving.

── Where it may run (refused otherwise, before any write) ─────────────────

  * database name matches `^(test_)?learnlm_g92_reseed[a-z0-9_]{0,40}$`;
  * host is loopback (127.0.0.1 / ::1 / localhost), checked again AFTER
    Django resolves its settings, with the test suite's own `_is_local`;
  * the database did not exist (or `--fresh` and it carries this script's
    marker comment, so `--fresh` can only ever recreate a database this
    script created);
  * Django's only database alias is `default` (every production operator
    alias variable is blanked first) and `.env` is NEVER read: python-dotenv
    is replaced by a no-op before `LearnLM.settings` is imported, and the
    test plugin `sparklm_test_isolation` (the one `pytest.ini` loads first)
    is imported to apply the same redirects the suite uses (POSTGRES_* local,
    PREIMAGE_* blank, Judge0 key blank and its URL on the loopback discard
    port);
  * Python-level network connections to anything but loopback are refused
    by a socket guard for the whole run;
  * it never runs `manage.py`.

The local stand-in runner itself refuses any database whose name does not
start with `test_` (owner decision D3). On a `learnlm_g92_reseed*` database
the certification, Oracle and quality steps are therefore REFUSED by D3 and
reported as such; use a `test_learnlm_g92_reseed*` name to rehearse them.

Usage (from backend/LearnLM, with the project venv's python):

  python scripts/qpg92_local_reseed_rehearsal.py --dry-run
  python scripts/qpg92_local_reseed_rehearsal.py --db test_learnlm_g92_reseed
  python scripts/qpg92_local_reseed_rehearsal.py --db test_learnlm_g92_reseed --fresh

Exit codes: 0 summary printed (whatever the step outcomes), 2 refused by a
guard (nothing written), 3 unexpected error.
"""

import argparse
import ipaddress
import json
import os
import pathlib
import re
import socket
import sys
import tempfile
import traceback

HERE = pathlib.Path(__file__).resolve().parent
BACKEND = HERE.parent                      # backend/LearnLM

NAME_PATTERN = re.compile(r"^(test_)?learnlm_g92_reseed[a-z0-9_]{0,40}$")
DEFAULT_DB = "learnlm_g92_reseed"
MARKER = "sparklm-qpg92-local-reseed-rehearsal (synthetic, disposable)"
LOOPBACK_NAMES = frozenset({"127.0.0.1", "::1", "localhost"})
LANGUAGES = ("python", "javascript", "java", "c", "cpp")
SUMMARY_SCHEMA = "sparklm.qpg92.local_reseed_rehearsal.v1"

#: Every environment variable that would give Django a SECOND database
#: alias (each one points at production with some write privilege) or a
#: provider credential. Blanked (present but empty) so neither the shell nor
#: anything else can supply them. Names only are ever reported.
_BLANKED = (
    "REMEDIATE_USER", "PREIMAGE_USER", "HIDDENTEST_USER", "CONTRACT_USER",
    "BOILERPLATE_USER", "ORACLE_USER", "APPROVE_USER", "PROMOTE_USER",
    "STATUS_USER", "VERSION_USER", "CERTIFY_USER", "EDUCATE_USER",
    "ACTIVATE_USER", "CANARY_USER", "CENSUS_USER", "GEMINI_API_KEY", "GROQ_API_KEY", "NIM_API_KEY",
    "SENTRY_DSN", "JUDGE0_API_KEY", "JUDGE0_API_HOST", "REDIS_URL",
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "EMAIL_HOST_PASSWORD",
)

#: Environment that says "this shell is configured for production".
_PRODUCTION_MARKERS = ("RENDER", "RENDER_SERVICE_ID", "RENDER_EXTERNAL_URL",
                       "DATABASE_URL")


#: Same value as `groups/conftest.py::AUTO_QUESTION_ID_FLOOR` (shipped code
#: may not import test support: `test_qpg90_db_privileges`). Synthetic ids
#: start here so they can never collide with a production id or the
#: content-quarantine list.
AUTO_QUESTION_ID_FLOOR = 1_000_000


class Refused(Exception):
    """A guard refused. Nothing has been written."""


def _is_local(host):
    """The test suite's locality predicate (`conftest.py::_is_local`),
    restated: shipped code may not import conftest. Empty = unix socket."""
    if not host:
        return True
    if host.lower() in ("127.0.0.1", "::1", "localhost",
                        "localhost.localdomain"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ═══════════════════════════════════════════════════════════════════════
# Synthetic content (deterministic; no LLM, no network)
# ═══════════════════════════════════════════════════════════════════════

CASES = [  # (nums, threshold, expected = count of entries > threshold)
    ([1, 5, 9], 4, 2), ([], 0, 0), ([7], 7, 0), ([3, 3, 3], 2, 3),
    ([-1, -5, 2], -2, 2), ([2147483647], 2147483646, 1),
    ([-2147483648, 0], -1, 1), ([10, 20, 30, 40], 25, 2),
    ([0, 0, 0], 0, 0), ([6, 1, 6, 1], 1, 2), ([100], -100, 1),
    ([4, 5, 6], 6, 0),
]


def spec_json(index):
    return {
        "spec_version": 1,
        "kind": {"kind": "function", "signature": {
            "name": "countAbove",
            "params": [{"name": "nums", "type": "list<int32>"},
                       {"name": "threshold", "type": "int32"}],
            "returns": "int32"}},
        "comparator": {"kind": "exact"}, "output_order": "ordered",
        "constraints": [],
        "limits": {"cpu_ms": 2000, "wall_ms": 5000, "memory_kb": 128000},
        "statement": {"narrative": f"[SYNTHETIC REHEARSAL {index}] Count "
                                   f"how many entries are strictly greater "
                                   f"than threshold."},
        "cases": [{"id": f"c{i:02d}", "input": {"args": [nums, threshold]},
                   "expected": expected, "categories": ["typical"]}
                  for i, (nums, threshold, expected) in enumerate(CASES, 1)],
    }


REFERENCES = {
    "python": ("class Solution:\n"
               "    def countAbove(self, nums, threshold):\n"
               "        return sum(1 for x in nums if x > threshold)\n"),
    "javascript": ("class Solution {\n"
                   "    countAbove(nums, threshold) {\n"
                   "        let c = 0;\n"
                   "        for (const x of nums) { if (x > threshold) c++; }\n"
                   "        return c;\n"
                   "    }\n"
                   "}\n"),
    "java": ("class Solution {\n"
             "    public int countAbove(int[] nums, int threshold) {\n"
             "        int c = 0;\n"
             "        for (int x : nums) if (x > threshold) c++;\n"
             "        return c;\n"
             "    }\n"
             "}\n"),
    "c": ("int countAbove(int* nums, int numsSize, int threshold) {\n"
          "    int c = 0;\n"
          "    for (int i = 0; i < numsSize; i++) if (nums[i] > threshold) c++;\n"
          "    return c;\n"
          "}\n"),
    "cpp": ("class Solution {\n"
            "public:\n"
            "    int countAbove(vector<int>& nums, int threshold) {\n"
            "        int c = 0;\n"
            "        for (int x : nums) if (x > threshold) c++;\n"
            "        return c;\n"
            "    }\n"
            "};\n"),
}

#: Python mutants for the quality campaign (the reference language).
MUTANTS = [
    ("t1-greater-or-equal", 1, "class Solution:\n"
     "    def countAbove(self, nums, threshold):\n"
     "        return sum(1 for x in nums if x >= threshold)\n"),
    ("t2-less-than", 2, "class Solution:\n"
     "    def countAbove(self, nums, threshold):\n"
     "        return sum(1 for x in nums if x < threshold)\n"),
]

RUBRIC_NOTE = "synthetic rehearsal content; rubric affirmed for the drill"


# ═══════════════════════════════════════════════════════════════════════
# Guards that run BEFORE Django is configured
# ═══════════════════════════════════════════════════════════════════════

def check_arguments(args):
    if not NAME_PATTERN.match(args.db):
        raise Refused(f"database name {args.db!r} does not match "
                      f"{NAME_PATTERN.pattern}: this script only touches its "
                      f"own disposable rehearsal databases")
    if args.host not in LOOPBACK_NAMES:
        raise Refused(f"host {args.host!r} is not loopback "
                      f"({sorted(LOOPBACK_NAMES)})")
    if not 1 <= args.port <= 65535:
        raise Refused(f"port {args.port} is out of range")
    if not 1 <= args.questions <= 5:
        raise Refused("--questions must be between 1 and 5")
    settings_module = os.environ.get("DJANGO_SETTINGS_MODULE")
    if settings_module not in (None, "", "LearnLM.settings"):
        raise Refused(f"DJANGO_SETTINGS_MODULE={settings_module!r}: only "
                      f"LearnLM.settings (with the local redirect) is allowed")
    present = [name for name in _PRODUCTION_MARKERS if os.environ.get(name)]
    if present:
        raise Refused(f"production environment markers are set: {present}")
    if (os.environ.get("DJANGO_DEBUG") or "").strip().lower() == "false":
        raise Refused("DJANGO_DEBUG=false: this shell is configured for a "
                      "production deployment")


def isolate_environment(args):
    """Same redirect as the test plugin, plus: no .env, no second alias."""
    blanked = sorted(name for name in _BLANKED if os.environ.get(name))
    for name in _BLANKED:
        os.environ[name] = ""
    os.environ["TEST_POSTGRES_DB"] = args.db
    os.environ["TEST_POSTGRES_HOST"] = args.host
    os.environ["TEST_POSTGRES_PORT"] = str(args.port)
    os.environ["TEST_POSTGRES_USER"] = args.user
    os.environ.setdefault("TEST_POSTGRES_PASSWORD", "yourpassword")
    os.environ["DJANGO_SETTINGS_MODULE"] = "LearnLM.settings"
    os.environ["DJANGO_DEBUG"] = "true"

    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    # `.env` is never read: settings.py calls load_dotenv() at import.
    import dotenv
    import dotenv.main

    def no_dotenv(*_args, **_kwargs):
        return False

    dotenv.load_dotenv = no_dotenv
    dotenv.main.load_dotenv = no_dotenv
    # The suite's own earliest redirect (POSTGRES_* local, PREIMAGE_* blank,
    # Judge0 key blank, Judge0 URL on 127.0.0.1:9).
    import importlib
    importlib.import_module("sparklm_test_isolation")
    return blanked


def guard_network():
    """Refuse every Python-level connection that is not loopback or a unix
    socket. (libpq connects outside Python; its host is pinned above.)"""
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def is_loopback(address):
        if not isinstance(address, tuple):
            return True                      # unix socket path
        host = address[0]
        if host in LOOPBACK_NAMES:
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def connect(self, address):
        if not is_loopback(address):
            raise ConnectionRefusedError(
                f"rehearsal network guard: {address!r} is not loopback")
        return real_connect(self, address)

    def connect_ex(self, address):
        if not is_loopback(address):
            raise ConnectionRefusedError(
                f"rehearsal network guard: {address!r} is not loopback")
        return real_connect_ex(self, address)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex


# ═══════════════════════════════════════════════════════════════════════
# The server and the database (psycopg, maintenance database `postgres`)
# ═══════════════════════════════════════════════════════════════════════

def _maintenance(args):
    import psycopg
    return psycopg.connect(host=args.host, port=args.port, user=args.user,
                           password=os.environ["TEST_POSTGRES_PASSWORD"],
                           dbname="postgres", autocommit=True,
                           connect_timeout=5)


def server_state(args):
    """Read-only: server version, whether the target exists, its marker."""
    with _maintenance(args) as conn:
        version = conn.execute("SELECT version()").fetchone()[0]
        row = conn.execute(
            "SELECT shobj_description(oid, 'pg_database') FROM pg_database "
            "WHERE datname = %s", [args.db]).fetchone()
    return {"server_version": version, "exists": row is not None,
            "marker": (row[0] if row else None)}


def create_fresh_database(args, state):
    if not NAME_PATTERN.match(args.db):           # belt and braces
        raise Refused(f"refusing to create {args.db!r}")
    import psycopg.sql as sql
    with _maintenance(args) as conn:
        if state["exists"]:
            if not args.fresh:
                raise Refused(f"database {args.db!r} already exists; a "
                              f"rehearsal needs a FRESH database (pass "
                              f"--fresh to recreate one this script made)")
            if state["marker"] != MARKER:
                raise Refused(f"database {args.db!r} exists but does not "
                              f"carry this script's marker; --fresh only "
                              f"recreates a database this script created")
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                sql.Identifier(args.db)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(
            sql.Identifier(args.db)))
        conn.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(
            sql.Identifier(args.db), sql.Literal(MARKER)))


# ═══════════════════════════════════════════════════════════════════════
# Django, verified
# ═══════════════════════════════════════════════════════════════════════

def setup_django(args):
    import django
    django.setup()
    from django.conf import settings

    aliases = sorted(settings.DATABASES)
    if aliases != ["default"]:
        raise Refused(f"Django resolved database aliases {aliases}; only "
                      f"'default' may exist in a rehearsal")
    default = settings.DATABASES["default"]
    if not _is_local(default.get("HOST")):
        raise Refused("the default database resolved to a non-local host")
    if default.get("NAME") != args.db or str(default.get("PORT")) != \
            str(args.port):
        raise Refused("the default database did not resolve to the "
                      "requested local rehearsal database")
    if not settings.DEBUG:
        raise Refused("settings.DEBUG is False: production settings")
    return settings


def assert_rehearsal_database(args):
    """Re-checked through Django's own connection immediately before every
    seeding write."""
    from django.db import connection

    if not _is_local(connection.settings_dict.get("HOST")):
        raise Refused("the live connection is not to a local host")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_database(), "
            "shobj_description(d.oid, 'pg_database') FROM pg_database d "
            "WHERE d.datname = current_database()")
        name, marker = cursor.fetchone()
    if name != args.db or not NAME_PATTERN.match(name or ""):
        raise Refused(f"connected to {name!r}, not the rehearsal database")
    if marker != MARKER:
        raise Refused(f"database {name!r} does not carry the rehearsal "
                      f"marker")


# ═══════════════════════════════════════════════════════════════════════
# The rehearsal
# ═══════════════════════════════════════════════════════════════════════

class Rehearsal:
    def __init__(self, args, workdir):
        self.args = args
        self.workdir = pathlib.Path(workdir)
        self.steps = []
        self.failed = set()

    # -- step bookkeeping -------------------------------------------------
    def step(self, name, fn, *, requires=(), expect="OK"):
        missing = [r for r in requires if r in self.failed]
        if missing:
            self.steps.append({"step": name, "status": "SKIPPED",
                               "detail": f"blocked by {missing}",
                               "expected": expect})
            self.failed.add(name)
            return None
        from django.core.management.base import CommandError
        try:
            result = fn()
        except Refused:
            raise
        except Pending as exc:
            entry = {"step": name, "status": "PENDING", "detail": str(exc)}
            self.failed.add(name)
        except CommandError as exc:
            entry = {"step": name, "status": "REFUSED",
                     "detail": _first_lines(str(exc))}
            self.failed.add(name)
        except Exception as exc:                          # noqa: BLE001
            entry = {"step": name, "status": "ERROR",
                     "detail": f"{type(exc).__name__}: "
                               f"{_first_lines(str(exc))}"}
            self.failed.add(name)
        else:
            entry = {"step": name, "status": "OK",
                     "detail": _first_lines(result or "")}
        entry["expected"] = expect
        entry["as_expected"] = entry["status"] == expect
        self.steps.append(entry)
        return entry

    def call(self, command, *argv, version_option=False):
        from io import StringIO

        from django.core.management import call_command
        if version_option and not supports_version(command):
            raise Pending(f"{command} has no --version option yet")
        out = StringIO()
        call_command(command, *[str(a) for a in argv], stdout=out,
                     stderr=out)
        return out.getvalue()

    # -- setup ------------------------------------------------------------
    def accounts(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        self.people = {}
        for role in ("author", "reviewer", "educator", "approver"):
            user, _ = User.objects.get_or_create(
                username=f"rehearsal-{role}",
                defaults={"email": f"rehearsal-{role}@sparklm.invalid",
                          "is_staff": True})
            self.people[role] = user
        return ", ".join(sorted(self.people))

    def raise_question_id_floor(self):
        from django.db import connection

        assert_rehearsal_database(self.args)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_get_serial_sequence('groups_question', "
                           "'id')")
            sequence = cursor.fetchone()[0]
            cursor.execute("SELECT setval(%s, %s, false)",
                           [sequence, AUTO_QUESTION_ID_FLOOR])
        return f"question ids start at {AUTO_QUESTION_ID_FLOOR}"

    def seed_synthetic_question(self, index):
        """The ONE direct Question write: a DRAFT, synthetic, on the
        verified rehearsal database. Everything after it is a command."""
        from groups.models import CodingPortal, Question, Topic

        assert_rehearsal_database(self.args)
        portal, _ = CodingPortal.objects.get_or_create(
            name="SYNTHETIC REHEARSAL PORTAL")
        topic, _ = Topic.objects.get_or_create(
            name="SyntheticRehearsalTopic",
            defaults={"structure_type": "flat", "portal": portal})
        question = Question.objects.create(
            title=f"[SYNTHETIC REHEARSAL {index}] Count above",
            content=(f"<p>[SYNTHETIC REHEARSAL {index}] Count how many "
                     f"entries are strictly greater than threshold.</p>"),
            topic=topic, base_difficulty=1200.0, boilerplate_code={},
            hidden_test_cases=[], hidden_wrapper_code={},
            status=Question.STATUS_DRAFT)
        return question

    # -- one question -----------------------------------------------------
    def run_question(self, index):
        from groups import pre_image
        from groups.models import (
            QualityRun, Question, QuestionReview, QuestionVersion,
            ReferenceSolution,
        )

        p = self.people
        tag = f"q{index}"
        state = {}

        def seed():
            state["question"] = self.seed_synthetic_question(index)
            return f"question {state['question'].pk} (DRAFT, synthetic)"

        self.step(f"{tag}.seed", seed)
        batch = f"rehearsal-{tag}"

        def capture():
            q = state["question"]
            self.call("preimage_capture", "--batch", batch, "--questions",
                      q.pk, "--purpose", "QP-G92 local reseed rehearsal",
                      "--operator", p["author"].username, "--local",
                      "--apply")
            return self.call("preimage_capture", "--batch", batch,
                             "--freeze", "--operator", p["author"].username,
                             "--local", "--apply")

        self.step(f"{tag}.batch", capture, requires=[f"{tag}.seed"])

        def to_status(target, who):
            q = state["question"]
            q.refresh_from_db()
            return self.call(
                "question_status", "--batch", batch, "--question", q.pk,
                "--to", target, "--digest", pre_image.live_digest(q),
                "--reason", "QP-G92 rehearsal", "--operator",
                p[who].username, "--local", "--apply")

        self.step(f"{tag}.pending_review",
                  lambda: to_status(Question.STATUS_PENDING_REVIEW,
                                    "author"),
                  requires=[f"{tag}.batch"])

        def version():
            path = self.workdir / f"{tag}-spec.json"
            path.write_text(json.dumps(spec_json(index)), encoding="utf-8")
            self.call("version_record_canonical", "--question",
                      state["question"].pk, "--spec", path, "--operator",
                      p["author"].username, "--reference-language", "python",
                      "--apply")
            state["version"] = (QuestionVersion.objects
                                .filter(question=state["question"])
                                .order_by("-number").first())
            return (f"version {state['version'].pk} "
                    f"({state['version'].origin})")

        self.step(f"{tag}.canonical_version", version,
                  requires=[f"{tag}.seed"])

        for language in LANGUAGES:
            def reference(language=language):
                source = self.workdir / f"{tag}-ref-{language}.txt"
                source.write_text(REFERENCES[language], encoding="utf-8")
                self.call("reference_create", "--question",
                          state["question"].pk, "--language", language,
                          "--source-file", source, "--origin",
                          ReferenceSolution.ORIGIN_HUMAN, "--operator",
                          p["author"].username, "--confirm")
                row = (ReferenceSolution.objects
                       .filter(question=state["question"], language=language)
                       .order_by("-pk").first())
                for action, extra in (("submit", []),
                                      ("approve", ["--confirm"]),
                                      ("activate", [])):
                    self.call("reference_review", action, row.pk,
                              "--operator", p["reviewer"].username, *extra)
                return f"reference {row.pk} ACTIVE"

            self.step(f"{tag}.reference.{language}", reference,
                      requires=[f"{tag}.canonical_version"])

        standin_expect = "OK" if self.args.db.startswith("test_") else \
            "REFUSED"
        for language in LANGUAGES:
            self.step(
                f"{tag}.certify.{language}",
                lambda language=language: self.call(
                    "certify_language", "--version", state["version"].pk,
                    "--language", language, "--operator",
                    p["author"].username, "--runner", "local", "--record"),
                requires=[f"{tag}.reference.{language}"],
                expect=standin_expect)

        self.step(f"{tag}.oracle", lambda: self.call(
            "oracle_execute", "--version", state["version"].pk, "--runner",
            "local", "--execute", "--operator", p["author"].username,
            version_option=True),
            requires=[f"{tag}.certify.python"], expect=standin_expect)

        def quality():
            path = self.workdir / f"{tag}-mutants.json"
            path.write_text(json.dumps({
                "question": state["question"].pk, "input_contract": {},
                "mutants": [{"identifier": ident, "tier": tier,
                             "description": ident, "source": source,
                             "language": "python"}
                            for ident, tier, source in MUTANTS]}),
                encoding="utf-8")
            self.call("quality_gate", "--version", state["version"].pk,
                            "--spec", path, "--operator",
                            p["author"].username, "--runner", "local",
                            "--record", "--confirm", version_option=True)
            state["run"] = (QualityRun.objects
                            .filter(question_version=state["version"])
                            .latest("pk"))
            return f"quality run {state['run'].pk} {state['run'].verdict}"

        self.step(f"{tag}.quality_gate", quality,
                  requires=[f"{tag}.oracle"], expect=standin_expect)

        def technical():
            out = self.call("question_review", "--version",
                            state["version"].pk, "--quality-run",
                            state["run"].pk, "--operator",
                            p["reviewer"].username, version_option=True)
            match = re.search(r"^  digest\s+([0-9a-f]{64})", out,
                              re.MULTILINE)
            if not match:
                raise RuntimeError("question_review printed no digest")
            state["digest"] = match.group(1)
            self.call("question_review_record", "--version",
                      state["version"].pk, "--quality-run", state["run"].pk,
                      "--digest", state["digest"], "--decision", "accept",
                      "--operator", p["reviewer"].username, "--confirm",
                      version_option=True)
            state["review"] = (QuestionReview.objects
                               .filter(question_version=state["version"])
                               .latest("pk"))
            return f"technical review {state['review'].pk} ACCEPT"

        self.step(f"{tag}.technical_review", technical,
                  requires=[f"{tag}.quality_gate"], expect=standin_expect)

        def educational():
            from groups.models import EducationalReview
            rubric = {key: True for key in EducationalReview.RUBRIC_KEYS}
            return self.call("educational_review_record", "--version",
                             state["version"].pk, "--operator",
                             p["educator"].username, "--decision", "accept",
                             "--rubric", json.dumps(rubric), "--notes",
                             RUBRIC_NOTE, "--confirm")

        self.step(f"{tag}.educational_review", educational,
                  requires=[f"{tag}.canonical_version"])

        self.step(f"{tag}.approval", lambda: self.call(
            "question_approve", "--version", state["version"].pk,
            "--quality-run", state["run"].pk, "--review", state["review"].pk,
            "--digest", state["digest"], "--operator",
            p["approver"].username, "--confirm", version_option=True),
            requires=[f"{tag}.technical_review",
                      f"{tag}.educational_review"],
            expect=standin_expect)

        # QP-G94 (GR-144): the canonical version becomes the question's
        # current content through the one activation writer. Needs no
        # execution evidence, so it is expected to succeed on either kind
        # of rehearsal database.
        self.step(f"{tag}.activation", lambda: self.call(
            "activate_version", "--version", state["version"].pk,
            "--reason", "QP-G94 rehearsal activation", "--operator",
            p["approver"].username, "--local", "--apply", "--confirm"),
            requires=[f"{tag}.canonical_version"])

        # D3 (QP-G91): stand-in evidence never writes trust.
        self.step(f"{tag}.promotion", lambda: self.call(
            "question_promote", "--version", state["version"].pk,
            "--operator", p["approver"].username, "--confirm",
            version_option=True),
            requires=[f"{tag}.approval"], expect="REFUSED")

        self.step(f"{tag}.publication",
                  lambda: to_status(Question.STATUS_PUBLISHED, "approver"),
                  requires=[f"{tag}.pending_review"], expect="REFUSED")

        return state

    def languages(self, state):
        """Per-language states from the trust report (and the stand-in
        label), never claimed eligible."""
        from groups import trust_derivation as td

        version = state.get("version")
        if version is None:
            return {language: {"status": "PENDING (no canonical version)"}
                    for language in LANGUAGES}
        try:
            report = json.loads(self.call("question_trust_report",
                                          "--version", version.pk, "--json",
                                          version_option=True))
        except Exception as exc:                           # noqa: BLE001
            return {language: {"status": f"UNAVAILABLE: {exc}"}
                    for language in LANGUAGES}
        out = {}
        for language in LANGUAGES:
            entry = report.get("languages", {}).get(language, {})
            labels = list(entry.get("labels", []))
            out[language] = {
                "labels": labels,
                "standin": entry.get("standin"),
                "runtime": "LOCAL STAND-IN" if td.STANDIN_LABEL in labels
                           else "none",
                "eligibility": "NOT ELIGIBLE",
                "eligible_claimed": "ELIGIBLE" in labels,
            }
        out["_version_labels"] = report.get("version_labels",
                                            report.get("labels", []))
        return out


class Pending(Exception):
    """A step whose command option has not landed yet."""


def supports_version(command):
    from django.core.management import load_command_class
    parser = load_command_class("groups", command).create_parser("", command)
    return any("--version" in action.option_strings
               and action.dest == "version_id" for action in parser._actions)


def _first_lines(text, limit=6):
    lines = [line for line in str(text).splitlines() if line.strip()]
    return "\n".join(lines[:limit])


# ═══════════════════════════════════════════════════════════════════════
# Entry point
# ═══════════════════════════════════════════════════════════════════════

PLAN = [
    "guards (name, loopback, no production markers, no .env, one alias)",
    "fresh database (CREATE + marker comment; --fresh recreates only a "
    "marked one)",
    "migrate (all apps, to the leaf)",
    "accounts: rehearsal-author / -reviewer / -educator / -approver (staff)",
    "question id floor (AUTO_QUESTION_ID_FLOOR, as groups/conftest.py)",
    "per synthetic question: seed DRAFT -> preimage_capture + freeze -> "
    "question_status PENDING_REVIEW -> version_record_canonical -> "
    "reference_create + reference_review x5 -> certify_language --runner "
    "local x5 -> oracle_execute --version -> quality_gate --version -> "
    "question_review + question_review_record --version -> "
    "educational_review_record -> question_approve --version -> "
    "activate_version (QP-G94) -> "
    "question_promote --version (expected REFUSED: stand-in, D3) -> "
    "question_status PUBLISHED (expected REFUSED) -> question_trust_report",
]


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--user", default="postgres")
    parser.add_argument("--questions", type=int, default=1)
    parser.add_argument("--fresh", action="store_true",
                        help="Recreate the database if THIS script made it.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Guards, settings and a read-only server check; "
                             "creates and writes nothing.")
    return parser.parse_args(argv)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args(argv)
    summary = {"schema": SUMMARY_SCHEMA, "database": args.db,
               "host": args.host, "port": args.port,
               "mode": "dry-run" if args.dry_run else "rehearsal",
               "content": "SYNTHETIC ONLY",
               "runtime_label": None, "judge0": "NOT USED"}
    try:
        check_arguments(args)
        summary["blanked_environment"] = isolate_environment(args)
        guard_network()
        state = server_state(args)
        summary["server_version"] = state["server_version"]
        summary["database_exists"] = state["exists"]
        settings = setup_django(args)
        from groups import trust_derivation as td
        summary["runtime_label"] = td.STANDIN_LABEL
        summary["django_aliases"] = sorted(settings.DATABASES)
        summary["d3_standin_allowed"] = args.db.startswith("test_")
        summary["version_options"] = {
            name: supports_version(name) for name in (
                "oracle_execute", "quality_gate", "question_review",
                "question_review_record", "question_approve",
                "question_promote", "question_trust_report")}
        if args.dry_run:
            if state["exists"] and not args.fresh:
                summary["would_refuse"] = (
                    "database exists; a rehearsal needs --fresh (and the "
                    "marker) or a new name")
            elif state["exists"] and state["marker"] != MARKER:
                summary["would_refuse"] = "database exists without marker"
            summary["plan"] = PLAN
            summary["result"] = "DRY RUN — nothing created or written"
            print(json.dumps(summary, indent=2, ensure_ascii=False))
            return 0

        create_fresh_database(args, state)
        from django.core.management import call_command
        from io import StringIO
        assert_rehearsal_database(args)
        call_command("migrate", interactive=False, verbosity=0,
                     stdout=StringIO())
        from django.db.migrations.recorder import MigrationRecorder
        from django.db import connection
        applied = [name for app, name in
                   MigrationRecorder(connection).applied_migrations()
                   if app == "groups"]
        summary["groups_leaf_applied"] = sorted(applied)[-1]

        with tempfile.TemporaryDirectory(prefix="sparklm_g92_rehearsal_") \
                as workdir:
            rehearsal = Rehearsal(args, workdir)
            rehearsal.step("accounts", rehearsal.accounts)
            rehearsal.step("question_id_floor",
                           rehearsal.raise_question_id_floor)
            questions = []
            for index in range(1, args.questions + 1):
                qstate = rehearsal.run_question(index)
                questions.append({
                    "index": index,
                    "question_id": getattr(qstate.get("question"), "pk",
                                           None),
                    "version_id": getattr(qstate.get("version"), "pk", None),
                    "languages": rehearsal.languages(qstate)})
        summary["steps"] = rehearsal.steps
        summary["questions"] = questions
        summary["unexpected"] = [s["step"] for s in rehearsal.steps
                                 if not s.get("as_expected", True)]
        summary["result"] = ("AS EXPECTED" if not summary["unexpected"]
                             else "UNEXPECTED OUTCOMES — see `unexpected`")
        summary["eligibility"] = ("NOT ELIGIBLE — every execution is the "
                                  "local stand-in")
        print(json.dumps(summary, indent=2, ensure_ascii=False,
                         default=str))
        return 0
    except Refused as exc:
        summary["refused"] = str(exc)
        summary["result"] = ("REFUSED by a guard — nothing written past "
                             "this point")
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 2
    except Exception as exc:                               # noqa: BLE001
        summary["error"] = f"{type(exc).__name__}: {exc}"
        summary["traceback"] = traceback.format_exc().splitlines()[-8:]
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
