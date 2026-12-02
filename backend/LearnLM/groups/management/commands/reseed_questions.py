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

The P2.7 workflow, each step under its own authority, role and gates (each
command documents its arguments in its module docstring):

  1. reseed_generate      statement and starter artifact FILES, offline, from
                          an operator-supplied specification; no database write
  2. reseed_orchestrate   applies reviewed statements and signatures through
                          reseed_statement and declare_signature; stops at
                          SIGNATURE_WRITTEN
  3. reseed_contract      selects the execution contract
  4. expand_hidden_tests  adds hidden test cases from a reviewed plan
  5. oracle_execute       runs the canonical reference against the hidden
                          cases and reports whether they agree
  6. question_approve     records a human approval of the grading artifact
  7. question_promote     sets trust_state and verified_language
  8. question_status      moves the question along its status lifecycle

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


#: The approved route, in order. Every name is an existing management
#: command; a test checks that, so the notice cannot drift into fiction.
P27_WORKFLOW = (
    "reseed_generate", "reseed_orchestrate", "reseed_contract",
    "expand_hidden_tests", "oracle_execute", "question_approve",
    "question_promote", "question_status",
)

RETIREMENT_NOTICE = (
    "reseed_questions is retired (QP-G86b). It no longer creates or updates "
    "questions, statements, starter code or hidden tests, and it calls no "
    "LLM. Nothing was read or written.\n"
    "Author placeholder questions through the P2.7 workflow:\n"
    "  1. reseed_generate      statement and starter artifact files, offline, "
    "from an operator-supplied specification\n"
    "  2. reseed_orchestrate   applies reviewed statements and signatures "
    "(reseed_statement, declare_signature)\n"
    "  3. reseed_contract      selects the execution contract\n"
    "  4. expand_hidden_tests  adds hidden test cases from a reviewed plan\n"
    "  5. oracle_execute       runs the canonical reference against the "
    "hidden cases\n"
    "  6. question_approve     records a human approval of the grading "
    "artifact\n"
    "  7. question_promote     sets trust from that approval\n"
    "  8. question_status      moves the question along its status lifecycle\n"
    "Each command documents its arguments in its module docstring."
)


class Command(BaseCommand):
    help = ("RETIRED (QP-G86b). Refuses every invocation and writes nothing; "
            "author questions through the P2.7 workflow (see the notice).")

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
