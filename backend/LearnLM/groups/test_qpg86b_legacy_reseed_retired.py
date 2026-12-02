"""
QP-G86b / QP-G86b.1: the legacy `reseed_questions` command is retired.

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
naming the P2.7 route. It reads no question, calls no LLM and writes no file.

QP-G86b.1 (after an independent review of QP-G86b) made the evidence match
the claims:

  * the notice gives the COMPLETE route, and every prerequisite it states is
    pinned here against the code that enforces it;
  * it says plainly that the reviewed route authors Python starters only;
  * "no database access" is observed on every configured connection AND on
    every role alias settings.py can define (none exists under pytest, so a
    request for one is recorded at the connection handler). That observer
    cannot see a raw driver connection opened outside Django; the import
    ban (`db`, `models`, `psycopg`, `psycopg2`, `sqlite3`) covers that case
    statically, and the claim is no wider than these two checks;
  * "no LLM" covers every LLM entry point, and the module's whole import
    graph is checked, not just its own import lines.

Suite fixtures carry their origin honestly. None of them unlocks anything:

  ORIGIN_UNKNOWN   untagged, as every suite stored before tagging existed is;
                   an LLM may have written it
  LLM_UNVERIFIED   explicitly tagged `llm_unverified`
  PROMOTED_STATE   the question's PERSISTED trust fields say it was promoted
                   (PUBLISHED, ORACLE_VERIFIED, verified_language). It is NOT
                   the evidence chain behind a promotion — there are no
                   OracleExecution or QuestionApproval rows here, and none is
                   invented. It shows only that a promoted-looking row unlocks
                   nothing either.

Every placeholder fixture is one the legacy command would have selected.
Tests drive the real command against the local test database; LLM entry
points are replaced by recording stand-ins that must never be called.
"""

import ast
import contextlib
import json
import pathlib
import re
from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
from django.core.management import (
    CommandError, call_command, load_command_class,
)
from django.db import IntegrityError, connections, transaction
from django.test.utils import CaptureQueriesContext
from django.utils.connection import BaseConnectionHandler

from groups import (
    ai_services, coding_views, oracle, pre_image, question_artifact,
    reseed_authoring, reseed_generation, suite_admission,
)
from groups.management.commands import _question_trust as trust
from groups.management.commands import question_status as status_command
from groups.management.commands import reseed_questions
from groups.models import (
    CodingPortal, OracleExecution, Question, QuestionApproval,
    QuestionPreImage, ReferenceSolution, RemediationAction, RemediationBatch,
    ReseedLedger, Topic,
)

GROUPS_DIR = pathlib.Path(reseed_questions.__file__).parents[2]
COMMANDS_DIR = pathlib.Path(reseed_questions.__file__).parent
BACKEND_DIR = GROUPS_DIR.parent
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

#: Every role alias `settings.py` can define (pinned against its source
#: below). Under pytest none of them exists.
ROLE_ALIASES = ("remediate", "preimage", "hiddentest", "contract",
                "boilerplate", "oracle", "approve", "promote", "status")


def stored_suite(tag=None):
    cases = [{"stdin": f"{STDIN_SENTINEL}-{i}",
              "expected_output": f"{ANSWER_SENTINEL}-{i}"} for i in range(12)]
    if tag:
        for case in cases:
            case["source"] = tag
    return cases


KINDS = ("empty", "origin_unknown", "llm_unverified", "promoted_state")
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


def make(topic, kind, *, verified_in="python", content=PLACEHOLDER,
         boilerplate=None):
    fields = dict(title=f"Legacy {kind}", content=content, topic=topic,
                  base_difficulty=1200.0,
                  boilerplate_code=dict(boilerplate or FIVE_STARTERS),
                  hidden_wrapper_code={}, execution_contract_version="v1")
    if kind == "empty":
        fields["hidden_test_cases"] = []
    elif kind == "origin_unknown":
        fields["hidden_test_cases"] = stored_suite()
    elif kind == "llm_unverified":
        fields["hidden_test_cases"] = stored_suite(
            reseed_questions.SOURCE_LLM_UNVERIFIED)
    elif kind == "promoted_state":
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


#: Every LLM entry point in the codebase: the module-level generators, the
#: service class, the two module-level client handles `ai_services` creates
#: at import, and the reseed formatter's two providers.
LLM_ENTRY_POINTS = (
    (ai_services, "generate_full_question"),
    (ai_services, "generate_test_cases"),
    (ai_services, "generate_starter_stubs"),
    (ai_services, "AIService"),
    (ai_services, "genai"),
    (ai_services, "groq_client"),
    (reseed_generation, "GeminiProvider"),
    (reseed_generation, "GroqProvider"),
)


@contextlib.contextmanager
def recording_llm():
    """
    Replace every LLM entry point with a recording stand-in. The generators
    return a valid payload, so a command that still generated would also
    still write. Yields {name: stand-in}; none may be touched.
    """
    stand_ins = {}
    with contextlib.ExitStack() as stack:
        for module, name in LLM_ENTRY_POINTS:
            if not hasattr(module, name):
                continue
            stand_in = MagicMock(return_value=llm_payload())
            stand_ins[name] = stand_in
            stack.enter_context(patch.object(module, name, stand_in))
        if hasattr(reseed_questions, "generate_full_question"):
            stack.enter_context(patch.object(
                reseed_questions, "generate_full_question",
                stand_ins["generate_full_question"]))
        yield stand_ins


def assert_untouched(stand_ins):
    touched = {name for name, mock in stand_ins.items() if mock.mock_calls}
    assert touched == set(), f"LLM entry points used: {sorted(touched)}"


class DatabaseObservation:
    """SQL on every configured connection + every alias anything asked for."""

    def __init__(self):
        self.sql = {}
        self.requested = []

    def sql_statements(self):
        return {alias: q for alias, q in self.sql.items() if q}


@contextlib.contextmanager
def observe_databases():
    """
    Capture SQL on EVERY configured connection, and record every connection
    alias requested from Django's connection handler. Under pytest only
    `default` is configured, so a request for a role alias (`remediate`,
    `hiddentest`, ...) is recorded here before Django refuses it as
    non-existent — the attempt is visible either way.
    """
    observation = DatabaseObservation()
    original = BaseConnectionHandler.__getitem__

    def recording(handler, alias):
        if handler is connections:
            observation.requested.append(alias)
        return original(handler, alias)

    with contextlib.ExitStack() as stack:
        captures = {alias: stack.enter_context(
            CaptureQueriesContext(connections[alias]))
            for alias in connections}
        stack.enter_context(patch.object(BaseConnectionHandler, "__getitem__",
                                         recording))
        try:
            yield observation
        finally:
            for alias, captured in captures.items():
                observation.sql[alias] = [q["sql"] for q in
                                          captured.captured_queries]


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
# The refusal and the exact notice
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("argv", LEGACY_ARGV,
                         ids=["bare", "dry-run", "limit", "topic", "delay",
                              "failure-file", "retry-failed"])
def test_every_legacy_invocation_raises_exactly_the_notice(topic, tmp_path,
                                                           argv):
    bank(topic)
    (tmp_path / "retry.json").write_text(json.dumps([]))

    with recording_llm():
        refusal, _output = invoke(*concrete(argv, tmp_path))

    assert refusal is not None, "the retired command returned normally"
    assert refusal == reseed_questions.RETIREMENT_NOTICE


# ═════════════════════════════════════════════════════════════
# The P2.7 route: complete, ordered, and each step's prerequisite pinned
# ═════════════════════════════════════════════════════════════

#: The route, source-verified (QP-G86b.1). Each edge (step, prerequisite) is
#: enforced by the code each witness test below names.
EXPECTED_ROUTE = (
    ("capture", "preimage_capture"), ("generate", "reseed_generate"),
    ("orchestrate", "reseed_orchestrate"), ("contract", "reseed_contract"),
    ("suite", "expand_hidden_tests"), ("reference", "reference_create"),
    ("reference_review", "reference_review"), ("oracle", "oracle_execute"),
    ("quality", "quality_gate"), ("review", "question_review"),
    ("approve", "question_approve"), ("pending", "question_status"),
    ("promote", "question_promote"), ("publish", "question_status"),
)
EXPECTED_PREREQUISITES = {
    ("generate", "capture"),
    ("orchestrate", "capture"), ("orchestrate", "generate"),
    ("contract", "capture"), ("contract", "orchestrate"),
    ("suite", "capture"), ("suite", "orchestrate"), ("suite", "contract"),
    ("reference_review", "reference"), ("oracle", "suite"),
    ("oracle", "reference_review"), ("quality", "suite"),
    ("review", "reference_review"), ("review", "quality"),
    ("approve", "review"), ("approve", "quality"), ("approve", "oracle"),
    ("pending", "capture"),
    ("promote", "approve"), ("promote", "pending"),
    ("publish", "capture"), ("publish", "promote"),
}

#: What each printed step must say, beyond its command name: the inputs an
#: operator must supply and the limits they must know. Each phrase is backed
#: by a witness below or by the command's own source.
MATERIAL = {
    "capture": ("--freeze",),
    "generate": ("--batch", "--spec-dir", "Python", "inapplicable",
                 "GR-103", "--provider"),
    "orchestrate": ("human", "frozen", "Python", "SIGNATURE_WRITTEN"),
    "contract": ("signature", "hidden test"),
    "suite": ("--plan", "frozen", "signature", "contract"),
    "reference": ("DRAFT", "inactive"),
    "reference_review": ("submit", "approve", "activate", "canonical"),
    "oracle": ("Judge0", "cannot write expected outputs", "adjudicates"),
    "quality": ("Judge0", "--report-out", "--structural-only",
                "cannot pass", "GR-102"),
    "review": ("read-only", "digest", "quality report", "blockers"),
    "approve": ("digest", "quality report", "blocker", "no trust field"),
    "pending": ("PENDING_REVIEW", "DRAFT"),
    "promote": ("ORACLE_VERIFIED", "verified_language", "not DRAFT"),
    "publish": ("PUBLISHED", "ORACLE_VERIFIED", "verified language"),
}


def test_the_route_is_the_complete_source_verified_one():
    route = tuple((s.step, s.command) for s in reseed_questions.P27_ROUTE)
    assert route == EXPECTED_ROUTE
    assert reseed_questions.P27_WORKFLOW == tuple(c for _s, c in route)
    edges = {(s.step, r) for s in reseed_questions.P27_ROUTE
             for r in s.requires}
    assert edges == EXPECTED_PREREQUISITES


def test_every_command_exists_and_every_prerequisite_comes_first():
    seen = set()
    for step in reseed_questions.P27_ROUTE:
        assert (COMMANDS_DIR / f"{step.command}.py").is_file(), step.command
        assert set(step.requires) <= seen, (step.step, step.requires)
        seen.add(step.step)


def test_the_notice_lists_every_step_in_order_with_what_it_does():
    notice = reseed_questions.RETIREMENT_NOTICE
    positions = []
    for number, step in enumerate(reseed_questions.P27_ROUTE, start=1):
        line = f"{number:>2}. {step.command}"
        assert line in notice, line
        assert step.does in notice, step.step
        positions.append(notice.index(line))
    assert positions == sorted(positions)


def _printed_line(number, step):
    prefix = f"{number:>2}. {step.command}"
    lines = [line for line in reseed_questions.RETIREMENT_NOTICE.splitlines()
             if line.startswith(prefix)]
    assert len(lines) == 1, prefix
    return lines[0]


def test_each_printed_step_states_its_material_inputs_and_limits():
    assert set(MATERIAL) == {s.step for s in reseed_questions.P27_ROUTE}
    for number, step in enumerate(reseed_questions.P27_ROUTE, start=1):
        line = _printed_line(number, step)
        for phrase in MATERIAL[step.step]:
            assert phrase in line, (step.step, phrase)


def test_the_notice_shows_which_earlier_steps_each_step_needs():
    numbers = {s.step: n for n, s in enumerate(reseed_questions.P27_ROUTE,
                                               start=1)}
    for number, step in enumerate(reseed_questions.P27_ROUTE, start=1):
        line = _printed_line(number, step)
        if step.requires:
            needs = ", ".join(str(n) for n in sorted(numbers[r]
                                                     for r in step.requires))
            assert f"[needs {needs}]" in line, (step.step, line[:60])
        else:
            assert "[needs" not in line, step.step


def test_the_notice_discloses_what_the_route_cannot_do_yet():
    notice = reseed_questions.RETIREMENT_NOTICE
    # Python only (GR-101): no reviewed starter route for the other four.
    assert "Python only" in notice and "GR-101" in notice
    for label in ("JavaScript", "Java", "C", "C++"):
        assert re.search(rf"(?<![\w+]){re.escape(label)}(?![\w+])", notice)
    # Unverified practice is served before any Oracle step (GR-28).
    assert "served as practice" in notice and "GR-28" in notice
    # External providers: an LLM formatter, and Judge0.
    for provider in ("Gemini", "Groq", "Judge0"):
        assert provider in notice


def test_no_step_before_promotion_claims_verification_or_publication():
    notice = reseed_questions.RETIREMENT_NOTICE
    promote = notice.index("question_promote")
    for claim in ("ORACLE_VERIFIED", "PUBLISHED", "trust_state"):
        assert notice.index(claim) > promote, claim


# ── the witnesses: each prerequisite, in the code that enforces it ──────

def _required_options(name):
    command = load_command_class("groups", name)
    parser = command.create_parser("manage.py", name)
    return {option for action in parser._actions if action.required
            for option in action.option_strings}


def _source(relative):
    return (GROUPS_DIR / relative).read_text(encoding="utf-8")


@pytest.mark.parametrize("name,options", [
    ("preimage_capture", {"--batch"}),
    ("reseed_generate", {"--spec-dir", "--out-dir"}),
    ("reseed_orchestrate", {"--batch"}),
    ("reseed_contract", {"--batch", "--expect-digest"}),
    ("expand_hidden_tests", {"--batch", "--plan"}),
    ("reference_create", {"--language", "--source-file", "--origin"}),
    ("quality_gate", {"--spec"}),
    ("question_review", {"--quality-report"}),
    ("question_approve", {"--quality-report", "--digest"}),
    ("question_status", {"--batch", "--to", "--digest"}),
])
def test_each_step_requires_the_inputs_the_notice_says_it_needs(name,
                                                                options):
    assert options <= _required_options(name), name


def test_every_step_that_names_the_batch_needs_its_frozen_pre_image():
    """generate (with --batch), contract, suite and both status steps call
    `require_pre_image`; orchestration checks the batch state itself."""
    assert "batch.state != RemediationBatch.STATE_CAPTURED" in _source(
        "management/commands/reseed_orchestrate.py")
    assert "batch.state = RemediationBatch.STATE_CAPTURED" in _source(
        "pre_image.py")
    for relative in ("reseed_generation.py",
                     "management/commands/reseed_contract.py",
                     "management/commands/expand_hidden_tests.py",
                     "management/commands/question_status.py"):
        assert "pre_image.require_pre_image(batch, question)" in _source(
            relative), relative


def test_artifacts_generated_without_the_batch_are_only_marked():
    """GR-103: without --batch the manifest says `applicable: false`, but no
    step that applies artifacts reads the manifest."""
    assert '"applicable": bool(accepted and spec.frozen)' in _source(
        "reseed_generation.py")
    for relative in ("management/commands/reseed_orchestrate.py",
                     "management/commands/reseed_statement.py",
                     "management/commands/declare_signature.py"):
        source = _source(relative)
        assert "applicable" not in source and "manifest" not in source


@pytest.mark.django_db
def test_suite_cases_cannot_bind_before_the_signature_is_declared(topic):
    undeclared = make(topic, "empty", boilerplate={"python": ""})
    checks = suite_admission.check_case(
        undeclared, {"stdin": "1\n", "expected_output": "1"})
    assert any("there is no declared signature to bind against" in str(c)
               for c in checks)


def test_a_quality_report_is_not_checked_against_the_suite_it_measured():
    """GR-102: review and approval read only the verdict fields, so a report
    from an earlier suite or reference reads the same as a current one."""
    verdict = {"tier1_kill_rate": 1.0, "tier2_kill_rate": 1.0,
               "blockers": [], "mutant_identifiers": ["m1"]}
    stale = dict(verdict, question_state_digest="an-earlier-suite",
                 reference_id=-1, case_identities=["gone"])
    outcome = question_artifact.QualityOutcome
    assert outcome.from_mapping(stale) == outcome.from_mapping(verdict)
    assert '"question_state_digest": pre_image.live_digest(question)' in (
        _source("management/commands/quality_gate.py"))


@pytest.mark.django_db
def test_a_suite_cannot_be_written_into_an_unfrozen_batch(topic,
                                                          django_user_model):
    operator = django_user_model.objects.create_user(
        username="qpg86b1-operator", password="pw")
    batch = RemediationBatch.objects.create(batch_key="qpg86b1-open",
                                            purpose="witness",
                                            created_by=operator)
    with pytest.raises(pre_image.CaptureIncomplete):
        pre_image.require_pre_image(batch, make(topic, "empty"))


def test_orchestration_reads_exactly_what_generation_writes():
    for relative in ("reseed_generation.py",
                     "management/commands/reseed_orchestrate.py"):
        source = _source(relative)
        assert ".statement.html" in source and ".starter.py" in source


@pytest.mark.django_db
def test_the_contract_needs_a_declared_signature_and_an_empty_suite(topic):
    variadic = make(topic, "empty", boilerplate={
        "python": "class Solution:\n    def solve(self, *args, **kwargs):\n"
                  "        pass\n"})
    armed = make(topic, "origin_unknown")
    assert any("declare_signature has not run" in blocker for blocker in
               reseed_authoring.contract_blockers(variadic))
    assert any("hidden test case(s) already exist" in blocker for blocker in
               reseed_authoring.contract_blockers(armed))


@pytest.mark.django_db
def test_a_drafted_reference_is_not_canonical_until_reviewed(topic):
    question = make(topic, "empty")
    ReferenceSolution.objects.create(
        question=question, language="python",
        source_code=FIVE_STARTERS["python"],
        origin=ReferenceSolution.ORIGIN_HUMAN)

    assert oracle.canonical_reference(question) is None
    with pytest.raises(CommandError, match="no canonical reference"):
        trust.resolve_reference(question)


def test_the_oracle_and_the_quality_gate_both_run_the_stored_suite():
    assert "cases = question.hidden_test_cases" in _source(
        "oracle_pipeline.py")
    assert "question.hidden_test_cases or []" in _source(
        "management/commands/quality_gate.py")


def test_approval_is_blocked_without_matching_oracle_evidence():
    # Both blockers are split across two string literals in the source.
    source = _source("question_artifact.py")
    assert "has no successful oracle execution for the " in source
    assert "current reference revision" in source
    assert "expected_output that is not backed by " in source
    assert "a matching oracle execution (legacy or conflicting)" in source


@pytest.mark.django_db
def test_promotion_cannot_happen_while_the_question_is_draft(topic):
    question = make(topic, "empty")
    with pytest.raises(IntegrityError), transaction.atomic():
        Question.objects.filter(pk=question.pk).update(
            trust_state="ORACLE_VERIFIED", verified_language="python")
    assert "QuestionApproval.current_for(" in _source(
        "management/commands/question_promote.py")


def test_publication_is_the_gated_status_edge():
    assert status_command.GATED_TARGET == Question.STATUS_PUBLISHED
    source = _source("management/commands/question_status.py")
    assert "def _publication_blockers" in source
    assert "ORACLE_VERIFIED" in source


@pytest.mark.parametrize("language", ["javascript", "java", "c", "cpp"])
def test_the_reviewed_signature_route_is_python_only(language):
    refusals = reseed_authoring.validate_signature(
        "", FIVE_STARTERS[language], language=language)
    assert refusals == [
        f"signature declaration supports python only, not {language!r}"]
    assert '"starter_python"' in _source("reseed_generation.py")


@pytest.mark.django_db
def test_a_question_is_served_as_practice_before_any_oracle_step(topic):
    question = make(topic, "origin_unknown",
                    content="<p>A real statement.</p>")
    assert (question.status, question.trust_state) == ("DRAFT", "UNVERIFIED")
    assert question.pk in set(coding_views._servable_questions()
                              .values_list("pk", flat=True))


def test_generation_may_call_an_llm_and_two_steps_use_judge0():
    command = load_command_class("groups", "reseed_generate")
    parser = command.create_parser("manage.py", "reseed_generate")
    provider = next(a for a in parser._actions
                    if "--provider" in a.option_strings)
    assert provider.default == "stub"
    generate = _source("management/commands/reseed_generate.py")
    assert '"gemini": gen.GeminiProvider' in generate
    assert '"groq": gen.GroqProvider' in generate
    assert "JUDGE0_CPU_TIME_LIMIT" in _source(
        "management/commands/oracle_execute.py")
    assert "--structural-only" in _source(
        "management/commands/quality_gate.py")


# ═════════════════════════════════════════════════════════════
# Nothing is read, written or generated
# ═════════════════════════════════════════════════════════════

def test_the_observer_covers_every_alias_settings_can_define():
    settings_source = (BACKEND_DIR / "LearnLM" / "settings.py").read_text(
        encoding="utf-8")
    defined = set(re.findall(r"DATABASES\[['\"]([a-z_]+)['\"]\]",
                             settings_source))
    assert defined == set(ROLE_ALIASES)


@pytest.mark.django_db
@pytest.mark.parametrize("alias", ("default",) + ROLE_ALIASES + ("reseed",))
def test_the_observer_detects_access_through_any_alias(topic, alias):
    """The instrument itself: an access through `alias` must be seen."""
    make(topic, "empty")
    with observe_databases() as observation:
        with contextlib.suppress(Exception):
            Question.objects.using(alias).exists()

    if alias == "default":
        assert observation.sql_statements()
    else:
        assert alias in observation.requested


@pytest.mark.django_db
@pytest.mark.parametrize("mode", [(), ("--dry-run",)], ids=["live", "dry-run"])
def test_the_command_touches_no_database_through_any_alias(topic, mode):
    bank(topic)

    with recording_llm(), observe_databases() as observation:
        invoke(*mode)

    assert observation.sql_statements() == {}
    assert [a for a in observation.requested if a != "default"] == []


@pytest.mark.django_db
@pytest.mark.parametrize("mode", [(), ("--dry-run",)], ids=["live", "dry-run"])
@pytest.mark.parametrize("kind", KINDS)
def test_no_question_changes_whatever_its_suite_claims(topic, kind, mode):
    """
    The outcome does not depend on the suite's tag: an origin-unknown suite
    is treated no better than an `llm_unverified` one — and a promoted-state
    row unlocks nothing either, because there is no write left to unlock.
    """
    question = make(topic, kind)
    before, counts = snapshot([question]), ledger_counts()

    with recording_llm():
        refusal, _output = invoke(*mode)

    assert snapshot([question]) == before
    assert ledger_counts() == counts
    assert refusal == reseed_questions.RETIREMENT_NOTICE


@pytest.mark.django_db
@pytest.mark.parametrize("mode", [(), ("--dry-run",)], ids=["live", "dry-run"])
def test_no_llm_entry_point_is_ever_touched(topic, mode):
    bank(topic)

    with recording_llm() as stand_ins:
        invoke(*mode)

    assert len(stand_ins) == len(LLM_ENTRY_POINTS)
    assert_untouched(stand_ins)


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
    A promoted-state question in ONE language beside an origin-unknown one,
    both carrying starters in all five. After the command: every starter in
    every language is the stored one, status and trust are as they were, and
    the verified language stays the only adaptive-eligible one — no language
    gains trust from another.
    """
    promoted = make(topic, "promoted_state", verified_in=verified_in)
    unknown = make(topic, "origin_unknown")
    eligible_before = {q.pk: eligibility(q) for q in (promoted, unknown)}
    before = snapshot([promoted, unknown])

    with recording_llm():
        invoke()

    assert snapshot([promoted, unknown]) == before
    for question in (promoted, unknown):
        question.refresh_from_db()
        assert question.boilerplate_code == FIVE_STARTERS
        assert eligibility(question) == eligible_before[question.pk]
    assert [lang for lang, ok in eligibility(promoted).items() if ok] == [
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

    with recording_llm() as stand_ins:
        for _ in range(3):
            invoke()
        invoke("--retry-failed", str(retry))

    assert snapshot(questions) == before
    assert_untouched(stand_ins)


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
# Structural: no write, no LLM, no network — in the module or its imports
# ═════════════════════════════════════════════════════════════

#: Calls that write a row, a table or a file, or run another command.
WRITE_CALLS = frozenset({
    "save", "update", "create", "get_or_create", "update_or_create",
    "bulk_create", "bulk_update", "delete", "execute", "executemany", "raw",
    "write_text", "write_bytes", "open", "call_command", "atomic",
})
#: Calls that import or run code chosen at run time.
DYNAMIC_CALLS = frozenset({"__import__", "import_module", "exec", "eval",
                           "compile"})
#: Any import whose dotted path contains one of these components is refused,
#: so `from groups import ai_services` is caught as surely as
#: `from groups.ai_services import ...`.
FORBIDDEN_IMPORT_PARTS = frozenset({
    "ai_services", "reseed_generation", "generate_full_question",
    "generate_test_cases", "generate_starter_stubs", "AIService",
    "GeminiProvider", "GroqProvider", "genai", "google", "groq", "openai",
    "anthropic", "requests", "httpx", "urllib", "http", "socket",
    "transaction", "connection", "connections", "call_command", "importlib",
    "agent", "views", "services",
    # Database access of any kind. The runtime observer sees every
    # connection Django's handler gives out; a raw driver connection
    # (psycopg, psycopg2, sqlite3) or an ORM read whose failure is
    # swallowed is caught here instead.
    "db", "models", "psycopg", "psycopg2", "sqlite3",
})


def _module_tree(path=None):
    path = path or pathlib.Path(reseed_questions.__file__)
    return ast.parse(path.read_text(encoding="utf-8"))


def _imports(tree):
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
            imported |= {f"{node.module}.{alias.name}" for alias in node.names}
    return imported


def test_the_command_module_imports_no_llm_network_or_write_machinery():
    offending = {path for path in _imports(_module_tree())
                 if FORBIDDEN_IMPORT_PARTS & set(path.split("."))}
    assert offending == set()


#: Everything the retired command may import. The deny-list above names what
#: was thought of; this names what is allowed, so `subprocess`, `os`,
#: `ctypes` or any module nobody listed is refused too. It cannot see
#: attribute reflection through an allowed module (`logging.os`), which no
#: static list can; that residual is stated in the QP-G86b.1 report.
ALLOWED_IMPORTS = frozenset({
    "logging", "re", "typing", "typing.NamedTuple",
    "django.core.management.base",
    "django.core.management.base.BaseCommand",
    "django.core.management.base.CommandError",
    "groups", "groups.hidden_tests", "groups.utils",
    "groups.utils.normalize_output",
    # the lazy import inside the retained `_readiness_blocker` validator
    "groups.language_readiness",
})


def test_the_command_module_imports_only_what_it_needs():
    assert _imports(_module_tree()) - ALLOWED_IMPORTS == set()


def test_the_command_module_makes_no_write_or_dynamic_call():
    calls = set()
    for node in ast.walk(_module_tree()):
        if isinstance(node, ast.Call):
            func = node.func
            name = (func.attr if isinstance(func, ast.Attribute) else
                    func.id if isinstance(func, ast.Name) else None)
            if name in WRITE_CALLS | DYNAMIC_CALLS:
                calls.add(name)
    assert calls == set()


def _project_module_path(dotted):
    base = BACKEND_DIR.joinpath(*dotted.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def test_no_llm_or_service_module_is_reachable_through_any_import():
    """
    The whole project import graph of the module, lazy imports included:
    a validator importing a module that imports `ai_services` would make the
    LLM clients load with the command, whatever its own lines say.
    """
    start = "groups.management.commands.reseed_questions"
    seen, todo = set(), [start]
    while todo:
        module = todo.pop()
        if module in seen:
            continue
        seen.add(module)
        path = _project_module_path(module)
        if path is None:
            continue
        todo.extend(name for name in _imports(_module_tree(path))
                    if name.split(".")[0] in ("groups", "common", "LearnLM")
                    and _project_module_path(name))
    reachable = {m for m in seen if _project_module_path(m)}
    assert {m for m in reachable
            if FORBIDDEN_IMPORT_PARTS & set(m.split("."))} == set()
    assert start in reachable and len(reachable) > 1


#: Commands that write or verify grading truth through an approved path,
#: and the P2.7 authoring commands. None may route through the legacy one.
APPROVED_AND_P27_COMMANDS = (
    "remediate_hidden_tests", "expand_hidden_tests", "rotate_suite",
    "remediate_inputs", "oracle_execute", "question_approve",
    "question_promote", "question_status", "question_review", "quality_gate",
    "reference_create", "reference_review", "preimage_capture",
    "reseed_generate", "reseed_orchestrate", "reseed_statement",
    "declare_signature", "reseed_contract",
)


@pytest.mark.parametrize("name", APPROVED_AND_P27_COMMANDS)
def test_approved_and_p27_paths_never_route_through_the_legacy_command(name):
    imported = _imports(_module_tree(COMMANDS_DIR / f"{name}.py"))
    assert not any("reseed_questions" in item for item in imported)
