"""
Django management command: reseed_questions — RETIRED (QP-G86b, 2026-12-02).

    python manage.py reseed_questions [any legacy flag]    # always refused

Every invocation is refused with `CommandError`, `--dry-run` included. The
command reads no question, calls no LLM, writes no file and writes nothing to
the database. It remains only so that old scripts and runbooks receive a
clear notice instead of an unknown-command error.

── What it used to do ──────────────────────────────────────────────────────

It asked an LLM for a statement, starter code in five languages and a hidden
test suite for every placeholder question, and saved them. The LLM's expected
outputs became grading truth that nothing had executed. Before P2.7b
(2026-08-11) the cases were stored with no provenance tag at all, and any
existing suite was overwritten; from P2.7b they were tagged `llm_unverified`.
A request-time grading fallback in `coding_views` (removed in P2.5,
2026-08-10) stored LLM cases untagged too.

── Why it is retired, not repaired ─────────────────────────────────────────

QP-G86 refused to store LLM expected outputs by reading the `source` tag. The
independent review found what no tag check can settle:

  B1  "no tag" is not evidence of review: the writers above stored untagged
      LLM suites, and giving such a question a real statement makes its
      suite servable;
  B2  replacing a starter under a live suite changes what the stored answers
      mean, because every stored case is bound against the declared
      signature (see `reseed_authoring`).

Its only remaining write was exactly that pair, so the owner retired the
whole write path rather than add more label checks.

── What to use instead ─────────────────────────────────────────────────────

The P2.7 route, `P27_ROUTE` below: fourteen steps over thirteen commands
(`question_status` runs twice), each command with its own role and gates.
The order was read from the commands' own code (QP-G86b.1, after the first
version of this notice omitted five required commands). QP-G86b.2, after an
independent review, stopped calling every dependency a check. Each one now
has a kind, and only the first is a check the command itself makes:

  checked            the command refuses unless the earlier result is there
  checked if --batch only when the optional --batch is given
  file               it reads a file the earlier step writes; it checks the
                     file exists and parses, never where it came from
  soft               nothing refuses; the result is a failure instead
  order              it must come later, but nothing checks that it does

Each step also carries `run`: the flags, read from its parser, that make it
act. Without them most steps print only a plan. `test_qpg86b_legacy_reseed_
retired` pins every dependency with a witness labelled by its evidence: it
runs the real command, calls the real check, or only searches source text.
None of that shows the route works end to end; it has never been run on a
real question. The refusal prints the route, with three disclosures:

  * Python only (GR-101): the reviewed route generates and declares Python
    starters only; JavaScript, Java, C and C++ have no reviewed
    starter-authoring route yet;
  * served before verified (GR-28): once a question has a real statement and
    hidden tests it is served as practice, whatever its status or trust;
  * external services: `reseed_generate` may call Gemini or Groq as a
    formatter, and `oracle_execute` and `quality_gate` run code on Judge0.

── What remains in this module ─────────────────────────────────────────────

Pure helpers that read and return values only: the provenance tag
(`SOURCE_LLM_UNVERIFIED`, `tag_unverified`) and the generation validators
(`_validate_ai_payload`, `_validate_starter_code`, `_readiness_blocker`,
`_python_is_annotated`). No production code calls them. They are kept because
their tests pin contracts the documentation still cites — the hidden-test
floor, C/C++ entry points, Python annotations and readiness delegation — and
removing them is a separate cleanup.
"""

import logging
import re
from typing import NamedTuple

from django.core.management.base import BaseCommand, CommandError

from groups import hidden_tests
from groups.utils import normalize_output

logger = logging.getLogger("reseed_questions")

# The coverage FLOOR (M2 P2.7b). Twelve is the minimum a proposal must clear,
# NOT evidence of coverage.
MIN_TEST_CASES = hidden_tests.MIN_HIDDEN_TESTS

#: The provenance tag the command stamped on every case it stored from
#: P2.7b (2026-08-11) until its retirement. Suites stored before that carry
#: no tag at all — which is why the absence of this tag proves nothing.
#:
#: `source` is an optional field in the P2.5 hidden-test contract.
SOURCE_LLM_UNVERIFIED = "llm_unverified"


def tag_unverified(cases):
    """
    Stamp proposed cases with their provenance, without altering their values.

    Deliberately does NOT touch `stdin` or `expected_output`.
    """
    tagged = []
    for case in cases:
        if isinstance(case, dict):
            case = {**case, "source": SOURCE_LLM_UNVERIFIED}
        tagged.append(case)
    return tagged


#: How one step depends on an earlier one (QP-G86b.2). Only CHECKED means
#: the dependent command itself refuses when the earlier result is missing.
CHECKED = "checked"
IF_BATCH = "checked if --batch"
FILE = "file"
SOFT = "soft"
ORDER = "order"
DEPENDENCY_KINDS = (CHECKED, IF_BATCH, FILE, SOFT, ORDER)

#: How each kind is printed, with the earlier step numbers in place of {}.
#: Only CHECKED is printed as "checks".
KIND_LABELS = {
    CHECKED: "checks {}",
    IF_BATCH: "with --batch, checks {}",
    FILE: "reads a file from {}",
    SOFT: "does not refuse without {}",
    ORDER: "must follow {}, unchecked",
}

#: What each kind means, in the order the notice explains them.
KIND_MEANINGS = {
    CHECKED: "the command itself refuses, or stops without acting, unless "
             "step N's result is there",
    IF_BATCH: "checked only when the optional --batch is given",
    FILE: "it needs a file step N writes; it checks the file exists and "
          "parses, never where it came from",
    SOFT: "nothing refuses; without step N the result is a failure instead",
    ORDER: "it must come after step N, but nothing checks that it did",
}


class Dependency(NamedTuple):
    """One earlier step this step depends on, and how."""
    on: str
    kind: str


class P27Step(NamedTuple):
    """One step: the command, the flags that make it act, what it does, and
    the earlier steps it depends on."""
    step: str
    command: str
    run: str
    does: str
    needs: tuple


#: The P2.7 route, in order. Read from the commands' code (QP-G86b.1) and
#: classified (QP-G86b.2): every dependency is pinned, with its kind and the
#: kind of evidence behind it, in `test_qpg86b_legacy_reseed_retired`. The
#: `run` flags were read from each command's argument parser. `reference`
#: may run at any point before `reference_review`; nothing in the code orders
#: it against the authoring steps. The route has never been run end to end.
P27_ROUTE = (
    P27Step(
        "capture", "preimage_capture",
        "--batch B --questions ID ... --purpose TEXT --operator U --apply; "
        "then --batch B --freeze --operator U --apply",
        "opens a remediation batch and captures each listed question's "
        "pre-image; the second run freezes the batch, after which its "
        "membership cannot change", ()),
    P27Step(
        "generate", "reseed_generate",
        "--spec-dir DIR --out-dir DIR --batch B --operator U --emit "
        "(without --emit nothing is written; --limit N, default 5, no "
        "maximum)",
        "writes <id>.statement.html and a Python <id>.starter.py from "
        "operator specifications: files only, no database write. Pass the "
        "frozen batch: without --batch the manifest marks the files "
        "inapplicable, but no later step reads that mark, and files are "
        "applied by question id alone, from any batch or none (GR-103). The "
        "formatter is a stub by default, or Gemini/Groq via --provider",
        (Dependency("capture", IF_BATCH),)),
    P27Step(
        "orchestrate", "reseed_orchestrate",
        "--batch B --operator U --content-dir DIR --statement-alias A "
        "--signature-alias A --apply (--limit N, default 5, 1-50)",
        "once a human has reviewed those files, applies them through "
        "reseed_statement and declare_signature (Python signatures only); "
        "refuses a batch that is not frozen; stops at SIGNATURE_WRITTEN. Its "
        "closing message lists hidden tests before the contract: follow "
        "this route instead",
        (Dependency("capture", CHECKED), Dependency("generate", FILE))),
    P27Step(
        "contract", "reseed_contract",
        "--batch B --question Q --expect-digest D --reason TEXT --operator U "
        "--apply",
        "chooses the execution contract for a question the frozen batch "
        "holds; refuses until the Python signature is declared. Do it "
        "before step 5: step 5 does not check it, and once any hidden test "
        "exists this command refuses, so a skipped choice stays at the "
        "default v1 and changing it may need a rollback (GR-105)",
        (Dependency("capture", CHECKED), Dependency("orchestrate", CHECKED))),
    P27Step(
        "suite", "expand_hidden_tests",
        "--batch B --question Q --plan PLAN --reason TEXT --operator U "
        "--apply (--expect-digest D optional)",
        "adds hidden test cases from a reviewed plan to a question the "
        "frozen batch holds a pre-image of; each case must bind to the "
        "declared signature under the question's current contract. Before "
        "step 3 it refuses every case, but only through Java's v1 check: "
        "on the variadic placeholder stub Python and JavaScript admit the "
        "case, and C and C++ are not validated. It does not check that step "
        "4 ran (GR-105)",
        (Dependency("capture", CHECKED), Dependency("orchestrate", CHECKED),
         Dependency("contract", ORDER))),
    P27Step(
        "reference", "reference_create",
        "--question Q --language L --source-file F --origin O --operator U "
        "--confirm (without --confirm it refuses; there is no dry run)",
        "stores a reference solution from a file, as DRAFT and inactive",
        ()),
    P27Step(
        "reference_review", "reference_review",
        "submit ID --operator U; approve ID --operator U --confirm; "
        "activate ID --operator U",
        "submit, approve, activate: only an approved, active, unchanged "
        "reference is canonical, and a question has exactly one",
        (Dependency("reference", CHECKED),)),
    P27Step(
        "oracle", "oracle_execute",
        "--question Q --execute --operator U",
        "runs every stored hidden case twice against the canonical "
        "reference on Judge0 and, with --execute, records each execution. "
        "Without --execute it still runs every case on Judge0, using quota, "
        "and records nothing. --execute refuses unless JUDGE0_CPU_TIME_LIMIT "
        "or JUDGE0_MEMORY_LIMIT is set (its message asks for both). A "
        "blocked run - no canonical reference, or no suite - runs no case "
        "and records nothing, and still exits 0. It cannot write expected "
        "outputs and does not "
        "decide who is right when it disagrees with a stored answer: a human "
        "adjudicates, then repairs the answer (remediate_hidden_tests) or "
        "replaces the reference, and the step is re-run. Its help text says "
        "no question-approval step exists; steps 10-11 are that step",
        (Dependency("suite", CHECKED),
         Dependency("reference_review", CHECKED))),
    P27Step(
        "quality", "quality_gate",
        "--question Q --operator U --spec SPEC --report-out FILE",
        "runs the mutation quality gate against the stored suite on Judge0 "
        "and, with --report-out, writes a JSON report; no database write. "
        "An empty or short suite is not refused: the report fails. A "
        "--structural-only run executes nothing, writes no report and cannot "
        "pass. The report is a plain file whose recorded provenance nothing "
        "checks (GR-102): re-run the gate after any change to the suite",
        (Dependency("suite", SOFT),)),
    P27Step(
        "review", "question_review",
        "--question Q --operator U --quality-report FILE",
        "read-only: shows the grading artifact and prints its digest; needs "
        "the canonical reference and the quality report file, and lists as "
        "blockers every case without agreeing Oracle executions that match "
        "the stored answer. It leaves no record that anyone reviewed "
        "anything (GR-104)",
        (Dependency("reference_review", CHECKED),
         Dependency("quality", FILE))),
    P27Step(
        "approve", "question_approve",
        "--question Q --operator U --quality-report FILE --digest D --confirm "
        "(without --confirm it refuses; --dry-run only prints the plan)",
        "records a human approval of that digest and quality report; it "
        "changes no trust field. It refuses while any blocker remains: "
        "missing or disagreeing Oracle evidence, a failing quality verdict, "
        "a content-quarantine entry for the question, or an approval of this "
        "exact artifact already on record. It does not check that step 10 "
        "ran: its own --dry-run prints the same digest, and no second "
        "reviewer is required (GR-104)",
        (Dependency("reference_review", CHECKED),
         Dependency("oracle", CHECKED), Dependency("quality", FILE),
         Dependency("review", ORDER))),
    P27Step(
        "pending", "question_status",
        "--batch B --question Q --to PENDING_REVIEW --digest D --reason TEXT "
        "--operator U --apply",
        "moves a question the frozen batch holds out of DRAFT; it needs no "
        "Oracle or approval evidence, but promotion refuses a DRAFT question",
        (Dependency("capture", CHECKED),)),
    P27Step(
        "promote", "question_promote",
        "--question Q --operator U --confirm (without --confirm it refuses; "
        "--dry-run only prints the plan)",
        "sets trust_state ORACLE_VERIFIED and verified_language only if, at "
        "that moment, an approval exists, its schema and digest still match, "
        "the reference is canonical, the Oracle evidence resolves, the "
        "approved quality verdict passed and the status is not DRAFT",
        (Dependency("reference_review", CHECKED),
         Dependency("oracle", CHECKED), Dependency("approve", CHECKED),
         Dependency("pending", CHECKED))),
    P27Step(
        "publish", "question_status",
        "--batch B --question Q --to PUBLISHED --digest D --reason TEXT "
        "--operator U --apply",
        "requires ORACLE_VERIFIED, status PENDING_REVIEW and the promoted "
        "approval, re-checked: its reference still canonical, its digest "
        "still matching, no artifact blocker; adaptive eligibility then "
        "holds in the verified language only",
        (Dependency("capture", CHECKED),
         Dependency("reference_review", CHECKED),
         Dependency("oracle", CHECKED), Dependency("approve", CHECKED),
         Dependency("pending", CHECKED), Dependency("promote", CHECKED))),
)

_NUMBER = {step.step: number for number, step in enumerate(P27_ROUTE, 1)}


def _route_lines(number, step):
    """The step's line — number, command, dependencies, what it does — and
    its `run:` line."""
    parts = []
    for kind in DEPENDENCY_KINDS:
        numbers = sorted(_NUMBER[d.on] for d in step.needs if d.kind == kind)
        if numbers:
            listed = ", ".join(map(str, numbers))
            parts.append(KIND_LABELS[kind].format(listed))
    needs = f"[{'; '.join(parts)}] " if parts else ""
    return [f"{number:>2}. {step.command:<19} {needs}{step.does}",
            f"      run: {step.run}"]


#: The commands of the route, in order (`question_status` appears twice).
P27_WORKFLOW = tuple(step.command for step in P27_ROUTE)

RETIREMENT_NOTICE = "\n".join(
    ["reseed_questions is retired (QP-G86b). It no longer creates or updates "
     "questions, statements, starter code or hidden tests, and it calls no "
     "LLM. Nothing was read or written.",
     "Author placeholder questions through the P2.7 route below, in this "
     "order. The list was checked against the commands' code; the route "
     "itself has never been run end to end.",
     "How to read it:",
     "  - run: gives the flags that make a step act. Without them most "
     "steps only print a plan, and a dry run is not a completed step: "
     "nothing it shows has been written, verified, approved or published. "
     "On production every --apply also needs --confirm; on any other "
     "database the batch commands need --local. Each command's database "
     "alias is in the README (Content-trust commands)."]
    + [f"  - [{KIND_LABELS[kind].format('N')}]: {KIND_MEANINGS[kind]}"
       for kind in DEPENDENCY_KINDS]
    + [line for number, step in enumerate(P27_ROUTE, start=1)
       for line in _route_lines(number, step)]
    + ["Know before you start:",
       "  - Python only (GR-101): the reviewed route generates and declares "
       "Python starters only. JavaScript, Java, C and C++ have no reviewed "
       "starter-authoring route yet.",
       "  - Served before it is verified (GR-28): once a question has a real "
       "statement and hidden tests it is served as practice, whatever its "
       "status or trust, before any Oracle step has run.",
       "  - External services: reseed_generate may call Gemini or Groq; "
       "oracle_execute, with or without --execute, and quality_gate run "
       "code on Judge0 and use its quota."])


class Command(BaseCommand):
    help = ("RETIRED (QP-G86b). Refuses every invocation and writes nothing; "
            "the refusal prints the P2.7 route to use instead.")

    def add_arguments(self, parser):
        # Every legacy flag is still ACCEPTED — as plain text, so no value can
        # fail parsing — and none is acted on. An old script then reaches the
        # retirement notice instead of an argument error.
        for flag in ("--limit", "--delay", "--topic", "--failure-file",
                     "--retry-failed"):
            parser.add_argument(flag, default=None,
                                help="Accepted for compatibility; refused.")
        parser.add_argument("--dry-run", action="store_true",
                            help="Accepted for compatibility; refused.")

    def handle(self, *args, **options):
        logger.warning("reseed_questions invoked after its retirement "
                       "(QP-G86b); refused, nothing read or written")
        raise CommandError(RETIREMENT_NOTICE)

    # ------------------------------------------------------------------
    # Retained pure validators (see the module docstring). They read their
    # arguments and return a refusal string or None; nothing else.
    # ------------------------------------------------------------------
    # Per-language starter validation (M2 P2.7b).
    #
    # The generator was producing templates that CANNOT run under the
    # execution model they are for: `class Solution { ... };` for C++ and a
    # bare `int methodName(...)` for C. Both languages are self-contained —
    # `_build_executable` runs them raw with no wrapper — so a template with
    # no main() has no entry point and cannot link. Every C/C++ starter it
    # has ever produced is unusable.
    #
    # Python is also checked for parameter annotations, because the v2
    # contract types arguments from the signature; without them it falls back
    # to a heuristic where a single-token line is a scalar, which is wrong for
    # a valid one-element array. The annotation belongs in the template, not
    # in a guess at grading time.
    # ------------------------------------------------------------------
    SELF_CONTAINED = ("c", "cpp", "c++")
    REFLECTION = ("python", "java", "javascript", "js")

    def _validate_starter_code(self, starter):
        if isinstance(starter, str):
            starter = {"python": starter}
        if not isinstance(starter, dict):
            return "starter_code is neither a string nor an object"

        for language, template in starter.items():
            key = str(language).lower()
            if not isinstance(template, str) or not template.strip():
                return f"starter_code[{key}] is empty"

            if key in self.SELF_CONTAINED:
                if "main" not in template:
                    return (
                        f"starter_code[{key}] has no main(); {key} is "
                        f"self-contained and runs with no wrapper, so a "
                        f"Solution-class template cannot link"
                    )
            elif key in self.REFLECTION:
                if "Solution" not in template:
                    return (
                        f"starter_code[{key}] has no Solution class; the "
                        f"{key} harness resolves the method by reflection"
                    )
                if key == "python" and not self._python_is_annotated(template):
                    return (
                        "starter_code[python] has unannotated parameters; the "
                        "v2 contract types arguments from the signature"
                    )

            # Whatever the readiness predicate can prove (M2 P2.38 / M6).
            #
            # The checks above look for a Solution class and for annotations
            # BEING PRESENT. Neither parses the template, and neither asks
            # whether the annotation names resolve — so this validator has
            # always accepted `nums: List[int]` with no import, which raises
            # NameError before the learner's first line, and a starter whose
            # newlines were lost, which does not parse at all. 84 and 21
            # questions in the bank respectively.
            #
            # Delegated rather than restated: `language_readiness` is the one
            # definition of "can this execute", and a second partial copy here
            # is how the two answers drift.
            problem = self._readiness_blocker(key, template)
            if problem:
                return f"starter_code[{key}] {problem}"
        return None

    @staticmethod
    def _readiness_blocker(language, template):
        """
        The readiness refusal for this starter, or None.

        `structural_type` is deliberately allowed through. A signature naming
        TreeNode/ListNode genuinely cannot execute today, but that is the
        M5 structural-input gap, not a generation defect — rejecting it here
        would make every tree and linked-list question ungeneratable while
        M5 is still undecided. It stays visible in
        `language_readiness_report` instead of being blocked at the source.
        """
        from groups import language_readiness

        result = language_readiness.assess_source(template, language)
        if result.ready or result.cause == language_readiness.STRUCTURAL_TYPE:
            return None
        return result.reason

    @staticmethod
    def _python_is_annotated(template):
        """
        Every parameter besides `self` carries an annotation.

        Reads the signature rather than guessing from names: a heuristic over
        identifiers ("nums must be a list") is exactly the fragile inference
        this check exists to remove.
        """
        match = re.search(r"def\s+\w+\s*\(([^)]*)\)", template)
        if not match:
            return False
        params = [p.strip() for p in match.group(1).split(",") if p.strip()]
        for param in params:
            if param in ("self", "cls") or param.startswith("*"):
                continue
            if ":" not in param:
                return False
        return True

    # ------------------------------------------------------------------
    # Schema + content-quality validation.
    #
    # IMPORTANT: an empty string is a *valid* expected_output for some problems
    # (e.g. "Longest Common Prefix" returning "" when there's no common prefix).
    # We only reject a test case when the key is truly absent or None — not when
    # it holds a legitimate falsy value.
    # ------------------------------------------------------------------
    def _validate_ai_payload(self, ai_data):
        if not isinstance(ai_data, dict):
            return "AI response is not a JSON object"

        required_keys = ("content", "starter_code", "hidden_test_cases")
        missing = [k for k in required_keys if k not in ai_data]
        if missing:
            return f"missing keys: {missing}"

        if not isinstance(ai_data["content"], str) or len(ai_data["content"].strip()) < 20:
            return "content is empty or too short"

        starter_problem = self._validate_starter_code(ai_data["starter_code"])
        if starter_problem:
            return starter_problem

        # starter_code may be a plain string (legacy: python only) or an
        # object keyed by language. Either way python must be present.
        starter = ai_data["starter_code"]
        if isinstance(starter, dict):
            python_starter = starter.get("python", "")
            if not isinstance(python_starter, str) or not python_starter.strip():
                return "starter_code object missing a python entry"
        elif not isinstance(starter, str) or not starter.strip():
            return "starter_code is empty"

        test_cases = ai_data["hidden_test_cases"]
        if not isinstance(test_cases, list) or len(test_cases) < MIN_TEST_CASES:
            got = len(test_cases) if isinstance(test_cases, list) else "non-list"
            return f"need at least {MIN_TEST_CASES} test cases, got {got}"

        for i, tc in enumerate(test_cases):
            if not isinstance(tc, dict):
                return f"test case {i} is not an object"
            if "stdin" not in tc or "expected_output" not in tc:
                return f"test case {i} missing stdin/expected_output key"
            stdin_val = tc["stdin"]
            expected_val = tc["expected_output"]
            if stdin_val is None or expected_val is None:
                # None means the AI didn't provide a value at all.
                # An empty string "" is a legitimate value and is NOT rejected here.
                return f"test case {i} has a null stdin/expected_output"
            # The grading path (services.py) calls .replace()/.strip() on
            # these unconditionally. An LLM returning an unquoted number
            # (e.g. "stdin": 5 instead of "5") passes a None-check but
            # crashes a real submission later with AttributeError — reject
            # it here instead, where it's cheap to just retry the call.
            if not isinstance(stdin_val, str) or not isinstance(expected_val, str):
                return (
                    f"test case {i} stdin/expected_output must be strings, got "
                    f"{type(stdin_val).__name__}/{type(expected_val).__name__}"
                )

        # Duplicate inputs (M2 P2.7b). A repeated stdin inflates the count
        # toward the floor while testing nothing new — precisely how a
        # generator asked for twelve cases reaches twelve cheaply. Compared on
        # NORMALISED text so trailing-whitespace variants of one input do not
        # read as two distinct cases.
        seen = {}
        for i, tc in enumerate(test_cases):
            key = normalize_output(tc["stdin"])
            if key in seen:
                return (
                    f"test case {i} duplicates the input of test case "
                    f"{seen[key]} — {len(test_cases)} cases but fewer distinct "
                    f"inputs"
                )
            seen[key] = i

        return None
