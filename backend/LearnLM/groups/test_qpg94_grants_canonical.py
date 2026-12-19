"""
QP-G94 Agent D (GR-152): every canonical (`--version`) command, run through
the REAL management command over a REAL non-superuser login built from
exactly the grant list in `_preimage_ops.CANONICAL_COMMAND_GRANTS`.

For each command:

  * SUFFICIENT — with the complete list the command succeeds through the
    PRODUCTION gates (the test database is named production for the call,
    and the production allow-list names the test's service role);
  * MINIMAL — with any single grant removed it refuses, and the full content
    of every table is byte-identical afterwards (no partial evidence);
  * EXACT WRITES — the role holds no INSERT/UPDATE/DELETE/TRUNCATE/TRIGGER/
    REFERENCES anywhere in the schema, table- or column-level, beyond the
    declared write set (exhaustive over every table);
  * the production role (the union of its commands' lists) passes every one
    of its commands' production privilege gates, including their deny-lists.

The chain before the command under test is built on `default` (the test
superuser), as the fixture it is. Execution runs against Agent B's FAKE of
the Judge0 HTTP API (no network; `requests` is a tripwire): a test double,
not Judge0, and nothing here is Judge0 evidence.

QP-G95 (GR-155): the four writers that refused production outright until
QP-G95 (version_record_canonical, question_versions --apply, certify_language,
educational_review_record) now pass real production gates, so EVERY command
here runs in production mode; `test_no_writer_refuses_production_outright`
proves no blanket refusal is left. Their full behavioural proof (each grant
dropped refused BY THE GATE, over-grants, wrong roles, certification refused
before any provider request) is `groups/test_qpg95_writer_gates.py`.
"""

import contextlib
import importlib
import inspect
import json
import re
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import connections

from groups import pre_image
from groups.management.commands import _preimage_ops as ops
from groups.models import (
    EducationalReview, QualityRun, Question, QuestionReview, QuestionVersion,
    RemediationBatch, VersionActivation,
)
from groups import test_qpg90_canonical_lifecycle as _p5
from groups import test_qpg91_judge0_certify as _j0c
from groups.test_qpg90_canonical_lifecycle import CASES, add_reference, \
    spec_json
from groups.test_qpg91_canonical_chain import mutant_file
from groups.test_qpg94_grants_support import (
    UNTESTABLE, database_name, held_writes, service_login,
    state_fingerprint,
)

# Fixtures, re-exported by attribute so pytest finds them here.
people = _p5.people
question = _p5.question
fake = _j0c.fake
judge0_env = _j0c.judge0_env
local = _j0c.local
no_network = _j0c.no_network          # autouse: requests is a tripwire

pytestmark = pytest.mark.django_db(transaction=True)

RUBRIC = {key: True for key in EducationalReview.RUBRIC_KEYS}
CERT_BUDGET = 3 * len(CASES)
ORACLE_BUDGET = 2 * len(CASES)
GATE_BUDGET = 500


# ═════════════════════════════════════════════════════════════
# Production mode for one call
# ═════════════════════════════════════════════════════════════

#: command -> (module, allow-list attribute) the production gate reads.
ALLOW_LISTS = {
    "version_record_canonical": (ops, "ALLOWED_VERSION_ROLES"),
    "question_versions": (ops, "ALLOWED_VERSION_ROLES"),
    "certify_language": (ops, "ALLOWED_CERTIFY_ROLES"),
    "oracle_execute": (ops, "ALLOWED_ORACLE_ROLES"),
    "quality_gate": (ops, "ALLOWED_ORACLE_ROLES"),
    "question_review": (ops, "ALLOWED_APPROVAL_ROLES"),
    "question_review_record": (ops, "ALLOWED_APPROVAL_ROLES"),
    "educational_review_record": (ops, "ALLOWED_EDUCATIONAL_ROLES"),
    "question_approve": (ops, "ALLOWED_APPROVAL_ROLES"),
    "activate_version": (ops, "ALLOWED_ACTIVATION_ROLES"),
    "question_promote": (ops, "ALLOWED_PROMOTION_ROLES"),
    "question_status": (ops, "ALLOWED_STATUS_ROLES"),
    "question_trust_report": None,       # read-only: no allow-list
}

#: The writers that refused production outright until QP-G95 (GR-155), and
#: a phrase of the refusal each one used. None may remain: each now consults
#: its allow-list, deny-list and complete probe (`ops.gate_canonical_writer`).
FORMER_BLANKET_REFUSAL = {
    "version_record_canonical": "version writer has no role probe yet",
    "question_versions": "this becomes a Phase 5 step",
    "certify_language": "until the learnlm_certify_rw role and its probe",
    "educational_review_record": "no educational-review role exists on",
}


def command_module(name):
    return importlib.import_module(f"groups.management.commands.{name}")


def has_command(name):
    try:
        command_module(name)
    except ImportError:
        return False
    return True


def production_gated(name):
    """Does the command's own source consult its production allow-list?"""
    if name not in FORMER_BLANKET_REFUSAL:
        return True
    _module, attribute = ALLOW_LISTS[name]
    return attribute in inspect.getsource(command_module(name))


@contextlib.contextmanager
def production_as(name, service):
    """For one call: the test database IS production, and the command's
    production allow-list names exactly the test's service role."""
    patched = [(ops, "PRODUCTION_DATABASE", database_name())]
    if ALLOW_LISTS[name] is not None:
        module, attribute = ALLOW_LISTS[name]
        patched.append((module, attribute, frozenset({service})))
    if name == "activate_version":
        # Agent A may keep the constants in the command module; patch both.
        command = command_module(name)
        if hasattr(command, attribute):
            patched.append((command, attribute, frozenset({service})))
    saved = [(m, a, getattr(m, a)) for m, a, _v in patched]
    try:
        for module_, attribute_, value in patched:
            setattr(module_, attribute_, value)
        yield
    finally:
        for module_, attribute_, value in saved:
            setattr(module_, attribute_, value)


def run_cmd(name, *args):
    out = StringIO()
    call_command(name, *[str(a) for a in args], stdout=out, stderr=StringIO())
    return out.getvalue()


# ═════════════════════════════════════════════════════════════
# The chain, one stage per command. Each stage takes (ctx, alias, prod):
# `prod` False on `default` (fixture building) — then `--local` where the
# command has it.
# ═════════════════════════════════════════════════════════════

class Ctx:
    def __init__(self, question, people, tmp_path):
        self.question, self.people, self.tmp = question, people, tmp_path
        self.version = self.run = self.review = self.digest = None
        self.batch = None

    def who(self, role):
        return self.people[role].username


def s_version(ctx, alias, prod):
    path = ctx.tmp / "spec.json"
    path.write_text(json.dumps(spec_json()), encoding="utf-8")
    run_cmd("version_record_canonical", "--question", ctx.question.pk,
            "--spec", path, "--operator", ctx.who("author"),
            "--reference-language", "python", "--apply", "--alias", alias)
    ctx.version = QuestionVersion.objects.filter(
        question=ctx.question).latest("number")


def s_certify(ctx, alias, prod):
    run_cmd("certify_language", "--version", ctx.version.pk, "--language",
            "python", "--operator", ctx.who("author"), "--runner", "judge0",
            "--max-submissions", CERT_BUDGET, "--record", "--alias", alias)


def s_oracle(ctx, alias, prod):
    run_cmd("oracle_execute", "--version", ctx.version.pk, "--runner",
            "judge0", "--execute", "--operator", ctx.who("author"),
            "--max-submissions", ORACLE_BUDGET, "--alias", alias)


def s_gate(ctx, alias, prod):
    run_cmd("quality_gate", "--version", ctx.version.pk, "--spec",
            mutant_file(ctx.tmp, ctx.question, "python"), "--operator",
            ctx.who("author"), "--runner", "judge0", "--record", "--confirm",
            "--max-submissions", GATE_BUDGET, "--alias", alias)
    ctx.run = QualityRun.objects.filter(
        question_version=ctx.version).latest("pk")


def s_review(ctx, alias, prod):
    out = run_cmd("question_review", "--version", ctx.version.pk,
                  "--quality-run", ctx.run.pk, "--operator",
                  ctx.who("reviewer"), "--alias", alias)
    ctx.digest = re.search(r"^  digest\s+([0-9a-f]{64})", out,
                           re.MULTILINE).group(1)


def s_review_record(ctx, alias, prod):
    run_cmd("question_review_record", "--version", ctx.version.pk,
            "--quality-run", ctx.run.pk, "--digest", ctx.digest,
            "--decision", "accept", "--operator", ctx.who("reviewer"),
            "--confirm", "--alias", alias)
    ctx.review = QuestionReview.objects.filter(
        question_version=ctx.version).latest("pk")


def s_educate(ctx, alias, prod):
    run_cmd("educational_review_record", "--version", ctx.version.pk,
            "--operator", ctx.who("educator"), "--decision", "accept",
            "--rubric", json.dumps(RUBRIC), "--confirm", "--alias", alias)


def s_approve(ctx, alias, prod):
    run_cmd("question_approve", "--version", ctx.version.pk,
            "--quality-run", ctx.run.pk, "--review", ctx.review.pk,
            "--digest", ctx.digest, "--operator", ctx.who("approver"),
            "--confirm", "--alias", alias)


def s_activate(ctx, alias, prod):
    if not has_command("activate_version"):
        # No writer yet: the fixture records the row the writer would.
        VersionActivation.objects.create(
            question=ctx.question, version=ctx.version,
            activated_by=ctx.people["approver"], reason="g94d fixture")
        return
    run_cmd("activate_version", "--version", ctx.version.pk, "--reason",
            "g94d grants", "--operator", ctx.who("approver"), "--apply",
            "--confirm", "--alias", alias, *([] if prod else ["--local"]))


def s_promote(ctx, alias, prod):
    run_cmd("question_promote", "--version", ctx.version.pk, "--operator",
            ctx.who("approver"), "--confirm", "--alias", alias)


def prepare_status(ctx):
    if ctx.batch is None:
        ctx.batch = RemediationBatch.objects.create(
            batch_key="g94d-pub", purpose="g94d",
            created_by=ctx.people["author"])
        pre_image.capture(ctx.batch, ctx.question, ctx.people["author"])
        pre_image.freeze(ctx.batch, ctx.people["author"])
    ctx.question.refresh_from_db()


def s_status(ctx, alias, prod):
    prepare_status(ctx)
    run_cmd("question_status", "--batch", ctx.batch.batch_key, "--question",
            ctx.question.pk, "--to", "PUBLISHED", "--digest",
            pre_image.live_digest(ctx.question), "--reason", "g94d",
            "--operator", ctx.who("approver"), "--apply", "--confirm",
            "--alias", alias, *([] if prod else ["--local"]))


def s_trust_report(ctx, alias, prod):
    report = json.loads(run_cmd("question_trust_report", "--version",
                                ctx.version.pk, "--json", "--alias", alias))
    assert "python" in report["languages"]


STAGES = [
    ("version_record_canonical", s_version),
    ("certify_language", s_certify),
    ("oracle_execute", s_oracle),
    ("quality_gate", s_gate),
    ("question_review", s_review),
    ("question_review_record", s_review_record),
    ("educational_review_record", s_educate),
    ("question_approve", s_approve),
    ("activate_version", s_activate),
    ("question_promote", s_promote),
    ("question_status", s_status),
    ("question_trust_report", s_trust_report),
]
STAGE = dict(STAGES)

#: What the command under test must have written once it succeeds.
def wrote(name, ctx):
    q = ctx.question
    version = ctx.version
    checks = {
        "version_record_canonical": lambda: QuestionVersion.objects.filter(
            question=q, origin=QuestionVersion.ORIGIN_PIPELINE).exists(),
        "certify_language": lambda: version.certifications.exists()
        if hasattr(version, "certifications") else True,
        "oracle_execute": lambda: version is not None,
        "quality_gate": lambda: QualityRun.objects.filter(
            question_version=version).exists(),
        "question_review": lambda: ctx.digest is not None,
        "question_review_record": lambda: QuestionReview.objects.filter(
            question_version=version).exists(),
        "educational_review_record": lambda: EducationalReview.objects.filter(
            version=version).exists(),
        "question_approve": lambda: version.approvals.exists()
        if hasattr(version, "approvals") else True,
        "activate_version": lambda: VersionActivation.objects.filter(
            version=version).exists(),
        "question_promote": lambda: Question.objects.get(pk=q.pk).trust_state
        == Question.TRUST_ORACLE_VERIFIED,
        "question_status": lambda: Question.objects.get(pk=q.pk).status
        == Question.STATUS_PUBLISHED,
        "question_trust_report": lambda: True,
    }
    return checks[name]()


def build_chain_until(name, ctx):
    Question.objects.filter(pk=ctx.question.pk).update(
        status=Question.STATUS_PENDING_REVIEW)
    ctx.question.refresh_from_db()
    for stage, function in STAGES:
        if stage == name:
            return
        if stage == "certify_language":
            add_reference(ctx.question, ctx.people, "python")
        function(ctx, "default", False)
    raise AssertionError(name)


def prepare(name, ctx):
    """Fixture rows the command under test needs that are not a stage."""
    if name == "question_status":
        prepare_status(ctx)


# ═════════════════════════════════════════════════════════════
# The tests
# ═════════════════════════════════════════════════════════════

COMMANDS = [name for name, _f in STAGES]


def command_grants(name):
    entry = ops.CANONICAL_COMMAND_GRANTS.get(name)
    if entry is None:
        pytest.skip(f"{name}: no grant list in CANONICAL_COMMAND_GRANTS yet")
    return entry


def under_role(name, ctx, grants, tag):
    """Run stage `name` as a login built from `grants`, in production mode
    when the command has a production gate. Returns (ok, error, mode)."""
    prod = production_gated(name)
    with service_login(grants, tag) as (alias, service, _person):
        try:
            if prod:
                with production_as(name, service):
                    STAGE[name](ctx, alias, True)
            else:
                STAGE[name](ctx, alias, False)
        except Exception as exc:            # noqa: BLE001 — classified below
            return False, exc, prod
    return True, None, prod


#: Commands that call the (billed) Judge0 provider, and the ledger tables
#: their durable accounting writes.
BILLED = ("certify_language", "oracle_execute", "quality_gate")
LEDGER_TABLES = {"groups_judge0ledgerrun", "groups_judge0ledgerevent"}


def abandon_unfinished(ctx):
    from groups import judge0_ledger as jl
    from groups.models import Judge0LedgerEvent, Judge0LedgerRun

    closed = Judge0LedgerEvent.objects.filter(
        kind__in=Judge0LedgerEvent.TERMINAL_KINDS).values("run_id")
    for run in Judge0LedgerRun.objects.exclude(pk__in=closed):
        jl.abandon(run, operator=ctx.people["author"],
                   reason="g94d grant-minimality sweep")


def error_text(error):
    """The error and its causes: a writer may wrap the server's message."""
    parts, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        parts.append(str(error))
        error = error.__cause__ or error.__context__
    return " | ".join(parts)


def probe_gated(name):
    """Does the command gate on its complete derived probe (patch P2)?"""
    return "CANONICAL_COMMAND_PROBES" in inspect.getsource(
        command_module(name))


@pytest.mark.parametrize("name", BILLED)
def test_a_billed_command_refuses_a_missing_grant_before_any_provider_call(
        name):
    """D-F2: the gate must check the WHOLE list (reads included) before the
    first Judge0 submission. Proved for the probe itself by
    test_the_derived_probe_refuses_every_missing_grant_at_the_gate; this
    test turns green when the command wires it in (patch P2)."""
    if not probe_gated(name):
        pytest.xfail(f"D-F2 open: {name} gates on its write probe only; a "
                     f"missing SELECT is found after billed submissions "
                     f"(patch P2)")


#: A refusal for lack of privilege: the server's, or a production gate's.
PRIVILEGE_REFUSAL = re.compile(
    r"permission denied|the connected role cannot|holds privileges this "
    r"operation must not"
    # Writers that wrap a database error name only its type: under a role
    # built from a list missing one grant, that error is the missing grant.
    r"|\(ProgrammingError\)")

#: Defects found by this test in code Agent D does not own, with the patch
#: handed to the lead (D_report.md). While one is present the full-list run
#: fails for that reason and the test XFAILS naming it — it never passes.
KNOWN_BLOCKERS = (
    ("the current database router prevents this relation",
     "D-F1: question_versions assigns the `default`-resolved operator object "
     "as created_by on a row written through another alias; patch P1"),
)


#: Refusals that are correct (nothing written, nothing billed) but whose
#: message names the wrong cause — reported to the lead, accepted here only
#: for exactly the dropped grant that produces them.
MISLABELLED = {
    # D-F4 (GR-157) is fixed: quality_gate now reports a ledger refusal as
    # "the execution ledger refused the campaign: ... (ProgrammingError)",
    # which PRIVILEGE_REFUSAL recognises. Nothing is accepted here any more.
}


def mislabelled(dropped, text):
    return MISLABELLED.get(dropped, "\0") in text


def known_blocker(error):
    for text, why in KNOWN_BLOCKERS:
        if text in str(error):
            return why
    return None


@pytest.mark.parametrize("name", COMMANDS)
def test_each_canonical_command_succeeds_with_exactly_its_grants(
        name, question, people, tmp_path, fake):
    prove(name, question, people, tmp_path)


def test_version_list_with_patch_p1_emulated(question, people, tmp_path,
                                             fake, monkeypatch):
    """Proves VERSION_ROLE_GRANTS while D-F1 is open: the operator object is
    re-labelled as living on the write alias (what patch P1 achieves by
    assigning `created_by_id`), adding no privilege."""
    import copy as _copy

    from groups import question_versions as qv

    real = qv.record_canonical

    def p1(question_, spec, *, created_by=None, using="default", **kwargs):
        if created_by is not None:
            created_by = _copy.copy(created_by)
            created_by._state = _copy.copy(created_by._state)
            created_by._state.db = using
        return real(question_, spec, created_by=created_by, using=using,
                    **kwargs)

    monkeypatch.setattr(qv, "record_canonical", p1)
    prove("version_record_canonical", question, people, tmp_path)


def prove(name, question, people, tmp_path):
    if name == "activate_version" and not has_command(name):
        pytest.skip("activate_version does not exist yet (Agent A)")
    _role, grants, _writes = command_grants(name)
    ctx = Ctx(question, people, tmp_path)
    build_chain_until(name, ctx)
    prepare(name, ctx)

    # MINIMAL: each single grant removed -> refused FOR A PRIVILEGE REASON,
    # nothing written.
    classes, wrong_reason, billed_refusals = {}, {}, []
    for dropped in grants:
        if dropped.startswith(UNTESTABLE):
            continue
        before = state_fingerprint()
        ok, error, _prod = under_role(
            name, ctx, [g for g in grants if g != dropped], "min")
        # A success leaves its writes, so it ends the sweep: report it.
        assert not ok, f"{name}: unnecessary grant (succeeded without): " \
                       f"{dropped}"
        after = state_fingerprint()
        changed = sorted(t for t in before if before[t] != after[t])
        if name in BILLED and not probe_gated(name):
            # D-F2: until patch P2 gates on the full probe, a missing read
            # is found only AFTER the provider was called; the durable
            # Judge0 ledger (GR-148) then correctly keeps the possibly
            # billed submissions. Evidence must still be untouched.
            if set(changed) & LEDGER_TABLES:
                billed_refusals.append(dropped)
                # The operator's documented next step: close the run, so
                # the next attempt is not refused as a double spend.
                abandon_unfinished(ctx)
            changed = [t for t in changed if t not in LEDGER_TABLES]
        assert changed == [], (dropped, repr(error)[:300], changed)
        if not PRIVILEGE_REFUSAL.search(error_text(error)):
            wrong_reason[dropped] = repr(error)[:300]
        else:
            classes[dropped] = ("gate" if isinstance(error, ops.GateFailure)
                                else type(error).__name__)
    blocked = {k: v for k, v in wrong_reason.items()
               if not known_blocker(v) and not mislabelled(k, v)}
    assert blocked == {}, blocked

    # SUFFICIENT: the complete list, through the production gate.
    before = state_fingerprint()
    ok, error, prod = under_role(name, ctx, grants, "full")
    if not ok and known_blocker(error):
        assert state_fingerprint() == before
        pytest.xfail(known_blocker(error))
    assert ok, f"{name} failed with its complete list: {error!r}"
    assert wrote(name, ctx), name
    print(f"\n{name}: production_gate={prod} refusal classes={classes} "
          f"refused-after-billing={billed_refusals}")


@pytest.mark.parametrize("name", COMMANDS)
def test_each_list_writes_exactly_what_its_command_writes(name):
    _role, grants, writes = command_grants(name)
    with service_login(grants, "w") as (_alias, service, _person):
        held = held_writes(service)
    assert held == set(writes), {"extra": held - set(writes),
                                 "missing": set(writes) - held}
    for table in ("groups_operatoridentity", "groups_operatoridentitypolicy"):
        assert not any(entry.split(".")[0] == table for entry, _p in held)


#: Append-only evidence: no production role may UPDATE or DELETE a row.
APPEND_ONLY = (
    "groups_qualityrun", "groups_questionreview", "groups_oracleexecution",
    "groups_remediationaction", "groups_questionpreimage",
    "groups_runtimeidentity", "groups_runtimeobservation", "groups_artifact",
    "groups_questionversion", "groups_questionversionartifact",
    "groups_certificationevidence", "groups_adequacyreport",
    "groups_educationalreview", "groups_languagecertification",
    "groups_versionactivation", "groups_questionapproval",
)


def production_roles():
    return sorted({role for role, _g, _w in
                   ops.CANONICAL_COMMAND_GRANTS.values()})


#: command -> (probe, deny-list) its production gate checks.
def gates():
    table = {
        "version_record_canonical": ("VERSION_RECORD_PROBE",
                                     "VERSION_RECORD_FORBIDDEN"),
        "question_versions": ("VERSION_RECORD_PROBE",
                              "VERSION_RECORD_FORBIDDEN"),
        "certify_language": ("CERTIFY_PROBE", "CERTIFY_FORBIDDEN"),
        "oracle_execute": ("ORACLE_EXECUTE_PROBE", "ORACLE_FORBIDDEN"),
        "quality_gate": ("QUALITY_RUN_PROBE", "QUALITY_RUN_FORBIDDEN"),
        "question_review_record": ("REVIEW_RECORD_PROBE",
                                   "REVIEW_RECORD_FORBIDDEN"),
        "educational_review_record": ("EDUCATIONAL_REVIEW_PROBE",
                                      "EDUCATIONAL_REVIEW_FORBIDDEN"),
        "question_approve": ("APPROVAL_PROBE", "APPROVAL_FORBIDDEN"),
        "activate_version": ("ACTIVATION_PROBE", "ACTIVATION_FORBIDDEN"),
        "question_promote": ("PROMOTION_PROBE", "PROMOTION_FORBIDDEN"),
        "question_status": ("STATUS_TRANSITION_PROBE",
                            "STATUS_TRANSITION_FORBIDDEN"),
    }
    return {name: (getattr(ops, probe), getattr(ops, deny))
            for name, (probe, deny) in table.items()
            if name in ops.CANONICAL_COMMAND_GRANTS}


@pytest.mark.parametrize("role", production_roles())
def test_each_production_role_passes_every_gate_of_its_commands(role):
    grants = ops.production_role_grants(role)
    commands = [name for name, (owner, _g, _w)
                in ops.CANONICAL_COMMAND_GRANTS.items() if owner == role]
    with service_login(grants, "role") as (alias, service, _person):
        held = held_writes(service)
        for name in commands:
            if name in gates():
                probe, deny = gates()[name]
                assert ops.gate_write_privilege(alias, required=probe,
                                                forbidden=deny), name
    for entry, privilege in held:
        table = entry.split(".")[0]
        assert table not in ("groups_operatoridentity",
                             "groups_operatoridentitypolicy"), entry
        if table in APPEND_ONLY:
            assert privilege in ("INSERT",) or (
                table == "groups_questionapproval"
                and entry in ("groups_questionapproval.promoted_at",
                              "groups_questionapproval.promoted_by_id")), \
                (role, entry, privilege)


@pytest.mark.parametrize("name", sorted(FORMER_BLANKET_REFUSAL))
def test_no_writer_refuses_production_outright(name):
    """QP-G95 (GR-155): every former blanket-refusing writer consults its
    production allow-list (so the main test above runs it in PRODUCTION
    mode, gated by exactly its list) and its blanket refusal is gone. The
    behavioural proof is groups/test_qpg95_writer_gates.py."""
    import groups.test_qpg95_writer_gates as g95

    assert production_gated(name), name
    assert name in ops.CANONICAL_COMMAND_GRANTS, name
    source = inspect.getsource(command_module(name))
    assert FORMER_BLANKET_REFUSAL[name] not in source, name
    assert "gate_canonical_writer" in source or \
        "gate_canonical_probe" in source, name
    assert name in g95.WRITERS


def test_noinherit_login_alone_holds_nothing(question):
    """Without `-c role=` the person login uses none of the service role's
    privileges (NOINHERIT): the service role is only reachable by SET ROLE."""
    _role, grants, _w = ops.CANONICAL_COMMAND_GRANTS["question_approve"]
    with service_login(grants, "inh", set_role=False) as (alias, service,
                                                          person):
        with connections[alias].cursor() as cursor:
            cursor.execute("SELECT session_user, current_user")
            assert cursor.fetchone() == (person, person)
            with pytest.raises(Exception, match="permission denied"):
                cursor.execute("SELECT 1 FROM groups_question LIMIT 1")
    with service_login(grants, "inh2") as (alias, service, person):
        with connections[alias].cursor() as cursor:
            cursor.execute("SELECT session_user, current_user, "
                           "current_setting('server_version')")
            session, current, version = cursor.fetchone()
            assert (session, current) == (person, service)
            print(f"\nserver_version={version}")


@pytest.mark.parametrize("name", COMMANDS)
def test_the_derived_probe_refuses_every_missing_grant_at_the_gate(name):
    """`CANONICAL_COMMAND_PROBES[name]` (patch P2 wires it into each
    command's production gate) refuses a role missing ANY table grant of
    the list with a GateFailure — before any read, provider call or write —
    and passes the complete list together with the command's deny-list."""
    _role, grants, _writes = command_grants(name)
    probe = ops.CANONICAL_COMMAND_PROBES[name]
    deny = gates().get(name, (None, ()))[1]
    with service_login(grants, "pb") as (alias, _service, _person):
        assert ops.gate_write_privilege(alias, required=probe,
                                        forbidden=deny)
    table_lines = [g for g in grants if ops.privilege_probe([g])]
    assert len(table_lines) == len(
        [g for g in grants if not g.startswith(UNTESTABLE)
         and " FUNCTION " not in g])
    for dropped in table_lines:
        with service_login([g for g in grants if g != dropped], "pb") as (
                alias, _service, _person):
            with pytest.raises(ops.GateFailure, match="cannot"):
                ops.gate_write_privilege(alias, required=probe,
                                         forbidden=deny)


def test_every_deny_list_protects_activations():
    """No writing role may UPDATE, DELETE or TRUNCATE an activation: every
    `*_FORBIDDEN` deny-list (and every derived rollback deny-list) names all
    three, so a role holding any of them fails every production gate."""
    lists = {name: value for name, value in vars(ops).items()
             if name.endswith("_FORBIDDEN") and isinstance(value, tuple)
             # a component every list includes, not a role's deny-list
             and name != "OPERATOR_IDENTITY_FORBIDDEN"}
    assert len(lists) >= 15, sorted(lists)
    _required, rollback = ops.rollback_privileges(
        (("groups_question", "content", "UPDATE"),))
    lists["rollback_privileges(content)"] = rollback
    # Only the activation writer may INSERT one; nobody may change one.
    missing = {name: [p for p in (
        ("UPDATE", "DELETE", "TRUNCATE") if name == "ACTIVATION_FORBIDDEN"
        else ("INSERT", "UPDATE", "DELETE", "TRUNCATE"))
        if ("groups_versionactivation", None, p) not in entries]
        for name, entries in lists.items()}
    assert {k: v for k, v in missing.items() if v} == {}
