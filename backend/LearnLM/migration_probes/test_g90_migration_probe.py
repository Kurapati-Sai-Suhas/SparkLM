"""
QP-G90 migration probe (opt-in; adapted from the QP-G89 reconciliation probe).

Runs ONLY on its own disposable database (see conftest.py and README.md).
Covers:

  1. the graph: one `groups` leaf (0061), no conflicts, the merge's parents;
  2. the fresh database the run creates from zero: no model drift, and the
     catalog holds the guards both chains install;
  3. upgrade paths: a database at QP-G88's state and one at D-core's state
     each reach the leaf with the same catalog as a fresh database, and the
     full round trip from 0054 does too;
  4. triggers FIRE after the round trip, not merely exist;
  5. 0061 refuses `migrate groups 0059` per D-core evidence category, and
     nothing is unapplied when it does;
  6. with QP-G88 evidence and no D-core evidence, 0061 passes and 0059
     refuses before either chain is touched.

Facts this relies on (QP-G89): migrating to a target unapplies only its
descendants; Django unapplies 0054's children in name order; row triggers do
not fire on TRUNCATE (the flush between transactional tests).
"""

import io

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder

from migration_probes.conftest import PROBE_PREFIXES

QPG87 = ("groups", "0055_quality_run_question_review")
QPG88 = ("groups", "0056_qpg88_evidence_guards")
DCORE = ("groups", "0058_dcore_audit_integrity_guards")
MERGE = ("groups", "0059_merge_qpg88_dcore")
CHECKS = ("groups", "0060_educational_review_checks")
GUARD = ("groups", "0061_dcore_reverse_guard")
BASE = "0054_contract_migration_action_class"


def catalog():
    with connection.cursor() as cursor:
        cursor.execute("SELECT c.relname || '.' || t.tgname FROM pg_trigger t "
                       "JOIN pg_class c ON c.oid = t.tgrelid "
                       "WHERE NOT t.tgisinternal AND t.tgname LIKE 'groups_%%'")
        triggers = sorted(r[0] for r in cursor.fetchall())
        cursor.execute("SELECT proname FROM pg_proc WHERE proname LIKE "
                       "'groups_%%'")
        functions = sorted(r[0] for r in cursor.fetchall())
        cursor.execute("SELECT conrelid::regclass::text || '.' || conname "
                       "FROM pg_constraint WHERE conrelid::regclass::text "
                       "LIKE 'groups_%%'")
        constraints = sorted(r[0] for r in cursor.fetchall())
        cursor.execute("SELECT tablename || '.' || indexname FROM pg_indexes "
                       "WHERE schemaname = 'public' AND tablename LIKE "
                       "'groups_%%'")
        indexes = sorted(r[0] for r in cursor.fetchall())
    return {"triggers": triggers, "functions": functions,
            "constraints": constraints, "indexes": indexes}


def migrate(target=None):
    out = io.StringIO()
    args = ["groups", target] if target else ["groups"]
    call_command("migrate", *args, verbosity=1, stdout=out)
    return out.getvalue()


def applied():
    return set(MigrationRecorder(connection).applied_migrations())


def tables_exist(*names):
    with connection.cursor() as cursor:
        cursor.execute("SELECT " + ", ".join(
            f"to_regclass('{name}') IS NOT NULL" for name in names))
        return cursor.fetchone()


def test_this_is_the_probe_database():
    from django.conf import settings
    assert settings.DATABASES["default"]["TEST"]["NAME"].startswith(
        PROBE_PREFIXES)


# ═════════════════════════════════════════════════════════════
# 1–2. Graph, drift, fresh catalog
# ═════════════════════════════════════════════════════════════

def groups_leaf():
    """The single `groups` leaf, whatever later migrations add (never
    hard-coded: migrations after 0061 must not break the probe)."""
    loader = MigrationLoader(None, ignore_no_migrations=True)
    leaves = [n for n in loader.graph.leaf_nodes() if n[0] == "groups"]
    assert len(leaves) == 1, leaves
    return leaves[0]


def up_to_guard():
    """Every `groups` migration 0061 depends on, and 0061 itself."""
    loader = MigrationLoader(None, ignore_no_migrations=True)
    return {key for key in loader.graph.forwards_plan(GUARD)
            if key[0] == "groups"}


def test_graph_one_leaf_no_conflict_and_parents():
    loader = MigrationLoader(None, ignore_no_migrations=True)
    assert loader.detect_conflicts() == {}
    leaf = groups_leaf()
    # 0061 is on the path to the leaf, so every backward plan that reaches
    # a D-core migration unapplies 0061 (and runs its guard) first.
    assert GUARD in loader.graph.forwards_plan(leaf)
    for dcore in (DCORE, MERGE, CHECKS):
        assert dcore in loader.graph.forwards_plan(GUARD)
    assert set(loader.graph.node_map[MERGE].parents) == {
        loader.graph.node_map[QPG88], loader.graph.node_map[DCORE]}
    for parent in (QPG88, DCORE):
        assert [c.key for c in loader.graph.node_map[parent].children] \
            == [MERGE]
    assert [c.key for c in loader.graph.node_map[CHECKS].children] == [GUARD]


@pytest.mark.django_db
def test_fresh_database_has_no_drift_and_the_full_catalog():
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database()")
        assert cursor.fetchone()[0].startswith(PROBE_PREFIXES)
    assert GUARD in applied()
    out = io.StringIO()
    try:
        call_command("makemigrations", "groups", check=True, dry_run=True,
                     verbosity=3, stdout=out)
    except SystemExit:
        pytest.fail("drift:\n" + out.getvalue()[:4000])
    state = catalog()
    for name in ("groups_qualityrun.groups_qualityrun_append_only_trg",
                 "groups_questionreview.groups_questionreview_append_only_trg",
                 "groups_questionapproval.groups_questionapproval_evidence_trg",
                 "groups_question.groups_question_trusted_content_trg",
                 "groups_question.groups_question_no_delete_trg",
                 "groups_questionversion.groups_questionversion_append_only_trg",
                 "groups_educationalreview."
                 "groups_educationalreview_append_only_trg"):
        assert name in state["triggers"], name
    for name in ("groups_educationalreview.educational_review_decision_is_known",
                 "groups_questionreview.review_rejection_has_findings",
                 "groups_questionapproval.approval_review_is_independent"):
        assert name in state["constraints"], name
    print("catalog sizes:", {k: len(v) for k, v in state.items()})


# ═════════════════════════════════════════════════════════════
# 3–4. Upgrade paths, round trip, triggers firing afterwards
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_upgrade_paths_round_trip_and_triggers_after():
    fresh = catalog()

    # (a) a database at QP-G88's state upgrades to the leaf.
    log = migrate(BASE)
    log += migrate(QPG88[1])
    assert tables_exist("groups_questionversion", "groups_qualityrun") \
        == (False, True)
    log += migrate()
    assert catalog() == fresh

    # (b) a database at D-core's state upgrades to the leaf.
    log += migrate(BASE)
    log += migrate(DCORE[1])
    assert tables_exist("groups_qualityrun", "groups_questionversion") \
        == (False, True)
    log += migrate()
    assert catalog() == fresh

    # (c) the full round trip from the common ancestor.
    log += migrate(BASE)
    assert tables_exist("groups_qualityrun", "groups_questionversion") \
        == (False, False)
    log += migrate()
    assert catalog() == fresh
    assert GUARD in applied()
    print(log[-3000:])

    from groups import question_versions
    from groups.conftest import (
        approved_reference, recorded_quality_run, staff_account,
    )
    from groups.models import CodingPortal, Question, Topic

    portal = CodingPortal.objects.create(name="g90-mig")
    topic = Topic.objects.create(name="g90-migT", structure_type="flat",
                                 portal=portal)
    question = Question.objects.create(
        title="t", content="<p>a</p>", topic=topic, base_difficulty=1200.0,
        hidden_test_cases=[], boilerplate_code={}, hidden_wrapper_code={},
        status=Question.STATUS_PUBLISHED,
        trust_state=Question.TRUST_ORACLE_VERIFIED, verified_language="python")
    # D-core audit F1: trusted content is frozen.
    with pytest.raises(IntegrityError, match="ORACLE_VERIFIED"):
        with transaction.atomic():
            Question.objects.filter(pk=question.pk).update(content="<p>b</p>")
    # D-core Phase 0: a question row is never deleted.
    with connection.cursor() as cursor:
        with pytest.raises(IntegrityError, match="never deleted"):
            with transaction.atomic():
                cursor.execute("DELETE FROM groups_question WHERE id = %s",
                               [question.pk])
    Question.objects.filter(pk=question.pk).update(
        trust_state=Question.TRUST_UNVERIFIED, verified_language=None,
        status=Question.STATUS_PENDING_REVIEW,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        boilerplate_code={"python": "class Solution:\n    def f(self, x: "
                                    "int) -> int: pass\n"})
    question.refresh_from_db()
    # D-core Phase 3: versions are append-only.
    version, _ = question_versions.snapshot_legacy(question, label="g90")
    # QP-G88: quality runs are append-only.
    staff = staff_account("g90-mig-op")
    run = recorded_quality_run(
        question, approved_reference(question, approver=staff),
        recorded_by=staff)
    with connection.cursor() as cursor:
        for statement, row in (
                ("UPDATE groups_questionversion SET number = 7 WHERE id = %s",
                 version.pk),
                ("UPDATE groups_qualityrun SET verdict = 'FAIL' WHERE id = %s",
                 run.pk)):
            with pytest.raises(IntegrityError, match="append-only"):
                with transaction.atomic():
                    cursor.execute(statement, [row])


# ═════════════════════════════════════════════════════════════
# 5. 0061 refuses per D-core evidence category
# ═════════════════════════════════════════════════════════════

def _categories():
    from groups.test_qpg90_db_reverse_guard import CATEGORIES
    return CATEGORIES


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("index", range(15))
def test_0061_refuses_migrate_0059_per_evidence_category(index):
    label, record = _categories()[index]
    record()
    guarded = up_to_guard()
    assert guarded <= applied()
    try:
        with pytest.raises(IrreversibleError) as refused:
            migrate(MERGE[1])
        assert "0061_dcore_reverse_guard" in str(refused.value)
        assert f"{label}=" in str(refused.value)
        # Refused before ANY D-core reverse: 0061 and everything below it
        # is still applied (migrations added after 0061 may have been
        # unapplied first — they are restored below), nothing was dropped.
        assert guarded <= applied()
        assert tables_exist("groups_questionversion",
                            "groups_executionfailure",
                            "groups_educationalreview") == (True, True, True)
    finally:
        migrate()


def test_the_parametrisation_covers_every_category():
    assert len(_categories()) == 15


# ═════════════════════════════════════════════════════════════
# 6. QP-G88 evidence alone: 0061 passes, 0059 refuses
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_0059_still_refuses_when_only_qpg88_evidence_exists():
    from groups.conftest import (
        approved_reference, recorded_quality_run, staff_account,
    )
    from groups.models import CodingPortal, Question, Topic

    staff = staff_account("g90-mig-op2")
    portal = CodingPortal.objects.create(name="g90-mig2")
    topic = Topic.objects.create(name="g90-migT2", structure_type="flat",
                                 portal=portal)
    question = Question.objects.create(
        title="t", content="<p>a</p>", topic=topic, base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        boilerplate_code={"python": "class Solution:\n    def f(self, x: int)"
                                    " -> int: pass\n"},
        hidden_wrapper_code={})
    recorded_quality_run(question, approved_reference(question,
                                                      approver=staff),
                         recorded_by=staff,
                         # a QP-G88-era run: GR-115 version binding would
                         # itself create D-core evidence (a QuestionVersion)
                         bind_version=False)
    import importlib
    guard = importlib.import_module("groups.migrations.0061_dcore_reverse_guard")
    from django.apps import apps as live_apps
    assert not any(guard.dcore_evidence_counts(live_apps, "default").values())
    try:
        with pytest.raises(IrreversibleError, match="0059_merge_qpg88_dcore"):
            migrate(BASE)
        # 0061 and 0060 (no data) were unapplied; 0059 refused before
        # either chain was touched.
        now = applied()
        assert MERGE in now and DCORE in now and QPG88 in now
        assert GUARD not in now and CHECKS not in now
        assert tables_exist("groups_questionversion", "groups_qualityrun") \
            == (True, True)
    finally:
        migrate()
    assert GUARD in applied()
