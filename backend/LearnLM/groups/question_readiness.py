"""
Canonical question readiness (QP1).

ONE read-only answer to "how ready is this question for the SparkLM pipeline?"
For any question it reports the derived pipeline stage, the blockers that stop
the next stage, exactly one actionable category (A-I), the operation that
category allows, per-language readiness and adaptive eligibility.

── Derived, never stored ───────────────────────────────────────────────────

The stages below are a READING of facts that already live elsewhere. The only
stored lifecycle is `Question.status` x `Question.trust_state` x
`verified_language`; this module does not add a field, a table or a second
trust system. A stage is reached when every stage before it holds, so the
report can never claim more than the evidence shows.

── Every rule is borrowed ──────────────────────────────────────────────────

    servable                  coding_views._servable_questions()
    structural deliverability deliverability.blocker
    per-language readiness    language_readiness.assess
    case admission            suite_admission.check_case (and its _answer_form)
    suite well-formedness     hidden_tests.validate_suite / is_gradable
    v2 structural path        migration_readiness.classify
    v1 input repair           input_repair.plan
    quarantine                content_quarantine.is_quarantined
    quality verdict           question_artifact.QualityOutcome
    adaptive eligibility      Question.is_adaptive_eligible / adaptive_eligible_for

What this module adds is only the ORDER in which those verdicts are read: the
stage sequence and the category precedence. Nothing here writes, executes code
or calls Judge0.
"""

import ast
import types
from dataclasses import dataclass, field

from common import languages
from groups import (content_quarantine, deliverability, execution_contract,
                    hidden_tests, input_repair, language_contract,
                    language_readiness, migration_readiness, suite_admission)
from groups.utils import normalize_output

#: 2 (QP-L1): every language carries a pipeline `state` and its blockers.
SCHEMA_VERSION = 2

# ── stages ────────────────────────────────────────────────────────────────

UNAUTHORED = "UNAUTHORED"
AUTHORED = "AUTHORED"
STRUCTURALLY_VALID = "STRUCTURALLY_VALID"
CHECKABLE = "CHECKABLE"
REFERENCE_PRESENT = "REFERENCE_PRESENT"
ORACLE_EVIDENCE = "ORACLE_EVIDENCE"
QUALITY_PASSED = "QUALITY_PASSED"
HUMAN_APPROVED = "HUMAN_APPROVED"
ORACLE_VERIFIED = "ORACLE_VERIFIED"
PUBLISHED = "PUBLISHED"
ADAPTIVE_ELIGIBLE = "ADAPTIVE_ELIGIBLE"

#: In pipeline order. A question's stage is the LAST one whose condition holds
#: together with every condition before it.
STAGES = (UNAUTHORED, AUTHORED, STRUCTURALLY_VALID, CHECKABLE,
          REFERENCE_PRESENT, ORACLE_EVIDENCE, QUALITY_PASSED, HUMAN_APPROVED,
          ORACLE_VERIFIED, PUBLISHED, ADAPTIVE_ELIGIBLE)

# ── blocker reason codes ──────────────────────────────────────────────────

NOT_AUTHORED_PLACEHOLDER = "NOT_AUTHORED_PLACEHOLDER"
NO_HIDDEN_TESTS = "NO_HIDDEN_TESTS"
STRUCTURAL_UNDELIVERABLE = "STRUCTURAL_UNDELIVERABLE"
NO_SOLUTION_CLASS = "NO_SOLUTION_CLASS"
PYTHON_NOT_READY = "PYTHON_NOT_READY"
NO_GRADED_METHOD = "NO_GRADED_METHOD"
UNANNOTATED_PARAMETER = "UNANNOTATED_PARAMETER"
IN_PLACE_RETURN = "IN_PLACE_RETURN"
OWN_WRAPPER = "OWN_WRAPPER"
MALFORMED_SUITE = "MALFORMED_SUITE"
DUPLICATE_CASES = "DUPLICATE_CASES"
BELOW_MIN_TESTS = "BELOW_MIN_TESTS"
PYTHON_ANSWER_FORM_REFUSED = "PYTHON_ANSWER_FORM_REFUSED"
PYTHON_INPUT_REFUSED = "PYTHON_INPUT_REFUSED"
LANGUAGE_BINDING_REFUSED = "LANGUAGE_BINDING_REFUSED"
NO_APPROVED_REFERENCE = "NO_APPROVED_REFERENCE"
NO_ORACLE_EVIDENCE = "NO_ORACLE_EVIDENCE"
NO_PASSING_QUALITY_APPROVAL = "NO_PASSING_QUALITY_APPROVAL"
NOT_ORACLE_VERIFIED = "NOT_ORACLE_VERIFIED"
NOT_PUBLISHED = "NOT_PUBLISHED"
NOT_ADAPTIVE_ELIGIBLE = "NOT_ADAPTIVE_ELIGIBLE"
QUARANTINED = "QUARANTINED"
TRUST_INVARIANT_BROKEN = "TRUST_INVARIANT_BROKEN"

# ── per-language pipeline states (QP-L1) ──────────────────────────────────
#
# One per language, in pipeline order: a language's state is the FIRST stage
# it fails, so a later state always means every earlier one holds. The trust
# states read the stored `trust_state` x `verified_language` — trust in one
# language never implies trust in another.

NOT_AUTHORED = "NOT_AUTHORED"
QUARANTINED_STATE = "QUARANTINED"
NOT_SUPPORTED = "NOT_SUPPORTED"
STARTER_MISSING = "STARTER_MISSING"
CONTRACT_INVALID = "CONTRACT_INVALID"
INPUT_BINDING_INVALID = "INPUT_BINDING_INVALID"
OUTPUT_INVALID = "OUTPUT_INVALID"
EXECUTION_INVALID = "EXECUTION_INVALID"
REFERENCE_MISSING = "REFERENCE_MISSING"
REFERENCE_INVALID = "REFERENCE_INVALID"
TEST_SUITE_INVALID = "TEST_SUITE_INVALID"
TRUST_PENDING = "TRUST_PENDING"
TRUST_VERIFIED = "TRUST_VERIFIED"
LANGUAGE_ADAPTIVE_ELIGIBLE = "ADAPTIVE_ELIGIBLE"

LANGUAGE_STATES = (
    NOT_AUTHORED, QUARANTINED_STATE, NOT_SUPPORTED, STARTER_MISSING,
    CONTRACT_INVALID, INPUT_BINDING_INVALID, OUTPUT_INVALID,
    EXECUTION_INVALID, REFERENCE_MISSING, REFERENCE_INVALID,
    TEST_SUITE_INVALID, TRUST_PENDING, TRUST_VERIFIED,
    LANGUAGE_ADAPTIVE_ELIGIBLE)

BLOCKER_CODES = (
    NOT_AUTHORED_PLACEHOLDER, NO_HIDDEN_TESTS, STRUCTURAL_UNDELIVERABLE,
    NO_SOLUTION_CLASS, PYTHON_NOT_READY, NO_GRADED_METHOD,
    UNANNOTATED_PARAMETER, IN_PLACE_RETURN, OWN_WRAPPER, MALFORMED_SUITE,
    DUPLICATE_CASES, BELOW_MIN_TESTS, PYTHON_ANSWER_FORM_REFUSED,
    PYTHON_INPUT_REFUSED, LANGUAGE_BINDING_REFUSED, NO_APPROVED_REFERENCE,
    NO_ORACLE_EVIDENCE, NO_PASSING_QUALITY_APPROVAL, NOT_ORACLE_VERIFIED,
    NOT_PUBLISHED, NOT_ADAPTIVE_ELIGIBLE, QUARANTINED, TRUST_INVARIANT_BROKEN)

# ── categories ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Category:
    letter: str
    name: str
    allowed_operation: str
    #: The furthest stage the allowed operation can carry a question to.
    #: Everything beyond it needs the next category's work.
    max_stage: str


CATEGORIES = {c.letter: c for c in (
    Category("A", "SAFE_AS_IS",
             "none; re-verify after any change to the question",
             ADAPTIVE_ELIGIBLE),
    Category("B", "SAFE_AUTOMATED_REPAIR",
             "proven transformation class through pre-image, plan digest, "
             "all-or-none apply and post-check (QP2)",
             CHECKABLE),
    Category("C", "HUMAN_REVIEW",
             "operator-authored change or decision through an existing "
             "command; never automated",
             ADAPTIVE_ELIGIBLE),
    Category("D", "REFERENCE_REQUIRED",
             "operator-authored reference, then oracle_execute, suite "
             "expansion, quality_gate, question_approve, question_promote, "
             "question_status",
             ADAPTIVE_ELIGIBLE),
    Category("E", "CONTRACT_REPAIR",
             "remediate_boilerplate (annotations), declare_signature, or "
             "remediate_contract (contract version; a product decision)",
             CHECKABLE),
    Category("F", "LANGUAGE_REPAIR",
             "repair the served language's starter or contract, or withdraw "
             "that language; Python trust is unaffected",
             CHECKABLE),
    Category("G", "STRUCTURAL_REPAIR",
             "migrate_contract_v2 (reviewed) once its blockers are cleared",
             CHECKABLE),
    Category("H", "QUARANTINE",
             "withhold; no repair exists until a new contract or a human "
             "resolution does",
             AUTHORED),
    Category("I", "DESIGN_FLAWED",
             "remove from serving, or redesign as an authoring task",
             AUTHORED),
)}

#: v2 migration verdicts that a reviewed migration can resolve.
_V2_REPAIRABLE = frozenset({
    migration_readiness.SAFE_TO_MIGRATE,
    migration_readiness.BLOCKED_BY_STARTER,
    migration_readiness.BLOCKED_BY_TEST_CONTRACT_INPUT,
    migration_readiness.BLOCKED_BY_TEST_CONTRACT_ARITY,
    migration_readiness.BLOCKED_BY_TEST_CONTRACT_OUTPUT,
})

#: Reflection languages whose harness binds stdin; the self-contained ones
#: (C, C++) read stdin themselves and have nothing to bind.
_REFLECTION = tuple(lang.key for lang in languages.REGISTRY
                    if not lang.self_contained)
_CONTRACT_LANGUAGE = suite_admission.CONTRACT_LANGUAGE

# ── the bank context ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class Approval:
    quality_passed: bool
    promoted: bool
    #: The language of the reference the approval was granted against.
    language: str = ""


@dataclass(frozen=True)
class OracleRun:
    """One recorded reference execution, as the per-language ladder reads it."""
    language: str
    reference_id: int
    case_digest: str
    status: str
    output: str


@dataclass
class BankContext:
    """
    Everything `assess` needs that lives in OTHER rows, read once.

    A dataclass rather than a loader so tests can supply facts directly and
    the engine stays free of queries. `load` is the one place that reads.
    """

    servable_ids: frozenset = frozenset()
    #: question id -> languages with an APPROVED and active reference
    references: dict = field(default_factory=dict)
    #: question id -> number of SUCCESS oracle executions
    oracle_success: dict = field(default_factory=dict)
    #: question id -> [Approval, ...]
    approvals: dict = field(default_factory=dict)
    #: question id -> {language: id of the APPROVED, active reference}
    reference_ids: dict = field(default_factory=dict)
    #: question id -> [OracleRun, ...] (QP-L1: per-language evidence)
    oracle_runs: dict = field(default_factory=dict)

    @classmethod
    def load(cls, question_ids=None):
        """
        A handful of reads for any number of questions. Never writes.

        Through the default alias only, because `_servable_questions()` and
        `deliverability.undeliverable_ids` read through it: serving another
        alias's facts beside the default's servable set would mix two
        databases in one report.
        """
        from groups.coding_views import _servable_questions
        from groups.models import (OracleExecution, QuestionApproval,
                                   ReferenceSolution)
        from groups.question_artifact import QualityOutcome

        def scoped(queryset, field_name):
            if question_ids is None:
                return queryset
            return queryset.filter(**{f"{field_name}__in": question_ids})

        servable_ids = frozenset(scoped(_servable_questions(), "pk")
                                 .values_list("pk", flat=True))

        references, reference_ids = {}, {}
        for qid, language, pk in scoped(
                ReferenceSolution.objects.filter(
                    review_state=ReferenceSolution.REVIEW_APPROVED,
                    is_active=True), "question_id").values_list(
                        "question_id", "language", "pk"):
            references.setdefault(qid, []).append(language)
            key = languages.canonical(language) or (language or "").lower()
            reference_ids.setdefault(qid, {})[key] = pk

        # ONE read for both the success counts and the per-language evidence
        # (QP-L1), so the context still costs the same number of queries.
        oracle_success, oracle_runs = {}, {}
        for qid, language, reference_id, digest, status, output in scoped(
                OracleExecution.objects, "question_id").values_list(
                    "question_id", "language", "reference_id", "case_digest",
                    "status", "produced_output"):
            if status == OracleExecution.STATUS_SUCCESS:
                oracle_success[qid] = oracle_success.get(qid, 0) + 1
            oracle_runs.setdefault(qid, []).append(OracleRun(
                languages.canonical(language) or (language or "").lower(),
                reference_id, digest, status, output or ""))

        approvals = {}
        for qid, outcome, promoted_at, language in scoped(
                QuestionApproval.objects, "question_id").values_list(
                    "question_id", "quality_outcome", "promoted_at",
                    "reference__language"):
            approvals.setdefault(qid, []).append(Approval(
                quality_passed=QualityOutcome.from_mapping(outcome or {}).passed,
                promoted=promoted_at is not None,
                language=languages.canonical(language) or (language or "")))

        return cls(servable_ids=servable_ids,
                   references={k: tuple(sorted(v)) for k, v in references.items()},
                   oracle_success=oracle_success, approvals=approvals,
                   reference_ids=reference_ids, oracle_runs=oracle_runs)


# ── the report ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Blocker:
    code: str
    #: The stage this blocker stops the question from reaching.
    stage: str
    detail: str = ""

    def as_dict(self):
        return {"code": self.code, "stage": self.stage, "detail": self.detail}


@dataclass(frozen=True)
class LanguageReadiness:
    language: str
    verdict: str
    cause: str
    served: bool
    self_contained: bool
    #: Cases this language's harness refuses, or None when not applicable.
    refused_cases: object
    adaptive_eligible: bool
    #: QP-L1: the language's pipeline state (one of LANGUAGE_STATES) and the
    #: blockers that hold it there.
    state: str = ""
    blockers: tuple = ()
    #: "stored", "platform_skeleton" (C/C++: the editor's compilable main)
    #: or "missing".
    starter: str = ""
    input_refused: int = 0
    output_refused: int = 0
    notes: tuple = ()

    def as_dict(self):
        return {"state": self.state,
                "blockers": [b.as_dict() for b in self.blockers],
                "starter": self.starter,
                "verdict": self.verdict, "cause": self.cause,
                "served": self.served, "self_contained": self.self_contained,
                "refused_cases": self.refused_cases,
                "input_refused": self.input_refused,
                "output_refused": self.output_refused,
                "notes": list(self.notes),
                "adaptive_eligible": self.adaptive_eligible}


@dataclass(frozen=True)
class ReadinessReport:
    question_id: int
    topic: object
    stage: str
    category: str
    reason: str
    allowed_operation: str
    blockers: tuple
    status: str
    trust_state: str
    verified_language: object
    contract_version: str
    servable: bool
    case_count: int
    language_readiness: tuple
    is_adaptive_eligible: bool
    #: Trust artifacts the question already holds, whatever its stage. A
    #: reference recorded against inputs that do not bind is still recorded.
    evidence: dict = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION

    def as_dict(self):
        return {
            "schema_version": self.schema_version,
            "question_id": self.question_id,
            "topic": self.topic,
            "stage": self.stage,
            "category": self.category,
            "reason": self.reason,
            "allowed_operation": self.allowed_operation,
            "blockers": [b.as_dict() for b in self.blockers],
            "status": self.status,
            "trust_state": self.trust_state,
            "verified_language": self.verified_language,
            "contract_version": self.contract_version,
            "servable": self.servable,
            "case_count": self.case_count,
            "language_readiness": {lr.language: lr.as_dict()
                                   for lr in self.language_readiness},
            "evidence": dict(self.evidence),
            "adaptive_eligibility": {
                "question": self.is_adaptive_eligible,
                **{lr.language: lr.adaptive_eligible
                   for lr in self.language_readiness}},
        }


# ── facts, each read through its owner ────────────────────────────────────

@dataclass
class _Facts:
    authored_problems: list
    servable: bool
    undeliverable_cause: object
    python_readiness: object
    method: object
    unannotated: list
    returns_none: bool
    own_wrappers: list
    suite_problems: list
    gradable: bool
    duplicates: int
    below_floor: bool
    refusals: dict            # language -> [(case, LanguageCheck)] refused only
    unserved: dict            # language -> detail, when its starter cannot run
    answer_form_refusals: int
    admitted_notes: dict      # language -> notes on admitted cases
    tf_respell: bool
    verdicts: dict            # language -> language_readiness.Readiness
    #: The status (RETIRED, BLOCKED) that alone keeps otherwise deliverable
    #: content from being served; "" when status is not the reason. QP-G90
    #: GR-124: withholding by status is not a structural defect, so the
    #: ladder reports it at the publication rung, not as CONTRACT_INVALID.
    withheld_status: str = ""

    def structurally_undeliverable(self):
        return not self.servable and not self.withheld_status

    def served_refusals(self):
        """Non-contract reflection languages that are served AND mis-bind."""
        return [lang for lang in _REFLECTION
                if lang != _CONTRACT_LANGUAGE and self.refusals[lang]
                and self.verdicts[lang].ready]


def _authored_problems(question):
    """The two content conditions `_servable_questions()` applies first."""
    from groups.models import Question

    problems = []
    if Question.PLACEHOLDER_MARKER.lower() in (question.content or "").lower():
        problems.append(Blocker(NOT_AUTHORED_PLACEHOLDER, AUTHORED,
                                "content carries the placeholder marker"))
    cases = question.hidden_test_cases
    if not isinstance(cases, list) or not cases:
        problems.append(Blocker(NO_HIDDEN_TESTS, AUTHORED,
                                "no hidden test cases"))
    return problems


def _facts(question, context):
    cases = question.hidden_test_cases if isinstance(
        question.hidden_test_cases, list) else []
    source = language_readiness.boilerplate_for(
        question, _CONTRACT_LANGUAGE) or ""
    blocker = deliverability.blocker(question)
    node, _problem = suite_admission._graded_method(source)
    parameters = ([a for a in node.args.args if a.arg not in ("self", "cls")]
                  if node is not None else [])

    from groups.services import wrapper_for

    suite_problems = hidden_tests.validate_suite(cases)
    verdicts = {lang.key: language_readiness.assess(question, lang.key)
                for lang in languages.REGISTRY}
    facts = _Facts(
        authored_problems=_authored_problems(question),
        servable=question.pk in context.servable_ids,
        undeliverable_cause=getattr(blocker, "cause", None) if blocker else None,
        python_readiness=verdicts[_CONTRACT_LANGUAGE],
        method=node,
        unannotated=[a.arg for a in parameters if a.annotation is None],
        returns_none=bool(node is not None and node.returns is not None
                          and ast.unparse(node.returns) == "None"),
        own_wrappers=[lang.key for lang in languages.REGISTRY
                      if wrapper_for(question, lang.key) is not None],
        suite_problems=[p for p in suite_problems if p.index is not None
                        and not p.message.startswith("duplicate")],
        gradable=hidden_tests.is_gradable(cases),
        duplicates=sum(1 for p in suite_problems
                       if p.message.startswith("duplicate")),
        below_floor=len(cases) < hidden_tests.MIN_HIDDEN_TESTS,
        refusals={lang: [] for lang in _REFLECTION},
        unserved={},
        answer_form_refusals=0,
        admitted_notes={},
        tf_respell=False,
        verdicts=verdicts,
    )
    from groups.coding_views import NOT_SERVABLE_STATUSES
    if (not facts.servable and question.status in NOT_SERVABLE_STATUSES
            and not facts.authored_problems and blocker is None):
        facts.withheld_status = question.status
    if facts.authored_problems:
        return facts

    for case in cases:
        if not isinstance(case, dict):
            continue
        for check in suite_admission.check_case(question, case):
            if check.language in facts.refusals and check.refused:
                facts.refusals[check.language].append((case, check))
            elif check.outcome == suite_admission.UNSERVED:
                facts.unserved.setdefault(check.language, check.detail)
            elif check.notes:
                facts.admitted_notes.setdefault(check.language, set()).update(
                    check.notes)

    python_refused = facts.refusals[_CONTRACT_LANGUAGE]
    if node is not None:
        # The refusal names its stage (QP-L1). A non-text answer is refused
        # at the input stage, before any answer form is read.
        answer_form = [(case, check) for case, check in python_refused
                       if check.stage == suite_admission.STAGE_OUTPUT]
        facts.answer_form_refusals = len(answer_form)
        declared = ast.unparse(node.returns) if node.returns is not None else ""
        facts.tf_respell = bool(
            python_refused and len(answer_form) == len(python_refused)
            and declared == "bool"
            and all(str(case.get("expected_output", "")).strip()
                    in ("True", "False") for case, _check in answer_form))
    return facts


def _python_admits_all(question, version):
    """Python admission of every case under a DIFFERENT contract version."""
    view = types.SimpleNamespace(
        pk=question.pk, execution_contract_version=version,
        boilerplate_code=question.boilerplate_code,
        hidden_wrapper_code=question.hidden_wrapper_code,
        hidden_test_cases=question.hidden_test_cases)
    for case in question.hidden_test_cases:
        if not isinstance(case, dict):
            return False
        check = next(c for c in suite_admission.check_case(view, case)
                     if c.language == _CONTRACT_LANGUAGE)
        # The INPUTS are what a contract change rebinds; an answer stored in
        # a form no contract prints is the next category's work, and must
        # not hide that the inputs would bind (QP-L1).
        if check.refused and check.stage != suite_admission.STAGE_OUTPUT:
            return False
    return True


# ── stage ─────────────────────────────────────────────────────────────────

def _stage_and_blockers(question, facts, context):
    """The highest stage reached, and the blockers that stop the next one."""
    blockers = list(facts.authored_problems)
    if blockers:
        return UNAUTHORED, blockers

    structural = []
    if facts.structurally_undeliverable():
        structural.append(Blocker(
            STRUCTURAL_UNDELIVERABLE, STRUCTURALLY_VALID,
            f"deliverability: {facts.undeliverable_cause}"))
    readiness = facts.python_readiness
    if readiness.cause == language_readiness.NO_SOLUTION_CLASS:
        structural.append(Blocker(NO_SOLUTION_CLASS, STRUCTURALLY_VALID,
                                  readiness.reason))
    elif not readiness.ready:
        structural.append(Blocker(PYTHON_NOT_READY, STRUCTURALLY_VALID,
                                  f"{readiness.cause}: {readiness.reason}"))
    elif facts.method is None:
        structural.append(Blocker(NO_GRADED_METHOD, STRUCTURALLY_VALID,
                                  "no Solution method for any harness to call"))
    if facts.unannotated:
        structural.append(Blocker(UNANNOTATED_PARAMETER, STRUCTURALLY_VALID,
                                  ", ".join(facts.unannotated)))
    if facts.returns_none:
        structural.append(Blocker(IN_PLACE_RETURN, STRUCTURALLY_VALID,
                                  "the graded method is declared -> None"))
    if structural:
        return AUTHORED, structural

    checkable = []
    if facts.suite_problems or not facts.gradable:
        checkable.append(Blocker(MALFORMED_SUITE, CHECKABLE,
                                 f"{len(facts.suite_problems)} malformed case(s)"))
    python_refused = facts.refusals[_CONTRACT_LANGUAGE]
    if facts.own_wrappers and python_refused:
        checkable.append(Blocker(OWN_WRAPPER, CHECKABLE,
                                 ", ".join(facts.own_wrappers)))
    if python_refused:
        input_refused = len(python_refused) - facts.answer_form_refusals
        if facts.answer_form_refusals:
            checkable.append(Blocker(
                PYTHON_ANSWER_FORM_REFUSED, CHECKABLE,
                f"{facts.answer_form_refusals} case(s)"))
        if input_refused:
            checkable.append(Blocker(
                PYTHON_INPUT_REFUSED, CHECKABLE,
                f"{input_refused} case(s); first: "
                f"{python_refused[0][1].detail[:160]}"))
    if checkable:
        return STRUCTURALLY_VALID, checkable

    stage = CHECKABLE
    advisory = []
    # Python trust is not blocked by another language, so this caps nothing;
    # it is reported because a learner choosing that language is mis-graded.
    for lang in facts.served_refusals():
        advisory.append(Blocker(
            LANGUAGE_BINDING_REFUSED, CHECKABLE,
            f"{lang}: {len(facts.refusals[lang])} case(s); first: "
            f"{facts.refusals[lang][0][1].detail[:120]}"))
    if facts.duplicates:
        advisory.append(Blocker(DUPLICATE_CASES, QUALITY_PASSED,
                                f"{facts.duplicates} duplicate input(s)"))
    if facts.below_floor:
        advisory.append(Blocker(
            BELOW_MIN_TESTS, QUALITY_PASSED,
            f"{len(question.hidden_test_cases)} case(s); the quality gate "
            f"requires {hidden_tests.MIN_HIDDEN_TESTS}"))

    approvals = context.approvals.get(question.pk, [])
    ladder = (
        (REFERENCE_PRESENT, NO_APPROVED_REFERENCE,
         bool(context.references.get(question.pk))),
        (ORACLE_EVIDENCE, NO_ORACLE_EVIDENCE,
         context.oracle_success.get(question.pk, 0) > 0),
        # Both facts first appear in the database in ONE QuestionApproval row:
        # a passing quality report that nobody has approved is a file, which a
        # read-only report cannot see. So the quality stage reads the verdict
        # the approval froze, and the approval stage reads that it exists.
        (QUALITY_PASSED, NO_PASSING_QUALITY_APPROVAL,
         any(a.quality_passed for a in approvals)),
        (HUMAN_APPROVED, NO_PASSING_QUALITY_APPROVAL, bool(approvals)),
        (ORACLE_VERIFIED, NOT_ORACLE_VERIFIED,
         question.trust_state == question.TRUST_ORACLE_VERIFIED),
        (PUBLISHED, NOT_PUBLISHED,
         question.status == question.STATUS_PUBLISHED),
        (ADAPTIVE_ELIGIBLE, NOT_ADAPTIVE_ELIGIBLE,
         question.is_adaptive_eligible),
    )
    for next_stage, code, holds in ladder:
        if not holds:
            return stage, advisory + [Blocker(code, next_stage)]
        stage = next_stage
    return stage, advisory


def _invariant_violations(question, stage):
    """Stored trust that the derived evidence does not support."""
    verified = question.trust_state == question.TRUST_ORACLE_VERIFIED
    if verified and STAGES.index(stage) < STAGES.index(HUMAN_APPROVED):
        return [Blocker(TRUST_INVARIANT_BROKEN, ORACLE_VERIFIED,
                        f"stored ORACLE_VERIFIED, derived stage {stage}")]
    if question.is_adaptive_eligible and stage != ADAPTIVE_ELIGIBLE:
        return [Blocker(TRUST_INVARIANT_BROKEN, ADAPTIVE_ELIGIBLE,
                        f"adaptive-eligible, derived stage {stage}")]
    return []


# ── category ──────────────────────────────────────────────────────────────

def _category(question, facts, stage, blockers):
    """
    Exactly one category, by deterministic precedence: the first rule that
    matches wins, and the rules are ordered so a stronger claim can never be
    reached past a weaker fact (quarantine before trust, trust only when every
    stage holds, Python refusals before references).
    """
    codes = {b.code for b in blockers}
    if content_quarantine.is_quarantined(question.pk):
        return "H", "QUARANTINED"
    if TRUST_INVARIANT_BROKEN in codes:
        return "C", "TRUST_INVARIANT_BROKEN"
    if stage == ADAPTIVE_ELIGIBLE and facts.servable:
        return "A", "TRUSTED_AND_SERVED"
    if facts.authored_problems:
        return "C", "NOT_AUTHORED"
    if facts.python_readiness.cause == language_readiness.NO_SOLUTION_CLASS:
        return "I", "NO_SOLUTION_CLASS"
    if STRUCTURAL_UNDELIVERABLE in codes:
        source = language_readiness.boilerplate_for(
            question, _CONTRACT_LANGUAGE) or ""
        verdict = migration_readiness.classify(
            question.pk, source, question.hidden_test_cases,
            version=question.execution_contract_version or "")
        bucket = getattr(verdict, "bucket", None)
        if bucket in _V2_REPAIRABLE:
            return "G", f"V2:{bucket}"
        return "H", f"STRUCTURAL_NO_CONTRACT:{facts.undeliverable_cause}:{bucket}"
    if IN_PLACE_RETURN in codes:
        return "H", "IN_PLACE"
    if OWN_WRAPPER in codes:
        return "H", "OWN_WRAPPER"
    if MALFORMED_SUITE in codes:
        return "C", "MALFORMED_SUITE"
    if PYTHON_NOT_READY in codes or NO_GRADED_METHOD in codes:
        return "E", "PYTHON_STARTER_NOT_READY"
    if UNANNOTATED_PARAMETER in codes:
        return "E", "UNANNOTATED_SIGNATURE"
    if PYTHON_INPUT_REFUSED in codes or PYTHON_ANSWER_FORM_REFUSED in codes:
        return _refusal_category(question, facts, codes)
    served_refusals = facts.served_refusals()
    if served_refusals:
        return "F", "LANGUAGE_BINDING:" + "+".join(served_refusals)
    if NO_APPROVED_REFERENCE in codes:
        return "D", "REFERENCE_REQUIRED"
    if NO_ORACLE_EVIDENCE in codes:
        return "D", "ORACLE_EVIDENCE_REQUIRED"
    if NO_PASSING_QUALITY_APPROVAL in codes:
        return "D", ("SUITE_EXPANSION_AND_QUALITY_REQUIRED"
                     if BELOW_MIN_TESTS in codes else "QUALITY_AND_APPROVAL_REQUIRED")
    if NOT_ORACLE_VERIFIED in codes:
        return "C", "AWAITING_PROMOTION"
    if NOT_PUBLISHED in codes:
        return "C", "AWAITING_PUBLICATION"
    return "C", "UNCLASSIFIED"


def _refusal_category(question, facts, codes):
    if PYTHON_INPUT_REFUSED not in codes:
        if facts.tf_respell:
            return "B", "ANSWER_FORM_TRUE_FALSE"
        return "C", "ANSWER_KEY_FORM"
    try:
        input_repair.plan(question)
        return "B", "INPUT_REPRESENTATION"
    except input_repair.RepairRefused:
        pass
    if _python_admits_all(question, "v3"):
        return "E", "CONTRACT_V3_ADMITS"
    if _python_admits_all(question, "v2"):
        return "E", "CONTRACT_V2_ADMITS"
    return "C", "INPUT_SEMANTICS"


# ── per-language readiness ────────────────────────────────────────────────

def _languages(question, facts, context):
    authored = not facts.authored_problems
    out = []
    for lang in languages.REGISTRY:
        verdict = facts.verdicts[lang.key]
        refused = None
        if authored and lang.key in facts.refusals:
            refused = len(facts.refusals[lang.key])
        state, blockers, notes, counts = _language_state(
            question, lang, facts, context)
        stored = language_readiness.boilerplate_for(question, lang.key)
        out.append(LanguageReadiness(
            language=lang.key, verdict=verdict.verdict, cause=verdict.cause,
            served=verdict.ready, self_contained=lang.self_contained,
            refused_cases=refused,
            adaptive_eligible=question.adaptive_eligible_for(lang.key),
            state=state, blockers=tuple(blockers),
            starter=("stored" if stored else
                     "platform_skeleton" if lang.self_contained else "missing"),
            input_refused=counts[0], output_refused=counts[1],
            notes=tuple(sorted(notes))))
    return tuple(out)


def _language_state(question, lang, facts, context):
    """
    (state, blockers, notes, (input_refused, output_refused)) for ONE
    language, by the first pipeline stage it fails.

    Every verdict is read from its owner — `language_readiness` for the
    starter, `suite_admission` for each case, `language_contract` for a
    self-contained suite's formats, and the context's per-language evidence
    for reference, Oracle and approval — so this adds order, not rules.
    """
    key = lang.key
    notes = set()
    counts = (0, 0)

    def stop(state, code, detail=""):
        blockers = [Blocker(code, state, (detail or "")[:200])]
        if (question.adaptive_eligible_for(key)
                and state != LANGUAGE_ADAPTIVE_ELIGIBLE):
            blockers.append(Blocker(TRUST_INVARIANT_BROKEN, state,
                                    f"adaptive-eligible in {key}, derived "
                                    f"state {state}"))
        return state, blockers, notes, counts

    if facts.authored_problems:
        return stop(NOT_AUTHORED, facts.authored_problems[0].code,
                    facts.authored_problems[0].detail)
    if content_quarantine.is_quarantined(question.pk):
        return stop(QUARANTINED_STATE, QUARANTINED, "content quarantine")
    version = question.execution_contract_version or "v1"
    if version == execution_contract.CONTRACT_V3 and key != _CONTRACT_LANGUAGE:
        return stop(NOT_SUPPORTED, "CONTRACT_PYTHON_ONLY",
                    f"{version} is defined for Python only; the grader "
                    f"refuses a {lang.label} submission")
    if facts.structurally_undeliverable():
        return stop(CONTRACT_INVALID, STRUCTURAL_UNDELIVERABLE,
                    f"the question is not servable "
                    f"({facts.undeliverable_cause})")
    if key in facts.own_wrappers:
        return stop(CONTRACT_INVALID, OWN_WRAPPER,
                    "graded by the question's own wrapper; no validator "
                    "models its input or output format")
    stored = language_readiness.boilerplate_for(question, key)
    if stored is None and not lang.self_contained:
        return stop(STARTER_MISSING, "NO_STARTER",
                    f"no {lang.label} starter is stored; the harness binds "
                    f"the method a starter declares")

    readiness = facts.verdicts[key]
    if stored is not None and not readiness.ready:
        return stop(CONTRACT_INVALID, (readiness.cause or "NOT_READY").upper(),
                    readiness.reason)
    if key == _CONTRACT_LANGUAGE:
        if facts.method is None:
            return stop(CONTRACT_INVALID, NO_GRADED_METHOD,
                        "no Solution method for any harness to call")
        if facts.unannotated:
            return stop(CONTRACT_INVALID, UNANNOTATED_PARAMETER,
                        ", ".join(facts.unannotated))
        if facts.returns_none:
            return stop(CONTRACT_INVALID, IN_PLACE_RETURN,
                        "the graded method is declared -> None")

    cases = question.hidden_test_cases
    if lang.self_contained:
        problem_in, problem_out = _self_contained_suite(question, lang, facts)
        if problem_in is not None:
            return stop(INPUT_BINDING_INVALID, problem_in.cause,
                        problem_in.detail)
        if problem_out is not None:
            return stop(OUTPUT_INVALID, problem_out.cause, problem_out.detail)
    else:
        refused = facts.refusals.get(key, [])
        contract_refusals = [c for _case, c in refused
                             if c.stage == suite_admission.STAGE_CONTRACT]
        inputs = [c for _case, c in refused
                  if c.stage == suite_admission.STAGE_INPUT]
        outputs = [c for _case, c in refused
                   if c.stage == suite_admission.STAGE_OUTPUT]
        counts = (len(inputs), len(outputs))
        if contract_refusals:
            return stop(CONTRACT_INVALID, "CASE_CONTRACT",
                        contract_refusals[0].detail)
        if key in facts.unserved:
            return stop(CONTRACT_INVALID, "UNSERVED", facts.unserved[key])
        if inputs:
            return stop(INPUT_BINDING_INVALID,
                        inputs[0].cause or "INPUT_REFUSED",
                        f"{len(inputs)} of {len(cases)} case(s); first: "
                        f"{inputs[0].detail}")
        if outputs:
            return stop(OUTPUT_INVALID, outputs[0].cause or "OUTPUT_REFUSED",
                        f"{len(outputs)} of {len(cases)} case(s); first: "
                        f"{outputs[0].detail}")
        notes.update(facts.admitted_notes.get(key, ()))

    if languages.judge0_id(key) is None:
        return stop(EXECUTION_INVALID, "NO_EXECUTOR",
                    f"no executor id is registered for {lang.label}")

    reference_id = context.reference_ids.get(question.pk, {}).get(key)
    if reference_id is None:
        return stop(REFERENCE_MISSING, NO_APPROVED_REFERENCE,
                    f"no APPROVED, active {lang.label} reference")
    coverage = _oracle_coverage(question, key, reference_id, context)
    if coverage:
        return stop(REFERENCE_INVALID, NO_ORACLE_EVIDENCE, coverage)

    approvals = [a for a in context.approvals.get(question.pk, [])
                 if a.language == key]
    if facts.duplicates:
        return stop(TEST_SUITE_INVALID, DUPLICATE_CASES,
                    f"{facts.duplicates} duplicate input(s)")
    if facts.below_floor:
        return stop(TEST_SUITE_INVALID, BELOW_MIN_TESTS,
                    f"{len(cases)} case(s); the quality gate requires "
                    f"{hidden_tests.MIN_HIDDEN_TESTS}")
    if not any(a.quality_passed for a in approvals):
        return stop(TEST_SUITE_INVALID, NO_PASSING_QUALITY_APPROVAL,
                    f"no approval of the {lang.label} reference froze a "
                    f"passing quality verdict")

    verified_in = languages.canonical(question.verified_language)
    if not (question.trust_state == question.TRUST_ORACLE_VERIFIED
            and verified_in == key):
        detail = (f"verified in {verified_in}, which says nothing about "
                  f"{lang.label}" if verified_in else
                  "approved but not promoted (question_promote)")
        return stop(TRUST_PENDING, NOT_ORACLE_VERIFIED, detail)
    if question.status != question.STATUS_PUBLISHED:
        return stop(TRUST_VERIFIED, NOT_PUBLISHED, f"status {question.status}")
    if not question.adaptive_eligible_for(key):
        return stop(TRUST_VERIFIED, NOT_ADAPTIVE_ELIGIBLE, "")
    return LANGUAGE_ADAPTIVE_ELIGIBLE, [], notes, counts


def _self_contained_suite(question, lang, facts):
    """
    (input_problem, output_problem) for C/C++ — a Verdict or None each.

    The program reads the raw stdin and prints the answer itself, so what can
    be checked is that the suite has ONE input format and ONE answer form.
    """
    from groups.services import ExecutionContractError, GradingService

    suite = question.hidden_test_cases
    if not all(isinstance(c, dict) and isinstance(c.get("stdin"), str)
               and isinstance(c.get("expected_output"), str) for c in suite):
        return (language_contract.Verdict(
            language_contract.INVALID, language_contract.NON_TEXT_CASE,
            "a case is not text stdin and text expected_output"), None)
    try:
        prepared = [GradingService.prepare_stdin(question, lang.key,
                                                 c["stdin"]) for c in suite]
    except ExecutionContractError as exc:
        return (language_contract.Verdict(
            language_contract.INVALID, "NOT_EXECUTABLE", str(exc)), None)
    decls, returns = (), language_contract.ANY
    if facts.method is not None:
        decls = tuple(language_contract.declared(
            ast.unparse(a.annotation) if a.annotation else "")
            for a in facts.method.args.args if a.arg not in ("self", "cls"))
        if facts.method.returns is not None:
            returns = language_contract.declared(
                ast.unparse(facts.method.returns))
    stdin = language_contract.suite_stdin_consistency(prepared, decls)
    if not stdin.valid:
        return stdin, None
    answers = language_contract.suite_answer_consistency(
        [normalize_output(c["expected_output"]) for c in suite], returns)
    return None, (None if answers.valid else answers)


def _oracle_coverage(question, language, reference_id, context):
    """
    "" when every current case has a SUCCESS execution of THIS language's
    active reference whose output equals the stored answer, else why not.
    """
    from groups import provenance

    runs = [r for r in context.oracle_runs.get(question.pk, [])
            if r.language == language and r.reference_id == reference_id]
    if not any(r.status == "SUCCESS" for r in runs):
        return (f"the {language} reference has no SUCCESS Oracle execution "
                f"(oracle_execute)")
    by_case = {}
    for run in runs:
        by_case.setdefault(run.case_digest, []).append(run)
    uncovered, conflicts = 0, 0
    for case in question.hidden_test_cases:
        if not isinstance(case, dict):
            uncovered += 1
            continue
        digest = provenance.case_identity(str(case.get("stdin", "")))
        successes = [r for r in by_case.get(digest, [])
                     if r.status == "SUCCESS"]
        if not successes:
            uncovered += 1
            continue
        expected = normalize_output(str(case.get("expected_output", "")))
        if any(normalize_output(r.output) != expected for r in successes):
            conflicts += 1
    if uncovered or conflicts:
        return (f"{uncovered} case(s) without a SUCCESS execution and "
                f"{conflicts} whose execution disagrees with the stored "
                f"answer, of {len(question.hidden_test_cases)}")
    return ""


# ── the entry point ───────────────────────────────────────────────────────

def assess(question, context):
    """
    The readiness report for one question. Reads only `question` and
    `context`; writes nothing and executes nothing.
    """
    facts = _facts(question, context)
    stage, blockers = _stage_and_blockers(question, facts, context)
    blockers = blockers + _invariant_violations(question, stage)
    if content_quarantine.is_quarantined(question.pk):
        entry = content_quarantine.entry_for(question.pk)
        blockers.append(Blocker(QUARANTINED, CHECKABLE,
                                getattr(entry, "finding", "")[:160]))
    letter, reason = _category(question, facts, stage, blockers)
    cases = question.hidden_test_cases
    approvals = context.approvals.get(question.pk, [])
    evidence = {
        "approved_references": list(context.references.get(question.pk, ())),
        "oracle_successes": context.oracle_success.get(question.pk, 0),
        "approvals": len(approvals),
        "passing_quality_approvals": sum(1 for a in approvals if a.quality_passed),
    }
    return ReadinessReport(
        question_id=question.pk,
        topic=getattr(getattr(question, "topic", None), "name", None),
        stage=stage,
        category=letter,
        reason=reason,
        allowed_operation=CATEGORIES[letter].allowed_operation,
        blockers=tuple(blockers),
        status=question.status,
        trust_state=question.trust_state,
        verified_language=question.verified_language,
        contract_version=question.execution_contract_version or "v1",
        servable=facts.servable,
        case_count=len(cases) if isinstance(cases, list) else 0,
        language_readiness=_languages(question, facts, context),
        is_adaptive_eligible=question.is_adaptive_eligible,
        evidence=evidence,
    )
