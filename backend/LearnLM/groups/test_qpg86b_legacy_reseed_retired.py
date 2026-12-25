"""
QP-G86b / QP-G86b.1 / QP-G86b.2: the legacy `reseed_questions` command is
retired, and its refusal prints the P2.7 route.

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

QP-G86b.2 (after the independent review of QP-G86b.1) stopped the notice
claiming more than the code does. Each dependency between steps now has a
kind — checked by the command, checked only with --batch, a file of any
origin, soft, or order only — and a witness test, labelled by its evidence:
it runs the real command, calls the real check that command calls, or only
searches source text. A source-text witness shows the code still contains a
call; it cannot show that the call is reached. None of these tests shows the
route works end to end: it has never been run in sequence on a real question.

QP-G86b.3 tested the suite step against the placeholder starters the bank's
creators really store (a variadic Python stub, an argument-free Java stub;
nothing for JavaScript, C or C++). Python and JavaScript admit cases against
that stub and C/C++ are not validated; Java refuses every case, so the
command refuses — the dependency on the signature step is real, but it is
enforced only through Java. It also showed that a blocked Oracle run returns
normally (exit status 0), that one Judge0 limit is enough for --execute, and
that reference_review refuses an unknown reference id.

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

from groups.conftest import bypassing_append_only
from groups import (
    ai_services, coding_views, content_quarantine, hidden_test_quality,
    oracle, oracle_pipeline, p27_route, pre_image, question_artifact,
    reseed_authoring, reseed_generation, suite_admission,
)
from groups import provenance as provenance_module
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust
from groups.management.commands import question_status as status_command
from groups.management.commands import (
    reseed_orchestrate as orchestrate_command,
)
from groups.models import (
    CodingPortal, OracleExecution, Question, QuestionApproval,
    QuestionPreImage, QuestionReview, ReferenceSolution, RemediationAction,
    RemediationBatch, ReseedLedger, Topic,
)

# Since QP-G89 the legacy command is gone (D-core deleted it); the route it
# printed lives in `groups.p27_route`.
GROUPS_DIR = pathlib.Path(p27_route.__file__).parent
COMMANDS_DIR = GROUPS_DIR / "management" / "commands"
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
                "boilerplate", "oracle", "approve", "promote", "status",
                "version", "certify", "educate", "activate", "census",
                "canary")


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
            pre_image.SOURCE_LLM_UNVERIFIED_TAG)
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
        # The legacy command that imported `generate_full_question` under its
        # own name is gone (QP-G89), so only the source modules are patched.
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


def assert_unknown_command(refusal):
    """The command was deleted by D-core (QP-G89): Django refuses it before
    any argument is parsed, any database is opened or any file is read."""
    assert refusal is not None, "the deleted command returned normally"
    assert refusal.startswith("Unknown command"), refusal
    assert "reseed_questions" in refusal, refusal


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
def test_every_legacy_invocation_is_an_unknown_command(topic, tmp_path,
                                                           argv):
    bank(topic)
    (tmp_path / "retry.json").write_text(json.dumps([]))

    with recording_llm():
        refusal, _output = invoke(*concrete(argv, tmp_path))

    assert_unknown_command(refusal)


# ═════════════════════════════════════════════════════════════
# The P2.7 route: order, dependency kinds, flags — and the evidence for each
# ═════════════════════════════════════════════════════════════
#
# These are DOCUMENTATION tests. They check that what the retirement notice
# tells an operator matches the code. They do not show that the 15 steps work
# end to end — the route has never been run in sequence on a real question.

#: The step order (a change detector: it pins the order the notice prints;
#: the evidence that the order is right is the witness map below).
EXPECTED_ROUTE = (
    ("capture", "preimage_capture"), ("generate", "reseed_generate"),
    ("orchestrate", "reseed_orchestrate"), ("contract", "reseed_contract"),
    ("suite", "expand_hidden_tests"), ("reference", "reference_create"),
    ("reference_review", "reference_review"), ("oracle", "oracle_execute"),
    ("quality", "quality_gate"), ("review", "question_review"),
    ("record", "question_review_record"), ("approve", "question_approve"),
    ("pending", "question_status"), ("promote", "question_promote"),
    ("publish", "question_status"),
)

#: The dependency kinds, spelled as the command spells them. QP-G87 removed
#: FILE: no step reads an earlier step's file without checking it any more.
CHECKED, IF_BATCH, SOFT, ORDER = (
    "checked", "checked if --batch", "soft", "order")

#: How a witness gets its evidence (E4: counted separately, never merged).
COMMAND = "runs the real command"
FUNCTION = "calls the real check the command calls"
DB_CONSTRAINT = "a database constraint, hit by a raw write"
SOURCE = "source text only"
EVIDENCE_KINDS = (COMMAND, FUNCTION, DB_CONSTRAINT, SOURCE)

#: Every dependency the notice states, its kind, and the tests that witness
#: it, each labelled by its evidence. A SOURCE witness only shows the code
#: still contains a call or a string; it cannot show the call is reached. A
#: DB_CONSTRAINT witness shows the database refuses a raw write, which is not
#: the same as the command refusing — so it never stands alone for a step the
#: command is said to check.
WITNESSES = {
    ("generate", "capture"): (IF_BATCH, (
        ("test_generation_checks_the_batch_only_when_one_is_given", SOURCE),)),
    ("orchestrate", "capture"): (CHECKED, (
        ("test_orchestration_refuses_a_batch_that_is_not_frozen", COMMAND),)),
    ("orchestrate", "generate"): (CHECKED, (
        ("test_orchestration_refuses_files_without_a_bound_manifest",
         COMMAND),)),
    ("contract", "capture"): (CHECKED, (
        ("test_batch_scoped_steps_refuse_an_unfrozen_batch", COMMAND),)),
    ("contract", "orchestrate"): (CHECKED, (
        ("test_the_contract_needs_a_declared_signature_and_an_empty_suite",
         FUNCTION),)),
    ("suite", "capture"): (CHECKED, (
        ("test_batch_scoped_steps_refuse_an_unfrozen_batch", COMMAND),)),
    ("suite", "orchestrate"): (CHECKED, (
        ("test_the_suite_step_refuses_the_real_placeholder_until_the_"
         "signature_is_declared", COMMAND),)),
    ("suite", "contract"): (CHECKED, (
        ("test_the_suite_step_refuses_the_real_placeholder_until_the_"
         "signature_is_declared", COMMAND),)),
    ("reference_review", "reference"): (CHECKED, (
        ("test_reference_review_refuses_a_missing_reference", COMMAND),)),
    ("oracle", "suite"): (CHECKED, (
        ("test_the_oracle_refuses_without_a_suite_or_a_canonical_reference",
         FUNCTION),)),
    ("oracle", "reference_review"): (CHECKED, (
        ("test_the_oracle_refuses_without_a_suite_or_a_canonical_reference",
         FUNCTION),)),
    ("quality", "suite"): (SOFT, (
        ("test_the_quality_gate_fails_an_empty_suite_instead_of_refusing",
         FUNCTION),)),
    ("quality", "reference_review"): (CHECKED, (
        ("test_recording_quality_needs_a_canonical_reference", COMMAND),)),
    ("review", "reference_review"): (CHECKED, (
        ("test_review_and_approval_refuse_without_a_canonical_reference",
         COMMAND),)),
    ("review", "quality"): (SOFT, (
        ("test_review_reports_a_missing_or_stale_run_without_refusing",
         COMMAND),)),
    ("record", "reference_review"): (CHECKED, (
        ("test_review_and_approval_refuse_without_a_canonical_reference",
         COMMAND),)),
    ("record", "oracle"): (CHECKED, (
        ("test_recording_a_review_refuses_without_evidence_or_a_bound_run",
         COMMAND),)),
    ("record", "quality"): (CHECKED, (
        ("test_recording_a_review_refuses_without_evidence_or_a_bound_run",
         COMMAND),)),
    ("record", "review"): (ORDER, (
        ("test_recording_a_review_does_not_check_that_question_review_ran",
         COMMAND),)),
    ("approve", "reference_review"): (CHECKED, (
        ("test_review_and_approval_refuse_without_a_canonical_reference",
         COMMAND),)),
    ("approve", "oracle"): (CHECKED, (
        ("test_the_artifact_blocks_approval_without_oracle_evidence",
         FUNCTION),)),
    ("approve", "quality"): (CHECKED, (
        ("test_approval_refuses_a_typed_or_stale_quality_run", COMMAND),)),
    ("approve", "record"): (CHECKED, (
        ("test_approval_refuses_without_an_independent_recorded_review",
         COMMAND),)),
    ("pending", "capture"): (CHECKED, (
        ("test_batch_scoped_steps_refuse_an_unfrozen_batch", COMMAND),)),
    ("promote", "approve"): (CHECKED, (
        ("test_promotion_refuses_without_an_approval", COMMAND),)),
    ("promote", "pending"): (CHECKED, (
        ("test_e3_promotion_refuses_a_draft_at_runtime_then_promotes_once_"
         "pending", COMMAND),
        ("test_e3_the_status_guard_under_the_lock_refuses_at_runtime",
         COMMAND),
        ("test_the_database_refuses_a_verified_draft", DB_CONSTRAINT))),
    ("promote", "reference_review"): (CHECKED, (
        ("test_promotion_refuses_when_reference_or_evidence_moves", COMMAND),
        ("test_promotion_and_publication_rebuild_reference_and_evidence",
         SOURCE))),
    ("promote", "oracle"): (CHECKED, (
        ("test_promotion_refuses_when_reference_or_evidence_moves", COMMAND),
        ("test_promotion_and_publication_rebuild_reference_and_evidence",
         SOURCE))),
    ("promote", "quality"): (CHECKED, (
        ("test_promotion_refuses_without_bound_quality_or_review",
         COMMAND),)),
    ("promote", "record"): (CHECKED, (
        ("test_promotion_refuses_without_bound_quality_or_review",
         COMMAND),)),
    ("publish", "capture"): (CHECKED, (
        ("test_batch_scoped_steps_refuse_an_unfrozen_batch", COMMAND),)),
    ("publish", "pending"): (CHECKED, (
        ("test_publication_is_reachable_only_from_pending_review",
         FUNCTION),)),
    ("publish", "approve"): (CHECKED, (
        ("test_publication_refuses_without_an_approval_or_promotion",
         FUNCTION),)),
    ("publish", "promote"): (CHECKED, (
        ("test_publication_refuses_without_an_approval_or_promotion",
         FUNCTION),)),
    ("publish", "reference_review"): (CHECKED, (
        ("test_publication_re_checks_the_reference_the_evidence_and_the_"
         "bound_evidence", FUNCTION),
        ("test_promotion_and_publication_rebuild_reference_and_evidence",
         SOURCE))),
    ("publish", "oracle"): (CHECKED, (
        ("test_publication_re_checks_the_reference_the_evidence_and_the_"
         "bound_evidence", FUNCTION),
        ("test_promotion_and_publication_rebuild_reference_and_evidence",
         SOURCE))),
    ("publish", "quality"): (CHECKED, (
        ("test_publication_re_checks_the_reference_the_evidence_and_the_"
         "bound_evidence", FUNCTION),)),
    ("publish", "record"): (CHECKED, (
        ("test_publication_re_checks_the_reference_the_evidence_and_the_"
         "bound_evidence", FUNCTION),)),
}

#: E4/E5: the counts, pinned so a change to the map is a visible change to
#: the report. `edges` counts dependencies; the other four count witness
#: ENTRIES by evidence (an edge may have several); `runtime_edges` counts
#: CHECKED edges with at least one COMMAND or FUNCTION witness.
WITNESS_COUNTS = {"edges": 38, "checked_edges": 34, COMMAND: 26,
                  FUNCTION: 12, DB_CONSTRAINT: 1, SOURCE: 5,
                  "runtime_edges": 34}

#: What each printed step must say, beyond its command name: the inputs and
#: flags an operator must supply and the limits they must know.
MATERIAL = {
    "capture": ("--freeze", "--apply"),
    "generate": ("--batch", "--spec-dir", "--emit", "Python", "inapplicable",
                 "GR-103", "--provider", "--limit", "manifest", "sha256"),
    "orchestrate": ("human", "frozen", "Python", "SIGNATURE_WRITTEN",
                    "--content-dir", "--apply", "closing message", "--limit",
                    "manifest", "GR-103"),
    "contract": ("signature", "before step 5", "GR-105", "v1", "rollback",
                 "--apply"),
    "suite": ("--plan", "frozen", "GR-105", "--apply",
              "Before any language check", "C and C++ read raw stdin",
              "contract"),
    "reference": ("DRAFT", "inactive", "--confirm"),
    "reference_review": ("submit", "approve", "activate", "canonical",
                         "--confirm"),
    "oracle": ("Judge0", "--execute", "records nothing",
               "cannot write expected outputs", "adjudicates",
               "no question-approval step", "JUDGE0_CPU_TIME_LIMIT",
               "JUDGE0_MEMORY_LIMIT", "still exits 0", "steps 10-12"),
    "quality": ("Judge0", "--record", "--structural-only", "--report-out",
                "GR-102", "not refused", "canonical reference"),
    "review": ("read-only", "digest", "quality run", "blockers",
               "records nothing", "step 11"),
    "record": ("--decision", "--findings", "ACCEPT", "digest", "quality run",
               "GR-104", "--confirm"),
    "approve": ("digest", "quality run", "ACCEPT review", "second staff "
                "account", "content-quarantine", "already on record",
                "GR-104", "--confirm", "--dry-run", "--review"),
    "pending": ("PENDING_REVIEW", "DRAFT", "--apply"),
    "promote": ("ORACLE_VERIFIED", "verified_language", "not DRAFT",
                "--confirm", "quality run", "review", "before QP-G87"),
    "publish": ("PUBLISHED", "ORACLE_VERIFIED", "PENDING_REVIEW",
                "verified language", "--apply", "quality run", "review"),
}

#: The switch that makes each command act, and the source text through which
#: the command reads it. Verified against the parsers below.
WRITE_SWITCH = {
    "preimage_capture": ("--apply", 'options["apply"]'),
    "reseed_generate": ("--emit", 'options["emit"]'),
    "reseed_orchestrate": ("--apply", 'options["apply"]'),
    "reseed_contract": ("--apply", 'options["apply"]'),
    "expand_hidden_tests": ("--apply", 'options["apply"]'),
    "reference_create": ("--confirm", 'options["confirm"]'),
    "reference_review": ("--confirm", 'options["confirm"]'),
    "oracle_execute": ("--execute", 'options["execute"]'),
    "quality_gate": ("--record", 'options["record"]'),
    "question_review_record": ("--confirm", 'options["confirm"]'),
    "question_approve": ("--confirm", 'options["confirm"]'),
    "question_status": ("--apply", 'options["apply"]'),
    "question_promote": ("--confirm", 'options["confirm"]'),
}

REAL_STATEMENT = "<p>A real statement for a witness question.</p>"
NO_DIGEST = "0" * 64
#: A well-formed quality report, as a person could type it.
HAND_WRITTEN_REPORT = {"tier1_kill_rate": 1.0, "tier2_kill_rate": 1.0,
                       "blockers": [], "mutant_identifiers": []}


@pytest.fixture
def staff(django_user_model):
    return django_user_model.objects.create_user(
        username="qpg86b2-operator", password="pw", is_staff=True)


@pytest.fixture
def open_batch(staff):
    return RemediationBatch.objects.create(
        batch_key="qpg86b2-open", purpose="witness", created_by=staff)


def canonical(question, staff):
    """An approved, active reference — the one canonical reference."""
    reference = ReferenceSolution.objects.create(
        question=question, language="python",
        source_code=FIVE_STARTERS["python"],
        origin=ReferenceSolution.ORIGIN_HUMAN)
    reference.submit_for_review()
    reference.approve(by=staff)
    reference.activate()
    reference.refresh_from_db()
    return reference


def never_run(*_args, **_kwargs):
    raise AssertionError("no case may be executed here")


def _source(relative):
    return (GROUPS_DIR / relative).read_text(encoding="utf-8")


def _printed_block(number, step):
    """The step's line and its `run:` line, as the notice prints them."""
    lines = p27_route.ROUTE_NOTICE.splitlines()
    prefix = f"{number:>2}. {step.command}"
    starts = [i for i, line in enumerate(lines) if line.startswith(prefix)]
    assert len(starts) == 1, prefix
    block = lines[starts[0]:starts[0] + 2]
    assert block[1].lstrip().startswith("run: "), block
    return "\n".join(block)


# ── the route's shape ─────────────────────────────────────────────

def test_the_route_order_is_the_one_the_notice_prints():
    route = tuple((s.step, s.command) for s in p27_route.P27_ROUTE)
    assert route == EXPECTED_ROUTE
    assert p27_route.P27_WORKFLOW == tuple(c for _s, c in route)


def test_every_dependency_points_backwards_and_has_a_known_kind():
    assert p27_route.DEPENDENCY_KINDS == (
        CHECKED, IF_BATCH, SOFT, ORDER)
    assert not hasattr(p27_route, "FILE")
    seen = set()
    for step in p27_route.P27_ROUTE:
        assert (COMMANDS_DIR / f"{step.command}.py").is_file(), step.command
        for dependency in step.needs:
            assert dependency.kind in p27_route.DEPENDENCY_KINDS
            assert dependency.on in seen, (step.step, dependency)
        seen.add(step.step)


def test_every_dependency_has_a_witness_of_its_kind():
    stated = {(step.step, dependency.on): dependency.kind
              for step in p27_route.P27_ROUTE
              for dependency in step.needs}
    assert stated == {edge: kind for edge, (kind, _w) in WITNESSES.items()}
    for edge, (kind, witnesses) in WITNESSES.items():
        assert witnesses, edge
        for witness, evidence in witnesses:
            assert callable(globals().get(witness)), witness
            assert witness.startswith("test_"), witness
            assert evidence in EVIDENCE_KINDS, (edge, evidence)
        evidences = {evidence for _w, evidence in witnesses}
        # A step said to CHECK something must be shown checking it at
        # runtime; a source match or a database constraint alone is not the
        # command refusing.
        if kind == CHECKED:
            assert evidences & {COMMAND, FUNCTION}, edge


def _witness_counts():
    counts = {"edges": len(WITNESSES),
              "checked_edges": sum(1 for kind, _w in WITNESSES.values()
                                   if kind == CHECKED),
              "runtime_edges": sum(
                  1 for kind, witnesses in WITNESSES.values()
                  if kind == CHECKED and {e for _t, e in witnesses}
                  & {COMMAND, FUNCTION})}
    for evidence in EVIDENCE_KINDS:
        counts[evidence] = sum(1 for _kind, witnesses in WITNESSES.values()
                               for _t, e in witnesses if e == evidence)
    return counts


def test_the_witness_counts_are_the_ones_the_report_cites():
    """E4/E5: real-command, real-check, DB-constraint and source-only
    witnesses, counted separately; a change here is a change to the
    report's numbers."""
    assert _witness_counts() == WITNESS_COUNTS
    kinds = [dependency.kind for step in p27_route.P27_ROUTE
             for dependency in step.needs]
    assert (kinds.count(CHECKED), kinds.count(IF_BATCH), kinds.count(SOFT),
            kinds.count(ORDER)) == (34, 1, 2, 1)


def test_only_checked_dependencies_are_called_checks():
    """The notice never says a command checks something it does not: only
    CHECKED dependencies are printed as `checks N`."""
    labels = p27_route.KIND_LABELS
    assert labels[p27_route.CHECKED] == "checks {}"
    assert not any(label.startswith("checks") for kind, label in
                   labels.items() if kind != p27_route.CHECKED)
    numbers = {s.step: n for n, s in enumerate(p27_route.P27_ROUTE,
                                               start=1)}
    for number, step in enumerate(p27_route.P27_ROUTE, start=1):
        first = _printed_block(number, step).splitlines()[0]
        parts = []
        for kind in p27_route.DEPENDENCY_KINDS:
            nums = sorted(numbers[d.on] for d in step.needs if d.kind == kind)
            if nums:
                parts.append(labels[kind].format(", ".join(map(str, nums))))
        head = f"{number:>2}. {step.command:<19} "
        if parts:
            assert first.startswith(f"{head}[{'; '.join(parts)}] "), first
        else:
            assert first.startswith(head + step.does[:30]), first


def test_the_notice_lists_every_step_in_order_with_what_it_does():
    notice = p27_route.ROUTE_NOTICE
    positions = []
    for number, step in enumerate(p27_route.P27_ROUTE, start=1):
        block = _printed_block(number, step)
        assert step.does in block, step.step
        assert step.run in block, step.step
        positions.append(notice.index(block))
    assert positions == sorted(positions)


def test_each_printed_step_states_its_material_inputs_and_limits():
    assert set(MATERIAL) == {s.step for s in p27_route.P27_ROUTE}
    for number, step in enumerate(p27_route.P27_ROUTE, start=1):
        block = _printed_block(number, step)
        for phrase in MATERIAL[step.step]:
            assert phrase in block, (step.step, phrase)


def test_the_notice_explains_the_dependency_kinds_and_dry_runs_first():
    notice = p27_route.ROUTE_NOTICE
    preamble = notice[:notice.index(" 1. preimage_capture")]
    for kind in p27_route.DEPENDENCY_KINDS:
        assert p27_route.KIND_LABELS[kind].format("N") in preamble, kind
    for phrase in ("a dry run is not a completed step", "--confirm",
                   "--local", "README", "never been run end to end",
                   "or stops without acting"):
        assert phrase in preamble, phrase


def test_the_notice_discloses_what_the_route_cannot_do_yet():
    notice = p27_route.ROUTE_NOTICE
    assert "Python only" in notice and "GR-101" in notice
    for label in ("JavaScript", "Java", "C", "C++"):
        assert re.search(rf"(?<![\w+]){re.escape(label)}(?![\w+])", notice)
    assert "served as practice" in notice and "GR-28" in notice
    for provider in ("Gemini", "Groq", "Judge0"):
        assert provider in notice


def test_no_step_before_promotion_claims_verification_or_publication():
    notice = p27_route.ROUTE_NOTICE
    promote = notice.index("question_promote")
    for claim in ("ORACLE_VERIFIED", "PUBLISHED", "trust_state"):
        assert notice.index(claim) > promote, claim


# ── flags (R-2): parser introspection plus the source that reads them ──

def _parser(name):
    command = load_command_class("groups", name)
    return command.create_parser("manage.py", name)


def _required_options(name):
    return {option for action in _parser(name)._actions if action.required
            for option in action.option_strings}


def _all_options(name):
    return {option for action in _parser(name)._actions
            for option in action.option_strings}


@pytest.mark.parametrize("name,options", [
    ("preimage_capture", {"--batch"}),
    ("reseed_generate", {"--spec-dir", "--out-dir"}),
    ("reseed_orchestrate", {"--batch"}),
    ("reseed_contract", {"--batch", "--expect-digest"}),
    ("expand_hidden_tests", {"--batch", "--plan"}),
    ("reference_create", {"--language", "--source-file", "--origin"}),
    ("quality_gate", {"--spec"}),
    ("question_review", {"--quality-run"}),
    ("question_review_record", {"--quality-run", "--digest", "--decision"}),
    ("question_approve", {"--quality-run", "--review", "--digest"}),
    ("question_status", {"--batch", "--to", "--digest"}),
])
def test_each_step_requires_the_inputs_the_notice_says_it_needs(name,
                                                                options):
    assert options <= _required_options(name), name


@pytest.mark.parametrize("step", p27_route.P27_ROUTE,
                         ids=lambda step: step.step)
def test_every_flag_in_the_notice_is_a_real_option_of_that_command(step):
    named = set(re.findall(r"--[a-z][a-z-]*", step.run))
    assert named, step.step
    assert named <= _all_options(step.command), (
        step.step, named - _all_options(step.command))


def test_reference_review_actions_are_the_parser_choices():
    choices = next(action.choices for action in _parser(
        "reference_review")._actions if action.dest == "action")
    step = next(s for s in p27_route.P27_ROUTE
                if s.step == "reference_review")
    for action in ("submit", "approve", "activate"):
        assert action in choices and action in step.run


@pytest.mark.parametrize("command", sorted(WRITE_SWITCH))
def test_each_step_names_the_switch_that_makes_it_act(command):
    """Parser + source: the flag exists and the command reads it."""
    switch, reads = WRITE_SWITCH[command]
    assert switch in _all_options(command)
    assert reads in _source(f"management/commands/{command}.py")
    runs = [s.run for s in p27_route.P27_ROUTE if s.command == command]
    assert runs and all(switch in run for run in runs), command


@pytest.mark.django_db
def test_oracle_without_execute_runs_every_case_and_records_nothing(
        topic, staff, monkeypatch):
    """Runtime, with Judge0 replaced: the dry run still executes."""
    for name in ("JUDGE0_API_HOST", "JUDGE0_API_KEY", "JUDGE0_URL"):
        monkeypatch.delenv(name, raising=False)
    executed = []

    def judge0_stand_in(source, language, stdin=""):
        executed.append(stdin)
        return {"status_id": 3, "status": "Accepted", "stdout": "x",
                "stderr": "", "compile_output": ""}

    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_stand_in)
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    canonical(question, staff)
    recorded = OracleExecution.objects.count()

    call_command("oracle_execute", "--question", str(question.pk),
                 stdout=StringIO())

    assert len(executed) >= len(question.hidden_test_cases)
    assert OracleExecution.objects.count() == recorded


# ── witnesses: each dependency, in the code that does (or does not) check it

def test_generation_checks_the_batch_only_when_one_is_given():
    """SOURCE. `build_spec` calls require_pre_image only under `if batch`;
    the runtime path is covered by P2.7's test_reseed_generation."""
    source = _source("reseed_generation.py")
    guarded = source.index("if batch is not None:")
    assert "pre_image.require_pre_image(batch, question)" in source[
        guarded:guarded + 300]
    assert '"applicable": bool(accepted and spec.frozen)' in source


@pytest.mark.django_db
def test_orchestration_refuses_a_batch_that_is_not_frozen(topic, staff,
                                                          open_batch):
    make(topic, "empty")
    with pytest.raises(CommandError, match="not CAPTURED"):
        call_command("reseed_orchestrate", "--batch", open_batch.batch_key,
                     "--operator", staff.username, "--local",
                     stdout=StringIO())


@pytest.mark.django_db
def test_orchestration_refuses_files_without_a_bound_manifest(topic, staff,
                                                              tmp_path):
    """COMMAND (GR-103, closed in QP-G87). The same two files are refused
    with no manifest and with a manifest from another batch, and applied
    once the manifest names this batch, question and pre-image."""
    from groups.conftest import write_slice

    question = make(topic, "empty", boilerplate=REAL_PLACEHOLDER_STARTERS)
    batch = _frozen_batch_holding(question, staff, "qpg87-manifest")
    apply = ("--batch", batch.batch_key, "--operator", staff.username,
             "--local", "--apply", "--confirm", "--statement-alias",
             "default", "--signature-alias", "default")

    for label, extra in (("none", {"manifest": False}),
                         ("foreign", {"batch_key": "another-batch"})):
        directory = write_slice(tmp_path / label, question, REAL_STATEMENT,
                                DECLARED_PYTHON, **extra)
        call_command("reseed_orchestrate", "--content-dir", directory,
                     *apply, stdout=StringIO())
        question.refresh_from_db()
        assert question.content == PLACEHOLDER, label
        assert "not bound to this question" in ReseedLedger.objects.get(
            question=question).last_error, label

    directory = write_slice(tmp_path / "bound", question, REAL_STATEMENT,
                            DECLARED_PYTHON)
    call_command("reseed_orchestrate", "--content-dir", directory, *apply,
                 stdout=StringIO())
    question.refresh_from_db()
    assert question.content == REAL_STATEMENT
    assert question.boilerplate_code["python"] == DECLARED_PYTHON


BATCH_SCOPED = {
    "reseed_contract": ["--expect-digest", NO_DIGEST, "--reason", "w"],
    "expand_hidden_tests": ["--plan", "unused.json", "--reason", "w"],
    "question_status --to PENDING_REVIEW": [
        "--to", "PENDING_REVIEW", "--digest", NO_DIGEST, "--reason", "w"],
    "question_status --to PUBLISHED": [
        "--to", "PUBLISHED", "--digest", NO_DIGEST, "--reason", "w"],
}


@pytest.mark.django_db
@pytest.mark.parametrize("invocation", sorted(BATCH_SCOPED))
def test_batch_scoped_steps_refuse_an_unfrozen_batch(topic, staff,
                                                     open_batch, invocation):
    question = make(topic, "empty")
    command = invocation.split()[0]
    with pytest.raises(pre_image.CaptureIncomplete, match="is not frozen"):
        call_command(command, "--batch", open_batch.batch_key,
                     "--question", str(question.pk), *BATCH_SCOPED[invocation],
                     "--operator", staff.username, "--local",
                     stdout=StringIO())


#: The placeholder starters the bank's creators stored (bulk_seed.py,
#: restore_questions.py, both deleted by D-core). JavaScript, C and C++ have
#: none. A historical constant: it is what existing placeholder rows hold.
REAL_PLACEHOLDER_STARTERS = {
    "python": "class Solution:\n    def solve(self, *args, **kwargs):\n"
              "        pass",
    "java": "class Solution {\n    public void solve() {\n    }\n}",
}
#: Step 3's effect: a declared, non-variadic Python signature.
DECLARED_PYTHON = ("class Solution:\n    def solve(self, x: int) -> int:\n"
                   "        pass\n")

#: Suite admission on the real placeholder, per language, for a one-argument
#: case — observed at runtime (QP-G86b.3), not assumed. C and C++ are
#: self-contained programs: no harness binds their stdin, so nothing is
#: validated for them.
PLACEHOLDER_ADMISSION = {
    "python": (suite_admission.VALIDATED, ""),
    "javascript": (suite_admission.VALIDATED, ""),
    "java": (suite_admission.REFUSED, "INPUT_MISBINDS"),
    "c": (suite_admission.RAW_STDIN, ""),
    "cpp": (suite_admission.RAW_STDIN, ""),
}


def test_the_placeholder_creators_are_gone():
    """SOURCE. The two creators of the bank's placeholders, `bulk_seed` and
    `restore_questions`, were deleted by D-core (QP-G89): no command creates
    a placeholder question any more. `REAL_PLACEHOLDER_STARTERS` is therefore
    a historical constant — what the existing placeholder rows hold (a
    variadic Python stub and an argument-free Java stub; nothing for
    JavaScript, C or C++), pinned in QP-G86b.3 while the creators existed."""
    for name in ("bulk_seed", "restore_questions"):
        assert not (COMMANDS_DIR / f"{name}.py").exists(), name
    assert set(REAL_PLACEHOLDER_STARTERS) == {"python", "java"}
    assert "*args, **kwargs" in REAL_PLACEHOLDER_STARTERS["python"]
    assert "public void solve()" in REAL_PLACEHOLDER_STARTERS["java"]


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGUAGES)
def test_each_language_on_the_real_placeholder_before_the_signature(
        topic, language):
    question = make(topic, "empty", boilerplate=REAL_PLACEHOLDER_STARTERS)
    checks = {check.language: check for check in suite_admission.check_case(
        question, {"stdin": "5\n", "expected_output": "5"})}
    outcome, cause = PLACEHOLDER_ADMISSION[language]
    assert checks[language].outcome == outcome, checks[language].detail
    assert checks[language].cause == cause, checks[language].detail


@pytest.mark.django_db
def test_java_refuses_a_zero_argument_case_on_the_real_placeholder(topic):
    question = make(topic, "empty", boilerplate=REAL_PLACEHOLDER_STARTERS)
    checks = {check.language: check for check in suite_admission.check_case(
        question, {"stdin": "", "expected_output": "42"})}
    assert checks["java"].outcome == suite_admission.REFUSED
    assert checks["java"].cause == "OUTPUT_UNPRINTABLE"
    assert checks["python"].outcome == suite_admission.VALIDATED


@pytest.mark.django_db
def test_java_refuses_the_variadic_stub_even_with_no_java_starter(topic):
    """Counterfactual — no creator stores a Python-only placeholder. The
    refusal does not depend on the stored Java stub: Java's v1 binding needs
    one line per named parameter, and the variadic stub names none."""
    question = make(topic, "empty", boilerplate={
        "python": REAL_PLACEHOLDER_STARTERS["python"]})
    for stdin in ("5\n", ""):
        checks = {c.language: c for c in suite_admission.check_case(
            question, {"stdin": stdin, "expected_output": "42"})}
        assert checks["java"].outcome == suite_admission.REFUSED
        assert checks["java"].cause == "INPUT_ARITY"
        assert checks["python"].outcome == suite_admission.VALIDATED
        assert checks["javascript"].outcome == suite_admission.VALIDATED


def _frozen_batch_holding(question, staff, key):
    batch = RemediationBatch.objects.create(batch_key=key, purpose="witness",
                                            created_by=staff)
    pre_image.capture(batch, question, staff)
    pre_image.freeze(batch, staff)
    return batch


def _expand(batch, question, staff, tmp_path, stdin, expected):
    """expand_hidden_tests as a dry run (no --apply): it writes nothing."""
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({
        "question": question.pk, "labels": {},
        "additions": [{"stdin": stdin, "expected_output": expected,
                       "category": "basic"}]}))
    out = StringIO()
    call_command("expand_hidden_tests", "--batch", batch.batch_key,
                 "--question", str(question.pk), "--plan", str(plan),
                 "--reason", "witness", "--operator", staff.username,
                 "--local", stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_the_suite_step_refuses_the_real_placeholder_until_the_signature_is_declared(  # noqa: E501
        topic, staff, tmp_path):
    """
    CHECKED, through the authoring guard (QP-G87 E1, GR-105). No
    QuerySet.update: the REAL reseed_statement and declare_signature declare
    the signature (step 3's two writers), and the suite step still refuses
    until the REAL reseed_contract (step 4) has run. The refusal comes before
    any language check — QP-G86b.3 recorded it coming only from Java's.
    """
    question = make(topic, "empty", boilerplate=REAL_PLACEHOLDER_STARTERS)
    batch = _frozen_batch_holding(question, staff, "qpg86b3-signature")
    common = ("--batch", batch.batch_key, "--question", str(question.pk),
              "--reason", "e1", "--operator", staff.username, "--local",
              "--apply")

    with pytest.raises(CommandError, match="no signature is declared") as \
            before:
        _expand(batch, question, staff, tmp_path, "5\n", "5")
    assert "[java]" not in str(before.value)

    # Since QP-G88 (F-03) both writers apply only a manifest-bound artifact.
    from groups.conftest import write_slice
    directory = pathlib.Path(write_slice(
        tmp_path / "artifact", question, REAL_STATEMENT, DECLARED_PYTHON,
        batch=batch))
    manifest = str(directory / f"{question.pk}.manifest.json")
    statement = directory / f"{question.pk}.statement.html"
    call_command("reseed_statement", "--content-file", str(statement),
                 "--manifest", manifest,
                 "--expect-digest", pre_image.live_digest(question), *common,
                 stdout=StringIO())
    question.refresh_from_db()
    starter = directory / f"{question.pk}.starter.py"
    call_command("declare_signature", "--source-file", str(starter),
                 "--manifest", manifest,
                 "--expect-digest", pre_image.live_digest(question), *common,
                 stdout=StringIO())
    question.refresh_from_db()
    assert question.boilerplate_code["python"] == DECLARED_PYTHON

    with pytest.raises(CommandError, match=ReseedLedger.STAGE_SIGNATURE):
        _expand(batch, question, staff, tmp_path, "5\n", "5")

    call_command("reseed_contract", "--expect-digest",
                 pre_image.live_digest(question), *common, stdout=StringIO())
    question.refresh_from_db()
    assert "DRY RUN" in _expand(batch, question, staff, tmp_path, "5\n", "5")
    question.refresh_from_db()
    assert question.hidden_test_cases == []


@pytest.mark.django_db
def test_suite_admission_does_not_check_that_the_contract_step_ran(topic):
    """A fact about the LANGUAGE layer, kept after QP-G87: suite admission
    alone admits a declared signature on the default v1 contract with no
    CONTRACT_DECLARATION on record. The suite step now checks the contract
    step itself, before admission (see the witness above); and once a suite
    exists the contract step refuses."""
    declared = make(topic, "empty", boilerplate={
        "python": "class Solution:\n    def solve(self, x: int) -> int:\n"
                  "        pass\n"})
    assert declared.execution_contract_version == "v1"
    assert not RemediationAction.objects.filter(
        question=declared,
        action_class=RemediationAction.CLASS_CONTRACT_DECLARATION).exists()

    checks = suite_admission.check_case(
        declared, {"stdin": "5\n", "expected_output": "5"})
    python = next(c for c in checks if c.language == "python")
    assert not python.refused, python.detail

    Question.objects.filter(pk=declared.pk).update(
        hidden_test_cases=[{"stdin": "5\n", "expected_output": "5"}])
    declared.refresh_from_db()
    assert any("hidden test case(s) already exist" in blocker for blocker in
               reseed_authoring.contract_blockers(declared))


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


@pytest.mark.django_db
def test_the_oracle_refuses_without_a_suite_or_a_canonical_reference(topic,
                                                                     staff):
    drafted = make(topic, "origin_unknown", content=REAL_STATEMENT)
    ReferenceSolution.objects.create(
        question=drafted, language="python",
        source_code=FIVE_STARTERS["python"],
        origin=ReferenceSolution.ORIGIN_HUMAN)
    report = oracle_pipeline.run_question(drafted, never_run, record=False)
    assert "no single canonical reference" in report.blockers

    empty = make(topic, "empty", content=REAL_STATEMENT)
    canonical(empty, staff)
    report = oracle_pipeline.run_question(empty, never_run, record=False)
    assert any("no hidden test cases" in b for b in report.blockers)


def test_the_quality_gate_fails_an_empty_suite_instead_of_refusing():
    """SOFT. Nothing is refused; the report simply cannot pass."""
    report = hidden_test_quality.evaluate_suite(
        [], [], never_run, hidden_test_quality.InputContract(), plan=None)
    assert any("floor" in blocker for blocker in report.blockers)
    assert report.verdict == hidden_test_quality.FAIL


def _reviewer():
    from groups.conftest import staff_account
    return staff_account("qpg87-reviewer")


def _bound_run(question, reference, staff, **overrides):
    from groups.conftest import recorded_quality_run
    return recorded_quality_run(question, reference, recorded_by=staff,
                                **overrides)


def _recorded_review(question, reference, run, reviewer):
    from groups.conftest import recorded_review
    return recorded_review(question, reference, run, reviewer=reviewer)


def _evidence(question, reference, staff):
    for case in question.hidden_test_cases:
        for _ in range(question_artifact.REQUIRED_AGREEING_RUNS):
            provenance_module.record_execution(
                question=question, reference=reference, stdin=case["stdin"],
                produced_output=case["expected_output"],
                status=OracleExecution.STATUS_SUCCESS,
                execution_contract_version=question.execution_contract_version
                or "v1", executor={"operator": staff.username})


def _digest(question, reference, run):
    from groups import authoring_evidence
    return trust.build(question, reference,
                       authoring_evidence.outcome_of(run)).digest()


@pytest.mark.django_db
@pytest.mark.parametrize("command", ["question_review",
                                     "question_review_record",
                                     "question_approve"])
def test_review_and_approval_refuse_without_a_canonical_reference(
        topic, staff, command):
    """COMMAND: each of steps 10-12 resolves the canonical reference first."""
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    reference = canonical(question, staff)
    run = _bound_run(question, reference, staff)
    review = _recorded_review(question, reference, run, _reviewer())
    reference.deactivate()
    extra = {"question_review": [],
             "question_review_record": ["--digest", NO_DIGEST, "--decision",
                                        "accept", "--confirm"],
             "question_approve": ["--digest", NO_DIGEST, "--review",
                                  str(review.pk), "--dry-run"]}[command]
    with pytest.raises(CommandError, match="no canonical reference"):
        call_command(command, "--question", str(question.pk),
                     "--operator", staff.username,
                     "--quality-run", str(run.pk), *extra,
                     stdout=StringIO())


@pytest.mark.django_db
def test_recording_quality_needs_a_canonical_reference(topic, staff,
                                                       tmp_path,
                                                       monkeypatch):
    """COMMAND (9 checks 7): --record refuses before running anything."""
    executed = _no_judge0(monkeypatch)
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({
        "question": question.pk, "input_contract": {"description": "x"},
        "mutants": [{"identifier": "t1", "tier": 1, "description": "x",
                     "source": "print(0)"}]}), encoding="utf-8")
    with pytest.raises(CommandError, match="no canonical reference"):
        call_command("quality_gate", "--question", str(question.pk),
                     "--operator", staff.username, "--spec", str(spec),
                     "--record", stdout=StringIO())
    assert executed == []


@pytest.mark.django_db
def test_review_reports_a_missing_or_stale_run_without_refusing(topic,
                                                                staff):
    """SOFT (10 on 9): question_review never refuses for a bad run; it shows
    the run as NOT FOUND or STALE and the artifact as not approvable."""
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    reference = canonical(question, staff)
    for run_id, expected in (("987654", "NOT FOUND"), (None, "STALE")):
        if run_id is None:
            run = _bound_run(question, reference, staff)
            Question.objects.filter(pk=question.pk).update(
                content=REAL_STATEMENT + " edited")
            run_id = str(run.pk)
        out = StringIO()
        call_command("question_review", "--question", str(question.pk),
                     "--operator", staff.username, "--quality-run", run_id,
                     stdout=out)
        assert expected in out.getvalue()
        assert "NOT approvable" in out.getvalue()


@pytest.mark.django_db
def test_recording_a_review_refuses_without_evidence_or_a_bound_run(
        topic, staff):
    """COMMAND (11 checks 8 and 9): an ACCEPT needs Oracle evidence and a
    bound, passing run of this question."""
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    reference = canonical(question, staff)
    run = _bound_run(question, reference, staff)
    reviewer = _reviewer()

    def record(run_id, digest):
        call_command("question_review_record", "--question",
                     str(question.pk), "--operator", reviewer.username,
                     "--quality-run", str(run_id), "--digest", digest,
                     "--decision", "accept", "--confirm", stdout=StringIO())

    with pytest.raises(CommandError, match="no successful oracle execution"):
        record(run.pk, _digest(question, reference, run))
    _evidence(question, reference, staff)
    with pytest.raises(CommandError, match="is not a recorded run"):
        record(987654, NO_DIGEST)
    failing = _bound_run(question, reference, staff, verdict="FAIL")
    with pytest.raises(CommandError, match="did not pass"):
        record(failing.pk, _digest(question, reference, failing))
    assert not QuestionReview.objects.exists()
    record(run.pk, _digest(question, reference, run))
    assert QuestionReview.objects.count() == 1


@pytest.mark.django_db
def test_recording_a_review_does_not_check_that_question_review_ran(
        topic, staff):
    """ORDER (11 after 10): the digest can be computed without ever running
    question_review, and nothing records that it ran."""
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    reference = canonical(question, staff)
    _evidence(question, reference, staff)
    run = _bound_run(question, reference, staff)
    reviewer = _reviewer()
    call_command("question_review_record", "--question", str(question.pk),
                 "--operator", reviewer.username, "--quality-run",
                 str(run.pk), "--digest", _digest(question, reference, run),
                 "--decision", "accept", "--confirm", stdout=StringIO())
    assert QuestionReview.objects.filter(decision="ACCEPT").count() == 1
    review = _module_tree(COMMANDS_DIR / "question_review.py")
    assert {node.func.attr for node in ast.walk(review)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)} & WRITE_CALLS == set()


@pytest.mark.django_db
def test_approval_refuses_a_typed_or_stale_quality_run(topic, staff):
    """COMMAND (12 checks 9, GR-102): a run with no campaign — the typed
    `[]` report as a row — and a run whose suite moved are both refused."""
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    reference = canonical(question, staff)
    _evidence(question, reference, staff)
    reviewer = _reviewer()
    typed = _bound_run(question, reference, staff, mutant_results=[])
    review = _recorded_review(question, reference, typed, reviewer)
    with pytest.raises(CommandError, match="missing mutation campaign"):
        call_command("question_approve", "--question", str(question.pk),
                     "--operator", staff.username, "--quality-run",
                     str(typed.pk), "--review", str(review.pk), "--digest",
                     _digest(question, reference, typed), "--confirm",
                     stdout=StringIO())

    run = _bound_run(question, reference, staff)
    Question.objects.filter(pk=question.pk).update(
        hidden_test_cases=question.hidden_test_cases[:-1])
    question.refresh_from_db()
    review = _recorded_review(question, reference, run, reviewer)
    with pytest.raises(CommandError, match="STALE QUALITY RUN"):
        call_command("question_approve", "--question", str(question.pk),
                     "--operator", staff.username, "--quality-run",
                     str(run.pk), "--review", str(review.pk), "--digest",
                     _digest(question, reference, run), "--confirm",
                     stdout=StringIO())
    assert not QuestionApproval.objects.exists()


@pytest.mark.django_db
def test_approval_refuses_without_an_independent_recorded_review(topic,
                                                                 staff):
    """COMMAND (12 checks 11, GR-104): no review, and a self-review."""
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    reference = canonical(question, staff)
    _evidence(question, reference, staff)
    run = _bound_run(question, reference, staff)
    digest = _digest(question, reference, run)

    def approve(review_id):
        call_command("question_approve", "--question", str(question.pk),
                     "--operator", staff.username, "--quality-run",
                     str(run.pk), "--review", str(review_id), "--digest",
                     digest, "--confirm", stdout=StringIO())

    with pytest.raises(CommandError, match="no recorded review"):
        approve(987654)
    own = _recorded_review(question, reference, run, staff)
    with pytest.raises(CommandError, match="recorded by the approving"):
        approve(own.pk)
    assert not QuestionApproval.objects.exists()
    approve(_recorded_review(question, reference, run, _reviewer()).pk)
    assert QuestionApproval.objects.count() == 1


@pytest.mark.django_db
def test_the_artifact_blocks_approval_without_oracle_evidence(topic, staff):
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    reference = canonical(question, staff)
    passing = question_artifact.QualityOutcome.from_mapping(
        HAND_WRITTEN_REPORT)
    artifact = trust.build(question, reference, passing)
    assert any("has no successful oracle execution" in blocker
               for blocker in artifact.blockers)


def test_approval_also_blocks_on_quarantine_and_on_a_repeat():
    """Runtime for the registry, source for the duplicate refusal."""
    assert content_quarantine.blocker_for(98) is not None
    approve = _source("management/commands/question_approve.py")
    assert "content_quarantine.blocker_for(question.pk)" in approve
    assert "already records this exact artifact" in approve


@pytest.mark.django_db
def test_promotion_refuses_without_an_approval(topic, staff):
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    with pytest.raises(CommandError, match="has no approval"):
        call_command("question_promote", "--question", str(question.pk),
                     "--operator", staff.username, "--dry-run",
                     stdout=StringIO())


def _approved(topic, staff):
    """A PENDING_REVIEW question with a bound, independent approval."""
    from groups.conftest import bound_approval
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    Question.objects.filter(pk=question.pk).update(status="PENDING_REVIEW")
    question.refresh_from_db()
    reference = canonical(question, staff)
    _evidence(question, reference, staff)
    approval = bound_approval(question, reference, approver=staff,
                              reviewer=_reviewer())
    return question, reference, approval


def _promote(question, staff):
    out = StringIO()
    call_command("question_promote", "--question", str(question.pk),
                 "--operator", staff.username, "--confirm", stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_promotion_refuses_when_reference_or_evidence_moves(topic, staff):
    """COMMAND (14 checks 7 and 8): a retired reference, then deleted Oracle
    evidence, each refuse promotion of an otherwise valid approval."""
    question, reference, _approval = _approved(topic, staff)
    reference.deactivate()
    with pytest.raises(CommandError, match="no canonical reference"):
        _promote(question, staff)
    reference.activate()
    OracleExecution.objects.filter(question=question).delete()
    with pytest.raises(CommandError, match="no successful oracle execution"):
        _promote(question, staff)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_promotion_refuses_without_bound_quality_or_review(topic, staff):
    """COMMAND (14 checks 9 and 11): an approval recorded the pre-QP-G87
    way names neither, and is refused; the same artifact with both
    promotes."""
    question, reference, approval = _approved(topic, staff)
    QuestionApproval.objects.create(
        question=question, reference=reference,
        reference_source_hash=reference.source_hash,
        artifact_digest=approval.artifact_digest,
        quality_outcome=approval.quality_outcome,
        approved_by_id=staff.pk, approved_at=approval.approved_at
        + __import__("datetime").timedelta(seconds=1))
    message = None
    try:
        _promote(question, staff)
    except CommandError as exc:
        message = str(exc)
    assert message and "names no recorded quality run" in message
    assert "names no recorded review" in message
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_the_database_refuses_a_verified_draft(topic):
    """DB_CONSTRAINT (14 on 13): a raw write the command never makes. It is
    NOT the command's refusal; that is witnessed at runtime by the E3 tests
    below."""
    question = make(topic, "empty")
    with pytest.raises(IntegrityError), transaction.atomic():
        Question.objects.filter(pk=question.pk).update(
            trust_state="ORACLE_VERIFIED", verified_language="python")


# ── E3: the whole chain through REAL commands, Judge0 replaced ─────

CHAIN_REFERENCE = ("class Solution:  # REFERENCE-QPG87\n"
                   "    def solve(self, n: int) -> int:\n"
                   "        return n * 2\n")
CHAIN_MUTANT = ("class Solution:  # MUTANT-QPG87\n"
                "    def solve(self, n: int) -> int:\n"
                "        return n\n")


def _chain_judge0(monkeypatch):
    """Runs the reference by its meaning and fails every mutant."""
    for name in ("JUDGE0_API_HOST", "JUDGE0_API_KEY", "JUDGE0_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "2")

    def stand_in(source, language, stdin=""):
        if "REFERENCE-QPG87" in source:
            value = int(re.findall(r"-?\d+", stdin)[0])
            stdout = str(value * 2)
        else:
            stdout = "WRONG"
        return {"status_id": 3, "status": "Accepted", "stdout": stdout,
                "stderr": "", "compile_output": ""}

    monkeypatch.setattr(coding_views, "_run_on_judge0", stand_in)


def _walk_the_chain(tmp_path, topic, staff, monkeypatch):
    """Steps 1, 7-12 as REAL commands on a DRAFT question with twelve cases:
    capture, reference, Oracle, quality --record, review record, approval."""
    from groups.models import QualityRun
    _chain_judge0(monkeypatch)
    question = Question.objects.create(
        title="Double it", content="<p>Return twice n.</p>", topic=topic,
        base_difficulty=1200.0,
        boilerplate_code={"python": "class Solution:\n"
                                    "    def solve(self, n: int) -> int:\n"
                                    "        pass\n"},
        hidden_test_cases=[{"stdin": f"{n}\n", "expected_output": str(n * 2),
                            "category": "typical"} for n in range(1, 13)],
        hidden_wrapper_code={}, execution_contract_version="v1",
        status=Question.STATUS_DRAFT)
    batch = _frozen_batch_holding(question, staff, "qpg87-e3")
    reference = ReferenceSolution.objects.create(
        question=question, language="python", source_code=CHAIN_REFERENCE,
        origin=ReferenceSolution.ORIGIN_HUMAN)
    for action, extra in (("submit", []), ("approve", ["--confirm"]),
                          ("activate", [])):
        call_command("reference_review", action, str(reference.pk),
                     "--operator", staff.username, *extra, stdout=StringIO())
    reference.refresh_from_db()

    call_command("oracle_execute", "--question", str(question.pk),
                 "--execute", "--operator", staff.username,
                 stdout=StringIO())
    # GR-115 (QP-G90): the evidence binds a recorded version of the content.
    from groups import question_versions
    question_versions.snapshot_legacy(question, label="test-g86b-chain")
    spec = tmp_path / "chain-spec.json"
    spec.write_text(json.dumps({
        "question": question.pk, "input_contract": {"description": "n"},
        "mutants": [{"identifier": "t1-identity", "tier": 1,
                     "description": "returns n", "source": CHAIN_MUTANT},
                    {"identifier": "t2-identity", "tier": 2,
                     "description": "returns n", "source": CHAIN_MUTANT}]}),
        encoding="utf-8")
    call_command("quality_gate", "--question", str(question.pk),
                 "--operator", staff.username, "--spec", str(spec),
                 "--record", stdout=StringIO())
    run = QualityRun.objects.get(question=question)
    assert run.verdict == "PASS", run.blockers

    digest = _digest(question, reference, run)
    reviewer = _reviewer()
    call_command("question_review_record", "--question", str(question.pk),
                 "--operator", reviewer.username, "--quality-run",
                 str(run.pk), "--digest", digest, "--decision", "accept",
                 "--confirm", stdout=StringIO())
    review = QuestionReview.objects.get(question=question)
    call_command("question_approve", "--question", str(question.pk),
                 "--operator", staff.username, "--quality-run", str(run.pk),
                 "--review", str(review.pk), "--digest", digest,
                 "--confirm", stdout=StringIO())
    return question, batch


@pytest.mark.django_db
def test_e3_promotion_refuses_a_draft_at_runtime_then_promotes_once_pending(
        tmp_path, topic, staff, monkeypatch):
    """
    E3 (QP-G86b.3 closeout): question_promote's status guard at RUNTIME, on
    a chain built entirely by real commands. The command refuses first, with
    a sentence; the DB CHECK is a separate witness and is never reached.
    Then the real step 13 moves it out of DRAFT and step 14 promotes it —
    so the guard, not something else, was what refused.
    """
    question, batch = _walk_the_chain(tmp_path, topic, staff, monkeypatch)
    with pytest.raises(CommandError) as refused:
        _promote(question, staff)
    assert f"question {question.pk} is DRAFT" in str(refused.value)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED
    assert QuestionApproval.objects.get().promoted_at is None

    call_command("question_status", "--batch", batch.batch_key,
                 "--question", str(question.pk), "--to", "PENDING_REVIEW",
                 "--digest", pre_image.live_digest(question),
                 "--reason", "E3", "--operator", staff.username, "--local",
                 "--apply", stdout=StringIO())
    _promote(question, staff)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
    assert question.verified_language == "python"


@pytest.mark.django_db
def test_e3_the_status_guard_under_the_lock_refuses_at_runtime(
        tmp_path, topic, staff, monkeypatch):
    """The SECOND status guard — re-read under the row lock — reached by
    letting the preflight read see PENDING_REVIEW while the row stays
    DRAFT: the race it exists for."""
    question, _batch = _walk_the_chain(tmp_path, topic, staff, monkeypatch)
    real = trust.resolve_question

    def preflight_sees_pending(question_id, alias="default"):
        row = real(question_id, alias)
        row.status = Question.STATUS_PENDING_REVIEW
        return row

    monkeypatch.setattr(trust, "resolve_question", preflight_sees_pending)
    with pytest.raises(CommandError, match="is DRAFT under lock; nothing "
                                           "written"):
        _promote(question, staff)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_publication_re_checks_the_reference_the_evidence_and_the_bound_evidence(  # noqa: E501
        topic, staff):
    """FUNCTION (15 checks 7, 8, 9 and 11): `_publication_blockers`, the
    check the publication edge calls, on a promoted question."""
    question, reference, approval = _approved(topic, staff)
    _promote(question, staff)
    question.refresh_from_db()

    def blockers():
        found, _evidence_shown = status_command.Command()._publication_blockers(
            question, "default", Question.STATUS_PUBLISHED)
        return found

    assert blockers() == []
    OracleExecution.objects.filter(question=question).delete()
    assert any("no successful oracle execution" in b for b in blockers())

    _evidence(question, reference, staff)
    with bypassing_append_only():  # GR-110 test-only
        # question_version too: since GR-115 a version-bound approval must
        # rest on a run and a review (CHECK), so the tampered row is shaped
        # like the pre-QP-G87 row it imitates.
        QuestionApproval.objects.filter(pk=approval.pk).update(
            review=None, question_version=None)
    assert any("names no recorded review" in b for b in blockers())

    with bypassing_append_only():  # GR-110 test-only
        QuestionApproval.objects.filter(pk=approval.pk).update(
            review=approval.review, quality_run=None)
    assert any("names no recorded quality run" in b for b in blockers())

    reference.deactivate()
    with pytest.raises(CommandError, match="no canonical reference"):
        blockers()


def test_promotion_and_publication_rebuild_reference_and_evidence():
    """SOURCE. Both commands resolve the canonical reference and rebuild the
    artifact, whose blockers carry the Oracle evidence; those two functions
    are exercised at runtime by the witnesses above."""
    for relative in ("management/commands/question_promote.py",
                     "management/commands/question_status.py"):
        source = _source(relative)
        assert "trust.resolve_reference(" in source, relative
        assert "trust.build(" in source and ".blockers" in source, relative


@pytest.mark.django_db
def test_publication_is_reachable_only_from_pending_review(topic):
    question = make(topic, "origin_unknown")
    edges = status_command.Command()
    assert any("not a legal transition" in blocker for blocker in
               edges._transition_blockers(question, "DRAFT", "PUBLISHED"))
    assert edges._transition_blockers(
        question, "PENDING_REVIEW", "PUBLISHED") == []
    assert status_command.GATED_TARGET == Question.STATUS_PUBLISHED


@pytest.mark.django_db
def test_publication_refuses_without_an_approval_or_promotion(topic):
    question = make(topic, "origin_unknown")
    blockers, _evidence = status_command.Command()._publication_blockers(
        question, "default", Question.STATUS_PUBLISHED)
    assert any("not ORACLE_VERIFIED" in blocker for blocker in blockers)
    assert any("has no approval" in blocker for blocker in blockers)


@pytest.mark.parametrize("language", ["javascript", "java", "c", "cpp"])
def test_the_reviewed_signature_route_is_python_only(language):
    refusals = reseed_authoring.validate_signature(
        "", FIVE_STARTERS[language], language=language)
    assert refusals == [
        f"signature declaration supports python only, not {language!r}"]
    assert '"starter_python"' in _source("reseed_generation.py")


@pytest.mark.django_db
def test_a_question_is_served_as_practice_before_any_oracle_step(topic):
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    assert (question.status, question.trust_state) == ("DRAFT", "UNVERIFIED")
    assert question.pk in set(coding_views._servable_questions()
                              .values_list("pk", flat=True))


def test_generation_may_call_an_llm_and_two_steps_use_judge0():
    provider = next(a for a in _parser("reseed_generate")._actions
                    if "--provider" in a.option_strings)
    assert provider.default == "stub"
    generate = _source("management/commands/reseed_generate.py")
    assert '"gemini": gen.GeminiProvider' in generate
    assert '"groq": gen.GroqProvider' in generate
    assert "JUDGE0_CPU_TIME_LIMIT" in _source(
        "management/commands/oracle_execute.py")
    assert "--structural-only" in _source(
        "management/commands/quality_gate.py")


# ── QP-G86b.3: a blocked Oracle, the Judge0 limits, missing references,
#    and the --limit rules ─────────────────────────────────────────────

def _no_judge0(monkeypatch):
    """No Judge0 host, key or URL: the runtime lookup returns before any
    request, and the runner below records instead of executing."""
    for name in ("JUDGE0_API_HOST", "JUDGE0_API_KEY", "JUDGE0_URL"):
        monkeypatch.delenv(name, raising=False)
    executed = []

    def judge0_stand_in(source, language, stdin=""):
        executed.append(stdin)
        return {"status_id": 3, "status": "Accepted", "stdout": "x",
                "stderr": "", "compile_output": ""}

    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_stand_in)
    return executed


@pytest.mark.django_db
@pytest.mark.parametrize("record", [False, True], ids=["dry-run", "execute"])
def test_a_blocked_oracle_run_executes_nothing_and_still_exits_0(
        topic, staff, monkeypatch, record):
    """A question with a suite but no canonical reference: the run is
    blocked, no case executes, nothing is recorded — and the command
    returns normally, which `manage.py` reports as exit status 0 (only a
    CommandError makes it exit 1)."""
    executed = _no_judge0(monkeypatch)
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "2")
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    ReferenceSolution.objects.create(
        question=question, language="python",
        source_code=FIVE_STARTERS["python"],
        origin=ReferenceSolution.ORIGIN_HUMAN)
    argv = ["--question", str(question.pk)]
    if record:
        argv += ["--execute", "--operator", staff.username]

    call_command("oracle_execute", *argv, stdout=StringIO())

    assert executed == []
    assert OracleExecution.objects.count() == 0


@pytest.mark.django_db
def test_oracle_execute_needs_at_least_one_judge0_limit(topic, staff,
                                                        monkeypatch):
    """QP-G94 GR-145: limits default to the one certified policy (5.0 /
    256000), so `--execute` runs with neither variable set; a MISCONFIGURED
    limit is refused before any request."""
    _no_judge0(monkeypatch)
    question = make(topic, "origin_unknown", content=REAL_STATEMENT)
    argv = ["--question", str(question.pk), "--execute", "--operator",
            staff.username]
    for name in ("JUDGE0_CPU_TIME_LIMIT", "JUDGE0_MEMORY_LIMIT"):
        monkeypatch.delenv(name, raising=False)
    call_command("oracle_execute", *argv, stdout=StringIO())
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "abc")
    with pytest.raises(CommandError, match="JUDGE0_CPU_TIME_LIMIT"):
        call_command("oracle_execute", *argv, stdout=StringIO())


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["submit", "approve", "activate"])
def test_reference_review_refuses_a_missing_reference(staff, action):
    missing = (ReferenceSolution.objects.order_by("-pk")
               .values_list("pk", flat=True).first() or 0) + 1000
    argv = [action, str(missing), "--operator", staff.username]
    if action == "approve":
        argv.append("--confirm")
    with pytest.raises(CommandError,
                       match=f"No reference solution with id {missing}"):
        call_command("reference_review", *argv, stdout=StringIO())


def test_the_notice_states_the_real_limit_rules():
    """The defaults and bounds printed are read from the parsers and the
    command, not restated: reseed_generate has no maximum."""
    route = p27_route.P27_ROUTE
    blocks = {s.step: _printed_block(n, s) for n, s in enumerate(route, 1)}
    generate = next(a for a in _parser("reseed_generate")._actions
                    if "--limit" in a.option_strings)
    orchestrate = next(a for a in _parser("reseed_orchestrate")._actions
                       if "--limit" in a.option_strings)
    assert (f"--limit N, default {generate.default}, no maximum"
            in blocks["generate"])
    assert (f"--limit N, default {orchestrate.default}, "
            f"1-{orchestrate_command.MAX_SLICE}" in blocks["orchestrate"])
    assert "MAX_SLICE" not in _source("management/commands/reseed_generate.py")
    assert 'options["limit"]' in _source(
        "management/commands/reseed_generate.py")


@pytest.mark.django_db
def test_orchestration_refuses_a_limit_outside_1_to_50(staff, open_batch):
    for limit in ("0", "51"):
        with pytest.raises(CommandError, match="--limit must be between 1 "
                                               "and 50"):
            call_command("reseed_orchestrate", "--batch",
                         open_batch.batch_key, "--operator", staff.username,
                         "--local", "--limit", limit, stdout=StringIO())


# ── stale P2.7 messages (R-6) and the README ────────────────────────

def test_the_notice_corrects_two_stale_p27_messages():
    """The warnings exist because the stale text still does (SOURCE); if
    either message is fixed, this test says so and the warning can go."""
    assert '"Stages 3-8 (hidden tests, contract, oracle' in _source(
        "management/commands/reseed_orchestrate.py")
    assert "question-approval step that does not yet exist" in _source(
        "management/commands/oracle_execute.py")
    notice = p27_route.ROUTE_NOTICE
    assert "closing message lists hidden tests before the contract" in notice
    assert "no question-approval step exists" in notice


README = BACKEND_DIR.parents[1] / "README.md"


def _readme_row(command):
    """The README table row whose first cell is `command` (in backticks) or,
    for a row that names no command, exactly `command`."""
    cells = (f"| `{command}` |", f"| {command} |")
    rows = [line for line in README.read_text(encoding="utf-8").splitlines()
            if line.startswith(cells)]
    assert len(rows) == 1, command
    return rows[0]


#: The README row that documents the route (QP-G89: the command is gone).
ROUTE_ROW = "P2.7 route (`groups/p27_route.py`)"


def test_the_readme_gives_the_route_with_its_flags_and_warnings():
    row = _readme_row(ROUTE_ROW)
    for phrase in ("--apply", "--confirm", "--execute", "--emit",
                   "--report-out", "--local", "not a completed",
                   "GR-102", "GR-103", "GR-104", "GR-105",
                   "never been run end to end", "only through Java",
                   "still exits 0"):
        assert phrase in row, phrase


def test_the_readme_names_the_real_role_for_reseed_orchestrate():
    settings_source = (BACKEND_DIR / "LearnLM" / "settings.py").read_text(
        encoding="utf-8")
    assert "DATABASES['reseed']" not in settings_source
    assert ops.ALLOWED_RESEED_ROLES == frozenset({"learnlm_reseed_rw"})
    row = _readme_row("reseed_orchestrate")
    assert "learnlm_reseed_rw" in row
    assert "no alias" in row and not row.endswith("| `reseed` |")


def test_the_readme_records_that_the_legacy_writers_are_gone():
    """QP-G89: the README no longer offers the deleted commands, and says
    why: the old sentence that backfill "still asks an LLM" was stale."""
    readme = README.read_text(encoding="utf-8")
    assert "still asks an LLM" not in readme
    for gone in ("reseed_questions", "backfill_boilerplate",
                 "restore_questions", "cleanup_question_bank --apply"):
        assert f"| `{gone}` |" not in readme, gone
        assert not (COMMANDS_DIR / f"{gone.split()[0]}.py").exists(), gone
    assert "is an unknown command" in readme


def test_the_readme_describes_how_each_p27_command_writes():
    readme = README.read_text(encoding="utf-8")
    assert "Every one of these is **dry-run by default**" not in readme
    for phrase in ("`--apply`", "`--confirm`", "`--execute`", "`--emit`",
                   "`--report-out`", "`--dry-run`", "`JUDGE0_CPU_TIME_LIMIT`",
                   "`JUDGE0_MEMORY_LIMIT`", "default 5", "1-50",
                   "no maximum", "still exits 0"):
        assert phrase in readme, phrase


# ═════════════════════════════════════════════════════════════
# Nothing is read, written or generated
# ═════════════════════════════════════════════════════════════

def test_the_observer_covers_every_alias_settings_can_define():
    from common.operator_aliases import ALL_ALIASES
    settings_source = (BACKEND_DIR / "LearnLM" / "settings.py").read_text(
        encoding="utf-8")
    # QP-G95 (GR-156): settings.py defines operator aliases only through
    # the helper; the helper's list is the observer's list.
    assert set(re.findall(r"DATABASES\[['\"]([a-z_]+)['\"]\]",
                          settings_source)) == {"default"}
    assert "build_operator_aliases(" in settings_source
    assert set(ALL_ALIASES) == set(ROLE_ALIASES)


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
    assert_unknown_command(refusal)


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
    path = path or pathlib.Path(p27_route.__file__)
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


def test_the_route_module_imports_no_llm_network_or_write_machinery():
    offending = {path for path in _imports(_module_tree())
                 if FORBIDDEN_IMPORT_PARTS & set(path.split("."))}
    assert offending == set()


#: Everything the route module may import (QP-G89: it was the retired
#: command until D-core deleted it). The deny-list above names what was
#: thought of; this names what is allowed, so `subprocess`, `os`, `ctypes`
#: or any module nobody listed is refused too.
ALLOWED_IMPORTS = frozenset({"typing", "typing.NamedTuple"})


def test_the_route_module_imports_only_what_it_needs():
    assert _imports(_module_tree()) - ALLOWED_IMPORTS == set()


def test_the_route_module_makes_no_write_or_dynamic_call():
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
    start = "groups.p27_route"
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
    assert start in reachable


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
