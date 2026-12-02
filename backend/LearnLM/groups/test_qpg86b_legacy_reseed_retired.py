"""
QP-G86b: the legacy `reseed_questions` command is retired.

QP-G86 refused LLM-made expected outputs by reading a provenance tag. The
independent review showed what a tag cannot settle:

  B1  untagged suites exist that an LLM wrote — the command itself before
      2026-08-11, and a request-time grading fallback before 2026-08-10 — so
      "no tag" is not evidence of review;
  B2  replacing a starter under a live suite changes what the stored answers
      mean, because every stored case is bound against the declared
      signature (reseed_authoring.py).

So the command writes nothing at all. It stays only as a compatibility entry
point: every invocation, with every legacy flag, is refused with a notice
naming the P2.7 workflow. It reads no question, calls no LLM and writes no
file.

Suite fixtures carry their origin honestly. None of them unlocks anything:

  ORIGIN_UNKNOWN   untagged, as every suite stored before tagging existed is;
                   an LLM may have written it
  LLM_UNVERIFIED   explicitly tagged `llm_unverified`
  EVIDENCED        the question was promoted: ORACLE_VERIFIED with a
                   verified_language, which is what `question_promote` records

Every placeholder fixture is one the legacy command would have selected.
Tests drive the real command against the local test database; the LLM entry
points are replaced by recording stand-ins that must never be called.
"""

import ast
import contextlib
import json
import pathlib
from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from groups import ai_services, reseed_authoring
from groups.management.commands import reseed_questions
from groups.models import (
    CodingPortal, OracleExecution, Question, QuestionApproval,
    QuestionPreImage, ReferenceSolution, RemediationAction, RemediationBatch,
    ReseedLedger, Topic,
)

COMMANDS_DIR = pathlib.Path(reseed_questions.__file__).parent
PLACEHOLDER = f"{Question.PLACEHOLDER_MARKER} the problem named in its title."
LANGUAGES = ("python", "javascript", "java", "c", "cpp")

#: Valid under the legacy generator's own validator, so the pre-retirement
#: command would have accepted and written them.
FIVE_STARTERS = {
    "python": "class Solution:\n    def solve(self, x: int) -> int:\n"
              "        pass\n",
    "java": "class Solution { public int solve(int x) { return 0; } }",
    "javascript": "class Solution {\n  solve(x) {\n    return 0;\n  }\n}\n",
    "c": "#include <stdio.h>\nint main(void) {\n    return 0;\n}\n",
    "cpp": "#include <iostream>\nint main() {\n    return 0;\n}\n",
}

#: What the (replaced) LLM would return — different starters in every
#: language, so any write would be visible.
LLM_STARTERS = {
    "python": "class Solution:\n    def solve(self, nums: list[int]) -> int:\n"
              "        pass\n",
    "java": "class Solution { public int solve(int[] nums) { return 1; } }",
    "javascript": "class Solution {\n  solve(nums) {\n    return 1;\n  }\n}\n",
    "c": "#include <stdio.h>\nint main(void) {\n    return 1;\n}\n",
    "cpp": "#include <iostream>\nint main() {\n    return 1;\n}\n",
}

STDIN_SENTINEL = "QPG86B-HIDDEN-STDIN-41ad"
ANSWER_SENTINEL = "QPG86B-HIDDEN-ANSWER-e07c"


def stored_suite(tag=None):
    cases = [{"stdin": f"{STDIN_SENTINEL}-{i}",
              "expected_output": f"{ANSWER_SENTINEL}-{i}"} for i in range(12)]
    if tag:
        for case in cases:
            case["source"] = tag
    return cases


KINDS = ("empty", "origin_unknown", "llm_unverified", "evidenced")
LEDGERS = (RemediationAction, RemediationBatch, QuestionPreImage, ReseedLedger,
           OracleExecution, QuestionApproval, ReferenceSolution)

#: Every flag the legacy command ever accepted. Each must reach the refusal
#: rather than an argument error, so old scripts get the notice.
LEGACY_ARGV = [
    [], ["--dry-run"], ["--limit", "3"], ["--topic", "QPG86b"],
    ["--delay", "0"], ["--failure-file", "FAILURE_FILE"],
    ["--retry-failed", "RETRY_FILE"],
]


@pytest.fixture
def topic(db):
    portal = CodingPortal.objects.create(name="QPG86b Portal")
    row, _ = Topic.objects.get_or_create(
        name="QPG86bTopic", defaults={"structure_type": "flat",
                                      "portal": portal})
    return row


def make(topic, kind, *, verified_in="python", content=PLACEHOLDER):
    fields = dict(title=f"Legacy {kind}", content=content, topic=topic,
                  base_difficulty=1200.0, boilerplate_code=dict(FIVE_STARTERS),
                  hidden_wrapper_code={}, execution_contract_version="v1")
    if kind == "empty":
        fields["hidden_test_cases"] = []
    elif kind == "origin_unknown":
        fields["hidden_test_cases"] = stored_suite()
    elif kind == "llm_unverified":
        fields["hidden_test_cases"] = stored_suite(
            reseed_questions.SOURCE_LLM_UNVERIFIED)
    elif kind == "evidenced":
        fields.update(hidden_test_cases=stored_suite(), status="PUBLISHED",
                      trust_state="ORACLE_VERIFIED",
                      verified_language=verified_in)
    else:
        raise AssertionError(kind)
    return Question.objects.create(**fields)


def bank(topic):
    return {kind: make(topic, kind) for kind in KINDS}


def snapshot(questions):
    return {q.pk: Question.objects.filter(pk=q.pk).values().get()
            for q in questions}


def ledger_counts():
    return {model.__name__: model.objects.count() for model in LEDGERS}


def eligibility(question):
    question.refresh_from_db()
    return {lang: question.adaptive_eligible_for(lang) for lang in LANGUAGES}


def llm_payload():
    return {
        "content": "<p>An LLM statement long enough for the old checks.</p>",
        "starter_code": dict(LLM_STARTERS),
        "hidden_test_cases": [{"stdin": f"llm-{i}", "expected_output": str(i)}
                              for i in range(12)],
    }


@contextlib.contextmanager
def recording_llm():
    """
    Replace every LLM entry point with a stand-in that returns a valid
    payload — so a command that still generated would also still write —
    and record each call. Patched at the source module, and at the command
    module too while it still imports the generator.
    """
    stand_in = MagicMock(return_value=llm_payload())
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(ai_services, "generate_full_question",
                                         stand_in))
        stack.enter_context(patch.object(ai_services, "generate_test_cases",
                                         stand_in))
        if hasattr(reseed_questions, "generate_full_question"):
            stack.enter_context(patch.object(
                reseed_questions, "generate_full_question", stand_in))
        yield stand_in


def invoke(*argv):
    """(refusal message or None, everything written to stdout/stderr)."""
    out = StringIO()
    try:
        call_command("reseed_questions", *argv, stdout=out, stderr=out)
    except CommandError as refused:
        return str(refused), out.getvalue()
    return None, out.getvalue()


def concrete(argv, tmp_path):
    return [str(tmp_path / "failures.json") if a == "FAILURE_FILE" else
            str(tmp_path / "retry.json") if a == "RETRY_FILE" else a
            for a in argv]


# ═════════════════════════════════════════════════════════════
# The refusal and the notice
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("argv", LEGACY_ARGV,
                         ids=["bare", "dry-run", "limit", "topic", "delay",
                              "failure-file", "retry-failed"])
def test_every_legacy_invocation_is_refused_with_the_notice(topic, tmp_path,
                                                            argv):
    bank(topic)
    (tmp_path / "retry.json").write_text(json.dumps([]))

    with recording_llm():
        refusal, _output = invoke(*concrete(argv, tmp_path))

    assert refusal is not None, "the retired command returned normally"
    assert "retired" in refusal.lower()


def test_the_notice_names_the_real_p27_workflow_in_order():
    """
    Only commands that exist, in the order their own docstrings give:
    artifacts offline, statement and signature through the orchestrator,
    contract, suite, Oracle, approval, promotion, status.
    """
    workflow = reseed_questions.P27_WORKFLOW
    assert workflow == ("reseed_generate", "reseed_orchestrate",
                        "reseed_contract", "expand_hidden_tests",
                        "oracle_execute", "question_approve",
                        "question_promote", "question_status")
    for name in workflow:
        assert (COMMANDS_DIR / f"{name}.py").is_file(), name
    notice = reseed_questions.RETIREMENT_NOTICE
    positions = [notice.index(name) for name in workflow]
    assert positions == sorted(positions)


# ═════════════════════════════════════════════════════════════
# Nothing is read, written or generated
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("mode", [(), ("--dry-run",)], ids=["live", "dry-run"])
def test_the_command_touches_the_database_not_at_all(topic, mode):
    bank(topic)

    with recording_llm(), CaptureQueriesContext(connection) as captured:
        invoke(*mode)

    assert captured.captured_queries == []


@pytest.mark.django_db
@pytest.mark.parametrize("mode", [(), ("--dry-run",)], ids=["live", "dry-run"])
@pytest.mark.parametrize("kind", KINDS)
def test_no_question_changes_whatever_its_suite_claims(topic, kind, mode):
    """
    The outcome does not depend on the suite's tag: an origin-unknown suite
    is treated no better than an `llm_unverified` one — and an evidenced one
    unlocks nothing either, because there is no write left to unlock.
    """
    question = make(topic, kind)
    before, counts = snapshot([question]), ledger_counts()

    with recording_llm():
        refusal, _output = invoke(*mode)

    assert snapshot([question]) == before
    assert ledger_counts() == counts
    assert refusal is not None


@pytest.mark.django_db
@pytest.mark.parametrize("mode", [(), ("--dry-run",)], ids=["live", "dry-run"])
def test_no_llm_is_ever_called(topic, mode):
    bank(topic)

    with recording_llm() as llm:
        invoke(*mode)

    llm.assert_not_called()


@pytest.mark.django_db
def test_no_file_is_written(topic, tmp_path):
    bank(topic)
    failures = tmp_path / "failures.json"

    with recording_llm():
        invoke("--failure-file", str(failures))
        invoke("--dry-run", "--failure-file", str(failures))

    assert not failures.exists()


# ═════════════════════════════════════════════════════════════
# Five languages: starters, status and trust are untouched
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("verified_in", LANGUAGES)
def test_every_language_keeps_its_starter_status_and_trust(topic,
                                                           verified_in):
    """
    A question promoted in ONE language beside an origin-unknown one, both
    carrying starters in all five. After the command: every starter in every
    language is the stored one, status and trust are as they were, and the
    verified language stays the only adaptive-eligible one — no language
    gains trust from another.
    """
    evidenced = make(topic, "evidenced", verified_in=verified_in)
    unknown = make(topic, "origin_unknown")
    eligible_before = {q.pk: eligibility(q) for q in (evidenced, unknown)}
    before = snapshot([evidenced, unknown])

    with recording_llm():
        invoke()

    assert snapshot([evidenced, unknown]) == before
    for question in (evidenced, unknown):
        question.refresh_from_db()
        assert question.boilerplate_code == FIVE_STARTERS
        assert eligibility(question) == eligible_before[question.pk]
    assert [lang for lang, ok in eligibility(evidenced).items() if ok] == [
        verified_in]
    assert not any(eligibility(unknown).values())


# ═════════════════════════════════════════════════════════════
# Repetition, the P2.7 path, and what the operator sees
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_repeated_runs_and_retries_change_nothing(topic, tmp_path):
    questions = list(bank(topic).values())
    before = snapshot(questions)
    retry = tmp_path / "retry.json"
    retry.write_text(json.dumps([{"id": q.pk, "title": q.title, "reason": "x"}
                                 for q in questions]))

    with recording_llm() as llm:
        for _ in range(3):
            invoke()
        invoke("--retry-failed", str(retry))

    assert snapshot(questions) == before
    llm.assert_not_called()


@pytest.mark.django_db
def test_a_placeholder_stays_a_p27_authoring_candidate(topic):
    question = make(topic, "empty")
    assert reseed_authoring.statement_blockers(question) == []

    with recording_llm():
        invoke()

    question.refresh_from_db()
    assert reseed_authoring.statement_blockers(question) == []


@pytest.mark.django_db
@pytest.mark.parametrize("mode", [(), ("--dry-run",)], ids=["live", "dry-run"])
def test_the_notice_carries_no_hidden_data_or_secret_names(topic, caplog,
                                                           mode):
    bank(topic)

    with recording_llm(), caplog.at_level("DEBUG"):
        refusal, output = invoke(*mode)

    seen = (refusal or "") + output + caplog.text
    assert STDIN_SENTINEL not in seen and ANSWER_SENTINEL not in seen
    for secret_name in ("GEMINI_API_KEY", "GROQ_API_KEY", "JUDGE0_API_KEY"):
        assert secret_name not in seen


# ═════════════════════════════════════════════════════════════
# Structural: the module holds no write and no LLM capability
# ═════════════════════════════════════════════════════════════

#: Calls that write a row, a table or a file, or run another command.
WRITE_CALLS = frozenset({
    "save", "update", "create", "get_or_create", "update_or_create",
    "bulk_create", "bulk_update", "delete", "execute", "executemany", "raw",
    "write_text", "write_bytes", "open", "call_command", "atomic",
})


def _module_tree():
    return ast.parse(pathlib.Path(reseed_questions.__file__)
                     .read_text(encoding="utf-8"))


def test_the_command_module_imports_no_llm_and_no_write_machinery():
    imported = set()
    for node in ast.walk(_module_tree()):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported |= {alias.name for alias in node.names}
    for forbidden in ("groups.ai_services", "generate_full_question",
                      "generate_test_cases", "transaction", "connection",
                      "call_command"):
        assert forbidden not in imported, forbidden


def test_the_command_module_makes_no_write_call():
    calls = set()
    for node in ast.walk(_module_tree()):
        if isinstance(node, ast.Call):
            func = node.func
            name = (func.attr if isinstance(func, ast.Attribute) else
                    func.id if isinstance(func, ast.Name) else None)
            if name in WRITE_CALLS:
                calls.add(name)
    assert calls == set()


#: Commands that write or verify grading truth through an approved path,
#: and the P2.7 authoring commands. None may route through the legacy one.
APPROVED_AND_P27_COMMANDS = (
    "remediate_hidden_tests", "expand_hidden_tests", "rotate_suite",
    "remediate_inputs", "oracle_execute", "question_approve",
    "question_promote", "question_status", "reseed_generate",
    "reseed_orchestrate", "reseed_statement", "declare_signature",
    "reseed_contract",
)


@pytest.mark.parametrize("name", APPROVED_AND_P27_COMMANDS)
def test_approved_and_p27_paths_never_route_through_the_legacy_command(name):
    tree = ast.parse((COMMANDS_DIR / f"{name}.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported |= {alias.name for alias in node.names}
    assert not any("reseed_questions" in item for item in imported)
