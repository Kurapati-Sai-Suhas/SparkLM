"""
The Question writer guard (D-core Phase 0).

Two halves:

  * the SCANNER is tested on synthetic sources, so a regression in what it can
    see is caught by a source that must be flagged, not by luck;
  * the REPOSITORY is scanned and held to `question_writers.REGISTRY`: every
    write site must be registered, every registered pipeline writer must carry
    its guardrails, and the registry may not name a file that no longer
    writes.

A new uncontrolled writer therefore fails here, in CI, before it is merged.
"""

import ast
import os
import textwrap

import pytest

from groups import question_writers as w

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def kinds(source):
    return {site.kind for site in w.scan_source(textwrap.dedent(source), "x")}


# ═════════════════════════════════════════════════════════════
# What the scanner can see
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("source,kind", [
    ("Question.objects.create(title='t')", "MANAGER_CREATE"),
    ("Question.objects.bulk_create(rows)", "MANAGER_BULK_CREATE"),
    ("Question.objects.filter(pk=1).update(content='x')", "MANAGER_UPDATE"),
    ("Question.objects.using(a).filter(pk=1).update(status='X')",
     "MANAGER_UPDATE"),
    ("Question.objects.all().delete()", "MANAGER_DELETE"),
    ("Question.objects.update_or_create(title='t', defaults={})",
     "MANAGER_UPDATE_OR_CREATE"),
    ("Question.objects.get_or_create(title='t')", "MANAGER_GET_OR_CREATE"),
    ("Question(title='t').save()", "CONSTRUCTOR"),
    ("topic.question_set.create(title='t')", "RELATED_CREATE"),
    ("topic.question_set.all().delete()", "RELATED_DELETE"),
    ("anything.hidden_test_cases = []", "ASSIGN"),
    ("anything.trust_state = 'ORACLE_VERIFIED'", "ASSIGN"),
    ("setattr(row, 'boilerplate_code', {})", "SETATTR"),
    ("cursor.execute('UPDATE groups_question SET content = 1')", "RAW_SQL"),
    ("cursor.execute('delete from \"groups_question\" where id=1')", "RAW_SQL"),
    ("cursor.execute('INSERT INTO groups_question (title) VALUES (1)')",
     "RAW_SQL"),
])
def test_the_scanner_flags_every_write_form(source, kind):
    assert kind in kinds(source), (source, kinds(source))


@pytest.mark.parametrize("source,kind", [
    # Pre-audit blind spots (F13 audit): each reached the manager by a route
    # the scanner did not follow, so each was an invisible writer.
    ("from groups.models import Question as Q\nQ.objects.create(title='t')",
     "MANAGER_CREATE"),
    ("from groups import models\nmodels.Question.objects.create(title='t')",
     "MANAGER_CREATE"),
    ("apps.get_model('groups', 'Question').objects.update(content='x')",
     "MANAGER_UPDATE"),
    ("apps.get_model('groups.Question').objects.all().delete()",
     "MANAGER_DELETE"),
    ("getattr(Question, 'objects').update(content='x')", "MANAGER_UPDATE"),
    ("def f(question):\n"
     "    type(question).objects.filter(pk=1).update(content='x')",
     "MANAGER_UPDATE"),
    ("def f():\n    qs = Question.objects.all()\n    qs.update(content='x')",
     "MANAGER_UPDATE"),
    ("Model = Question\nModel.objects.bulk_update(rows, ['content'])",
     "MANAGER_BULK_UPDATE"),
])
def test_the_scanner_follows_every_route_to_the_manager(source, kind):
    assert kind in kinds(source), (source, kinds(source))


def test_a_save_on_a_name_bound_to_a_question_query_is_a_write():
    source = """
    def fix(pk):
        row = Question.objects.select_for_update().get(pk=pk)
        row.title = 'renamed'
        row.save()
    """
    found = kinds(source)
    assert "INSTANCE_SAVE" in found
    assert "ASSIGN" in found      # `title` on a name bound to a Question


def test_a_loop_over_questions_binds_the_loop_variable():
    source = """
    def fix():
        for item in Question.objects.all():
            item.content = 'x'
            item.save()
    """
    assert {"ASSIGN", "INSTANCE_SAVE"} <= kinds(source)


def test_a_question_parameter_is_recognised_by_name():
    assert "INSTANCE_SAVE" in kinds("""
    def restore(question):
        question.save(update_fields=['content'])
    """)


@pytest.mark.parametrize("source", [
    # A mastery row named `locked` (recompute_mastery) is not a question.
    """
    def repair(pk):
        locked = UserTopicMastery.objects.select_for_update().get(pk=pk)
        locked.reviews = 3
        locked.save()
    """,
    # A skill row (shadow) is not a question either.
    """
    def record(q_skill):
        q_skill.save()
    """,
    # Reading is not writing.
    "rows = list(Question.objects.filter(status='PUBLISHED'))",
    "count = Question.objects.count()",
    # Naming the table in prose is not SQL.
    "doc = 'the groups_question table holds the bank'",
])
def test_the_scanner_does_not_flag_look_alikes(source):
    assert w.scan_source(textwrap.dedent(source), "x") == []


def test_test_files_are_exempt_but_star_tests_commands_are_not():
    assert w.is_test_file("test_anything.py")
    assert w.is_test_file("tests.py")
    assert w.is_test_file("conftest.py")
    # These are COMMANDS. Treating them as tests hid two real writers.
    assert not w.is_test_file("remediate_hidden_tests.py")
    assert not w.is_test_file("expand_hidden_tests.py")


# ═════════════════════════════════════════════════════════════
# The repository, held to the registry
# ═════════════════════════════════════════════════════════════

@pytest.fixture(scope="module")
def inventory():
    return w.scan_repository(ROOT)


def _render(inventory, paths):
    lines = []
    for path in paths:
        for site in inventory.get(path, []):
            lines.append(f"  {path}:{site.line} {site.kind} {site.detail}")
    return "\n".join(lines)


def test_every_question_write_site_is_registered(inventory):
    unregistered = sorted(p for p in inventory if p not in w.REGISTRY)
    assert not unregistered, (
        "New Question write site(s) outside the registry. Route the write "
        "through a gated pipeline command (pre-image, column-scoped role, "
        "audit row) and register it in groups/question_writers.py:\n"
        + _render(inventory, unregistered))


def test_the_registry_names_no_file_without_a_write_site(inventory):
    stale = sorted(p for p in w.REGISTRY if p not in inventory)
    assert not stale, (
        f"registry entries with no remaining write site (remove them, so the "
        f"registry stays an exact inventory): {stale}")


def test_nothing_is_classified_unsafe_or_unknown():
    bad = {path: entry.classification for path, entry in w.REGISTRY.items()
           if entry.classification in (w.LEGACY_UNSAFE, w.UNKNOWN)}
    assert bad == {}


def test_every_pipeline_writer_carries_its_guardrails():
    missing = {}
    for path, entry in w.REGISTRY.items():
        if entry.classification != w.SAFE_PIPELINE_WRITER:
            continue
        with open(os.path.join(ROOT, path), encoding="utf-8") as handle:
            names = w.called_names(handle.read())
        absent = [g for g in entry.guardrails if g not in names]
        if absent:
            missing[path] = absent
    assert missing == {}, f"pipeline writers missing guardrails: {missing}"


def test_every_pipeline_writer_guardrail_set_is_non_empty():
    """A writer registered with no guardrails would pass the check above
    vacuously."""
    empty = [path for path, entry in w.REGISTRY.items()
             if entry.classification == w.SAFE_PIPELINE_WRITER
             and not entry.guardrails]
    assert empty == []


def test_every_pipeline_writer_save_is_column_scoped(inventory):
    """
    A pipeline writer's `.save()` on a question must name `update_fields`.
    A bare save writes every column, which is exactly the over-reach the
    column-scoped roles exist to refuse — this catches it before production
    does.
    """
    unscoped = []
    for path, entry in w.REGISTRY.items():
        if entry.classification != w.SAFE_PIPELINE_WRITER:
            continue
        save_lines = {s.line for s in inventory.get(path, [])
                      if s.kind == "INSTANCE_SAVE"}
        with open(os.path.join(ROOT, path), encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and node.lineno in save_lines
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "save"
                    and not any(k.arg == "update_fields"
                                for k in node.keywords)):
                unscoped.append(f"{path}:{node.lineno}")
    assert unscoped == []


# ═════════════════════════════════════════════════════════════
# The deleted writers stay deleted
# ═════════════════════════════════════════════════════════════

DELETED_COMMANDS = (
    "reseed_questions", "seed_problems", "seed_leetcode", "seed_data",
    "bulk_seed", "restore_questions", "backfill_boilerplate",
    "cleanup_question_bank",
)

DELETED_SCRIPTS = (
    "update_db.py", "update_db_pascal.py", "update_db_missing_ranges.py",
    "scripts/enrich_all.py", "scripts/add_two_numbers_seed.py",
    "scripts/fix_seed_data.py", "scripts/fix_add_two_numbers_wrapper.py",
    "scripts/clear_rows.py", "scripts/refactor_models.py",
    "scripts/test_judge.py", "scripts/test_judge2.py", "scripts/test_judge3.py",
)


@pytest.mark.parametrize("command", DELETED_COMMANDS)
def test_a_deleted_writer_command_is_not_registered(command):
    from django.core.management import get_commands

    assert command not in get_commands()


@pytest.mark.parametrize("path", DELETED_SCRIPTS)
def test_a_deleted_writer_script_does_not_exist(path):
    assert not os.path.exists(os.path.join(ROOT, path))


# ═════════════════════════════════════════════════════════════
# Version and evidence tables: one writer each (K2, audit F13)
# ═════════════════════════════════════════════════════════════

@pytest.fixture(scope="module")
def evidence_inventory():
    return w.scan_evidence_writers(ROOT)


@pytest.mark.parametrize("model", sorted(w.EVIDENCE_WRITERS))
def test_every_evidence_write_site_is_its_registered_writer(
        evidence_inventory, model):
    allowed = set(w.EVIDENCE_WRITERS[model][1])
    extra = sorted(set(evidence_inventory[model]) - allowed)
    assert not extra, (
        f"{model} is written outside its one writer: "
        + ", ".join(f"{p}:{s.line} {s.kind}"
                    for p in extra for s in evidence_inventory[model][p]))


@pytest.mark.parametrize("model", sorted(
    m for m, (_t, allowed) in w.EVIDENCE_WRITERS.items() if allowed))
def test_every_registered_evidence_writer_still_writes(
        evidence_inventory, model):
    stale = set(w.EVIDENCE_WRITERS[model][1]) - set(evidence_inventory[model])
    assert not stale, f"{model}: registry names {stale}, which no longer write"


@pytest.mark.parametrize("source", [
    "QuestionVersion.objects.create(question=q, number=2)",
    "from groups.models import QuestionVersion as V\nV.objects.create()",
    "Artifact(digest=d, content=c).save()",
    "cursor.execute('UPDATE groups_questionversion SET digest = 1')",
    "CertificationEvidence.objects.bulk_create(rows)",
])
def test_the_evidence_scanner_flags_an_unregistered_writer(source):
    model = next(m for m in w.EVIDENCE_WRITERS
                 if m in source or w.EVIDENCE_WRITERS[m][0] in source)
    sites = w.scan_model_writes(source, "groups/new_module.py", model,
                                w.EVIDENCE_WRITERS[model][0])
    assert sites, source


def test_reading_evidence_is_not_writing_it():
    source = ("rows = list(QuestionVersion.objects.filter(question=q))\n"
              "n = Artifact.objects.count()\n")
    assert w.scan_model_writes(source, "x", "QuestionVersion",
                               "groups_questionversion") == []
    assert w.scan_model_writes(source, "x", "Artifact", "groups_artifact") == []
