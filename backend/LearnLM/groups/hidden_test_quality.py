"""
Hidden-test quality gate (M2 P2.7h-1).

`MIN_HIDDEN_TESTS = 12` is a FLOOR, not a quality score. Twelve near-identical
cases satisfy it while testing one thing. This module answers the question the
floor cannot: **would this suite actually catch a wrong solution?**

── What it is ──────────────────────────────────────────────────────────────

Pure assessment. It reads a suite and a set of candidate wrong solutions,
executes them through a caller-supplied runner, and reports. It has no ORM
writes, no Django model imports, and no way to reach a `Question` row.

It NEVER manufactures grading truth. It reads `expected_output`; it cannot
write one. A suite it judges excellent is not thereby verified — verification
is oracle execution against an approved reference (P2.7g), and this gate runs
*after* that, never instead of it.

── Execution ───────────────────────────────────────────────────────────────

`runner` is the callable this repository already uses in two places —
`GradingService(runner)` and `OracleService(runner)` — with the signature

    (source, language, stdin) -> verdict dict

so the gate needs no Judge0 credentials and no execution engine of its own.
Tests inject a synthetic in-process runner; a future operator command would
inject the real one. Nothing here assumes any particular language actually
runs: a runner that cannot execute Java reports EXECUTION_ERROR, which is a
BLOCKER, not a silent pass.

── The gate ────────────────────────────────────────────────────────────────

    1. count      >= MIN_HIDDEN_TESTS
    2. contract    zero malformed cases (hidden_tests.validate_suite)
    3. duplicates  zero, under NORMALIZED comparison
    4. categories  every REQUIRED and APPLICABLE category present
    5. Tier 1      100% of applicable curated mutants killed
    6. Tier 2      >= 80% effective kill rate

A survivor can never be hidden by shrinking the denominator: EQUIVALENT
requires a written structural argument, and an unexplained "equivalent" is
recorded as SURVIVED.
"""

from dataclasses import asdict, dataclass, field
from typing import Callable, Optional, Sequence

from groups import execution_status, hidden_tests
from groups.utils import normalize_output

#: Tier-1 curated wrong solutions must ALL die. They are hand-written to be
#: the mistakes a learner actually makes, so a suite that misses one is a
#: suite that would mark a real misconception "Accepted".
TIER1_REQUIRED_KILL_RATE = 1.0

#: Tier-2 syntactic mutants are mechanical, so a residue of un-killable but
#: not-provably-equivalent mutants is expected. 80% is the contract's figure.
TIER2_REQUIRED_KILL_RATE = 0.80

KILLED = "KILLED"
SURVIVED = "SURVIVED"
EQUIVALENT = "EQUIVALENT"
NOT_APPLICABLE = "NOT_APPLICABLE"
EXECUTION_ERROR = "EXECUTION_ERROR"

PASS = "PASS"
FAIL = "FAIL"


# ═════════════════════════════════════════════════════════════
# The problem's input contract — what categories even mean here
# ═════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class InputContract:
    """
    What this problem's inputs actually look like.

    Category coverage is meaningless without it. "negative values" is a real
    gap for a problem over integers and nonsense for one over string lengths,
    and demanding it everywhere trains authors to add junk cases to satisfy a
    checklist. Every generic category below is gated on a property of THIS
    contract.
    """

    accepts_empty_input: bool = False
    is_sequence: bool = False
    numeric: bool = False
    allows_duplicates: bool = False
    allows_negative: bool = False
    allows_zero: bool = False
    order_sensitive: bool = False
    has_size_bounds: bool = False
    overflow_sensitive: bool = False
    description: str = ""


@dataclass(frozen=True)
class CategoryRule:
    name: str
    applies: Callable[[InputContract], bool]
    required: bool = True
    rationale: str = ""


#: Generic categories, each with the contract property that makes it apply.
#: Ordered for deterministic reporting.
GENERIC_CATEGORIES: tuple = (
    CategoryRule("empty_input", lambda c: c.accepts_empty_input,
                 rationale="the contract admits an empty input"),
    CategoryRule("singleton", lambda c: c.is_sequence,
                 rationale="sequence problems break on length 1"),
    CategoryRule("minimum_boundary", lambda c: c.has_size_bounds,
                 rationale="the contract states a lower bound"),
    CategoryRule("maximum_boundary", lambda c: c.has_size_bounds,
                 rationale="the contract states an upper bound"),
    CategoryRule("duplicate_values", lambda c: c.allows_duplicates,
                 rationale="inputs may repeat"),
    CategoryRule("negative_values", lambda c: c.numeric and c.allows_negative,
                 rationale="the domain includes negatives"),
    CategoryRule("zero", lambda c: c.numeric and c.allows_zero,
                 rationale="zero is in the domain and is a common special case"),
    CategoryRule("already_sorted", lambda c: c.is_sequence and c.order_sensitive,
                 required=False,
                 rationale="ordering assumptions hide here"),
    CategoryRule("reverse_sorted", lambda c: c.is_sequence and c.order_sensitive,
                 required=False,
                 rationale="the mirror of already_sorted"),
    CategoryRule("overflow_sensitive", lambda c: c.overflow_sensitive,
                 rationale="values can exceed a 32-bit accumulator"),
)


@dataclass(frozen=True)
class CategorySubstitution:
    """
    A problem-specific failure mode standing in for a generic category.

    Recorded rather than silently accepted: substituting is a judgement about
    THIS problem, and a later reviewer needs to see both what was replaced and
    why.
    """

    replaces: str
    name: str
    reason: str


# ═════════════════════════════════════════════════════════════
# Mutants
# ═════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class Mutant:
    """
    A candidate wrong solution.

    Tier 1 is curated — a realistic algorithmic misconception, written by a
    human for this problem. Tier 2 is mechanical — an operator flip, a
    boundary nudge.

    `applicable=False` means this mutation does not make sense for this
    problem (there is no `<=` to flip, the problem has no loop bound). It is
    excluded from BOTH numerator and denominator and reported separately — it
    is not a kill.

    `equivalence_argument` is the ONLY route to EQUIVALENT. Passing every test
    is not evidence of equivalence; it is evidence of a possible gap. Without
    a written structural reason the outcome is SURVIVED.
    """

    identifier: str
    tier: int
    description: str
    source: str
    language: str = "python"
    applicable: bool = True
    not_applicable_reason: str = ""
    equivalence_argument: str = ""

    def __post_init__(self):
        if self.tier not in (1, 2):
            raise ValueError(f"mutant {self.identifier}: tier must be 1 or 2")
        if not self.applicable and not self.not_applicable_reason:
            raise ValueError(
                f"mutant {self.identifier}: NOT_APPLICABLE needs a reason — "
                f"an unexplained exclusion is how a kill rate gets inflated")


@dataclass
class MutantResult:
    identifier: str
    tier: int
    description: str
    outcome: str
    detail: str = ""
    killed_by_case: Optional[int] = None
    #: How the deciding attempt was classified (GR-120): one of `ATTEMPTS`,
    #: or "" for a NOT_APPLICABLE mutant, which is never executed. For an
    #: EXECUTION_ERROR the class also prefixes `detail`, which is what a
    #: stored QualityRun row keeps.
    attempt_class: str = ""


# ═════════════════════════════════════════════════════════════
# Attempt classification (GR-120, QP-G90)
# ═════════════════════════════════════════════════════════════
#
# The gate used to count ANY non-ACCEPTED attributable outcome as a kill: a
# mutant that failed to compile ("stillborn") or timed out on a loaded
# provider inflated the very adequacy number the gate exists to measure.
# Each attempt is now classified, and only a BEHAVIOURAL kill counts.
#
# The rules, per (language, case) within ONE campaign:
#
#   * A case's harness is PROVEN when some execution in this campaign, in the
#     same language, ran to completion on it (status Accepted, whatever it
#     printed): the wrapper compiled, the stored stdin was parsed and the
#     program returned. Every mutant runs the same harness on the same
#     prepared stdin, so a mutant that then crashes on that case crashed
#     because of its own code.
#   * WRONG_ANSWER (completed, wrong output): a behavioural kill, always.
#   * RUNTIME_ERROR / MEMORY_LIMIT: a behavioural kill on a proven case;
#     otherwise NEEDS_ATTRIBUTION (the harness may be what crashes).
#   * TIME_LIMIT: a behavioural kill only on a proven case AND when exactly
#     ONE confirmation run of the same mutant on the same case fails again
#     (a timeout, a crash or a wrong output). A confirmation that completes
#     correctly or compiles differently is NEEDS_ATTRIBUTION: a one-off
#     timeout on a shared provider is contention until shown otherwise. No
#     other retry exists.
#   * COMPILE_ERROR: never a kill. STILLBORN when some execution in that
#     language compiled in this campaign (the harness compiles; the mutant
#     does not); HARNESS_FAILURE when none did (the unmutated harness is not
#     shown to work at all).
#   * The execution contract refusing a case (build/prepare raised):
#     HARNESS_FAILURE.
#   * Any non-attributable outcome, or a runner that raised:
#     PROVIDER_FAILURE — never a kill, never a survival.
#
# Every class other than PASSED and BEHAVIOURAL_KILL is UNMEASURED: stored as
# EXECUTION_ERROR, counted in its tier's total and error count, excluded from
# the kill numerator AND the kill-rate denominator, and a blocker — so the
# campaign is reported incomplete (FAIL), never silently smaller. Proofs are
# collected over the whole campaign before any attempt is attributed, so the
# result does not depend on the order mutants are evaluated in.

ATTEMPT_PASSED = "PASSED"
ATTEMPT_BEHAVIOURAL_KILL = "BEHAVIOURAL_KILL"
ATTEMPT_STILLBORN = "STILLBORN"
ATTEMPT_HARNESS_FAILURE = "HARNESS_FAILURE"
ATTEMPT_PROVIDER_FAILURE = "PROVIDER_FAILURE"
ATTEMPT_NEEDS_ATTRIBUTION = "NEEDS_ATTRIBUTION"

ATTEMPTS = (ATTEMPT_PASSED, ATTEMPT_BEHAVIOURAL_KILL, ATTEMPT_STILLBORN,
            ATTEMPT_HARNESS_FAILURE, ATTEMPT_PROVIDER_FAILURE,
            ATTEMPT_NEEDS_ATTRIBUTION)

#: Neither a kill nor a survival: the mutant was not validly measured.
UNMEASURED_ATTEMPTS = frozenset({
    ATTEMPT_STILLBORN, ATTEMPT_HARNESS_FAILURE, ATTEMPT_PROVIDER_FAILURE,
    ATTEMPT_NEEDS_ATTRIBUTION})

# Raw attempt kinds (one execution, before campaign-level attribution).
_MATCH = "match"
_WRONG = "wrong"
_CRASH = "crash"
_TIMEOUT = "timeout"
_COMPILE = "compile"
_PROVIDER = "provider"
_CONTRACT = "contract"

#: Kinds that prove the harness COMPILED in the mutant's language.
_COMPILED_KINDS = frozenset({_MATCH, _WRONG, _CRASH, _TIMEOUT})


# ═════════════════════════════════════════════════════════════
# Report
# ═════════════════════════════════════════════════════════════

@dataclass
class QualityReport:
    total_cases: int
    duplicate_count: int
    malformed_count: int
    contract_problems: list = field(default_factory=list)

    category_records: list = field(default_factory=list)
    missing_required_categories: list = field(default_factory=list)
    substitutions: list = field(default_factory=list)

    tier1_total: int = 0
    tier1_applicable: int = 0
    tier1_killed: int = 0
    tier1_survived: int = 0
    tier1_not_applicable: int = 0
    tier1_errors: int = 0
    tier1_kill_rate: Optional[float] = None

    tier2_total: int = 0
    tier2_applicable: int = 0
    tier2_killed: int = 0
    tier2_survived: int = 0
    tier2_equivalent: int = 0
    tier2_not_applicable: int = 0
    tier2_errors: int = 0
    tier2_effective_kill_rate: Optional[float] = None

    results: list = field(default_factory=list)
    blockers: list = field(default_factory=list)
    verdict: str = FAIL

    def as_dict(self):
        data = asdict(self)
        data["results"] = [asdict(r) for r in self.results]
        return data


# ═════════════════════════════════════════════════════════════
# Execution
# ═════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class ExecutionPlan:
    """
    How a candidate solution and a stored case become a real execution.

    REQUIRED, with no default (M2 P2.7 follow-up). The gate used to call

        runner(mutant.source, mutant.language, case.get("stdin", ""))

    which bypassed the shared seam on BOTH halves: the mutant was never wrapped
    by `GradingService._build_executable`, and the stored stdin never passed
    through `prepare_stdin`. Tier-1 and Tier-2 kill rates were therefore
    measured against semantics no learner ever experiences — a suite could pass
    the gate while the grader treated the same inputs differently.

    A default would have quietly restored that, so there is none. Production
    builds this through `GradingService.quality_execution_plan(question)`; the
    two callables it holds are the same seam the grader and the oracle use.

    Kept as plain callables rather than an ORM object so this module stays pure
    — it still imports no models and reaches no database.
    """

    #: (source, language) -> the source that will actually be executed.
    build_executable: Callable[[str, str], str]
    #: (stored stdin, language) -> the bytes actually written to stdin.
    prepare_stdin: Callable[[str, str], str]
    #: Optional (case, verdict) -> bool: whether a COMPLETED execution
    #: produced the case's expected answer. None (every legacy caller) keeps
    #: the grader's own `normalize_output` comparison. A canonical gate
    #: passes `canonical_grading.judge` through the declared comparator
    #: (QP-G91), so a kill is judged exactly as a learner is graded.
    judge: Optional[Callable[[dict, dict], bool]] = None


@dataclass(frozen=True)
class _Attempt:
    """One execution of one mutant on one case, before attribution."""

    kind: str
    detail: str = ""

    @property
    def completed(self):
        return self.kind in (_MATCH, _WRONG)

    @property
    def matched(self):
        """None: nothing attributable came back; True/False otherwise."""
        if self.kind in (_PROVIDER, _CONTRACT):
            return None
        return self.kind == _MATCH

    def __iter__(self):
        # `matched, detail = _run_case(...)` — the pre-GR-120 contract.
        return iter((self.matched, "" if self.kind == _MATCH else self.detail))


def _run_case(runner, plan, mutant, case):
    """
    Execute ONE case once and classify the raw result. Never raises.

    Returns an `_Attempt`, which still unpacks as the old `(matched, detail)`
    pair: `matched` is None when nothing attributable to the program came
    back (a provider failure, or the execution contract refused the case),
    False for any attributable non-match. Whether a non-match is a VALID kill
    is decided by `evaluate_suite`, which sees the whole campaign (GR-120).

    The runner is reached ONLY with the plan-produced `source` and `stdin`
    (test_quality_gate_seam pins this on this function).

    Comparison uses `normalize_output` — the SAME comparator
    `GradingService.grade` uses. A gate that compared more loosely than the
    grader would pass suites the grader then fails.
    """
    from groups import judge0_diagnostics

    try:
        # Both halves of the seam, in the grader's own order: decide what runs,
        # then decide what it is fed. `prepare_stdin` raises for a question
        # whose stored case cannot be executed under its declared contract:
        # a HARNESS failure — an unmeasured mutant, never a silent pass.
        source = plan.build_executable(mutant.source, mutant.language)
        stdin = plan.prepare_stdin(case.get("stdin", ""), mutant.language)
    except Exception as exc:                                  # noqa: BLE001
        return _Attempt(_CONTRACT, f"execution contract: "
                        f"{type(exc).__name__}: {exc}")

    try:
        verdict = runner(source, mutant.language, stdin)
    except Exception as exc:                                  # noqa: BLE001
        # Stored in append-only evidence: sanitized like `describe()`.
        return _Attempt(_PROVIDER, f"runner raised {type(exc).__name__}: "
                        f"{judge0_diagnostics.sanitize(str(exc))}")

    if not isinstance(verdict, dict):
        return _Attempt(_PROVIDER, f"runner returned "
                        f"{type(verdict).__name__}, expected dict")
    # One classification for every execution (D-core Phase 0). A provider
    # fault is UNMEASURED, never a kill.
    run = execution_status.classify_judge0(verdict)
    if not run.attributable:
        return _Attempt(_PROVIDER, run.describe())
    if run.outcome == execution_status.COMPILE_ERROR:
        return _Attempt(_COMPILE, run.describe())
    if run.outcome == execution_status.TIME_LIMIT:
        return _Attempt(_TIMEOUT, run.describe())
    if not run.ran_to_completion:                    # runtime / memory limit
        return _Attempt(_CRASH, run.describe())

    # `str()` because a malformed case may hold a non-string expected_output.
    # That is ALREADY a blocker — `validate_suite` catches it and the verdict
    # is FAIL regardless — so the coercion exists only so the gate reports the
    # violation instead of crashing on it.
    if plan.judge is not None:
        try:
            matched = bool(plan.judge(case, verdict))
        except Exception as exc:                              # noqa: BLE001
            return _Attempt(_CONTRACT, f"judge: {type(exc).__name__}: {exc}")
        return _Attempt(_MATCH if matched else _WRONG)
    actual = normalize_output(str(verdict.get("stdout") or ""))
    expected = normalize_output(str(case.get("expected_output") or ""))
    return _Attempt(_MATCH if actual == expected else _WRONG)


class _Campaign:
    """What one campaign has shown about its harness, per language."""

    def __init__(self):
        self.proven = {}         # language -> {case index ran to completion}
        self.compiled = set()    # languages whose harness compiled at least once

    def observe(self, language, index, attempt):
        if attempt.completed:
            self.proven.setdefault(language, set()).add(index)
        if attempt.kind in _COMPILED_KINDS:
            self.compiled.add(language)

    def is_proven(self, language, index):
        return index in self.proven.get(language, ())


def _first_failure(runner, plan, mutant, cases, campaign):
    """
    (index, attempt) of the first case the mutant does not pass, or None.
    Every attempt feeds the campaign's harness evidence.
    """
    for index, case in enumerate(cases):
        attempt = _run_case(runner, plan, mutant, case)
        campaign.observe(mutant.language, index, attempt)
        if attempt.kind != _MATCH:
            return index, attempt
    return None


def _result(mutant, outcome, attempt_class, detail="", killed_by_case=None):
    return MutantResult(mutant.identifier, mutant.tier, mutant.description,
                        outcome, detail, killed_by_case=killed_by_case,
                        attempt_class=attempt_class)


def _unmeasured(mutant, attempt_class, index, detail):
    return _result(mutant, EXECUTION_ERROR, attempt_class,
                   f"{attempt_class}: case {index + 1}: {detail}")


def _attribute(runner, plan, mutant, cases, failure, campaign):
    """The MutantResult for one mutant, under the GR-120 rules above."""
    if failure is None:
        if mutant.equivalence_argument:
            return _result(mutant, EQUIVALENT, ATTEMPT_PASSED,
                           mutant.equivalence_argument)
        # Passed every test with no argument for why it must: a SUITE GAP.
        return _result(
            mutant, SURVIVED, ATTEMPT_PASSED,
            "passed every hidden test; no equivalence argument was supplied, "
            "so this is recorded as a gap rather than assumed harmless")

    index, attempt = failure
    proven = campaign.is_proven(mutant.language, index)

    if attempt.kind == _WRONG:
        return _result(mutant, KILLED, ATTEMPT_BEHAVIOURAL_KILL,
                       "wrong output", killed_by_case=index + 1)
    if attempt.kind == _PROVIDER:
        return _unmeasured(mutant, ATTEMPT_PROVIDER_FAILURE, index,
                           attempt.detail)
    if attempt.kind == _CONTRACT:
        return _unmeasured(mutant, ATTEMPT_HARNESS_FAILURE, index,
                           attempt.detail)
    if attempt.kind == _COMPILE:
        if mutant.language in campaign.compiled:
            return _unmeasured(mutant, ATTEMPT_STILLBORN, index,
                               f"{attempt.detail}; the mutant does not "
                               f"compile, so it tests nothing")
        return _unmeasured(mutant, ATTEMPT_HARNESS_FAILURE, index,
                           f"{attempt.detail}; nothing in "
                           f"{mutant.language} compiled in this campaign")
    if attempt.kind == _CRASH:
        if proven:
            return _result(mutant, KILLED, ATTEMPT_BEHAVIOURAL_KILL,
                           f"{attempt.detail} on a case the harness "
                           f"completes", killed_by_case=index + 1)
        return _unmeasured(mutant, ATTEMPT_NEEDS_ATTRIBUTION, index,
                           f"{attempt.detail}; no execution in this campaign "
                           f"completed this case, so the harness may be what "
                           f"fails")
    # _TIMEOUT
    if not proven:
        return _unmeasured(mutant, ATTEMPT_NEEDS_ATTRIBUTION, index,
                           f"{attempt.detail}; no execution in this campaign "
                           f"completed this case")
    # Exactly ONE confirmation run — bounded, never a loop.
    confirmation = _run_case(runner, plan, mutant, cases[index])
    if confirmation.kind in (_TIMEOUT, _CRASH, _WRONG):
        return _result(mutant, KILLED, ATTEMPT_BEHAVIOURAL_KILL,
                       f"{attempt.detail}, reproduced by one confirmation run "
                       f"({confirmation.detail or confirmation.kind})",
                       killed_by_case=index + 1)
    if confirmation.kind == _PROVIDER:
        return _unmeasured(mutant, ATTEMPT_PROVIDER_FAILURE, index,
                           f"timeout, then {confirmation.detail}")
    return _unmeasured(mutant, ATTEMPT_NEEDS_ATTRIBUTION, index,
                       f"{attempt.detail} did not reproduce on one "
                       f"confirmation run ({confirmation.kind}); possibly "
                       f"provider contention")


def evaluate_mutant(runner, plan, mutant, cases, *, campaign=None):
    """
    Run one mutant against the whole suite, through `plan`.

    A mutant dies the moment a case shows a VALID behavioural failure (see
    the attribution rules above). Surviving every case is what needs
    explaining. Called alone, the only harness evidence is the mutant's own
    attempts; `evaluate_suite` attributes across the whole campaign.
    """
    if not mutant.applicable:
        return MutantResult(mutant.identifier, mutant.tier, mutant.description,
                            NOT_APPLICABLE, mutant.not_applicable_reason)
    campaign = campaign if campaign is not None else _Campaign()
    failure = _first_failure(runner, plan, mutant, cases, campaign)
    return _attribute(runner, plan, mutant, cases, failure, campaign)


# ═════════════════════════════════════════════════════════════
# Categories
# ═════════════════════════════════════════════════════════════

def assess_categories(contract, cases, substitutions=(),
                      case_categories=None):
    """
    (records, missing_required) for the categories that APPLY to this problem.

    A category the contract does not admit is reported as not applicable and
    counts neither for nor against the suite. `case_categories` (QP-G91) is
    an optional list of category collections aligned with `cases`: a
    canonical case may carry several categories.
    """
    present = {
        str(case.get("category")).strip().lower()
        for case in cases
        if isinstance(case, dict) and case.get("category")
    }
    for labels in case_categories or ():
        present |= {str(label).strip().lower() for label in labels if label}
    replaced = {s.replaces: s for s in substitutions}

    records, missing = [], []
    for rule in GENERIC_CATEGORIES:
        applicable = bool(rule.applies(contract))
        substitution = replaced.get(rule.name)

        if not applicable:
            records.append({
                "category": rule.name, "applicable": False,
                "required": False, "present": False,
                "substituted_by": None, "note": "not applicable to this contract",
            })
            continue

        if substitution is not None:
            satisfied = substitution.name.strip().lower() in present
            records.append({
                "category": rule.name, "applicable": True,
                "required": rule.required, "present": satisfied,
                "substituted_by": substitution.name,
                "note": f"substituted: {substitution.reason}",
            })
            if rule.required and not satisfied:
                missing.append(f"{rule.name} (substituted by "
                               f"{substitution.name}, which is also absent)")
            continue

        satisfied = rule.name in present
        records.append({
            "category": rule.name, "applicable": True,
            "required": rule.required, "present": satisfied,
            "substituted_by": None, "note": rule.rationale,
        })
        if rule.required and not satisfied:
            missing.append(rule.name)

    return records, missing


# ═════════════════════════════════════════════════════════════
# The gate
# ═════════════════════════════════════════════════════════════

def normalized_duplicate_indexes(cases):
    """
    Duplicate inputs under NORMALIZED comparison.

    P2.7h-1 deliberately adopts the stricter of the two definitions already in
    the repository. `hidden_tests.validate_suite` compares raw `stdin`;
    `reseed_questions` compares `normalize_output(stdin)`. Two cases differing
    only by a trailing newline are the same test, so the normalized definition
    is the one that means anything — and a gate that were more permissive than
    the generator could pass a suite the generator would reject.

    This module does NOT change either existing definition. Unifying them is a
    separate change with its own blast radius; see the P2.7h-1 report.
    """
    seen, duplicates = {}, []
    for index, case in enumerate(cases):
        if not isinstance(case, dict) or not isinstance(case.get("stdin"), str):
            continue
        key = normalize_output(case["stdin"])
        if key in seen:
            duplicates.append((index, seen[key]))
        else:
            seen[key] = index
    return duplicates


def evaluate_suite(cases, mutants, runner, contract, *, plan,
                   substitutions=(), floor=hidden_tests.MIN_HIDDEN_TESTS,
                   case_categories=None):
    """
    The whole gate, deterministically.

    Nothing here writes. `cases` is read, `mutants` are executed through the
    caller's runner VIA `plan`, and a report comes back. The same inputs always
    produce the same report — no randomness, no iteration-order dependence, no
    clock.

    `plan` is keyword-only and has no default on purpose: a gate that can be
    called without one is a gate that can silently measure the wrong semantics,
    which is exactly the defect this parameter exists to close.
    """
    cases = list(cases or [])
    report = QualityReport(total_cases=len(cases), duplicate_count=0,
                           malformed_count=0)

    # 1-2. Contract and structure, reusing the established validator rather
    # than re-deriving what a valid case is for the fourth time.
    problems = hidden_tests.validate_suite(cases, floor=floor)
    report.contract_problems = sorted(str(p) for p in problems)
    report.malformed_count = sum(
        1 for p in problems if p.index is not None
        and "duplicate" not in p.message)

    if len(cases) < floor:
        report.blockers.append(
            f"only {len(cases)} hidden tests; the floor is {floor}")

    if report.malformed_count:
        report.blockers.append(
            f"{report.malformed_count} case(s) violate the hidden-test contract")

    # 3. Duplicates, normalized.
    duplicates = normalized_duplicate_indexes(cases)
    report.duplicate_count = len(duplicates)
    if duplicates:
        pairs = ", ".join(f"case {i + 1} repeats case {j + 1}"
                          for i, j in duplicates)
        report.blockers.append(
            f"{len(duplicates)} duplicate input(s) under normalized "
            f"comparison: {pairs}")

    # 4. Categories.
    records, missing = assess_categories(contract, cases, substitutions,
                                         case_categories)
    report.category_records = records
    report.missing_required_categories = missing
    report.substitutions = [asdict(s) for s in substitutions]
    if missing:
        report.blockers.append(
            f"missing required categor{'y' if len(missing) == 1 else 'ies'}: "
            + ", ".join(missing))

    # 5-6. Mutants. Sorted by identifier so the report is order-independent.
    # Two phases (GR-120): every mutant runs first, so the harness evidence
    # of the WHOLE campaign is known before any failure is attributed.
    ordered = sorted(mutants, key=lambda m: (m.tier, m.identifier))
    campaign = _Campaign()
    # A list aligned with `ordered`, not a dict: identifiers are not
    # guaranteed unique here, and a collision must not merge two attempts.
    failures = [_first_failure(runner, plan, m, cases, campaign)
                if m.applicable else None for m in ordered]
    results = [
        _attribute(runner, plan, m, cases, failure, campaign)
        if m.applicable else
        MutantResult(m.identifier, m.tier, m.description, NOT_APPLICABLE,
                     m.not_applicable_reason)
        for m, failure in zip(ordered, failures)]
    report.results = results

    _summarise_tier(report, results, tier=1)
    _summarise_tier(report, results, tier=2)

    _apply_tier1_rule(report)
    _apply_tier2_rule(report)

    errors = [r for r in results if r.outcome == EXECUTION_ERROR]
    if errors:
        # NEVER a silent pass. An unrunnable mutant is an unmeasured mutant.
        report.blockers.append(
            f"{len(errors)} mutant(s) could not be executed: "
            + ", ".join(sorted(r.identifier for r in errors)))

    report.verdict = FAIL if report.blockers else PASS
    report.blockers = sorted(report.blockers)
    return report


def _summarise_tier(report, results, tier):
    subset = [r for r in results if r.tier == tier]
    counts = {outcome: sum(1 for r in subset if r.outcome == outcome)
              for outcome in (KILLED, SURVIVED, EQUIVALENT, NOT_APPLICABLE,
                              EXECUTION_ERROR)}
    if tier == 1:
        report.tier1_total = len(subset)
        report.tier1_killed = counts[KILLED]
        report.tier1_survived = counts[SURVIVED] + counts[EQUIVALENT]
        report.tier1_not_applicable = counts[NOT_APPLICABLE]
        report.tier1_errors = counts[EXECUTION_ERROR]
        report.tier1_applicable = (report.tier1_killed + report.tier1_survived
                                   + report.tier1_errors)
    else:
        report.tier2_total = len(subset)
        report.tier2_killed = counts[KILLED]
        report.tier2_survived = counts[SURVIVED]
        report.tier2_equivalent = counts[EQUIVALENT]
        report.tier2_not_applicable = counts[NOT_APPLICABLE]
        report.tier2_errors = counts[EXECUTION_ERROR]
        report.tier2_applicable = (report.tier2_killed + report.tier2_survived
                                   + report.tier2_errors)


def _apply_tier1_rule(report):
    """
    Tier 1 is all-or-nothing, and EQUIVALENT is not a defence.

    A curated mutant is a wrong algorithm somebody deliberately wrote. If it
    survives, the suite would mark that misconception "Accepted" — which is
    the exact outcome the gate exists to prevent. There is no percentage here.
    """
    denominator = report.tier1_killed + report.tier1_survived
    if denominator == 0:
        report.tier1_kill_rate = None
        if report.tier1_total == 0:
            report.blockers.append(
                "no Tier-1 curated wrong solutions were supplied; a suite "
                "cannot be shown to catch realistic mistakes without any")
        else:
            report.blockers.append(
                "every Tier-1 mutant was excluded as not-applicable or failed "
                "to execute; nothing was actually measured")
        return

    report.tier1_kill_rate = report.tier1_killed / denominator
    if report.tier1_kill_rate < TIER1_REQUIRED_KILL_RATE:
        report.blockers.append(
            f"Tier-1 kill rate {report.tier1_kill_rate:.0%} — every curated "
            f"wrong solution must be caught ({report.tier1_survived} survived)")


def _apply_tier2_rule(report):
    """
    Effective kill rate = killed / (killed + survived).

    EQUIVALENT is excluded — but only ever with a written structural argument
    (see `Mutant`), so the denominator cannot be shrunk by relabelling an
    inconvenient survivor. NOT_APPLICABLE is excluded because a mutation that
    could not be made is not a test of anything.
    """
    denominator = report.tier2_killed + report.tier2_survived
    if denominator == 0:
        report.tier2_effective_kill_rate = None
        if report.tier2_total == 0:
            report.blockers.append(
                "no Tier-2 mutants were supplied; the automated kill rate is "
                "unmeasured, not satisfied")
        else:
            report.blockers.append(
                "every Tier-2 mutant was excluded or unrunnable; the kill "
                "rate is unmeasured, not satisfied")
        return

    report.tier2_effective_kill_rate = report.tier2_killed / denominator
    if report.tier2_effective_kill_rate < TIER2_REQUIRED_KILL_RATE:
        report.blockers.append(
            f"Tier-2 effective kill rate "
            f"{report.tier2_effective_kill_rate:.0%} is below "
            f"{TIER2_REQUIRED_KILL_RATE:.0%} "
            f"({report.tier2_survived} survived of {denominator} measured)")
