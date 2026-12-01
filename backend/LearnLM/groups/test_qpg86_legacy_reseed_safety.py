"""
QP-G86: the legacy `reseed_questions` command can never create executable
grading truth from an LLM.

The rule: an LLM-generated expected output never becomes grading truth.
Expected outputs come from an approved reference executed through the Oracle,
or from a reviewed, ledgered repair — never from this command, whose only
source of cases is `generate_full_question`.

Before QP-G86 the command armed every question with an empty suite in the same
atomic save as its statement and starter, tagging each case `llm_unverified`.
Those questions then left the placeholder filter and became servable practice
whose grading truth no one had executed.

These tests drive the REAL command (`call_command`) against the local test
database, with only the LLM call replaced, and assert the database before and
after: the question row, its suite, and every ledger and evidence table. All
values are synthetic. Nothing here contacts an LLM or Judge0.
"""

import ast
import json
import pathlib
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from groups import coding_views, reseed_authoring
from groups.management.commands import reseed_questions
from groups.models import (
    CodingPortal, OracleExecution, Question, QuestionApproval,
    QuestionPreImage, ReferenceSolution, RemediationAction, RemediationBatch,
    ReseedLedger, Topic,
)

GENERATOR = "groups.management.commands.reseed_questions.generate_full_question"
PY_OK = "class Solution:\n    def solve(self, x: int) -> int:\n        pass\n"
JAVA_OK = "class Solution { public int solve(int x) { return 0; } }"
PLACEHOLDER = f"{Question.PLACEHOLDER_MARKER} the problem named in its title."

#: Values no output, log line or failure record may ever contain.
STDIN_SENTINEL = "QPG86-HIDDEN-STDIN-7f3a"
ANSWER_SENTINEL = "QPG86-HIDDEN-ANSWER-9c1d"

#: A suite an operator wrote through an approved, ledgered path. It carries
#: no `source` tag, exactly like the bank's existing reviewed suites.
REVIEWED_SUITE = [{"stdin": f"r{i}", "expected_output": f"a{i}"}
                  for i in range(12)]

LEDGERS = (RemediationAction, RemediationBatch, QuestionPreImage, ReseedLedger,
           OracleExecution, QuestionApproval, ReferenceSolution)


def llm_payload(*, source=None, n_cases=12, starter=None):
    """What `generate_full_question` returns: statement, starters, cases."""
    cases = []
    for i in range(n_cases):
        case = {"stdin": f"{STDIN_SENTINEL}-{i}",
                "expected_output": f"{ANSWER_SENTINEL}-{i}"}
        if source is not None:
            case["source"] = source
        cases.append(case)
    return {
        "content": "<p>A statement long enough to pass the length check.</p>",
        "starter_code": starter or {"python": PY_OK},
        "hidden_test_cases": cases,
    }


@pytest.fixture
def topic(db):
    portal = CodingPortal.objects.create(name="QPG86 Portal")
    row, _ = Topic.objects.get_or_create(
        name="QPG86Topic", defaults={"structure_type": "flat", "portal": portal})
    return row


def placeholder_question(topic, *, cases=None, boilerplate=None, pk=None):
    fields = dict(title="Legacy Reseed Target", content=PLACEHOLDER,
                  topic=topic, base_difficulty=1200.0,
                  boilerplate_code=boilerplate if boilerplate is not None
                  else {"java": JAVA_OK},
                  hidden_test_cases=cases if cases is not None else [])
    if pk is not None:
        fields["id"] = pk
    return Question.objects.create(**fields)


def snapshot(question):
    """Every concrete column of the row, as stored."""
    return Question.objects.filter(pk=question.pk).values().get()


def ledger_counts():
    return {model.__name__: model.objects.count() for model in LEDGERS}


def run(*args, payload=None, side_effect=None, failure_file=None):
    """The real command, with only the LLM call replaced. Returns output."""
    out = StringIO()
    argv = ["reseed_questions", "--delay", "0"]
    if failure_file is not None:
        argv += ["--failure-file", str(failure_file)]
    with patch(GENERATOR) as generator:
        if side_effect is not None:
            generator.side_effect = side_effect
        else:
            generator.return_value = payload if payload is not None \
                else llm_payload()
        call_command(*argv, *args, stdout=out, stderr=out)
    return out.getvalue()


def writes(captured):
    return [q["sql"] for q in captured.captured_queries
            if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE",
                                                     "DELETE"))]


def refusal(cases, existing=()):
    """The pure decision, through the module's public entry point."""
    return reseed_questions.grading_truth_refusal(list(existing), cases)


# ═════════════════════════════════════════════════════════════
# 1–2. LLM expected outputs are refused and never persisted
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_llm_generated_expected_outputs_are_refused(topic, tmp_path):
    question = placeholder_question(topic)
    before = snapshot(question)

    output = run(failure_file=tmp_path / "failures.json")

    assert snapshot(question) == before
    assert "REFUSED" in output and reseed_questions.LLM_EXPECTED_OUTPUT in output
    record = json.loads((tmp_path / "failures.json").read_text())
    assert record == [{"id": question.pk, "title": "Legacy Reseed Target",
                       "reason": f"refused: {reseed_questions.LLM_EXPECTED_OUTPUT}"}]


@pytest.mark.django_db
def test_llm_unverified_cases_are_never_persisted_by_any_entry_point(topic):
    question = placeholder_question(topic)

    run()
    with pytest.raises(reseed_questions.GradingTruthRefused):
        reseed_questions.Command()._save_question(
            question, llm_payload(), "new content")

    for row in Question.objects.all():
        for case in row.hidden_test_cases or []:
            assert case.get("source") != reseed_questions.SOURCE_LLM_UNVERIFIED
    question.refresh_from_db()
    assert question.hidden_test_cases == []


def test_the_llm_tag_is_refused_whatever_the_model_claims():
    """The model cannot launder its output by claiming a provenance."""
    spoofed = reseed_questions.tag_unverified(
        llm_payload(source="oracle_verified")["hidden_test_cases"])

    code, _reason = refusal(spoofed)

    assert code == reseed_questions.LLM_EXPECTED_OUTPUT


# ═════════════════════════════════════════════════════════════
# 3–4. Missing and unknown provenance fail closed
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("case", [
    {"stdin": "1", "expected_output": "1"},
    {"stdin": "1", "expected_output": "1", "source": None},
    {"stdin": "1", "expected_output": "1", "source": ""},
    {"stdin": "1", "expected_output": "1", "source": "   "},
    {"stdin": "1", "expected_output": "1", "source": 7},
    "not a case",
])
def test_missing_provenance_fails_closed(case):
    code, _reason = refusal([case])

    assert code == reseed_questions.PROVENANCE_MISSING


@pytest.mark.parametrize("source", ["oracle", "oracle_verified",
                                    "reviewer_approved", "human", "operator"])
def test_unknown_provenance_fails_closed(source):
    """
    No provenance is allow-listed: this command has no route to reviewed or
    Oracle-derived outputs, so a value claiming either is unverifiable here.
    """
    code, _reason = refusal([{"stdin": "1", "expected_output": "1",
                              "source": source}])

    assert code == reseed_questions.PROVENANCE_UNKNOWN


def test_no_cases_at_all_is_refused():
    code, _reason = refusal([])

    assert code == reseed_questions.NO_CASES


@pytest.mark.django_db
@pytest.mark.parametrize("source,code", [
    (None, "PROVENANCE_MISSING"),
    ("oracle_verified", "PROVENANCE_UNKNOWN"),
])
def test_untagged_or_spoofed_cases_are_refused_even_if_tagging_regresses(
        topic, source, code):
    """
    If `tag_unverified` were ever bypassed, the cases would reach the save
    with no tag, or with whatever the model claimed. Both still fail closed.
    """
    question = placeholder_question(topic)
    before = snapshot(question)

    with patch.object(reseed_questions, "tag_unverified", lambda cases: cases):
        output = run(payload=llm_payload(source=source))

    assert snapshot(question) == before
    assert code in output


# ═════════════════════════════════════════════════════════════
# 5. No database write before the refusal
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_refusal_issues_no_write_statement_at_all(topic):
    question = placeholder_question(topic)
    before, counts = snapshot(question), ledger_counts()

    with CaptureQueriesContext(connection) as captured:
        run()

    assert writes(captured) == []
    assert snapshot(question) == before
    assert ledger_counts() == counts


@pytest.mark.django_db
def test_save_question_refuses_before_saving_anything(topic):
    question = placeholder_question(topic, boilerplate={"python": PY_OK})
    before = snapshot(question)

    with CaptureQueriesContext(connection) as captured, \
            patch.object(Question, "save") as save:
        with pytest.raises(reseed_questions.GradingTruthRefused) as refused:
            reseed_questions.Command()._save_question(
                question, llm_payload(starter={"java": JAVA_OK}),
                "new content")

    save.assert_not_called()
    assert writes(captured) == []
    assert refused.value.code == reseed_questions.LLM_EXPECTED_OUTPUT
    assert snapshot(question) == before


# ═════════════════════════════════════════════════════════════
# 6. Dry-run never writes
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("cases", [[], REVIEWED_SUITE])
def test_dry_run_never_writes(topic, cases):
    question = placeholder_question(topic, cases=list(cases))
    before, counts = snapshot(question), ledger_counts()

    with CaptureQueriesContext(connection) as captured:
        output = run("--dry-run")

    assert writes(captured) == []
    assert snapshot(question) == before
    assert ledger_counts() == counts
    if cases:
        assert "[DRY RUN] Would update" in output
    else:
        assert "[DRY RUN] Would REFUSE" in output


# ═════════════════════════════════════════════════════════════
# 7–9. What still works: reviewed suites, statements and starters
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_statement_and_starter_still_generate_over_a_reviewed_suite(topic):
    """
    A question whose suite came through an approved path asks for no
    expected-output persistence, so the authoring half still runs: statement
    and starter are written, the suite is left byte-identical, and the
    hidden-test column is not even in the write.
    """
    question = placeholder_question(topic, cases=list(REVIEWED_SUITE),
                                    boilerplate={"java": JAVA_OK})

    with CaptureQueriesContext(connection) as captured:
        output = run()

    question.refresh_from_db()
    assert Question.PLACEHOLDER_MARKER not in question.content
    assert question.boilerplate_code == {"java": JAVA_OK, "python": PY_OK}
    assert question.hidden_test_cases == REVIEWED_SUITE
    updates = [sql for sql in writes(captured) if "groups_question" in sql]
    assert len(updates) == 1 and "hidden_test_cases" not in updates[0]
    assert "Updated" in output


@pytest.mark.django_db
def test_save_question_writes_only_statement_and_starter(topic):
    question = placeholder_question(topic, cases=list(REVIEWED_SUITE))

    with patch.object(Question, "save", autospec=True) as save:
        reseed_questions.Command()._save_question(
            question, llm_payload(), "new content")

    assert save.call_count == 1
    assert sorted(save.call_args.kwargs["update_fields"]) == [
        "boilerplate_code", "content"]


#: Commands that write or verify grading truth through an approved path,
#: and the P2.7 authoring commands. None may route through the legacy
#: command — so QP-G86 cannot change what they accept.
APPROVED_AND_P27_COMMANDS = (
    "remediate_hidden_tests", "expand_hidden_tests", "rotate_suite",
    "remediate_inputs", "oracle_execute", "question_approve",
    "question_promote", "reseed_generate", "reseed_orchestrate",
    "reseed_statement", "declare_signature", "reseed_contract",
)


@pytest.mark.parametrize("name", APPROVED_AND_P27_COMMANDS)
def test_approved_and_p27_paths_never_route_through_the_legacy_command(name):
    path = (pathlib.Path(reseed_questions.__file__).parent / f"{name}.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported |= {alias.name for alias in node.names}
    assert not any("reseed_questions" in name for name in imported)


# ═════════════════════════════════════════════════════════════
# 10. The P2.7 workflow is untouched — and still reachable
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_refused_question_stays_a_p27_authoring_candidate(topic):
    """
    Refusing the whole question, not just its suite, is what keeps the safe
    path open: writing the statement alone would remove the placeholder
    marker, and P2.7 statement authoring requires a live one.
    """
    question = placeholder_question(topic)
    assert reseed_authoring.statement_blockers(question) == []

    run()

    question.refresh_from_db()
    assert reseed_authoring.statement_blockers(question) == []


# ═════════════════════════════════════════════════════════════
# 11. Repetition cannot arm
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_repeated_runs_and_retries_never_arm_the_suite(topic, tmp_path):
    question = placeholder_question(topic)
    before = snapshot(question)
    failures = tmp_path / "failures.json"

    for _ in range(3):
        run(failure_file=failures)
    run("--retry-failed", str(failures), failure_file=tmp_path / "again.json")

    assert snapshot(question) == before
    assert question.pk not in set(coding_views._servable_questions()
                                  .values_list("pk", flat=True))


# ═════════════════════════════════════════════════════════════
# 12. Nothing hidden leaks into the operator's view
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("mode", [(), ("--dry-run",)])
def test_refusal_output_logs_and_records_carry_no_hidden_data(
        topic, tmp_path, caplog, mode):
    placeholder_question(topic)
    failures = tmp_path / "failures.json"

    with caplog.at_level("DEBUG"):
        output = run(*mode, failure_file=failures)

    seen = output + caplog.text + failures.read_text()
    assert "REFUSE" in output
    assert STDIN_SENTINEL not in seen and ANSWER_SENTINEL not in seen
    for secret_name in ("GEMINI_API_KEY", "GROQ_API_KEY", "JUDGE0_API_KEY"):
        assert secret_name not in seen


@pytest.mark.django_db
def test_the_refusal_tells_the_operator_what_to_do_instead(topic):
    placeholder_question(topic)

    output = run()

    for step in ("reseed_orchestrate", "oracle_execute", "question_approve",
                 "question_promote"):
        assert step in output
    assert "nothing was written" in output.lower()


# ═════════════════════════════════════════════════════════════
# The alternate legacy path: activating an existing LLM suite
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_statement_is_never_written_over_an_llm_suite(topic):
    """
    A placeholder question that already holds an `llm_unverified` suite is
    unservable only because of its placeholder statement. Writing a real
    statement over it would make LLM grading truth servable without storing
    a single new case — so that is refused too.
    """
    llm_suite = reseed_questions.tag_unverified(
        [{"stdin": f"s{i}", "expected_output": f"e{i}"} for i in range(12)])
    question = placeholder_question(topic, cases=llm_suite)
    before = snapshot(question)

    output = run()

    assert snapshot(question) == before
    assert reseed_questions.LLM_SUITE_ACTIVATION in output
    assert question.pk not in set(coding_views._servable_questions()
                                  .values_list("pk", flat=True))


def test_a_mixed_suite_with_any_llm_case_is_not_activated():
    existing = [{"stdin": "a", "expected_output": "b"},
                {"stdin": "c", "expected_output": "d",
                 "source": reseed_questions.SOURCE_LLM_UNVERIFIED}]

    code, _reason = refusal(llm_payload()["hidden_test_cases"],
                            existing=existing)

    assert code == reseed_questions.LLM_SUITE_ACTIVATION


def test_a_reviewed_suite_is_left_alone_and_not_refused():
    assert refusal(llm_payload()["hidden_test_cases"],
                   existing=REVIEWED_SUITE) is None


# ═════════════════════════════════════════════════════════════
# Five languages: one shared suite, so one refusal for all
# ═════════════════════════════════════════════════════════════

#: One starter per language, valid under the generator's CURRENT contract.
#: C and C++ are complete programs (the whole-program model). That is the
#: legacy generator's rule, not the approved C/C++ function-binding contract
#: (GR-90); QP-G86 does not change starter generation.
FIVE_STARTERS = {
    "python": PY_OK,
    "java": JAVA_OK,
    "javascript": "class Solution {\n  solve(x) {\n    return 0;\n  }\n}\n",
    "c": "#include <stdio.h>\nint main(void) {\n    return 0;\n}\n",
    "cpp": "#include <iostream>\nint main() {\n    return 0;\n}\n",
}
LANGUAGES = tuple(FIVE_STARTERS)


def assert_trusted_nowhere(question):
    """No language gains trust from anything this command does."""
    question.refresh_from_db()
    assert (question.status, question.trust_state,
            question.verified_language) == ("DRAFT", "UNVERIFIED", None)
    for language in LANGUAGES:
        assert not question.adaptive_eligible_for(language), language


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_the_refusal_holds_whichever_language_the_starter_is_for(
        topic, language):
    """
    A hidden suite is one list of stdin/expected_output pairs that every
    language is graded against. An LLM-made answer is refused for all five,
    and no language's starter is written either.
    """
    question = placeholder_question(topic, boilerplate={})
    before = snapshot(question)
    starter = {"python": PY_OK, language: FIVE_STARTERS[language]}

    output = run(payload=llm_payload(starter=starter))

    assert snapshot(question) == before
    assert reseed_questions.LLM_EXPECTED_OUTPUT in output
    assert_trusted_nowhere(question)


@pytest.mark.django_db
def test_all_five_starters_at_once_are_refused_together(topic):
    question = placeholder_question(topic, boilerplate={})
    before = snapshot(question)

    run(payload=llm_payload(starter=dict(FIVE_STARTERS)))

    assert snapshot(question) == before
    assert_trusted_nowhere(question)


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_authoring_still_works_for_every_language_over_a_reviewed_suite(
        topic, language):
    """
    Over a suite from an approved path, each language's starter is still
    merged in, the suite is byte-identical, and no language becomes trusted.
    """
    question = placeholder_question(topic, cases=list(REVIEWED_SUITE),
                                    boilerplate={})

    run(payload=llm_payload(starter={"python": PY_OK,
                                     language: FIVE_STARTERS[language]}))

    question.refresh_from_db()
    assert question.boilerplate_code[language] == FIVE_STARTERS[language]
    assert question.hidden_test_cases == REVIEWED_SUITE
    assert_trusted_nowhere(question)
