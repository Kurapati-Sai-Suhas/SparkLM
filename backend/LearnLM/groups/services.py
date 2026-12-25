"""
groups.services — grading and progression services extracted from
CodeSubmitView (frozen architecture §2.4.6: pure move, tests unchanged).

The split gives each phase of a submission a named home:

* GradingService — builds the executable (per-question DB wrapper or a
  generic language harness), fans the hidden test cases out to Judge0
  through an injected runner, and reduces the verdicts to a final status.
  The runner is injected by the caller, so the existing test seam
  (monkeypatching coding_views._run_on_judge0) keeps working unchanged.
* ProgressionService — persists the submission, closes the recommendation
  flywheel log, triggers the agentic coach, and applies every learning
  update (Elo with the repeat-solve guard, SM-2/HLR memory, mastery
  accuracy, GDCP graph decay).

Execution order is the behavioral contract: grade -> apply_submission
(one atomic, row-locked transaction per §2.2) -> coach. The coach
failure count deliberately includes the just-persisted row; the SM-2
quality scan deliberately excludes it. Network calls never happen while
locks are held: grading precedes the transaction (its result is passed
in) and the coach webhook runs after commit.

Locking model (frozen architecture §2.2): select_for_update on the
profile row first — the per-user serialization point — then on every
mastery row the submission will touch, in ascending topic-id order. The
fixed order is what precludes deadlocks.
"""

import hashlib
import logging
import re
from dataclasses import dataclass, field

from django.db import transaction

from common import languages
from groups import (
    canonical_serving, execution_adapter, execution_contract,
    execution_identity,
)
from .engines.agentic_coach import trigger_agentic_coach, visible_case_diffs
from .engines.elo_engine import EloEngine
from .engines.hlr_engine import HLREngine
# U2a: on its own line, two lines away from the agentic_coach import, so this
# branch and the U1 coach fix (which edits that import) merge without conflict.
from groups import execution_status, grading_deadline
from .hybrid_router import GDCPEngine, HierarchicalEngine, IRTEngine
from .models import (
    CodeSubmission, Question, RecommendationLog, Topic,
    UserCodingProfile, UserTopicMastery,
)
from .utils import normalize_output

logger = logging.getLogger(__name__)


# ── Generic language harnesses (LeetCode style) ──────────────────────
# Used when a question has no per-question hidden_wrapper_code entry for
# the language. C and C++ have no generic harness: under the legacy path the
# learner's source is self-contained. These three templates are also the ONLY
# per-question wrappers learner execution accepts (GR-160, QP-G95: see
# `learner_wrapper_refusal`).

GENERIC_PYTHON_WRAPPER = """{user_code}

import sys
import json

if __name__ == '__main__':
    stdin_str = sys.stdin.read().strip()
    args = None
    try:
        parsed_input = json.loads(stdin_str)
    except Exception:
        # Whole-blob parse failed. Multi-parameter questions store one JSON
        # value per line (e.g. nums1 on line 1, nums2 on line 2) — that is
        # NOT valid single-document JSON, so try one json.loads per line
        # before giving up and treating the input as an opaque string.
        lines = [ln for ln in stdin_str.split(chr(10)) if ln.strip() != '']
        try:
            args = [json.loads(ln) for ln in lines]
            parsed_input = None
        except Exception:
            parsed_input = stdin_str

    sol = Solution()
    try:
        # Auto-detect the method name dynamically
        methods = [m for m in dir(sol) if not m.startswith('_') and callable(getattr(sol, m))]
        target_method = getattr(sol, methods[0]) if methods else sol.solve

        if args is not None:
            res = target_method(*args)
        elif isinstance(parsed_input, list):
            res = target_method(*parsed_input) if type(parsed_input) is list else target_method(parsed_input)
        elif isinstance(parsed_input, dict):
            res = target_method(**parsed_input)
        else:
            res = target_method(parsed_input)

        if isinstance(res, (list, dict)):
            print(json.dumps(res).replace(" ", ""))
        elif isinstance(res, bool):
            print(str(res).lower())
        else:
            print(str(res))
    except Exception as e:
        # Reported on stderr and exited non-zero (M2 P2.6). This used to print
        # to stdout and exit 0, so Judge0 returned status_id 3 "Accepted", the
        # final-status scan for ids 7-12 could never fire, and every Python
        # runtime error was recorded as wrong_answer. The submission fails
        # either way — `all_passed` is unchanged — so this corrects the LABEL
        # without altering any verdict, which is why it applies to v1 too.
        import sys as _sys
        print(f"Runtime Error: {e}", file=_sys.stderr)
        raise SystemExit(1)
"""

GENERIC_JAVA_WRAPPER = """import java.util.*;
import java.lang.reflect.*;

public class Main {
    public static void main(String[] args) {
        Scanner scanner = new Scanner(System.in);
        StringBuilder sb = new StringBuilder();
        while (scanner.hasNextLine()) {
            sb.append(scanner.nextLine()).append("\\n");
        }
        String input = sb.toString().trim();

        try {
            Solution sol = new Solution();
            Method[] methods = Solution.class.getDeclaredMethods();
            Method targetMethod = null;
            for (Method m : methods) {
                if (Modifier.isPublic(m.getModifiers()) && !m.getDeclaringClass().equals(Object.class)) {
                    targetMethod = m;
                    break;
                }
            }

            if (targetMethod == null) {
                System.out.println("Error: No public method found in Solution class.");
                return;
            }

            Class<?>[] paramTypes = targetMethod.getParameterTypes();
            Object[] argsToPass = new Object[paramTypes.length];

            String[] inputs = input.split("\\\\n");
            for (int i = 0; i < paramTypes.length && i < inputs.length; i++) {
                Class<?> pType = paramTypes[i];
                String val = inputs[i].trim();
                if (pType == int.class || pType == Integer.class) {
                    argsToPass[i] = Integer.parseInt(val);
                } else if (pType == int[].class) {
                    String clean = val.replace("[", "").replace("]", "").trim();
                    if (clean.isEmpty()) {
                        argsToPass[i] = new int[0];
                    } else {
                        String[] parts = clean.split("[, ]+");
                        int[] arr = new int[parts.length];
                        for(int j=0; j<parts.length; j++) arr[j] = Integer.parseInt(parts[j].trim());
                        argsToPass[i] = arr;
                    }
                } else if (pType == double.class || pType == Double.class) {
                    argsToPass[i] = Double.parseDouble(val);
                } else if (pType == boolean.class || pType == Boolean.class) {
                    argsToPass[i] = Boolean.parseBoolean(val);
                } else {
                    argsToPass[i] = val;
                }
            }
            Object result;
            if (targetMethod.isVarArgs()) {
                result = targetMethod.invoke(sol, new Object[]{argsToPass});
            } else {
                result = targetMethod.invoke(sol, argsToPass);
            }
            if (result != null) {
                if (result instanceof int[]) {
                    int[] res = (int[])result;
                    for(int j=0; j<res.length; j++) System.out.print(res[j] + (j == res.length-1 ? "" : " "));
                    System.out.println();
                } else if (result instanceof double[]) {
                    double[] res = (double[])result;
                    for(int j=0; j<res.length; j++) System.out.print(res[j] + (j == res.length-1 ? "" : " "));
                    System.out.println();
                } else if (result instanceof Object[]) {
                    Object[] res = (Object[])result;
                    for(int j=0; j<res.length; j++) System.out.print(res[j] + (j == res.length-1 ? "" : " "));
                    System.out.println();
                } else {
                    System.out.println(result.toString().trim());
                }
            }

        } catch (Exception e) {
            // Rethrown as an unchecked exception (M2 P2.6) so the JVM exits
            // non-zero and Judge0 classifies the run. printStackTrace alone
            // returned normally, so a crash reached the grader as an empty
            // stdout and was recorded as wrong_answer. Verdict unchanged —
            // only the status label — so this applies to v1 as well.
            throw new RuntimeException(e);
        }
    }
}

{user_code}
"""

GENERIC_JS_WRAPPER = """{user_code}

const __stdin = require('fs').readFileSync(0, 'utf8').trim();
let __parsed;
let __args = null;
try {
    __parsed = JSON.parse(__stdin);
} catch (e) {
    // Whole-blob parse failed. Multi-parameter questions store one JSON
    // value per line (nums1 on line 1, nums2 on line 2, ...) — not valid
    // single-document JSON. Try one JSON.parse per line before giving up
    // and treating the input as an opaque string.
    const __lines = __stdin.split(String.fromCharCode(10)).map(l => l.trim()).filter(l => l.length > 0);
    try {
        __args = __lines.map(l => JSON.parse(l));
    } catch (e2) {
        __parsed = __stdin;
    }
}

try {
    const __sol = new Solution();
    const __methods = Object.getOwnPropertyNames(Solution.prototype)
        .filter(m => m !== 'constructor' && typeof __sol[m] === 'function');
    const __target = __methods.length ? __sol[__methods[0]].bind(__sol) : __sol.solve.bind(__sol);

    let __res;
    if (__args !== null) {
        __res = __target(...__args);
    } else if (Array.isArray(__parsed)) {
        __res = __target(...__parsed);
    } else {
        __res = __target(__parsed);
    }

    if (Array.isArray(__res) || (__res !== null && typeof __res === 'object')) {
        console.log(JSON.stringify(__res).replace(/ /g, ''));
    } else if (typeof __res === 'boolean') {
        console.log(String(__res));
    } else {
        console.log(String(__res));
    }
} catch (e) {
    // stderr + non-zero exit (M2 P2.6): see the Python wrapper's note. This
    // printed to stdout and exited 0, so a crash was graded as wrong_answer.
    process.stderr.write(`Runtime Error: ${e.message}\\n`);
    process.exit(1);
}
"""


# The API accepts two spellings for JavaScript: LANGUAGE_IDS maps both "js"
# and "javascript" to the same Judge0 id, and the frontend's selector submits
# "js" while questions store their templates under "javascript". A
# per-question wrapper must therefore be found under either spelling —
# otherwise a submission silently falls through to the generic harness and is
# graded against the wrong scaffolding.
# Derived from common.languages (M4 Phase B). Seed data files a template
# under any accepted spelling depending on which generation produced it, so
# the lookup tries every spelling the registry knows for that language.
# Name kept: test_wrapper_contract.py imports it.
WRAPPER_LANGUAGE_ALIASES = {
    spelling: lang.spellings
    for lang in languages.REGISTRY
    for spelling in lang.spellings
}


def wrapper_for(question, lang_key):
    """
    The per-question wrapper template for a language, or None if the question
    does not carry a usable one. Empty/blank entries count as absent so a
    stray "" never produces an empty executable.
    """
    wrappers = getattr(question, "hidden_wrapper_code", None) or {}
    if not isinstance(wrappers, dict):
        return None
    for key in languages.wrapper_spellings(lang_key):
        template = wrappers.get(key)
        if isinstance(template, str) and template.strip():
            return template
    return None


# ── GR-160 (QP-G95): a custom wrapper never reaches a learner ────────
#
# `hidden_wrapper_code` is text a person wrote. It is concatenated with the
# learner's code and executed, and a learner's program can print its own file
# in any encoding (review D-04), so whatever a wrapper holds is learner-
# visible. QP-G94 proved the GENERATED harnesses hold no hidden stdin, expected
# output or reference (test_qpg94_wrapper_invariant.py); nothing can prove the
# same of arbitrary text — base64, reversal, splitting, character codes and
# hex all defeat a scan (test_qpg95_custom_wrappers.py shows two of them
# slipping past one). So the rule is identity, not inspection:
#
#   learner execution (Run, Submit, the agent's grade_submission) may use a
#   per-question wrapper ONLY when it is byte-for-byte a generated template
#   for that language; every other one is refused before any provider call.
#
# Authoring internals (oracle, quality gate, identity digests, example check)
# still build through `_build_executable` and the question's own wrapper:
# their output never reaches a learner.

#: Learner-facing refusal code and text. They name nothing hidden: not the
#: wrapper, its digest, a case, or why it was refused.
LEARNER_HARNESS_NOT_REVIEWED = "harness_not_reviewed"
LEARNER_HARNESS_MESSAGE = ("This question is not available in this language "
                           "right now.")


def wrapper_digest(text):
    """sha256 of a wrapper's exact text (UTF-8, every byte significant)."""
    return hashlib.sha256(
        (text or "").encode("utf-8", "surrogatepass")).hexdigest()


def generated_wrapper_digests(language):
    """
    The digests a stored wrapper for `language` may equal: the generic
    template the generator itself emits for that language. Read from the
    module constants at call time, so a template change moves the allow-list
    with it. C and C++ have none: under the legacy path their source is
    self-contained, and the 2026-10-14 function binding is served only by the
    canonical generated harness.
    """
    key = languages.canonical((language or "").lower()) or \
        (language or "").lower()
    template = {"python": GENERIC_PYTHON_WRAPPER,
                "java": GENERIC_JAVA_WRAPPER,
                "javascript": GENERIC_JS_WRAPPER}.get(key)
    return frozenset() if template is None else \
        frozenset({wrapper_digest(template)})


def learner_wrapper_refusal(question, language):
    """
    None when `question` may be executed for a learner in `language`, else
    the refusal code. THE one predicate: Run, Submit, the agent and the
    language list NextProblemView offers all ask it. Fails closed: anything
    unexpected while deciding is a refusal.
    """
    try:
        template = wrapper_for(question, (language or "").lower())
        if template is None:
            return None
        if wrapper_digest(template) in generated_wrapper_digests(language):
            return None
    except Exception:                                      # noqa: BLE001
        logger.warning("learner wrapper check failed for question %s (%s); "
                       "refused", getattr(question, "pk", "?"), language)
    return LEARNER_HARNESS_NOT_REVIEWED


class GradingUnavailable(Exception):
    """
    The provider could not grade the submission (D-core Phase 0 + U2a,
    reconciled in QP-G89).

    Raised for EVERY outcome not attributable to the program — transport and
    auth failures, quota, a full queue, a polling or grading deadline, In
    Queue / Processing that never finished, Internal Error (13), Exec Format
    Error (14), an unknown status, a missing or malformed status, an
    unrequested status 4. None of them may become a learner verdict: the
    caller answers 503 and persists nothing about the learner.

    `details` is the operator-readable line. It may carry provider text, so
    it goes only to the SANITIZED log line and the sanitized ExecutionFailure
    row — never to a learner. `outcome` and `retryable` may be returned to
    the client; `category`, `provider_status_id` and `case_index` are
    operator-only and never carry program output.
    """

    def __init__(self, details, outcome=None, retryable=True,
                 provider_status_id=None, category="", case_index=None):
        super().__init__(details)
        self.details = details
        self.outcome = outcome or execution_status.PROVIDER_UNAVAILABLE
        self.retryable = retryable
        self.provider_status_id = provider_status_id
        self.category = category
        self.case_index = case_index

    @classmethod
    def from_run(cls, run, case_index=None):
        # The provider's own error line when it gave one; the classified
        # description otherwise. `retryable` honours the runner's own flag
        # and its categories (QP-G89; see `RunStatus.retryable`).
        return cls(run.message or run.describe(), outcome=run.outcome,
                   retryable=run.retryable,
                   provider_status_id=run.provider_status_id,
                   category=run.category, case_index=case_index)


class ExecutionContractError(Exception):
    """
    A stored test case cannot be executed as written (M2 P2.7 follow-up).

    Raised INSTEAD of the accidental `AttributeError` that 48 production
    questions currently trigger by storing a list where `stdin` or
    `expected_output` must be text. Both produce a failed request; the
    difference is that this one names the defect and cannot be mistaken for a
    Judge0 outage or a learner's wrong answer.

    Deliberately not a verdict. Marking the submission `wrong_answer` would
    tell a learner their correct solution was incorrect, and marking it
    `accepted` would mint grading truth from a test case nobody can run. The
    question's data is broken and the honest response is to refuse.
    """

    def __init__(self, details):
        super().__init__(details)
        self.details = details


class CustomWrapperRefused(ExecutionContractError):
    """
    A learner execution reached a question whose own wrapper for the language
    is not a generated template (GR-160, QP-G95). Raised before any runner
    call. An `ExecutionContractError`, so every learner path already turns it
    into a refusal that names nothing hidden (Submit's 409, the agent's
    ToolError). `details` is operator-only and carries the question, the
    language and a digest prefix — never the wrapper's text.
    """

    def __init__(self, question_id, language, digest,
                 reason=LEARNER_HARNESS_NOT_REVIEWED):
        super().__init__(
            f"question {question_id}: its own {language} wrapper (sha256 "
            f"{(digest or '')[:16]}) is not a generated harness; learner "
            f"execution refused (GR-160)")
        self.question_id = question_id
        self.language = language
        self.reason = reason


@dataclass
class GradeResult:
    """Outcome of grading one submission against its hidden test cases."""

    # User code as it must be persisted: Java arrives import-stripped
    # because the strip happens before wrapping AND before storage — a
    # detail the extraction must not silently change.
    stored_code: str
    final_status: str
    passed: int
    total: int
    results: list = field(default_factory=list)
    #: Per-case provenance (D-core Phase 1): outcome, provider status, time,
    #: memory, a hash of the output and the provider token — see
    #: `execution_identity.case_record`. Stored on the submission.
    case_records: list = field(default_factory=list)

    @property
    def all_passed(self):
        return self.passed == self.total


#: Verdicts that carry evidence about the learner's CONCEPTUAL ability
#: (M2 P2.8b).
#:
#: `accepted` and `wrong_answer` mean the program built and ran, so the verdict
#: is about the algorithm the learner wrote. `compile_error`, `runtime_error`
#: and `time_limit` mean something else went wrong first — a typo, an
#: unhandled edge case in I/O plumbing, an unfamiliar language's syntax — and
#: the previous code lumped all of them together under `not all_passed`, so a
#: missing semicolon counted as a topic failure in the learner's accuracy
#: statistic and cut their memory half-life by 70%.
#:
#: U2a extends this to EVERY learner estimator: legacy Elo, the routing-log
#: label, mastery, SM-2/HLR (including the `last_practiced` stamp) and the
#: Glicko shadow. It is the same object as
#: `execution_status.KNOWLEDGE_EVIDENCE_STATUSES` — one definition, not two
#: lists that can drift.
LEARNER_EVIDENCE_STATUSES = execution_status.KNOWLEDGE_EVIDENCE_STATUSES


def first_case_stats(results):
    """Execution stats reported by the first test case (ms, KB) or None."""
    exec_time = int(float(results[0]['time'] or 0) * 1000) if results and results[0].get('time') else None
    mem_used = results[0]['memory'] if results else None
    return exec_time, mem_used


class GradingService:
    """
    Wraps user code for execution and grades it against a question's
    hidden test cases. Stateless apart from the injected runner.
    """

    def __init__(self, runner):
        # Callable(source_code, language, stdin) -> Judge0 verdict dict.
        self._runner = runner

    def grade(self, question, language, raw_code):
        # ONE deadline for the whole suite (U2a follow-up): every runner call
        # below — each case's submission and its polls — draws on it, so N
        # hidden cases can no longer take N full budgets.
        with grading_deadline.shared() as deadline:
            return self._grade_within(question, language, raw_code, deadline)

    def _grade_within(self, question, language, raw_code, deadline):
        # `grade` is learner execution only (Submit, the agent): GR-160.
        executable_code, stored_code = self.build_learner_executable(
            question, language, raw_code)

        passed = 0
        results = []
        case_records = []
        test_cases = question.hidden_test_cases

        # An empty suite has nothing to say about the program, so it cannot
        # produce a verdict (D-core Phase 0). This used to fall through to
        # `passed == total == 0` and grade every submission `accepted`.
        # `_servable_questions()` already excludes such questions; this makes
        # the grader refuse them on its own authority too.
        if not test_cases:
            raise ExecutionContractError(
                f"question {question.pk} has no hidden test cases")

        for i, tc in enumerate(test_cases):
            # Both fields read WITHOUT assuming they are text. This used to be
            # `tc.get('stdin', '').replace(...)` and `.strip()`, which raises
            # AttributeError on the 48 questions storing a list in either one.
            raw_stdin, raw_expected, problem = execution_adapter.read_test_case(tc)
            if problem:
                raise ExecutionContractError(
                    f"question {question.pk} test case {i + 1}: {problem}")

            # Checked here as well as in the runner: a runner that ignores the
            # deadline (an injected one, a future one) is still never called
            # once it has passed. A partly graded suite supports no verdict.
            if deadline.expired():
                raise GradingUnavailable(
                    f"grading deadline reached before hidden case {i + 1} "
                    f"of {len(test_cases)}",
                    outcome=execution_status.PROVIDER_UNAVAILABLE,
                    category=execution_status.CATEGORY_GRADING_DEADLINE,
                    case_index=i + 1)

            verdict = self._runner(
                executable_code, language,
                self.prepare_stdin(question, language, raw_stdin))

            # The provider's answer is classified BEFORE anything is compared
            # (U2a). Anything not attributable to the program — pending,
            # internal error, exec-format error, unknown or missing status,
            # an unrequested status 4, or a runner error — aborts the WHOLE
            # grade: a half-executed suite supports no verdict at all.
            run = execution_status.classify_judge0(verdict)
            if not run.attributable:
                raise GradingUnavailable.from_run(run, case_index=i + 1)

            expected = raw_expected.strip()

            raw_actual = verdict.get('stdout')
            if raw_actual is None:
                raw_actual = ''
            actual = raw_actual.strip()

            # Normalize line endings / trailing whitespace before comparing.
            expected_norm = normalize_output(expected)
            actual_norm = normalize_output(actual)
            matches = actual_norm == expected_norm
            # Hidden inputs, expected outputs and program output are NOT
            # logged: the program's output on a hidden input can echo it.
            logger.debug(
                "Judge0 case %d q=%s outcome=%s status=%r output_matches=%s",
                i + 1, question.pk, run.outcome, run.provider_status_id, matches,
            )

            # Status 4 never reaches here: it is classified as an anomaly
            # above and refuses the grade (owner decision D2).
            outcome = execution_status.case_outcome(run, matches)
            ok = outcome == execution_status.ACCEPTED
            if ok:
                passed += 1

            results.append({
                "test_case":       i + 1,
                "passed":          ok,
                "outcome":         outcome,
                "status":          verdict.get('status'),
                "status_id":       verdict.get('status_id'),
                "your_output":     actual,
                "expected_output": expected,
                "time":            verdict.get('time'),
                "memory":          verdict.get('memory'),
            })
            case_records.append(
                execution_identity.case_record(i + 1, outcome, verdict))

        total = len(test_cases)

        # One reduction, defined in `execution_status`: the first time-limit,
        # compile, runtime or memory-limit case (suite order) decides;
        # otherwise accepted only if every case was accepted. Identical to the
        # previous scan for Judge0 ids 5, 6 and 7-12; what it no longer does
        # is let an unrecognised status reach here and become wrong_answer.
        # An empty suite never reaches here: it is refused above (D-core
        # Phase 0), which retires the U2a "vacuously accepted" residual risk.
        final_status = execution_status.final_status(
            r["outcome"] for r in results)

        return GradeResult(
            stored_code=stored_code,
            final_status=final_status,
            passed=passed,
            total=total,
            results=results,
            case_records=case_records,
        )

    @staticmethod
    def prepare_stdin(question, language, raw_stdin):
        """
        The bytes actually written to the process's stdin (M2 P2.7 follow-up).

        The SECOND half of the shared execution seam. `_build_executable`
        decides what code runs; this decides what it is fed. Both the grader
        and the oracle call both, so there is one parser and no way for the
        answer key to be minted under different semantics from the grading.

        v1 and v2 are BYTE-FOR-BYTE unchanged — the literal-`\\n` expansion and
        nothing else. Every production question is v1, so this method changes
        no existing grading. Only v3 gets the canonical envelope, and zero
        questions declare v3.
        """
        expanded = (raw_stdin or "").replace("\\n", "\n")

        version = execution_contract.contract_version(question)
        if version != execution_contract.CONTRACT_V3:
            return expanded

        if (language or "").lower() != "python":
            raise ExecutionContractError(
                f"question {getattr(question, 'pk', '?')} declares v3, which is "
                f"defined for python only; {language!r} was requested")

        invocation = execution_adapter.build_invocation(
            raw_stdin, GradingService._python_starter(question))
        if not invocation.ok:
            raise ExecutionContractError(
                f"question {getattr(question, 'pk', '?')}: "
                f"{invocation.outcome} — {invocation.detail}")
        return invocation.envelope()

    @staticmethod
    def _python_starter(question):
        """
        The question's Python starter, or "".

        The declared contract of record for EVERY language: it is the only one
        of the five starters that carries types, and both readers of it — the
        v3 envelope and the v2 kind vector — must be looking at the same text.
        Two call sites reaching into `boilerplate_code` themselves is how they
        would drift apart.
        """
        starter = getattr(question, "boilerplate_code", None) or {}
        if not isinstance(starter, dict):
            return ""
        return starter.get("python") or ""

    @staticmethod
    def quality_execution_plan(question):
        """
        The execution seam, packaged for the hidden-test quality gate
        (M2 P2.7 follow-up).

        The gate used to call its runner with `mutant.source` and the RAW
        stored stdin, wrapping nothing and preparing nothing. Its Tier-1 and
        Tier-2 kill rates were therefore computed under semantics no learner
        experiences: a suite could pass the gate while the grader fed the same
        question different arguments.

        This hands the gate the same two functions the grader and the oracle
        use, so a mutant is wrapped exactly as a submission is and is fed
        exactly what a submission is fed. Imported lazily so the pure gate
        module never needs to know services exists.
        """
        from groups.hidden_test_quality import ExecutionPlan

        return ExecutionPlan(
            build_executable=lambda source, language: (
                GradingService._build_executable(question, language, source)[0]),
            prepare_stdin=lambda stdin, language: (
                GradingService.prepare_stdin(question, language, stdin)),
        )

    @staticmethod
    def build_learner_executable(question, language, raw_code):
        """
        `_build_executable` for code a LEARNER can observe — Run, Submit and
        the agent (GR-160, QP-G95). Identical output, except that a
        per-question wrapper which is not a generated template is refused
        (`CustomWrapperRefused`) before anything is built or run.
        """
        refusal = learner_wrapper_refusal(question, language)
        if refusal is not None:
            template = wrapper_for(question, (language or "").lower()) or ""
            raise CustomWrapperRefused(getattr(question, "pk", None),
                                       language, wrapper_digest(template),
                                       reason=refusal)
        return GradingService._build_executable(question, language, raw_code)

    @staticmethod
    def _build_executable(question, language, raw_code):
        """
        Returns (executable_code, stored_code). A per-question wrapper takes
        precedence; otherwise a generic harness is selected by language.

        NOT for learner execution: Run, Submit and the agent go through
        `build_learner_executable`, which refuses a custom wrapper that is not
        a generated template (GR-160). This builder stays for authoring
        internals (oracle, quality gate, identity digests), whose output no
        learner sees.
        """
        lang_key = language.lower()

        # Pre-process Java code to strip imports, as they cause compile
        # errors inside wrappers. The stripped source is what gets wrapped
        # AND what gets persisted, so it is returned as stored_code.
        if lang_key == "java":
            raw_code = re.sub(r'^\s*import\s+.*?;', '', raw_code, flags=re.MULTILINE)

        custom_wrapper = wrapper_for(question, lang_key)
        if custom_wrapper is not None:
            # A per-question wrapper defines its own I/O contract and is
            # therefore unaffected by the version — seed_problems.py's
            # questions are comma-separated, for instance. Checked FIRST so
            # versioning never overrides a question's own harness (M2 P2.6).
            executable_code = custom_wrapper.replace("{user_code}", raw_code)
            return executable_code, raw_code

        # No custom wrapper: the generic harness applies, and which one
        # depends on the question's declared contract.
        version = execution_contract.contract_version(question)
        if version == execution_contract.CONTRACT_V2:
            template = execution_contract.V2_WRAPPERS.get(
                languages.canonical(lang_key) or lang_key
            )
            if template is not None:
                # The declared kinds travel WITH the harness (Phase 1 M8).
                # JavaScript carries no annotations, so without them its
                # parser had only the token count to go on and collapsed a
                # one-element declared sequence to a scalar while Python,
                # reading the same signature's annotation, did not. Computed
                # for every v2 language: the Python and Java templates carry
                # no placeholder, so the substitution is inert there and the
                # vector cannot be built one way for one language.
                starter = GradingService._python_starter(question)
                kinds = execution_contract.v2_parameter_kinds(starter)
                # The RETURN kind too (Phase 1 M5): the empty structure and
                # "no value" are the same object in every reflection language,
                # so only the declaration can tell an empty tree that must
                # print `[]` from a method with no result that must print
                # nothing.
                returns = execution_contract.v2_return_kind(starter)
                return (execution_contract.render_v2(template, raw_code, kinds,
                                                     returns),
                        raw_code)
            # C and C++ are self-contained under every contract: the learner
            # writes a complete program, so there is nothing to wrap.
            return raw_code, raw_code

        # v3 falls through to here on purpose: it reuses v1's harness verbatim
        # and differs ONLY in the stdin it is fed (see `prepare_stdin`). No new
        # template exists, so there is no new template to get wrong.
        if lang_key == "python":
            executable_code = GENERIC_PYTHON_WRAPPER.replace("{user_code}", raw_code)
        elif lang_key == "java":
            executable_code = GENERIC_JAVA_WRAPPER.replace("{user_code}", raw_code)
        elif lang_key in ("js", "javascript"):
            executable_code = GENERIC_JS_WRAPPER.replace("{user_code}", raw_code)
        else:
            # Direct execution fallback (C++ needs a per-question
            # hidden_wrapper_code entry — there is no generic C++ harness).
            executable_code = raw_code

        return executable_code, raw_code


class ProgressionService:
    """Persistence and learning-model updates for a graded submission."""

    @staticmethod
    def apply_submission(user, question, language, difficulty, grade,
                         on_persisted=None, canonical=None):
        """
        All learner-state mutation for one graded submission in a single
        transaction (§2.2): profile row locked first, then every mastery
        row that will be touched, ascending topic id. With the profile
        locked, the farming-guard check is race-free — two concurrent
        first solves serialize here and exactly one earns rating.

        `on_persisted(submission)` runs INSIDE the transaction, right after
        the submission row exists (D-core Phase 0). Submit uses it to complete
        its idempotency claim atomically with the submission: if the callback
        raises, the submission and every learning update roll back together.

        `canonical` (S10, QP-G91): the `canonical_serving.Serving` that graded
        `grade`, or None (every legacy submission). A canonical submission
        records the VERSION and harness that graded it and is practice-only.

        Returns (submission, elo_result, profile).
        """
        all_passed = grade.all_passed
        # Only accepted / wrong_answer say anything about the learner's
        # knowledge (U2a). Compile, runtime and time-limit verdicts are stored
        # and shown, but move NO estimator: not Elo, not the routing-log label,
        # not mastery, SM-2/HLR or `last_practiced`, not the Glicko shadow.
        is_evidence = execution_status.is_knowledge_evidence(grade.final_status)

        # GDCP is NO LONGER RESOLVED OR APPLIED HERE (M2 P2.8b — B5).
        #
        # It used to subtract a constant from `UserTopicMastery.accuracy` for
        # every descendant of the failed topic. `accuracy` is defined as a
        # running mean of outcomes, and both of its writers — the incremental
        # update below and `recompute_mastery` — compute exactly
        # accepted / total. Subtracting an arbitrary penalty made the column
        # stop being a mean of anything, and every consumer (the mastery gate,
        # the weak-topic list, the ML tensor's Logic Accuracy feature, the
        # review queue) was reading a number whose definition had silently
        # changed.
        #
        # Worse, the two were mutually destructive: `recompute_mastery`
        # rebuilds accuracy from submissions, and GDCP's penalties are not
        # derivable from submissions, so every maintenance run silently erased
        # them. Whether a learner carried a GDCP penalty depended on whether an
        # operator had happened to run a command.
        #
        # Removing the write restores the invariant: `accuracy` has exactly two
        # writers and they agree. Reinstating cross-topic curriculum penalties
        # needs somewhere to put them that is not a statistic — see the P2.8b
        # report; it requires a schema change, which is not authorised here.
        #
        # `GDCPEngine.propagate_decay` and `_resolve_gdcp_penalties` are kept:
        # they are pure, correct, and are what a future phase will build on.
        # Not calling `_resolve_gdcp_penalties` also removes a per-descendant
        # `Topic.objects.filter(...)` N+1 from the submission path.

        exec_time, mem_used = first_case_stats(grade.results)

        # Execution provenance (D-core Phase 1), computed BEFORE the
        # transaction: it reads the latest runtime observation, and nothing
        # that is not learner state belongs under the profile lock. Never
        # raises — a provenance defect leaves a field empty, it does not fail
        # the learner's submission.
        try:
            limits_sent = execution_contract.judge0_resource_limits()
        except ValueError:
            # QP-G94 review G-11: read here AFTER the paid submissions were
            # sent; a configuration that became invalid meanwhile must not
            # turn them into an HTTP 500. The limits are then recorded as
            # not known (never as a guess).
            limits_sent = None
        provenance = execution_identity.submission_provenance(
            question, language, grade, limits_sent=limits_sent)
        if canonical is not None:
            provenance.update(canonical.provenance(language))

        with transaction.atomic():
            # Lock 1: the profile row — the per-user serialization point.
            profile, _ = (
                UserCodingProfile.objects.select_for_update().get_or_create(user=user)
            )

            # Elo farming guard, now under the lock: a concurrent first
            # solve has either committed (visible here) or is blocked on
            # the profile lock behind us.
            already_solved = CodeSubmission.objects.filter(
                user=user, question=question, status='accepted'
            ).exists()

            # Decided HERE, from the question's trust state AND the language
            # actually submitted, and frozen onto the row (M2 P2.7c, extended
            # by P2.36). Enforced in the service rather than the view so any
            # future caller inherits it — the views are a second layer, not
            # the only one.
            #
            # The language term is what stops a Python-verified question from
            # teaching the learner model through a C++ submission. The oracle
            # ran one reference in one language; that is the only language its
            # answer key demonstrably grades correctly.
            adaptive_eligible = question.adaptive_eligible_for(language)
            if canonical is not None:
                # S10: derived eligibility is the only authority for a
                # canonical version, and its policy is uncalibrated, so a
                # canonical submission never teaches the learner model.
                adaptive_eligible = False

            submission = CodeSubmission.objects.create(
                user=user,
                question=question,
                language=language,
                code=grade.stored_code,
                status=grade.final_status,
                execution_time_ms=exec_time,
                memory_used_kb=mem_used,
                adaptive_eligible=adaptive_eligible,
                **provenance,
            )
            if on_persisted is not None:
                on_persisted(submission)

            # The data-flywheel loop for the routing classifier is TRAINING
            # DATA, so an unverified verdict must not close it (M2 P2.7c), and
            # neither may a technical failure (U2a): a compile error is not a
            # "False" for "did the learner know this".
            if adaptive_eligible and is_evidence:
                recent_log = RecommendationLog.objects.filter(
                    user=user,
                    problem_id=str(question.id),
                    actual_result_correct__isnull=True
                ).order_by('-created_at').first()
                if recent_log:
                    recent_log.actual_result_correct = all_passed
                    recent_log.save()

            profile.total_submissions += 1
            if all_passed:
                profile.successful_submissions += 1

            if not adaptive_eligible:
                # The core P2.7c invariant. The verdict is still computed,
                # returned and stored — the learner practises and sees a
                # result — but this question's answer key has never been
                # checked by an oracle, so a Wrong Answer here may be OUR
                # defect rather than the learner's mistake. Letting it move
                # the rating would teach the model that a correct solver is
                # weak. Rating is reported unchanged rather than hidden, so
                # the response shape the frontend reads is preserved.
                elo_result = {
                    "old_rating": round(profile.elo_rating, 2),
                    "new_rating": round(profile.elo_rating, 2),
                    "rating_change": 0.0,
                    "insight": "Practice mode: this problem's answers are not "
                               "yet verified, so it doesn't change your rating.",
                }
            elif not is_evidence:
                # U2a: the program never got to be judged on its logic, so the
                # verdict says nothing about the learner's knowledge. Reported
                # unchanged rather than hidden, preserving the response shape.
                elo_result = {
                    "old_rating": round(profile.elo_rating, 2),
                    "new_rating": round(profile.elo_rating, 2),
                    "rating_change": 0.0,
                    "insight": "Your code did not complete (compile error, "
                               "runtime error, time limit or memory limit), "
                               "so your rating is unchanged. Fix it and "
                               "submit again.",
                }
            elif all_passed and already_solved:
                # Re-solving an already-accepted problem is legitimate
                # spaced repetition (mastery/HLR still update below), but
                # it must not farm rating points.
                elo_result = {
                    "old_rating": round(profile.elo_rating, 2),
                    "new_rating": round(profile.elo_rating, 2),
                    "rating_change": 0.0,
                    "insight": "✅ Solved again! Repeat solves keep your memory fresh but don't change your rating.",
                }
            else:
                # QP-G96 (GR-190): correctness and difficulty only. The
                # first case's Judge0 time/memory (`exec_time`, `mem_used`)
                # is stored on the row above as provenance and is never
                # passed to the rating — runtime is not learner evidence.
                elo_result = EloEngine.calculate_new_rating(
                    user_rating=profile.elo_rating,
                    question_difficulty=difficulty,
                    is_correct=all_passed,
                )

            profile.elo_rating = elo_result["new_rating"]
            profile.save()

            # Lock 2: the mastery row for this question's topic (§2.2's
            # deadlock preclusion — a single row now that GDCP no longer
            # touches descendants, so the ascending-topic-id ordering that
            # rule prescribes is trivially satisfied).
            mastery, _ = (
                UserTopicMastery.objects.select_for_update().get_or_create(
                    user=user, topic=question.topic
                )
            )

            # Mastery and SM-2 half-life are learner-model writes and are
            # skipped for an ineligible submission (M2 P2.7c). The row is
            # still locked above so the lock order in §2.2 is unchanged
            # whether or not the update runs.
            if adaptive_eligible:
                ProgressionService._apply_sm2_update(
                    user, question, grade, submission, mastery
                )

        # ── Shadow adaptive model (M2 P2.9a) ──────────────────────────────
        #
        # UNARMED. Writes only to LearnerTopicSkill / QuestionSkill, reads
        # nothing production depends on, and returns nothing to the caller —
        # the response above is already built. Production Elo, mastery and
        # routing are unchanged whether this runs, fails, or is deleted.
        #
        # AFTER the transaction commits, deliberately. Inside it, a shadow
        # failure that escaped its savepoint could abort a real submission,
        # and the shadow model is not worth that risk. `record_submission_safely`
        # additionally swallows and logs everything.
        #
        # Imported here rather than at module scope: groups.shadow imports
        # LEARNER_EVIDENCE_STATUSES from this module, and a top-level import
        # would be circular.
        from groups import shadow
        shadow.record_submission_safely(submission)

        return submission, elo_result, profile

    @staticmethod
    def _resolve_gdcp_penalties(user, question):
        """
        Graph-Decay Cross-Pollination: failing a topic penalizes its
        downstream dependencies. Resolves the penalties to concrete Topic
        rows using reads only (safe pre-lock). Mirrors the legacy
        resilience — any failure logs and decays nothing.
        """
        try:
            portal_name = "DSA Masterclass"
            if question.topic.portal:
                portal_name = question.topic.portal.name

            graph = HierarchicalEngine._get_graph(portal_name)
            penalties = GDCPEngine.propagate_decay(graph, question.topic.name, base_decay=0.1)
            resolved = []
            for desc_node, penalty in penalties.items():
                desc_topic = Topic.objects.filter(name=desc_node).first()
                if desc_topic:
                    resolved.append((desc_topic, penalty))
            return resolved
        except Exception:
            logger.exception(
                "GDCP decay failed user=%s topic=%s", user.id, question.topic.name
            )
            return []

    @staticmethod
    def _apply_sm2_update(user, question, grade, submission, mastery):
        """
        SM-2 spaced repetition on the (locked) mastery row: quality comes
        from the eligible wrong answers immediately preceding this attempt on
        this question (consecutive, newest first, back to the last
        acceptance). The look-back reads ELIGIBLE KNOWLEDGE EVIDENCE only —
        adaptive-eligible rows with status in `LEARNER_EVIDENCE_STATUSES`
        (GR-83) — so compile, runtime and time-limit verdicts and ineligible
        attempts are never counted as failed recalls. Lifetime counting would
        permanently cap quality at 3 after two historic fails, no matter how
        cleanly later reviews go.
        """
        # Only a verdict that says something about the learner's ALGORITHM
        # updates the statistics (M2 P2.8b — B4). A compile error, a crash or
        # a timeout means the program never got to be judged on its logic;
        # counting it as a failed recall put a 0 into the accuracy mean and
        # cut `hlr_halflife` to 30%, so one missing semicolon looked identical
        # to forgetting the topic.
        #
        # U2a: NOTHING on the mastery row moves for a non-evidence verdict —
        # including `last_practiced`, which drives the review schedule and
        # the legacy Elo inactivity decay. (P2.8b still stamped it here.)
        # The attempt itself remains recorded as a CodeSubmission row.
        if not execution_status.is_knowledge_evidence(grade.final_status):
            return

        quality = 0
        if grade.all_passed:
            # The look-back reads the SAME evidence this writer accepts
            # (GR-83): eligible rows whose verdict is knowledge evidence.
            # Technical failures are not forgetting, and attempts the trust
            # gate excluded (unverified practice, an unverified language) are
            # not trusted history — neither may lower the recall quality.
            prior_statuses = CodeSubmission.objects.filter(
                user=user, question=question, adaptive_eligible=True,
                status__in=LEARNER_EVIDENCE_STATUSES,
            ).exclude(pk=submission.pk).order_by('-submitted_at').values_list('status', flat=True)[:10]

            recent_fails = 0
            for sub_status in prior_statuses:
                if sub_status != 'accepted':
                    recent_fails += 1
                else:
                    break

            if recent_fails == 0:
                quality = 5
            elif recent_fails == 1:
                quality = 4
            else:
                quality = 3

        new_halflife = HLREngine.update_halflife(quality, mastery.hlr_halflife)
        mastery.hlr_halflife = max(0.1, min(100.0, new_halflife))  # bound halflife

        # Bound accuracy strictly between 0 and 1.
        new_acc = (mastery.accuracy * mastery.reviews + (1.0 if grade.all_passed else 0.0)) / (mastery.reviews + 1)
        mastery.accuracy = max(0.0, min(1.0, new_acc))
        mastery.reviews += 1
        mastery.save()

        # A real submission ends any inactivity window: move last_practiced
        # forward and reset the decay checkpoint (FIX-05 support).
        EloEngine.record_real_submission(mastery)

    @staticmethod
    def apply_onboarding(user, known_topics):
        """
        Cold-start calibration (§2.2 applies here too: the unconditional
        elo write below would otherwise race with a concurrent submission's
        Elo update and clobber it). Synthetic accepted submissions mark
        known topics so the recommenders skip them. Returns the calibrated
        theta.
        """
        with transaction.atomic():
            profile, _ = (
                UserCodingProfile.objects.select_for_update().get_or_create(user=user)
            )

            for topic_name in known_topics:
                try:
                    # Per-topic savepoint keeps one bad topic from failing
                    # the whole onboarding, as in the legacy loop.
                    with transaction.atomic():
                        # Never a BLOCKED or RETIRED question (GR-124).
                        from groups.coding_views import NOT_SERVABLE_STATUSES
                        candidates = Question.objects.filter(
                            topic__name__iexact=topic_name
                        ).exclude(status__in=NOT_SERVABLE_STATUSES)
                        # S10 (QP-G91): never a withheld canonical question.
                        # Empty (legacy query unchanged) when none exists.
                        excluded = canonical_serving.onboarding_excluded_ids()
                        if excluded:
                            candidates = candidates.exclude(pk__in=excluded)
                        question = candidates.first()
                        if question:
                            already_accepted = CodeSubmission.objects.filter(
                                user=user, question=question, status='accepted'
                            ).exists()
                            if not already_accepted:
                                # adaptive_eligible=False, unconditionally
                                # (M2 P2.7c). These rows are SELF-REPORTED
                                # ("I already know this topic"), not measured:
                                # no code ran and no verdict was earned. They
                                # exist so the recommenders skip the topic,
                                # which is a deduplication job, and dedup
                                # reads the row regardless of eligibility.
                                #
                                # This also closes a pre-existing hole: these
                                # rows carry status='accepted', so routing
                                # telemetry was counting a learner's own claim
                                # as evidence of accuracy — independent of any
                                # question's trust state.
                                CodeSubmission.objects.create(
                                    user=user,
                                    question=question,
                                    language='python',
                                    adaptive_eligible=False,
                                    code='# Skipped via Onboarding',
                                    status='accepted',
                                    execution_time_ms=10,
                                    memory_used_kb=1024,
                                )
                except Exception:
                    logger.exception("Error onboarding topic %s", topic_name)

            # 3-Parameter IRT cold-start calibration, assuming a diagnostic
            # test of 10 average questions: maps 0-10 known topics onto the
            # -2.0..2.0 theta range.
            num_known = len(known_topics)
            theta_guess = (num_known / 10.0) * 4.0 - 2.0
            theta_guess = max(-4.0, min(4.0, theta_guess))

            # Sanity-check the calibration against the 3PL IRT curve.
            expected = IRTEngine.expected_score(theta=theta_guess, a=1.0, b=0.0, c=0.2)
            logger.info(
                "Onboarding IRT calibration: theta=%.2f expected_score=%.2f",
                theta_guess, expected,
            )

            # The claim is STORED, and stays a claim (M2 P2.8a).
            #
            # `irt_latent_*` is written here and read by nothing — which is
            # exactly the right shape for self-reported skill. It is a record
            # of what the learner said, available to any future model that
            # knows how to weight an unmeasured prior.
            profile.irt_latent_logic = theta_guess
            profile.irt_latent_syntax = theta_guess
            profile.irt_latent_optimization = theta_guess

            # elo_rating is deliberately NOT written (M2 P2.8a).
            #
            # This line used to read `profile.elo_rating = 1200 + num_known*50`.
            # `elo_rating` is the routing engine's ability estimate — it picks
            # the difficulty band in NextProblemView — so ten checkboxes moved
            # a learner to 1700 against a bank whose hardest question is rated
            # 1600, and the very first problem they saw was the hardest one
            # available. Reaching 1700 by solving takes roughly 15–30 wins.
            #
            # P2.7c stopped self-reported ROWS from teaching the model but
            # left this write ungated, so the claim still reached routing by
            # the shortest possible path. Ability is a measurement; a claim is
            # not a measurement. Everyone now starts at the honest default of
            # 1200 and moves on evidence.
            #
            # No cold-start regression: 1200 selects the middle difficulty
            # band, which is the correct default for an unmeasured learner,
            # and a genuine expert leaves it within a handful of solves.
            profile.save()

        return theta_guess

    @staticmethod
    def coach_hint(user, problem_id, question, grade):
        """
        Agentic coach trigger: escalating hint after 3+ consecutive
        failures on this question, None otherwise.
        """
        if grade.all_passed:
            return None

        # Count consecutive failures on this question, newest first,
        # stopping at the last accepted submission. The current failed
        # submission is already persisted, so it's included in the scan.
        # Scanning 15 back keeps the 5-fail (pseudocode) and 7-fail
        # (worked example) escalation tiers reachable.
        recent_statuses = CodeSubmission.objects.filter(
            user=user, question=question
        ).order_by('-submitted_at').values_list('status', flat=True)[:15]

        failed_count = 0
        for sub_status in recent_statuses:
            if sub_status != 'accepted':
                failed_count += 1
            else:
                break

        if failed_count < 3:
            return None

        # U1: never `str(grade.results)` — every entry carries a hidden case's
        # expected output and the program's output on a hidden input. Only the
        # verdict class and explicitly visible cases are handed over.
        return trigger_agentic_coach(
            user=user,
            problem_id=problem_id,
            code_snippet=grade.stored_code,
            failed_attempts=failed_count,
            verdict_class=grade.final_status,
            visible_case_diffs=visible_case_diffs(grade.results),
        )
