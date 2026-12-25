"""
QP-G88: historical writer protection (GR-98, GR-100, GR-108, GR-109) and the
GR-97 census (prepared, never run against production).

Local/synthetic database only. No LLM provider is constructed (the one
command that would call one is stubbed and must not reach the stub), and no
production alias is used.

The per-command runtime tests for the reviewed writers live beside each
command's own tests (`test_remediate_hidden_tests`, `test_rotate_suite`,
`test_remediate_inputs`, `test_remediate_statement`,
`test_expand_hidden_tests`). This file holds what is shared: the choke point
every reviewed writer passes through, the retired writers, the inventory that
keeps new writers from appearing unreviewed, and the census.
"""

import ast
import json
import pathlib
import uuid
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from groups import pre_image
from groups.conftest import make_verified, tainted
from groups.management.commands import _preimage_ops as ops
from groups.models import (
    CodingPortal, Question, RemediationAction, RemediationBatch, Topic,
)

GROUPS = pathlib.Path(pre_image.__file__).parent
COMMANDS = GROUPS / "management" / "commands"
BACKEND = GROUPS.parent
CASES = [{"stdin": "1\n", "expected_output": "1"},
         {"stdin": "2\n", "expected_output": "2"}]


@pytest.fixture
def staff(db):
    return get_user_model().objects.create_user(
        username="g88-op", password="pw", email="g88@example.com",
        is_staff=True)


@pytest.fixture
def topic(db):
    portal = CodingPortal.objects.create(name="G88 Portal")
    row, _ = Topic.objects.get_or_create(
        name="G88Topic", defaults={"structure_type": "flat", "portal": portal})
    return row


def make(topic, pk, **fields):
    defaults = dict(id=pk, title=f"G88 {pk}", content="A real statement.",
                    topic=topic, base_difficulty=1200.0,
                    boilerplate_code={"python": "class Solution:\n"
                                                "    def solve(self, x: int):"
                                                "\n        pass\n"},
                    hidden_test_cases=json.loads(json.dumps(CASES)),
                    hidden_wrapper_code={}, execution_contract_version="v1")
    defaults.update(fields)
    return Question.objects.create(**defaults)


def frozen(question, staff, key):
    batch = RemediationBatch.objects.create(batch_key=key, purpose="g88",
                                            created_by=staff)
    pre_image.capture(batch, question, staff)
    pre_image.freeze(batch, staff)
    return batch


# ═════════════════════════════════════════════════════════════
# The choke point: pre_image.record_action (GR-108, GR-98)
# ═════════════════════════════════════════════════════════════

ALL_CLASSES = [value for value, _label in RemediationAction.CLASS_CHOICES]
#: Classes that do NOT change graded content: a trusted question may still
#: be demoted, moved between statuses, rolled back or reviewed.
NON_CONTENT = {"TRUST_DEMOTION", "STATUS_TRANSITION", "ROLLBACK",
               "MANUAL_REVIEW"}
#: Classes whose write lands in `hidden_test_cases`.
SUITE_WRITES = {"HIDDEN_TEST_REPAIR", "EXPECTED_OUTPUT_REPAIR", "INPUT_REPAIR",
                "SUITE_EXPANSION", "COMPLETE_REBUILD"}


@pytest.mark.django_db
@pytest.mark.parametrize("action_class", ALL_CLASSES)
def test_a_trusted_question_records_no_content_action(topic, staff,
                                                      action_class):
    """
    Every reviewed writer records its action INSIDE its write transaction,
    after the write. Refusing here rolls the write back, whichever writer it
    is — including the ones without a runtime test of their own.
    """
    question = make(topic, 9960)
    batch = frozen(question, staff, f"g88-{action_class.lower()}")
    make_verified(question)
    if action_class in NON_CONTENT:
        pre_image.record_action(batch, question, action_class, staff)
        return
    with pytest.raises(CommandError, match=r"ORACLE_VERIFIED.*demote"):
        pre_image.record_action(batch, question, action_class, staff)
    assert not RemediationAction.objects.filter(question=question).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("action_class", ALL_CLASSES)
def test_a_suite_write_may_not_leave_an_llm_proposed_case(topic, staff,
                                                          action_class):
    question = make(topic, 9961)
    batch = frozen(question, staff, f"g88-taint-{action_class.lower()}")
    Question.objects.filter(pk=question.pk).update(
        hidden_test_cases=tainted(CASES))
    if action_class not in SUITE_WRITES:
        pre_image.record_action(batch, question, action_class, staff)
        return
    with pytest.raises(CommandError, match="llm_unverified"):
        pre_image.record_action(batch, question, action_class, staff)


def test_there_is_one_definition_of_the_llm_tag():
    """The retired generator that also defined it was deleted by D-core
    (QP-G89); stored suites still carry the value, so it is pinned."""
    assert pre_image.SOURCE_LLM_UNVERIFIED_TAG == "llm_unverified"
    assert tainted([{"stdin": "1", "expected_output": "1"}])[0]["source"] \
        == pre_image.SOURCE_LLM_UNVERIFIED_TAG


def test_the_content_classes_are_exactly_the_non_exempt_ones():
    assert pre_image.GRADED_CONTENT_CLASSES == frozenset(ALL_CLASSES) - \
        NON_CONTENT
    assert pre_image.SUITE_WRITE_CLASSES == frozenset(SUITE_WRITES)


# ═════════════════════════════════════════════════════════════
# Deleted writers (GR-98, GR-100; QP-G89)
# ═════════════════════════════════════════════════════════════
#
# QP-G88 retired these in place; D-core deleted them, and QP-G89 took the
# deletion: a deleted writer cannot run at all, which is stronger than one
# that refuses. D-core's own `test_question_writer_guard` and
# `common/test_destructive_seed_guard` assert the files are gone; these are
# BEHAVIOURAL witnesses that calling one now changes nothing.

#: Every legacy command that wrote question content without review.
DELETED_COMMANDS = ("reseed_questions", "seed_problems", "seed_leetcode",
                    "backfill_boilerplate", "seed_data", "bulk_seed",
                    "restore_questions", "cleanup_question_bank")

#: The scripts that wrote question content (or learner history) against the
#: DEFAULT alias — production in this repository — with no pre-image, role
#: gate or audit.
DELETED_SCRIPTS = ("update_db.py", "update_db_missing_ranges.py",
                   "update_db_pascal.py", "scripts/add_two_numbers_seed.py",
                   "scripts/enrich_all.py",
                   "scripts/fix_add_two_numbers_wrapper.py",
                   "scripts/fix_seed_data.py", "scripts/clear_rows.py")


@pytest.mark.django_db
@pytest.mark.parametrize("command", DELETED_COMMANDS)
def test_a_deleted_writer_is_an_unknown_command_and_changes_nothing(
        topic, command, monkeypatch):
    """A trusted question beside it keeps every byte; no query runs and no
    LLM entry point is reached (patched at its SOURCE module)."""
    from groups import ai_services

    question = make(topic, 9962, title="Remove Element")
    make_verified(question)
    before = pre_image.question_state(question)
    count = Question.objects.count()
    calls = []
    for name in ("generate_starter_stubs", "generate_full_question"):
        monkeypatch.setattr(ai_services, name,
                            lambda *a, **k: calls.append(1) or {})
    with CaptureQueriesContext(connection) as queries:
        with pytest.raises(CommandError, match="Unknown command"):
            call_command(command, stdout=StringIO())
    assert len(queries) == 0
    assert calls == []
    question.refresh_from_db()
    assert pre_image.question_state(question) == before
    assert Question.objects.count() == count
    assert not (COMMANDS / f"{command}.py").exists()


@pytest.mark.parametrize("script", DELETED_SCRIPTS)
def test_a_deleted_script_is_gone(script):
    assert not (BACKEND / script).exists(), script


# ═════════════════════════════════════════════════════════════
# The writer inventory: no question writer goes unreviewed again
# ═════════════════════════════════════════════════════════════

GRADED_FIELDS = {"content", "hidden_test_cases", "boilerplate_code",
                 "hidden_wrapper_code", "execution_contract_version"}
FIELD_CONSTANTS = {"REPAIRABLE_FIELD", "AUTHORED_FIELD", "DECLARED_FIELD"}


def _writes_question_content(source):
    """Whether a module writes a graded Question field, by any spelling."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Attribute) and \
                        target.attr in GRADED_FIELDS:
                    return True
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name == "setattr" and len(node.args) >= 2 and (
                    (isinstance(node.args[1], ast.Name)
                     and node.args[1].id in FIELD_CONSTANTS)
                    or (isinstance(node.args[1], ast.Constant)
                        and node.args[1].value in GRADED_FIELDS)):
                return True
            if name in ("update", "update_or_create", "bulk_update") and any(
                    keyword.arg in GRADED_FIELDS or keyword.arg == "defaults"
                    for keyword in node.keywords):
                return True
    return False


#: Every module that writes graded question content, and why it may.
#:   REVIEWED   pre-image + role gates + `record_action` inside the write
#:              transaction (so the QP-G88 choke point applies)
#:   LIBRARY    returns a value or restores a captured state; called only by
#:              a REVIEWED command
#:   NOT_GRADED the scanner's pattern matches, but what is written is not a
#:              graded Question field (each one read and recorded here)
#: QP-G89: the CREATES and RETIRED kinds are gone with their files (D-core
#: deleted them; see DELETED_COMMANDS / DELETED_SCRIPTS above). No module
#: in the merged tree creates placeholder questions any more.
WRITER_INVENTORY = {
    # `REPAIRABLE_FIELD = "status"`: a reviewed status transition.
    "groups/management/commands/question_status.py": "NOT_GRADED",
    # A task-heartbeat row's `defaults`, not a Question.
    "common/models.py": "NOT_GRADED",
    # `_Row.execution_contract_version`: an in-memory value object.
    "groups/deliverability.py": "NOT_GRADED",
    # `report.execution_contract_version`: an Oracle report object.
    "groups/oracle_pipeline.py": "NOT_GRADED",
    "groups/management/commands/declare_signature.py": "REVIEWED",
    "groups/management/commands/expand_hidden_tests.py": "REVIEWED",
    "groups/management/commands/input_repair_pilot.py": "REVIEWED",
    "groups/management/commands/migrate_contract_v2.py": "REVIEWED",
    "groups/management/commands/remediate_boilerplate.py": "REVIEWED",
    "groups/management/commands/remediate_contract.py": "REVIEWED",
    "groups/management/commands/remediate_hidden_tests.py": "REVIEWED",
    "groups/management/commands/remediate_inputs.py": "REVIEWED",
    "groups/management/commands/remediate_statement.py": "REVIEWED",
    "groups/management/commands/reseed_contract.py": "REVIEWED",
    "groups/management/commands/reseed_statement.py": "REVIEWED",
    "groups/management/commands/rotate_suite.py": "REVIEWED",
    "groups/pre_image.py": "LIBRARY",
}


def _candidate_modules():
    for path in sorted(BACKEND.rglob("*.py")):
        relative = path.relative_to(BACKEND).as_posix()
        if (relative.startswith(".venv") or "/migrations/" in relative
                or "/test_" in relative or relative.startswith("test_")
                or relative.endswith(("tests.py", "conftest.py"))):
            continue
        yield relative, path


def test_every_question_content_writer_is_in_the_inventory():
    found = {relative for relative, path in _candidate_modules()
             if _writes_question_content(path.read_text(encoding="utf-8"))}
    unlisted = found - set(WRITER_INVENTORY)
    assert not unlisted, f"unreviewed question writers: {sorted(unlisted)}"


@pytest.mark.parametrize("relative", sorted(
    module for module, kind in WRITER_INVENTORY.items() if kind == "REVIEWED"))
def test_every_reviewed_writer_uses_the_pre_image_and_the_choke_point(
        relative):
    source = (BACKEND / relative).read_text(encoding="utf-8")
    assert "require_pre_image" in source, relative
    assert "record_action(" in source, relative
    assert "require_content_writable(" in source, relative


def test_every_inventoried_writer_exists_and_has_a_known_kind():
    for relative, kind in WRITER_INVENTORY.items():
        assert (BACKEND / relative).is_file(), relative
        assert kind in ("REVIEWED", "LIBRARY", "NOT_GRADED"), relative


# ═════════════════════════════════════════════════════════════
# GR-97: the historical census — prepared, local only
# ═════════════════════════════════════════════════════════════

@pytest.fixture
def census_bank(topic, staff):
    """One question of every origin class the census distinguishes."""
    rows = {
        "empty": make(topic, 9970, hidden_test_cases=[]),
        "placeholder": make(topic, 9971, hidden_test_cases=[],
                            content=f"<p>{Question.PLACEHOLDER_MARKER} x</p>"),
        "llm": make(topic, 9972, hidden_test_cases=tainted(CASES)),
        "unknown": make(topic, 9973),
        "examples": make(topic, 9974, content="<h3>Example</h3><p>1</p>"),
    }
    return rows


#: The tables the census reads (HISTORICAL_CENSUS_RUNBOOK.md §3).
CENSUS_READS = ("groups_question", "groups_referencesolution",
                "groups_oracleexecution", "groups_questionapproval",
                "groups_remediationaction")


def _census(tmp_path, *argv, as_superuser=False):
    """
    Run the census. Since QP-G96 (D96-01) its role gates run on EVERY
    target, so by default it runs as a SELECT-only role for the duration.
    `SET LOCAL SESSION AUTHORIZATION`, not `SET ROLE`: since Agent F's F-03
    the gate also checks session_user, and a superuser session that merely
    SET ROLE could return to the superuser. CREATE ROLE is transactional,
    so nothing survives the test. `as_superuser` keeps the test database's
    owner, for the tests that need a writable connection.
    """
    out = tmp_path / "census.json"
    if not as_superuser:
        role = f"g88census_{uuid.uuid4().hex[:8]}"
        with connection.cursor() as cursor:
            cursor.execute(f'CREATE ROLE "{role}" NOLOGIN')
            for table in CENSUS_READS:
                cursor.execute(f'GRANT SELECT ON {table} TO "{role}"')
            cursor.execute(f'SET LOCAL SESSION AUTHORIZATION "{role}"')
    try:
        call_command("historical_content_census", "--json-out", str(out),
                     *argv, stdout=StringIO())
    finally:
        if not as_superuser:
            with connection.cursor() as cursor:
                cursor.execute("RESET SESSION AUTHORIZATION")
    return json.loads(out.read_text(encoding="utf-8"))


#: Transaction control the census may send around its reads (QP-G96,
#: D96-04): a READ ONLY savepoint inside the test's transaction, rolled
#: back. None of these writes anything.
TRANSACTION_CONTROL = {"SAVEPOINT", "RELEASE", "ROLLBACK", "SET", "RESET",
                       "CREATE", "GRANT"}


@pytest.mark.django_db
def test_the_census_reads_and_never_writes(census_bank, tmp_path):
    with CaptureQueriesContext(connection) as queries:
        _census(tmp_path)
    sql = [q["sql"].strip() for q in queries]
    statements = [s.split()[0].upper() for s in sql]
    data = [s for s in statements if s not in TRANSACTION_CONTROL]
    assert data and set(data) == {"SELECT"}, set(statements)
    # The only CREATE/GRANT/SET are the helper's own throwaway read-only
    # role and the census's READ ONLY transaction; never a data write.
    for statement in sql:
        head = statement.split()[0].upper()
        if head in ("CREATE", "GRANT"):
            assert "g88census_" in statement, statement
            assert head == "CREATE" or statement.upper().startswith(
                "GRANT SELECT ON "), statement
        if head == "SET":
            assert statement.upper() in (
                "SET TRANSACTION READ ONLY",
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY",
            ) or statement.upper().startswith(
                "SET LOCAL SESSION AUTHORIZATION "), statement


@pytest.mark.django_db
def test_the_census_classifies_each_origin(census_bank, tmp_path):
    from groups import historical_census

    doc = _census(tmp_path)
    assert historical_census.validate_evidence(doc) == []
    by_id = {row["question_id"]: row for row in doc["questions"]}
    assert by_id[9970]["suite_origin"] == "EMPTY"
    assert by_id[9971]["placeholder"] is True
    assert by_id[9972]["suite_origin"] == "LLM_UNVERIFIED"
    assert by_id[9972]["llm_unverified_cases"] == 1
    assert by_id[9973]["suite_origin"] == "ORIGIN_UNKNOWN"
    assert by_id[9974]["statement_has_examples"] is True
    assert doc["summary"]["by_suite_origin"]["LLM_UNVERIFIED"] == 1
    assert doc["summary"]["questions"] == len(doc["questions"])


@pytest.mark.django_db
def test_the_census_reports_servable_and_trusted_tainted_questions(
        census_bank, tmp_path):
    make_verified(census_bank["llm"])
    doc = _census(tmp_path)
    row = next(r for r in doc["questions"] if r["question_id"] == 9972)
    assert row["servable"] is True
    assert row["trust_state"] == "ORACLE_VERIFIED"
    assert doc["summary"]["trusted_with_llm_unverified_cases"] == 1
    assert doc["summary"]["servable_with_llm_unverified_cases"] == 1


@pytest.mark.django_db
def test_the_census_counts_only_servable_untraceable_suites(
        census_bank, topic, tmp_path):
    """A placeholder that still holds cases is untraceable but never served;
    the figure GR-97 needs is the SERVED untraceable suites."""
    make(topic, 9975, content=f"<p>{Question.PLACEHOLDER_MARKER} x</p>")
    doc = _census(tmp_path)
    row = next(r for r in doc["questions"] if r["question_id"] == 9975)
    assert (row["suite_origin"], row["servable"]) == ("ORIGIN_UNKNOWN", False)
    unknown = [r for r in doc["questions"]
               if r["suite_origin"] == "ORIGIN_UNKNOWN"]
    assert doc["summary"]["by_suite_origin"]["ORIGIN_UNKNOWN"] == len(unknown)
    assert doc["summary"]["servable_origin_unknown"] == \
        sum(r["servable"] for r in unknown) == len(unknown) - 1


@pytest.mark.django_db
def test_the_census_refuses_production_without_explicit_authorization(
        census_bank, tmp_path, monkeypatch):
    monkeypatch.setattr(
        ops, "describe_target",
        lambda alias: {"database": "neondb", "role": "learnlm_census_ro",
                       "server_version": "17", "is_production": True})
    with pytest.raises(CommandError, match="not authorized"):
        _census(tmp_path)


@pytest.mark.django_db
def test_the_census_refuses_a_writable_production_connection(
        census_bank, tmp_path, monkeypatch):
    """Even with the flag, a production connection must hold no write."""
    monkeypatch.setattr(
        ops, "describe_target",
        lambda alias: {"database": "neondb", "role": "postgres",
                       "server_version": "17", "is_production": True})
    with pytest.raises(CommandError, match="no write privilege"):
        _census(tmp_path, "--production-read-authorized", as_superuser=True)


def test_the_evidence_schema_file_matches_the_validator():
    from groups import historical_census

    schema = json.loads(historical_census.SCHEMA_PATH.read_text(
        encoding="utf-8"))
    assert schema["properties"]["schema_version"]["const"] == \
        historical_census.SCHEMA_VERSION
    assert set(schema["required"]) == set(historical_census.REQUIRED_TOP)
    row = schema["properties"]["questions"]["items"]
    assert set(row["required"]) == set(historical_census.ROW_FIELDS)
