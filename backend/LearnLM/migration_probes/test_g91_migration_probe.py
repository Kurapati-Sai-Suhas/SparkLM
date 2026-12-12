"""
QP-G91/92 migration probe (opt-in; same disposable database and rules as the
QP-G90 probe, see conftest.py and README.md).

Covers what QP-G91 adds after the QP-G90 leaf `0065`:

  1. the graph: the single `groups` leaf is derived from the loader (never
     hard-coded), `0065` is on its path, and every node after `0065` is
     listed for the report;
  2. upgrade from the QP-G90 leaf with REPRESENTATIVE rows of every evidence
     table present (legacy NULL-version approvals, binding-v2 quality runs,
     v3 version-bound runs, certification headers and probes, Oracle rows,
     educational reviews, activations, D-core rows): the database goes down
     to `0065`, every `groups_*` row is snapshotted (content AND `xmin`),
     then migrated to the leaf; NO row may be rewritten (same content on the
     old columns, same `xmin`, new columns NULL) and the catalog must equal
     a fresh database's;
  3. the QP-G91 reverse guard (when `0066_qpg91_canonical_chain` exists):
     an empty database reverses past it; a QualityRun that records a
     runtime identity makes the reverse refuse, naming 0066, with nothing
     unapplied.

The server version is printed (`-s`) so a run records exactly which
PostgreSQL it proved.
"""

import io

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder

from migration_probes.conftest import PROBE_PREFIXES

QPG90_LEAF = ("groups", "0065_phase5_certification_guards")
QPG91_CHAIN = ("groups", "0066_qpg91_canonical_chain")


def migrate(target=None):
    out = io.StringIO()
    args = ["groups", target] if target else ["groups"]
    call_command("migrate", *args, verbosity=1, stdout=out)
    return out.getvalue()


def applied():
    return set(MigrationRecorder(connection).applied_migrations())


def loader():
    return MigrationLoader(None, ignore_no_migrations=True)


def groups_leaf():
    leaves = [n for n in loader().graph.leaf_nodes() if n[0] == "groups"]
    assert len(leaves) == 1, leaves
    return leaves[0]


def after_qpg90():
    """`groups` nodes the leaf depends on that are not below 0065."""
    graph = loader().graph
    below = set(graph.forwards_plan(QPG90_LEAF))
    return [key for key in graph.forwards_plan(groups_leaf())
            if key[0] == "groups" and key not in below]


def column_exists(table, column):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM information_schema.columns "
                       "WHERE table_schema = 'public' AND table_name = %s "
                       "AND column_name = %s", [table, column])
        return cursor.fetchone() is not None


def catalog():
    from migration_probes.test_g90_migration_probe import catalog as g90
    return g90()


def groups_tables():
    with connection.cursor() as cursor:
        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = "
                       "'public' AND tablename LIKE 'groups\\_%%' "
                       "ORDER BY tablename")
        return [row[0] for row in cursor.fetchall()]


def snapshot():
    """{table: sorted [(xmin, row-as-jsonb-text)]} for every groups_ table."""
    state = {}
    with connection.cursor() as cursor:
        for table in groups_tables():
            cursor.execute(f'SELECT xmin::text, to_jsonb(t)::text '
                           f'FROM "{table}" t')
            state[table] = sorted(cursor.fetchall(), key=lambda pair: pair[1])
    return state


def assert_no_row_rewritten(before, after):
    """Every row present before is present after: same `xmin`, same values
    on every column it had, and any column added since is NULL."""
    import json

    problems = []
    for table, rows in before.items():
        assert table in after, f"{table} disappeared"
        remaining = [(xmin, json.loads(row)) for xmin, row in after[table]]
        assert len(remaining) == len(rows), (table, len(rows), len(remaining))
        by_xmin = {}
        for xmin, row in remaining:
            by_xmin.setdefault(xmin, []).append(row)
        for xmin, text in rows:
            old = json.loads(text)
            candidates = by_xmin.get(xmin, [])
            match = next((row for row in candidates
                          if {k: row.get(k) for k in old} == old), None)
            if match is None:
                problems.append(f"{table}: row {old.get('id')} rewritten "
                                f"(xmin {xmin})")
                continue
            candidates.remove(match)
            added = {k: v for k, v in match.items() if k not in old}
            if any(value is not None for value in added.values()):
                problems.append(f"{table}: row {old.get('id')} has non-NULL "
                                f"new column(s) {added}")
    assert not problems, "\n".join(problems)


def test_this_is_the_probe_database_and_the_server_version():
    from django.conf import settings
    assert settings.DATABASES["default"]["TEST"]["NAME"].startswith(
        PROBE_PREFIXES)


@pytest.mark.django_db
def test_print_server_version():
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), version(), "
                       "current_setting('server_version_num'), "
                       "(SELECT extversion FROM pg_extension "
                       " WHERE extname = 'vector')")
        database, version, number, vector = cursor.fetchone()
    assert database.startswith(PROBE_PREFIXES)
    print(f"\nPROBE SERVER: {database} | {version} | server_version_num="
          f"{number} | pgvector={vector}")


# ═════════════════════════════════════════════════════════════
# 1. Graph
# ═════════════════════════════════════════════════════════════

def test_the_qpg90_leaf_is_on_the_path_to_the_single_leaf():
    graph = loader()
    assert graph.detect_conflicts() == {}
    leaf = groups_leaf()
    assert QPG90_LEAF in graph.graph.forwards_plan(leaf)
    print(f"\nleaf: {leaf[1]}; after QP-G90: "
          f"{[key[1] for key in after_qpg90()]}")


# ═════════════════════════════════════════════════════════════
# 2. Upgrade from 0065 with representative evidence rows
# ═════════════════════════════════════════════════════════════

def evidence_tables():
    """The tables that must hold a row before the upgrade: every table the
    reverse guards protect (0061, 0065) and every registered evidence
    writer's table — derived, not restated."""
    import importlib

    from groups import question_writers

    tables = {table for table, _allowed
              in question_writers.EVIDENCE_WRITERS.values()}
    for module in ("groups.migrations.0061_dcore_reverse_guard",
                   "groups.migrations.0065_phase5_certification_guards"):
        guard = importlib.import_module(module)
        tables |= {f"groups_{model}" for model, _why in guard.GUARDED_TABLES}
    tables |= {"groups_referencesolution", "groups_codesubmission"}
    return sorted(tables)


def record_representative_rows():
    """One or more rows in every evidence table, through the same fixtures
    the suite uses (so each row is one the code could have produced)."""
    import uuid

    from groups.conftest import (
        approved_reference, bound_approval, recorded_quality_run,
        recorded_review, staff_account,
    )
    from groups.models import (
        LanguageCertification, QualityRun, VersionActivation,
    )
    from groups.test_qpg90_db_reverse_guard import (
        CATEGORIES, legacy_oracle_row, legacy_submission, make_identity,
        make_question, make_version,
    )

    # D-core categories (each one at least one row).
    for _label, record in CATEGORIES:
        record()
    legacy_oracle_row()                      # pre-D-core shape
    legacy_submission()                      # pre-D-core shape

    operator = staff_account("g91-probe-operator")
    reviewer = staff_account("g91-probe-reviewer")
    approver = staff_account("g91-probe-approver")

    # A QP-G88-era chain: binding v2, no version (GR-115 legacy, kept and
    # never rewritten), legacy NULL-version approval.
    legacy_q = make_question()
    legacy_ref = approved_reference(legacy_q, approver=reviewer)
    legacy_run = recorded_quality_run(legacy_q, legacy_ref,
                                      recorded_by=operator,
                                      bind_version=False, binding_version=2)
    assert legacy_run.question_version_id is None
    legacy_review = recorded_review(legacy_q, legacy_ref, legacy_run,
                                    reviewer=reviewer)
    legacy_approval = bound_approval(legacy_q, legacy_ref, approver=approver,
                                     reviewer=reviewer, run=legacy_run,
                                     review=legacy_review)
    assert legacy_approval.question_version_id is None

    # A QP-G90 v3 version-bound chain.
    bound_q = make_question()
    bound_ref = approved_reference(bound_q, approver=reviewer)
    bound_run = recorded_quality_run(bound_q, bound_ref, recorded_by=operator)
    assert bound_run.question_version_id is not None
    bound_approval(bound_q, bound_ref, approver=approver, reviewer=reviewer,
                   run=bound_run)

    # Certification headers: a FAIL without a runtime, a PASS with one.
    version = make_version()
    identity = make_identity()
    for verdict, runtime in (("FAIL", None), ("PASS", identity)):
        LanguageCertification.objects.create(
            version=version, language="python", runtime_identity=runtime,
            run_id=uuid.uuid4(), policy_version="cert-policy-1",
            graded_spec_digest="1" * 64, suite_digest="2" * 64,
            wire_contract="canonical-1", starter_digest="3" * 64,
            harness_digest="4" * 64, generator_digest="5" * 64,
            grader_digest="6" * 64, evidence_digest="7" * 64,
            verdict=verdict, blockers=[] if verdict == "PASS" else ["x"],
            recorded_by=operator)
    VersionActivation.objects.create(question=version.question,
                                     version=version, activated_by=operator,
                                     reason="g91 probe activation")
    VersionActivation.objects.create(question=version.question, version=None,
                                     activated_by=operator,
                                     reason="g91 probe rollback to legacy")
    return QualityRun.objects.count()


def row_counts(tables):
    counts = {}
    with connection.cursor() as cursor:
        for table in tables:
            cursor.execute(f'SELECT count(*) FROM "{table}"')
            counts[table] = cursor.fetchone()[0]
    return counts


@pytest.mark.django_db(transaction=True)
def test_upgrade_from_the_qpg90_leaf_rewrites_no_evidence_row():
    leaf = groups_leaf()
    if leaf == QPG90_LEAF:
        pytest.skip("no migration after 0065 yet")
    fresh = catalog()
    record_representative_rows()

    required = evidence_tables()
    counts = row_counts(required)
    empty = sorted(table for table, rows in counts.items() if not rows)
    assert not empty, f"no representative row in: {empty}"
    try:
        log = migrate(QPG90_LEAF[1])
        assert QPG90_LEAF in applied()
        assert not set(after_qpg90()) & applied()
        at_0065 = snapshot()
        assert row_counts(required) == counts
        log += migrate()
        assert leaf in applied()
        after = snapshot()
        assert_no_row_rewritten(at_0065, after)
        assert catalog() == fresh
        print(f"\nupgrade 0065 -> {leaf[1]}: {len(at_0065)} groups_ tables, "
              f"{sum(len(rows) for rows in at_0065.values())} rows, none "
              f"rewritten; evidence rows per table: {counts}")
        print(log[-1500:])
    finally:
        migrate()


# ═════════════════════════════════════════════════════════════
# 3. The QP-G91 reverse guard
# ═════════════════════════════════════════════════════════════

def _require_0066():
    if QPG91_CHAIN not in loader().graph.nodes:
        pytest.skip("0066_qpg91_canonical_chain does not exist")


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_reverses_past_0066_and_back():
    _require_0066()
    try:
        migrate(QPG90_LEAF[1])
        assert QPG91_CHAIN not in applied()
        assert not column_exists("groups_qualityrun", "runtime_identity_id")
    finally:
        migrate()
    assert QPG91_CHAIN in applied()
    assert column_exists("groups_qualityrun", "runtime_identity_id")


@pytest.mark.django_db(transaction=True)
def test_0066_refuses_reversal_while_a_run_records_a_runtime():
    _require_0066()
    from groups.conftest import (
        approved_reference, recorded_quality_run, staff_account,
    )
    from groups.test_qpg90_db_reverse_guard import make_identity, make_question

    question = make_question()
    run = recorded_quality_run(
        question, approved_reference(question),
        recorded_by=staff_account("g91-probe-rt"),
        runtime_identity=make_identity())
    assert run.runtime_identity_id is not None
    try:
        with pytest.raises(IrreversibleError) as refused:
            migrate(QPG90_LEAF[1])
        assert "0066_qpg91_canonical_chain" in str(refused.value)
        assert QPG91_CHAIN in applied()
        assert column_exists("groups_qualityrun", "runtime_identity_id")
        with connection.cursor() as cursor:
            cursor.execute("SELECT runtime_identity_id FROM groups_qualityrun "
                           "WHERE id = %s", [run.pk])
            assert cursor.fetchone()[0] == run.runtime_identity_id
    finally:
        migrate()
