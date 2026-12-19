"""
QP-G95 Agent A (GR-159): least-privilege access to Judge0 ledger tokens.

`groups_judge0ledgerevent.token` is the provider submission token, kept so a
paid-for result can be re-polled on resume. Only the roles that drive and
RESUME billed runs (`learnlm_certify_rw`, `learnlm_oracle_rw`) may read it:

  * POSITIVE: a login built from the certification list resumes an
    interrupted run by re-polling its token (production gates, real
    command, fake provider);
  * NEGATIVE: a login built from the ledger-operator list
    (`LEDGER_OPERATOR_GRANTS`: every event column EXCEPT `token`) cannot
    select the token, yet `judge0_ledger show`, `reconcile` and `abandon`
    work through the production gate; the certification list WITHOUT the
    token column is refused by the gate before any provider request;
  * every production role: only the two token roles hold any ledger
    privilege, neither holds UPDATE/DELETE/TRUNCATE (G-08); the census role
    as production's default privileges make it reads the token until the
    documented REVOKE runs, and nothing after it;
  * the token-free view classifies every execution exactly as the token
    view does, cannot drive a run, and refuses a run without markers.

No token value is ever printed or asserted on by value here. The provider
is Agent B's FAKE (`requests` is a tripwire): nothing here is Judge0
evidence.
"""

import contextlib
from io import StringIO

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections

from groups import judge0_ledger as jl
from groups.management.commands import _preimage_ops as ops
from groups import test_qpg94_judge0_ledger as _l
from groups.test_qpg94_grants_support import (
    database_name, service_login, state_fingerprint,
)

people = _l.people
question = _l.question
judge0_env = _l.judge0_env
local = _l.local
fake = _l.fake
no_network = _l.no_network
ready = _l.ready
default_limits = _l.default_limits

Event = jl.Judge0LedgerEvent
AT, PLANNED = _l.AT, _l.PLANNED
EVENT_TABLE, TOKEN = ops.LEDGER_TOKEN_COLUMN

pytestmark = pytest.mark.django_db(transaction=True)


# ═════════════════════════════════════════════════════════════
# Helpers
# ═════════════════════════════════════════════════════════════

@contextlib.contextmanager
def production(**allow):
    """The test database IS production; `allow` maps allow-list attribute
    -> the one service role it names for the duration."""
    patched = [("PRODUCTION_DATABASE", database_name())] + [
        (attribute, frozenset({role})) for attribute, role in allow.items()]
    saved = [(attribute, getattr(ops, attribute)) for attribute, _v in patched]
    try:
        for attribute, value in patched:
            setattr(ops, attribute, value)
        yield
    finally:
        for attribute, value in saved:
            setattr(ops, attribute, value)


def ledger_cmd(*args, alias="default"):
    out = StringIO()
    call_command("judge0_ledger", *[str(a) for a in args], "--alias", alias,
                 stdout=out, stderr=StringIO())
    return out.getvalue()


def certify(version, people, *extra, alias="default", budget=PLANNED):
    out = StringIO()
    call_command("certify_language", "--version", str(version.pk),
                 "--language", "python", "--operator",
                 people["author"].username, "--runner", "judge0",
                 "--max-submissions", str(budget), "--record", *extra,
                 "--alias", alias, stdout=out, stderr=StringIO())
    return out.getvalue()


def tokens_of(run):
    return set(Event.objects.filter(run=run).exclude(token="")
               .values_list("token", flat=True))


def lost_post_run(ready, people, fake):
    """A run stopped by a POST whose answer was lost (UNKNOWN), after
    AT - 1 accepted submissions (whose tokens are kept)."""
    fake.on_post = lambda n, payload: (requests.ReadTimeout("read timed out")
                                       if n == AT else None)
    with pytest.raises(CommandError, match="INCOMPLETE"):
        certify(ready, people, budget=PLANNED + 2)
    fake.on_post = None
    run = jl.Judge0LedgerRun.objects.latest("pk")
    assert Event.POST_UNKNOWN in _l.kinds(run)
    assert tokens_of(run)
    return run


def mid_poll_run(ready, people, fake):
    """A run killed while polling execution AT: its token is pending."""
    target = {}

    def on_poll(token, k):
        if not target and token.startswith(f"{AT:08d}"):
            target["token"] = token
        if target.get("token") == token and k == 1:
            raise _l.Crash("killed mid-poll")
        return None

    fake.on_poll = on_poll
    with pytest.raises(_l.Crash):
        certify(ready, people)
    fake.on_poll = None
    return jl.Judge0LedgerRun.objects.latest("pk"), target


def equivalent(run, using="default"):
    """The token-free view and the token view agree on every fact."""
    full = jl.Ledger(run, using)
    free = jl.Ledger(run, using, tokens=False)
    assert set(full._attempts) == set(free._attempts)
    for key in full._attempts:
        a, b = full.state(key), free.state(key)
        assert (a.state, a.attempt, a.verdict) == (b.state, b.attempt,
                                                   b.verdict), key
        assert b.token == ""
    assert full.counts() == free.counts()
    assert full.unknown_attempts() == free.unknown_attempts()
    assert full.possibly_billed() == free.possibly_billed()
    assert full.terminal_kind == free.terminal_kind
    return full.counts()


def privileges(cursor, role, table):
    """Every privilege `role` holds on `table`, table- or column-level."""
    held = set()
    for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE",
                      "REFERENCES", "TRIGGER"):
        cursor.execute("SELECT has_table_privilege(%s, %s, %s)",
                       [role, f"public.{table}", privilege])
        if cursor.fetchone()[0]:
            held.add(privilege)
    for privilege in ("SELECT", "INSERT", "UPDATE", "REFERENCES"):
        cursor.execute("SELECT has_any_column_privilege(%s, %s, %s)",
                       [role, f"public.{table}", privilege])
        if cursor.fetchone()[0]:
            held.add(f"{privilege}(column)")
    return held


def can_read_token(cursor, role):
    cursor.execute("SELECT has_column_privilege(%s, %s, %s, 'SELECT')",
                   [role, f"public.{EVENT_TABLE}", TOKEN])
    return cursor.fetchone()[0]


# ═════════════════════════════════════════════════════════════
# The grant lists
# ═════════════════════════════════════════════════════════════

def test_the_public_columns_are_every_event_column_but_the_token():
    columns = [field.column for field in Event._meta.concrete_fields]
    assert TOKEN in columns
    assert sorted(ops.LEDGER_EVENT_PUBLIC_COLUMNS) == sorted(
        c for c in columns if c != TOKEN)
    line = [g for g in ops.LEDGER_OPERATOR_GRANTS if EVENT_TABLE in g
            and g.startswith("GRANT SELECT")]
    assert len(line) == 1 and f" {TOKEN}," not in line[0] \
        and f"({TOKEN}" not in line[0] and f" {TOKEN})" not in line[0]
    assert ops.LEDGER_OPERATOR_PROBE == ops.privilege_probe(
        ops.LEDGER_OPERATOR_GRANTS)
    assert (EVENT_TABLE, TOKEN, "SELECT") not in ops.LEDGER_OPERATOR_PROBE
    assert ops.CANONICAL_COMMAND_GRANTS["judge0_ledger"][1] == \
        ops.LEDGER_OPERATOR_GRANTS


def test_the_operator_list_cannot_select_a_token(ready, people, fake):
    lost_post_run(ready, people, fake)
    with service_login(ops.LEDGER_OPERATOR_GRANTS, "tok") as (
            alias, service, _person):
        with connections[alias].cursor() as cursor:
            assert not can_read_token(cursor, service)
            cursor.execute(f"SELECT count(id), count(kind), count(detail) "
                           f"FROM {EVENT_TABLE}")
            assert cursor.fetchone()[0] > 0
        with pytest.raises(Exception, match="permission denied"):
            with connections[alias].cursor() as cursor:
                cursor.execute(f"SELECT count({TOKEN}) FROM {EVENT_TABLE}")


def production_roles():
    return sorted({role for role, _g, _w in
                   ops.CANONICAL_COMMAND_GRANTS.values()}
                  | set(ops.LEGACY_ROLE_GRANTS))


@pytest.mark.parametrize("role", production_roles())
def test_only_the_token_roles_hold_any_ledger_privilege(role):
    with service_login(ops.production_role_grants(role), "lp") as (
            alias, service, _person):
        with connections[alias].cursor() as cursor:
            held = {table: privileges(cursor, service, table)
                    for table in ops.LEDGER_TABLES}
            token = can_read_token(cursor, service)
    if role in ops.LEDGER_TOKEN_ROLES:
        assert token, role
        for table, privs in held.items():
            # G-08: append-only — read and insert, never rewrite.
            assert {"SELECT", "INSERT"} <= privs, (role, table, privs)
            assert not privs & {"UPDATE", "DELETE", "TRUNCATE", "TRIGGER",
                                "REFERENCES", "UPDATE(column)",
                                "REFERENCES(column)"}, (role, table, privs)
    else:
        assert not token, role
        assert held == {table: set() for table in ops.LEDGER_TABLES}, \
            (role, held)


def test_the_census_role_loses_the_token_only_through_the_revoke():
    """Production's default privileges give learnlm_census_ro SELECT on
    every table the owner creates (0068 included). Simulated with a
    schema-wide SELECT: without the documented REVOKE the census role reads
    the token; with it, it holds nothing on either ledger table."""
    census = ops.production_role_grants("learnlm_census_ro") + (
        "GRANT SELECT ON ALL TABLES IN SCHEMA public TO {role}",)
    with service_login(census, "cen") as (alias, service, _person):
        with connections[alias].cursor() as cursor:
            assert can_read_token(cursor, service)      # the hazard is real
    with service_login(census + ops.LEDGER_CENSUS_REVOKES, "cenr") as (
            alias, service, _person):
        with connections[alias].cursor() as cursor:
            assert not can_read_token(cursor, service)
            for table in ops.LEDGER_TABLES:
                assert privileges(cursor, service, table) == set(), table
            # ... and the census still reads what it reports on.
            cursor.execute("SELECT count(*) FROM groups_questionversion")


# ═════════════════════════════════════════════════════════════
# Token-free operator decisions, through the production gate
# ═════════════════════════════════════════════════════════════

def test_show_and_reconcile_work_without_the_token_and_resume_uses_it(
        ready, people, fake):
    run = lost_post_run(ready, people, fake)
    counts = equivalent(run)
    assert counts["unknown"] == 1
    expected = jl.describe(run)
    secrets = tokens_of(run)
    with service_login(ops.LEDGER_OPERATOR_GRANTS, "op") as (
            alias, service, _person):
        with production(ALLOWED_LEDGER_OPERATOR_ROLES=service):
            shown = ledger_cmd("show", "--run", run.run_id, alias=alias)
            unfinished = ledger_cmd("show", "--unfinished", alias=alias)
            decided = ledger_cmd(
                "reconcile", "--run", run.run_id, "--decision", "resubmit",
                "--operator", people["approver"].username, "--reason",
                "g95a: provider shows no completed submission", "--confirm",
                alias=alias)
    assert shown.splitlines() == expected
    assert str(run.run_id) in unfinished
    assert "production      True" in decided
    for text in (shown, unfinished, decided):
        assert not any(secret in text for secret in secrets)
    reconciled = Event.objects.get(run=run, kind=Event.RECONCILED)
    assert reconciled.recorded_by == people["approver"]
    assert equivalent(run)["unknown"] == 0

    # POSITIVE: the certification list (which reads tokens) resumes it
    # through the production gate, re-POSTing only the lost execution.
    posts = fake.posts
    _role, grants, _w = ops.CANONICAL_COMMAND_GRANTS["certify_language"]
    with service_login(grants, "res") as (alias, service, _person):
        with production(ALLOWED_CERTIFY_ROLES=service):
            certify(ready, people, "--resume", run.run_id, alias=alias,
                    budget=PLANNED + 2)
    assert fake.posts == posts + (PLANNED - (AT - 1))
    assert _l.kinds(run)[-1] == Event.COMPLETED
    equivalent(run)


def test_abandon_works_without_the_token(ready, people, fake):
    run, _target = mid_poll_run(ready, people, fake)
    counts = equivalent(run)
    assert counts["pending_tokens"] == 1            # the token is pending
    with service_login(ops.LEDGER_OPERATOR_GRANTS, "ab") as (
            alias, service, _person):
        with production(ALLOWED_LEDGER_OPERATOR_ROLES=service):
            out = ledger_cmd("abandon", "--run", run.run_id, "--operator",
                             people["approver"].username, "--reason",
                             "g95a: closing", "--confirm", alias=alias)
    assert "ABANDONED" in out
    abandoned = Event.objects.get(run=run, kind=Event.ABANDONED)
    assert abandoned.detail["pending_tokens"] == 1
    assert equivalent(run)["pending_tokens"] == 1


def test_resume_re_polls_the_token_through_the_certify_list(ready, people,
                                                            fake):
    run, target = mid_poll_run(ready, people, fake)
    assert fake.posts == AT
    _role, grants, _w = ops.CANONICAL_COMMAND_GRANTS["certify_language"]
    with service_login(grants, "rp") as (alias, service, _person):
        with production(ALLOWED_CERTIFY_ROLES=service):
            out = certify(ready, people, "--resume", run.run_id, alias=alias)
    assert fake.posts == PLANNED                  # polled, never re-POSTed
    assert fake._polls[target["token"]] >= 2
    assert target["token"] not in out
    _l.assert_certified(ready)


def test_a_certify_list_without_the_token_is_refused_before_any_request(
        ready, people, fake):
    """The billed commands NEED the token (resume): a certification role
    given only the token-free event columns fails the gate first."""
    run, _target = mid_poll_run(ready, people, fake)
    _role, grants, _w = ops.CANONICAL_COMMAND_GRANTS["certify_language"]
    column_line = [g for g in ops.LEDGER_OPERATOR_GRANTS
                   if g.startswith("GRANT SELECT (")]
    tokenless = tuple(g for g in grants
                      if g != f"GRANT SELECT ON {EVENT_TABLE} TO {{role}}") \
        + tuple(column_line)
    assert len(tokenless) == len(grants)
    before, calls = state_fingerprint(), len(fake.calls)
    with service_login(tokenless, "nt") as (alias, service, _person):
        with production(ALLOWED_CERTIFY_ROLES=service):
            with pytest.raises(ops.GateFailure,
                               match=f"cannot SELECT on {EVENT_TABLE}"):
                certify(ready, people, "--resume", run.run_id, alias=alias)
    assert len(fake.calls) == calls
    assert state_fingerprint() == before


# ═════════════════════════════════════════════════════════════
# The token-free view
# ═════════════════════════════════════════════════════════════

def test_the_token_free_view_agrees_on_every_interrupted_shape(
        ready, people, fake, monkeypatch):
    # Accepted, token committed, then killed: REPOLL.
    restore = _l.crash_on(monkeypatch, Event.POST_ACCEPTED, nth=AT,
                          after=True)
    with pytest.raises(_l.Crash):
        certify(ready, people)
    restore()
    run = jl.Judge0LedgerRun.objects.latest("pk")
    assert equivalent(run)["pending_tokens"] == 1
    # Accepted but killed before the token was committed: UNKNOWN.
    ledger_cmd("abandon", "--run", run.run_id, "--operator",
               people["approver"].username, "--reason", "next", "--confirm")
    restore = _l.crash_on(monkeypatch, Event.POST_ACCEPTED, nth=AT)
    with pytest.raises(_l.Crash):
        certify(ready, people, budget=PLANNED + 1)
    restore()
    run = jl.Judge0LedgerRun.objects.latest("pk")
    assert equivalent(run)["unknown"] == 1
    ledger_cmd("abandon", "--run", run.run_id, "--operator",
               people["approver"].username, "--reason", "next", "--confirm")
    # Terminal response, killed before its RESULT: REPOLL by token.
    restore = _l.crash_on(monkeypatch, Event.RESULT, nth=AT)
    with pytest.raises(_l.Crash):
        certify(ready, people)
    restore()
    run = jl.Judge0LedgerRun.objects.latest("pk")
    equivalent(run)
    # ... and a completed run.
    certify(ready, people, "--resume", run.run_id)
    assert equivalent(run)["done"] > 0
    for each in jl.Judge0LedgerRun.objects.all():
        equivalent(each)


def test_every_tokened_event_carries_the_presence_marker(ready, people,
                                                         fake):
    certify(ready, people)
    events = Event.objects.all()
    assert events.exists()
    for event in events:
        assert bool(event.token) == bool(
            (event.detail or {}).get(jl.TOKEN_HELD)), event.kind
        assert event.token not in str(event.detail) or not event.token


def test_a_token_free_view_cannot_drive_a_run(ready, people, fake):
    run = lost_post_run(ready, people, fake)
    before = _l.kinds(run)
    with pytest.raises(jl.LedgerError, match="read-only"):
        jl.Ledger(run, tokens=False).append(Event.STOPPED, detail={})
    assert _l.kinds(run) == before


def test_a_run_without_markers_is_refused_not_guessed(ready, people, fake):
    """A run written before QP-G95 (simulated: a tokened POST_ACCEPTED with
    no marker, inserted around `append`) cannot be classified without the
    token; the token-free view and `show` refuse instead of guessing."""
    run = lost_post_run(ready, people, fake)
    Event.objects.create(run=run, kind=Event.POST_ACCEPTED,
                         source_sha256="a" * 64, stdin_sha256="b" * 64,
                         occurrence=1, attempt=1, token="legacy-" + "0" * 30)
    with pytest.raises(jl.LedgerError, match="predates"):
        jl.Ledger(run, tokens=False)
    with pytest.raises(CommandError, match="predates"):
        ledger_cmd("show", "--run", run.run_id)
    jl.Ledger(run)                       # the token view still reads it
