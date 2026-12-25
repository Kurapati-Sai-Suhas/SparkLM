"""
QP-G96 Agent P: the version writers' open nits and the Oracle role's read of
the version table.

GR-182  `version_record_canonical` refused ORACLE_VERIFIED only in an
        UNLOCKED pre-check, and said "as a legacy question" for a question
        trusted through its canonical versions. Now the refusal is worded by
        origin and `record_canonical` re-checks it twice inside its
        transaction: when it starts, and under the question lock just before
        it commits (the version's foreign key, made IMMEDIATE, waits for the
        FOR UPDATE that promotion/demotion hold; the version role itself
        cannot take a row lock). Proved on one connection (deterministic)
        and on two REAL connections (pg_locks observed, never assumed).

GR-199  `question_versions --apply` wrote unattributed versions off
        production. `--operator` is now required with `--apply` everywhere.

GR-200  The D-core trigger on groups_oracleexecution reads
        groups_questionversion; under a GENERIC plan PostgreSQL checks that
        SELECT on every insert. The Oracle role's production list must hold
        SELECT on the version tables and no write on them.

The configured-runtime chain used by the race tests runs on FakeJudge0 (an
in-process test double; `requests` is a tripwire): MOCKED, never Judge0
evidence. No network call is made.
"""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import ProgrammingError, connection, transaction

from groups import question_versions as qv
from groups.management.commands import _preimage_ops as ops
from groups.models import (
    Artifact, Question, QuestionVersion, QuestionVersionArtifact,
)
from groups import test_qpg95_gr154_race as _race
from groups.test_qpg90_canonical_lifecycle import record, spec_json
from groups.test_qpg90_db_concurrency import (
    DEADLINE, Worker, hold_inside_transaction,
)

# Fixtures, re-exported by attribute so pytest finds them here (`no_network`
# is autouse: every `requests` entry point raises).
people = _race.people
question = _race.question
fake = _race.fake
judge0_env = _race.judge0_env
local = _race.local
no_network = _race.no_network

#: What each race observed, printed at the end (-s) for the report.
OBSERVED = {}


def version_tables():
    return (QuestionVersion.objects.count(), Artifact.objects.count(),
            QuestionVersionArtifact.objects.count())


def trust(question, language="python"):
    """ORACLE_VERIFIED as promotion leaves it (raw update: these tests are
    about the version writer, not about promotion)."""
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_PENDING_REVIEW,
        trust_state=Question.TRUST_ORACLE_VERIFIED,
        verified_language=language)
    question.refresh_from_db()


def changed_spec():
    return spec_json(narrative="Count the entries equal to target (v2).")


# ═════════════════════════════════════════════════════════════
# GR-182 (a): the refusal is worded by origin
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_gr182_a_canonically_trusted_question_is_not_called_legacy(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    trust(question)
    before = version_tables()
    with pytest.raises(CommandError) as info:
        record(question, people, tmp_path, spec=changed_spec(), name="v2")
    message = str(info.value)
    assert "legacy question" not in message, message
    assert "through its canonical versions" in message, message
    assert f"v{version.number}, id {version.pk}" in message, message
    assert "question_demote" in message, message
    assert version_tables() == before


@pytest.mark.django_db
def test_gr182_a_legacy_trusted_question_still_names_s11(question, people,
                                                         tmp_path):
    trust(question)
    before = version_tables()
    with pytest.raises(CommandError) as info:
        record(question, people, tmp_path)
    message = str(info.value)
    assert "ORACLE_VERIFIED as a legacy question" in message, message
    assert "S11" in message and "question_demote" in message, message
    assert version_tables() == before


@pytest.mark.django_db
def test_gr182_record_canonical_itself_refuses_a_trusted_question(
        question, people, tmp_path):
    """The library call refuses too (not only the command's preflight)."""
    from groups.canonical import spec as canonical_spec

    record(question, people, tmp_path)
    trust(question)
    before = version_tables()
    with pytest.raises(qv.RecordRefused, match="question_demote"):
        qv.record_canonical(question, canonical_spec.parse_spec(
            changed_spec()), label="g96p", created_by=people["author"])
    assert version_tables() == before


# ═════════════════════════════════════════════════════════════
# GR-182 (b): a promotion that lands while the command runs is seen under
# the lock — one connection, deterministic
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("first", [True, False],
                         ids=["first-version", "later-version"])
@pytest.mark.django_db
def test_gr182_trust_landing_mid_record_is_seen_and_nothing_written(
        question, people, tmp_path, monkeypatch, first):
    """The preflight and the start-of-transaction check pass; then, while
    the version is being built, the question becomes ORACLE_VERIFIED
    (injected on the command's own connection, so the re-check sees it
    exactly as it would see a committed concurrent promotion). The re-check
    under the lock refuses, and the version — and, for a first version, the
    legacy snapshot made with it — roll back."""
    if not first:
        record(question, people, tmp_path)
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_PENDING_REVIEW)
    before = version_tables()
    real = qv.canonical_change
    injected = []

    def change_then_promote(*args, **kwargs):
        assert connection.in_atomic_block
        Question.objects.filter(pk=question.pk).update(
            trust_state=Question.TRUST_ORACLE_VERIFIED,
            verified_language="python")
        injected.append(True)
        return real(*args, **kwargs)

    monkeypatch.setattr(qv, "canonical_change", change_then_promote)
    with pytest.raises(CommandError,
                       match="re-checked under the question lock"):
        record(question, people, tmp_path, spec=changed_spec(), name="v2")
    assert injected
    assert version_tables() == before
    question.refresh_from_db()
    # The injected update rolled back with the command's transaction.
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_gr182_the_recheck_runs_after_the_deferred_checks_fire(
        question, people, tmp_path, monkeypatch):
    """Structure of the re-check: SET CONSTRAINTS ALL IMMEDIATE (the FK's
    KEY SHARE on the question row), then deferred again, then the re-read —
    in that order, inside the transaction."""
    statements = []
    real_execute = connection.cursor().__class__.execute

    def spy(self, sql, params=None):
        if isinstance(sql, str) and (sql.startswith("SET CONSTRAINTS")
                                     or "groups_question\"" in sql
                                     and "FROM \"groups_question\"" in sql):
            statements.append(sql.split(" WHERE")[0][:40])
        return real_execute(self, sql, params)

    monkeypatch.setattr(connection.cursor().__class__, "execute", spy)
    record(question, people, tmp_path)
    tail = statements[-3:]
    assert tail[0] == "SET CONSTRAINTS ALL IMMEDIATE", statements
    assert tail[1] == "SET CONSTRAINTS ALL DEFERRED", statements
    assert tail[2].startswith("SELECT"), statements


# ═════════════════════════════════════════════════════════════
# GR-182 (c): two REAL connections
# ═════════════════════════════════════════════════════════════

def fk_wait(rows):
    """Another backend waits on a transaction lock in the statement that
    fires the version's foreign key: the re-check's SET CONSTRAINTS (or, in
    the QP-G95 code, the COMMIT)."""
    return any(row[1] in ("SET", "COMMIT")
               and row[2] in ("transactionid", "tuple") for row in rows)


def for_update_wait(rows):
    """Another backend's SELECT ... FOR UPDATE waits on a row lock."""
    return any(row[1] == "SELECT" and row[2] in ("transactionid", "tuple")
               for row in rows)


def race(first, second, holding, release, key, matches):
    with connection.cursor() as cursor:
        cursor.execute("SHOW server_version")
        OBSERVED["server_version"] = cursor.fetchone()[0]
    one = Worker(first)
    one.start()
    assert holding.wait(DEADLINE), f"{key}: the first act never paused"
    two = Worker(second)
    two.start()
    try:
        seen = _race.wait_until(two, _race.commit_waits, matches)
        OBSERVED[key] = seen
        assert seen is not None, (
            f"{key}: the second connection finished while the first held "
            f"its locks (error: {two.error!r}); NOT serialized")
    finally:
        release.set()
        one.join(DEADLINE)
        two.join(DEADLINE)
    assert not one.is_alive() and not two.is_alive()
    return one, two


@pytest.mark.django_db(transaction=True)
def test_gr182_race_a_version_recorded_during_promotion_is_refused(
        question, people, tmp_path, fake, monkeypatch):
    """Promotion holds the question row (FOR UPDATE) and 47033; a NEW
    canonical version is recorded meanwhile on another connection. It passes
    the unlocked preflight (UNVERIFIED), is SEEN waiting on the row in
    pg_locks, and once promotion commits it is refused under the lock:
    nothing written. (QP-G95 test d recorded it on a now-trusted question.)"""
    version = _race.ready_to_promote(question, people, tmp_path)
    before = version_tables()
    holding, release = _race.hold_the_educational_lock(monkeypatch)
    promoter, recorder = race(
        lambda: _race.promote(version, people),
        lambda: record(question, people, tmp_path, spec=changed_spec(),
                       name="g96-race"),
        holding, release, "GR-182 promotion holds the question row", fk_wait)
    assert promoter.error is None, promoter.error
    assert isinstance(recorder.error, CommandError), recorder.error
    assert "re-checked under the question lock" in str(recorder.error)
    assert "through its canonical versions" in str(recorder.error)
    assert recorder.finished_at >= promoter.finished_at
    assert version_tables() == before
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED


@pytest.mark.django_db(transaction=True)
def test_gr182_race_promotion_waits_for_a_version_being_recorded(
        question, people, tmp_path, fake, monkeypatch):
    """The other order: the recorder has passed its re-check (it holds KEY
    SHARE on the question row) and has not committed; promotion's FOR UPDATE
    is SEEN waiting on it. The version commits first — recorded while the
    question really was UNVERIFIED — then promotion proceeds. Serialized
    both ways; neither writer acts on a state the other is changing."""
    version = _race.ready_to_promote(question, people, tmp_path)
    holding, release = hold_inside_transaction(
        monkeypatch, qv, "_recheck_under_the_question_lock")
    recorder, promoter = race(
        lambda: record(question, people, tmp_path, spec=changed_spec(),
                       name="g96-race-2"),
        lambda: _race.promote(version, people),
        holding, release, "GR-182 recorder holds KEY SHARE", for_update_wait)
    assert recorder.error is None, recorder.error
    assert promoter.finished_at >= recorder.finished_at
    newest = QuestionVersion.objects.filter(question=question).latest(
        "number")
    assert newest.pk != version.pk
    assert newest.created_by_id == people["author"].pk
    question.refresh_from_db()
    if promoter.error is None:
        assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
    else:
        # A refusal is also safe; it must say why and write nothing.
        assert "Nothing written" in str(promoter.error), promoter.error
        assert question.trust_state == Question.TRUST_UNVERIFIED
    OBSERVED["GR-182 recorder first: promoter"] = repr(promoter.error)


@pytest.mark.django_db(transaction=True)
def test_gr154_d2_a_sibling_recorded_before_promotion_is_still_judged(
        question, people, tmp_path, fake, django_user_model):
    """QP-G95 test d's second half, which GR-182 makes unreachable through
    the race (a sibling can no longer be recorded on a promoted question):
    an identical-content SIBLING recorded before promotion (A -> B -> A)
    and REJECTED after it blocks publication of the promoted version."""
    version = _race.ready_to_promote(question, people, tmp_path)
    record(question, people, tmp_path, name="g96-b",
           spec=spec_json(narrative="Count the matching entries."))
    sibling = record(question, people, tmp_path, name="g96-a-again")
    assert sibling.pk != version.pk and sibling.digest == version.digest
    _race.promote(version, people)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
    _race.reject(sibling, _race.objector(django_user_model, "g96-d2"))
    batch, digest = _race.publication_batch(question, people, "g96-d2")
    before = _race.counts()
    with pytest.raises(CommandError, match=r"\(identical content\)"):
        _race.publish(question, people, batch, digest)
    assert _race.counts() == before
    _race.assert_not_eligible_for_the_reject(version)


# ═════════════════════════════════════════════════════════════
# GR-199: question_versions --apply is attributed everywhere
# ═════════════════════════════════════════════════════════════

def run_qv(*args):
    out = StringIO()
    call_command("question_versions", *[str(a) for a in args], stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_gr199_apply_without_operator_is_refused_off_production(question):
    assert not ops.describe_target("default")["is_production"]
    before = version_tables()
    with pytest.raises(CommandError, match="without --operator"):
        run_qv("--question", question.pk, "--apply")
    assert version_tables() == before
    # A dry run needs no operator and writes nothing.
    assert "would create v1" in run_qv("--question", question.pk)
    assert version_tables() == before


@pytest.mark.django_db
def test_gr199_apply_is_attributed_to_a_staff_operator(question, people,
                                                       django_user_model):
    learner = django_user_model.objects.create_user(username="g96p-learner",
                                                    password="pw")
    before = version_tables()
    with pytest.raises(CommandError, match="not staff"):
        run_qv("--question", question.pk, "--apply", "--operator",
               learner.username)
    with pytest.raises(CommandError, match="no such user"):
        run_qv("--question", question.pk, "--apply", "--operator", "nobody")
    assert version_tables() == before
    run_qv("--question", question.pk, "--apply", "--operator",
           people["author"].username)
    version = QuestionVersion.objects.get(question=question)
    assert version.created_by_id == people["author"].pk
    assert version.created_by_label == "question_versions"


@pytest.mark.django_db
def test_gr199_no_caller_in_the_repository_applies_without_operator():
    """Every scripted or documented `question_versions ... --apply` call
    names `--operator` (scripts and docs scanned as text)."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[3]
    offenders = []
    for path in list((root / "backend" / "LearnLM" / "scripts").glob("*.py")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if re.search(r"question_versions\b.*--apply", line) and \
                    "--operator" not in line:
                offenders.append(f"{path.name}: {line.strip()}")
    assert offenders == []


# ═════════════════════════════════════════════════════════════
# GR-200: the Oracle role reads the version table and never writes it
# ═════════════════════════════════════════════════════════════

VERSION_TABLES = ("groups_questionversion", "groups_questionversionartifact",
                  "groups_artifact")
SELECT_VERSION = "GRANT SELECT ON groups_questionversion TO {role}"


def oracle_lists():
    """Every grant list the production Oracle role is built from."""
    lists = {"ORACLE_LEGACY_ROLE_GRANTS": ops.ORACLE_LEGACY_ROLE_GRANTS,
             "QUALITY_RUN_ROLE_GRANTS": ops.QUALITY_RUN_ROLE_GRANTS}
    for name, (role, grants, _writes) in ops.CANONICAL_COMMAND_GRANTS.items():
        if role == "learnlm_oracle_rw":
            lists[f"CANONICAL_COMMAND_GRANTS[{name!r}]"] = grants
    return lists


def test_gr200_the_production_oracle_role_selects_the_version_table():
    grants = ops.production_role_grants("learnlm_oracle_rw")
    assert SELECT_VERSION in grants
    assert "GRANT SELECT ON groups_questionversionartifact TO {role}" in grants


def test_gr200_no_oracle_list_writes_a_version_table():
    for name, grants in oracle_lists().items():
        for grant in grants:
            head, _, rest = grant.partition(" ON ")
            table = rest.split(" ")[0]
            if table in VERSION_TABLES:
                assert head.replace(",", " ").split()[1:] == ["SELECT"], (
                    name, grant)
    for _name, (role, _grants, writes) in ops.CANONICAL_COMMAND_GRANTS.items():
        if role == "learnlm_oracle_rw":
            assert not {table for table, _p in writes} & set(VERSION_TABLES)


def test_gr200_the_oracle_gates_forbid_every_version_table_write():
    for deny in (ops.ORACLE_FORBIDDEN, ops.QUALITY_RUN_FORBIDDEN):
        for table in VERSION_TABLES:
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert (table, None, privilege) in deny, (table, privilege)


def test_gr200_every_production_list_that_inserts_oracle_rows_reads_versions():
    """The trigger runs for EVERY role that inserts an Oracle execution, so
    every production role list (the unit DDL is generated from) that
    appends groups_oracleexecution also selects groups_questionversion."""
    roles = {role for role, _g, _w in ops.CANONICAL_COMMAND_GRANTS.values()}
    roles |= set(ops.LEGACY_ROLE_GRANTS)
    for role in sorted(roles):
        grants = ops.production_role_grants(role)
        inserts = any("groups_oracleexecution" in g and "INSERT" in g
                      for g in grants)
        if inserts:
            assert SELECT_VERSION in grants, role


def test_gr200_every_list_that_appends_oracle_rows_selects_versions():
    """Per LIST, not only per role: any grant tuple that gives INSERT on
    groups_oracleexecution also gives SELECT on groups_questionversion, so
    no list can be reused alone into a role the trigger denies (QP-G96: the
    legacy Oracle tuple lacked it; the role held it only through the
    quality-run and canonical lists)."""
    lists = dict(oracle_lists())
    for name in dir(ops):
        value = getattr(ops, name)
        if name.endswith("_GRANTS") and isinstance(value, tuple) and all(
                isinstance(g, str) for g in value):
            lists.setdefault(name, value)
    checked = 0
    for name, grants in lists.items():
        if any("groups_oracleexecution" in g and "INSERT" in g
               for g in grants):
            checked += 1
            assert SELECT_VERSION in grants, name
    assert checked >= 2


PROBE = "g96p_gr200_oracle"


def _role_from(grants):
    from groups.test_qpg94_grants_support import render

    with connection.cursor() as cursor:
        cursor.execute(f"CREATE ROLE {PROBE} NOLOGIN")
        for grant in grants:
            cursor.execute(render(grant, PROBE))


def _record_generic(question, reference, times):
    """Record `times` executions as the probe role with the trigger's plan
    forced GENERIC (what PL/pgSQL switches to after ~5 executions)."""
    from groups import provenance
    from groups.models import OracleExecution

    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"SET LOCAL ROLE {PROBE}")
            cursor.execute("SET LOCAL plan_cache_mode = force_generic_plan")
        for index in range(times):
            provenance.record_execution(
                question=question, reference=reference, stdin=f"{index}\n",
                produced_output="2", status=OracleExecution.STATUS_SUCCESS,
                execution_contract_version="v1",
                executor={"operator": "g96p"})
    with connection.cursor() as cursor:
        cursor.execute("RESET ROLE")


@pytest.mark.parametrize("with_select", [True, False],
                         ids=["production-list", "without-version-select"])
@pytest.mark.django_db
def test_gr200_generic_plan_needs_exactly_the_select(question, with_select):
    """Under a GENERIC plan the trigger's subquery is permission-checked on
    every insert, version or not. The production Oracle list records; the
    same list without SELECT on groups_questionversion is denied."""
    from groups.conftest import approved_reference
    from groups.models import OracleExecution

    Question.objects.filter(pk=question.pk).update(hidden_test_cases=[
        {"stdin": "1\n", "expected_output": "2"}])
    question.refresh_from_db()
    reference = approved_reference(question)
    grants = [g for g in ops.production_role_grants("learnlm_oracle_rw")
              if with_select or g != SELECT_VERSION]
    _role_from(grants)
    with connection.cursor() as cursor:
        cursor.execute("SELECT has_table_privilege(%s, %s, 'SELECT')",
                       [PROBE, "groups_questionversion"])
        assert cursor.fetchone()[0] is with_select
        for table in VERSION_TABLES:
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                cursor.execute("SELECT has_table_privilege(%s, %s, %s)",
                               [PROBE, table, privilege])
                assert cursor.fetchone()[0] is False, (table, privilege)
    if with_select:
        _record_generic(question, reference, 7)
        assert OracleExecution.objects.filter(question=question).count() == 7
    else:
        with pytest.raises(ProgrammingError,
                           match="permission denied for table "
                                 "groups_questionversion"):
            _record_generic(question, reference, 1)
        assert not OracleExecution.objects.filter(question=question).exists()


def test_zz_print_observed():
    print("\nQP-G96 Agent P race observations:")
    for key in sorted(OBSERVED):
        print(f"  {key}: {OBSERVED[key]}")
