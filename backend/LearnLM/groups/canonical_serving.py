"""
Certified-language serving of canonical versions (QP-G91, S10). BUILT BUT
DISABLED: owner decision D6 (serve only certified languages) stays deferred,
so everything here sits behind `SPARKLM_CANONICAL_SERVING`, which is OFF
unless it is set to exactly `on`.

── Which questions this module governs ─────────────────────────────────────

A question is CANONICAL-CURRENT when its latest `VersionActivation` names a
version that is not a legacy snapshot (a PIPELINE version, i.e. a version
linking a ProblemSpec). That is the serving notion of "current"
(`trust_derivation.current_version_id`: the latest activation wins). A
question with a recorded but NOT activated canonical version is still a
legacy question: its legacy columns are what is current, and they are served
exactly as before. An activation of legacy content (version NULL) or of a
legacy snapshot is legacy too.

── Flag OFF (the default) ──────────────────────────────────────────────────

Legacy questions: byte-identical. With no canonical-current question at all
(every database today: no activation writer exists) `restrict` returns the
legacy queryset object unchanged, so the SQL is the SQL of before.

Canonical-current questions are WITHHELD on every path. Their legacy columns
are not served either: the activation says they are not the current content,
and grading against them would bind submissions to a non-current version. No
canonical binding (starter, harness, spec, cases) is ever served.

── Flag ON (tests only until D6) ───────────────────────────────────────────

A canonical-current question is served from its VERSION (statement, starter
per language, sample case, harness for Run/Submit), and only in the languages
the ONE shared eligibility predicate accepts:
`trust_derivation.canonical_language_eligibility` (Agent A). This module does
not re-derive trust; it adds only serving facts the predicate does not own
(the language has a generated starter + harness in the version, the kind is
gradable by `canonical_grading`, GR-124 status). A question with no eligible
language is withheld. Submissions graded here are practice-only
(`adaptive_eligible=False`): derived eligibility is the only authority for a
canonical version and its policy is not calibrated.

── Refusal reasons ─────────────────────────────────────────────────────────

Every refusal carries one machine-readable code (below). The codes and their
learner messages name no hidden case, expected output, reference or harness.
The predicate's own reasons stay server-side (`LanguageState.reasons`).
"""

import contextlib
import contextvars
import functools
import hashlib
import html
import logging
import os
import threading
from dataclasses import dataclass, field

from common import languages as language_registry

logger = logging.getLogger(__name__)

#: The flag. Read at call time (tests set it per test); only `on` enables.
ENV_FLAG = "SPARKLM_CANONICAL_SERVING"
ENABLED_VALUE = "on"

# ── refusal codes ──────────────────────────────────────────────────────────
#: Flag OFF: a canonical-current question is withheld.
WITHHELD_FLAG_OFF = "canonical_serving_disabled"
#: Flag ON, the question is BLOCKED/RETIRED (GR-124).
STATUS_NOT_SERVABLE = "status_not_servable"
#: The activated version's spec does not parse or validate.
SPEC_INVALID = "canonical_spec_invalid"
#: `canonical_grading` cannot grade this kind (GR-138: functions only).
KIND_NOT_GRADABLE = "canonical_kind_not_gradable"
#: No language passes the predicate.
NO_CERTIFIED_LANGUAGE = "no_certified_language"
#: Per language: the spec or the version has no binding for it.
LANGUAGE_UNSUPPORTED = "language_unsupported"
#: Per language: not certified, or not eligible, on the configured provider.
LANGUAGE_NOT_CERTIFIED = "language_not_certified"
#: Per language: a certification exists but no longer matches the version.
CERTIFICATION_STALE = "certification_stale"
#: The shared predicate is missing or raised: fail closed.
PREDICATE_UNAVAILABLE = "eligibility_predicate_unavailable"
#: Per language: the VERSION is not eligible (not current/activated, not
#: published, no promoted approval, an educational or technical block...).
QUESTION_NOT_ELIGIBLE = "question_not_eligible"
#: Flag ON: the question fails a deliverability quarantine every served
#: question must pass (placeholder statement, M17 structural escape).
NOT_DELIVERABLE = "question_not_deliverable"

#: Learner-facing text per code. Generic on purpose.
MESSAGES = {
    WITHHELD_FLAG_OFF: "This question is not available right now.",
    STATUS_NOT_SERVABLE: "This question is not available right now.",
    SPEC_INVALID: "This question is not available right now.",
    KIND_NOT_GRADABLE: "This question is not available right now.",
    NO_CERTIFIED_LANGUAGE: "This question is not available in any language "
                           "yet.",
    LANGUAGE_UNSUPPORTED: "This question is not offered in this language.",
    LANGUAGE_NOT_CERTIFIED: "This language has not been certified for this "
                            "question yet.",
    CERTIFICATION_STALE: "This language's certification for this question "
                         "is out of date.",
    PREDICATE_UNAVAILABLE: "This language cannot be offered right now.",
    QUESTION_NOT_ELIGIBLE: "This question is not available in this language "
                           "right now.",
    NOT_DELIVERABLE: "This question is not available right now.",
}

RUN_MODE_CANONICAL = "canonical_harness"
RUN_MODE_SCRATCHPAD = "scratchpad"


def enabled():
    """True only when the flag is set to exactly `on` (case-insensitive)."""
    return os.getenv("SPARKLM_CANONICAL_SERVING", "").strip().lower() \
        == ENABLED_VALUE


def message(code):
    return MESSAGES.get(code, "This question is not available right now.")


# ═════════════════════════════════════════════════════════════
# Which questions are canonical-current
# ═════════════════════════════════════════════════════════════

def canonical_current_versions(using="default"):
    """{question_id: version_id} for every canonical-current question."""
    from groups.models import QuestionVersion, VersionActivation

    latest = (VersionActivation.objects.using(using)
              .order_by("question_id", "-created_at", "-pk")
              .distinct("question_id")
              .values_list("question_id", "version_id", "version__origin"))
    return {question_id: version_id
            for question_id, version_id, origin in latest
            if version_id is not None
            and origin != QuestionVersion.ORIGIN_LEGACY_SNAPSHOT}


def current_version_for(question_id, using="default"):
    """The canonical-current QuestionVersion of `question_id`, or None."""
    from groups.models import QuestionVersion, VersionActivation

    activation = (VersionActivation.objects.using(using)
                  .filter(question_id=question_id)
                  .select_related("version")
                  .order_by("-created_at", "-pk").first())
    if activation is None or activation.version is None:
        return None
    if activation.version.origin == QuestionVersion.ORIGIN_LEGACY_SNAPSHOT:
        return None
    return activation.version


# ═════════════════════════════════════════════════════════════
# The shared predicate (Agent A), through a thin adapter
# ═════════════════════════════════════════════════════════════

def _predicate():
    """
    `trust_derivation.canonical_language_eligibility(version, language, *,
    runtime_identity=None, using="default") -> (eligible, reasons)`, or None
    while it does not exist. ADAPTER (QP-G91): the contract is Agent A's;
    nothing here re-implements it.
    """
    from groups import trust_derivation

    return getattr(trust_derivation, "canonical_language_eligibility", None)


def serving_code(reasons):
    """
    The serving refusal code for a NOT-eligible decision, from the
    predicate's structured reason CODES (QP-G94) — never from their wording.
    Most specific first: an unsupported language, a stale certification,
    any other certification gap, then a version-level gap. A reason with no
    known code (a plain string) gives the generic LANGUAGE_NOT_CERTIFIED:
    the label is only a label, and the decision is already "not eligible".
    """
    from groups import trust_derivation as td

    codes = set(td.reason_codes(reasons))
    if td.UNSUPPORTED_LANGUAGE in codes:
        return LANGUAGE_UNSUPPORTED
    if td.STALE_CERTIFICATION in codes:
        return CERTIFICATION_STALE
    if codes & td.CERTIFICATION_CODES:
        return LANGUAGE_NOT_CERTIFIED
    if codes and codes <= td.VERSION_CODES:
        return QUESTION_NOT_ELIGIBLE
    return LANGUAGE_NOT_CERTIFIED


def _evaluate(version, language, using):
    """(eligible, reasons, code) straight from the shared predicate."""
    predicate = _predicate()
    if predicate is None:
        return False, ["trust_derivation.canonical_language_eligibility is "
                       "not available"], PREDICATE_UNAVAILABLE
    try:
        eligible, reasons = predicate(version, language, using=using)
    except Exception as exc:                                 # noqa: BLE001
        # The type only: a message may carry a DSN or a query.
        logger.warning("canonical eligibility predicate raised %s for "
                       "version %s %s", type(exc).__name__, version.pk,
                       language)
        return False, [f"the predicate raised {type(exc).__name__}"], \
            PREDICATE_UNAVAILABLE
    reasons = list(reasons or [])
    if eligible is True and not reasons:
        return True, reasons, None
    if eligible is True:
        # "Eligible" with reasons is ambiguous: fail closed.
        return False, reasons, LANGUAGE_NOT_CERTIFIED
    return False, reasons, serving_code(reasons)


def language_eligibility(version, language, using="default"):
    """(eligible, reasons, code) from the shared predicate, through the
    GR-149 cache (`eligibility_cache`). Fails CLOSED."""
    return eligibility_cache.decide(version, language, using)


# ═════════════════════════════════════════════════════════════
# GR-149: caching eligibility decisions (must exist before D6)
# ═════════════════════════════════════════════════════════════
#
# Two layers, both keyed so that a decision is never reused across a change
# of anything it depends on:
#
#   1. a PER-REQUEST memo (`request_scope`): one decision per (alias,
#      version id, version digest, language) for the life of one request or
#      agent tool call, so the predicate runs once per language however many
#      times `_servable_questions()` is evaluated. Always on inside a scope.
#   2. an optional PROCESS cache with a short TTL, OFF unless
#      `SPARKLM_ELIGIBILITY_CACHE_TTL` is a positive number of seconds
#      (capped at MAX_TTL_SECONDS). Its key is
#      `trust_derivation.eligibility_fingerprint`: every input of the
#      decision (version id + digest, activation, approvals + promotion
#      stamps, educational and technical reviews, quality runs, Oracle
#      executions, references, certification headers and probes, the
#      configured runtime's latest observation, question status/trust, and
#      the trust-policy identity). Any change -> a different key -> a miss.
#
# Fail closed: if the fingerprint cannot be computed the cache is BYPASSED
# (a fresh decision is made). A decision is stored only when the
# fingerprint read AFTER the decision equals the one read before it (state
# that moved mid-decision is never cached). A predicate failure is never
# cached. An entry expires at the earlier of its TTL and the moment the
# runtime observation leaves the monitor window.

#: Process-cache TTL, seconds. Unset, empty, non-numeric or <= 0 -> OFF.
CACHE_TTL_ENV = "SPARKLM_ELIGIBILITY_CACHE_TTL"
MAX_TTL_SECONDS = 60
MAX_ENTRIES = 4096

_REQUEST_MEMO = contextvars.ContextVar("canonical_eligibility_memo",
                                       default=None)


@contextlib.contextmanager
def request_scope():
    """One per-request memo of eligibility decisions (nested scopes share
    the outermost one)."""
    if _REQUEST_MEMO.get() is not None:
        yield
        return
    token = _REQUEST_MEMO.set({})
    try:
        yield
    finally:
        _REQUEST_MEMO.reset(token)


def per_request(function):
    """Run `function` inside `request_scope()`."""
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        with request_scope():
            return function(*args, **kwargs)
    return wrapper


def cache_ttl_seconds():
    # The literal name: common/test_feature_flags.py scans for it.
    raw = os.getenv("SPARKLM_ELIGIBILITY_CACHE_TTL", "").strip()
    try:
        value = float(raw)
    except ValueError:
        return 0.0
    if value != value or value <= 0:                       # NaN or off
        return 0.0
    return min(value, float(MAX_TTL_SECONDS))


class EligibilityCache:
    """See the section comment. Thread-safe; one per process."""

    def __init__(self):
        self._lock = threading.Lock()
        self._entries = {}
        self.stats = {"hits": 0, "misses": 0, "stored": 0, "bypassed": 0,
                      "unstable": 0}

    def clear(self):
        with self._lock:
            self._entries.clear()
            for key in self.stats:
                self.stats[key] = 0

    def __len__(self):
        with self._lock:
            return len(self._entries)

    # ── the two layers ──────────────────────────────────────────

    def decide(self, version, language, using="default"):
        memo = _REQUEST_MEMO.get()
        memo_key = (using, version.pk, getattr(version, "digest", None),
                    language)
        if memo is not None and memo_key in memo:
            return self._copy(memo[memo_key])
        result = self._decide(version, language, using)
        if memo is not None:
            memo[memo_key] = self._freeze(result)
        return self._copy(result)

    def _decide(self, version, language, using):
        ttl = cache_ttl_seconds()
        if ttl <= 0:
            return _evaluate(version, language, using)
        from django.utils import timezone

        from groups import trust_derivation as td

        try:
            key, observed_until = td.eligibility_fingerprint(
                version, language, using)
        except Exception as exc:                             # noqa: BLE001
            self._count("bypassed")
            logger.warning("eligibility fingerprint unavailable (%s); "
                           "cache bypassed", type(exc).__name__)
            return _evaluate(version, language, using)
        now = timezone.now()
        hit = self._get(key, now)
        if hit is not None:
            self._count("hits")
            return hit
        self._count("misses")
        result = _evaluate(version, language, using)
        if result[2] == PREDICATE_UNAVAILABLE:
            return result
        try:
            after, _ = td.eligibility_fingerprint(version, language, using)
        except Exception:                                    # noqa: BLE001
            self._count("bypassed")
            return result
        if after != key:
            # Something the decision depends on changed while it was being
            # made: the decision may mix two states. Not cached.
            self._count("unstable")
            return result
        import datetime

        expires = now + datetime.timedelta(seconds=ttl)
        if observed_until is not None:
            expires = min(expires, observed_until)
        if expires > now:
            self._put(key, result, expires)
        return result

    # ── storage ─────────────────────────────────────────────────

    @staticmethod
    def _freeze(result):
        eligible, reasons, code = result
        return (eligible, tuple(reasons), code)

    @staticmethod
    def _copy(result):
        eligible, reasons, code = result
        return eligible, list(reasons), code

    def _count(self, name):
        with self._lock:
            self.stats[name] += 1

    def _get(self, key, now):
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires, result = entry
            if expires <= now:
                del self._entries[key]
                return None
            return self._copy(result)

    def _put(self, key, result, expires):
        with self._lock:
            if len(self._entries) >= MAX_ENTRIES:
                # Drop the entries closest to expiry (oldest first).
                for stale in sorted(self._entries,
                                    key=lambda k: self._entries[k][0])[
                                        :max(1, MAX_ENTRIES // 8)]:
                    del self._entries[stale]
            self._entries[key] = (expires, self._freeze(result))
            self.stats["stored"] += 1


eligibility_cache = EligibilityCache()


# ═════════════════════════════════════════════════════════════
# The serving view of one canonical-current question
# ═════════════════════════════════════════════════════════════

@dataclass
class LanguageState:
    language: str
    eligible: bool
    code: str = None
    #: Server-side detail (predicate reasons). Never returned to a learner.
    reasons: list = field(default_factory=list)


@dataclass
class Serving:
    question: object
    version: object
    spec: object = None
    #: Question-level refusal code; None when at least one language serves.
    code: str = None
    languages: dict = field(default_factory=dict)
    _artifacts: dict = field(default_factory=dict)

    # ── decisions ────────────────────────────────────────────────

    @property
    def servable(self):
        return self.code is None

    @property
    def eligible_languages(self):
        return [key for key, state in self.languages.items() if state.eligible]

    def refusal(self, language):
        """None when `language` (any spelling) may be served, else a code."""
        if self.code is not None:
            return self.code
        key = language_registry.canonical(language)
        state = self.languages.get(key)
        if state is None:
            return LANGUAGE_UNSUPPORTED
        return None if state.eligible else state.code

    # ── content, from the VERSION ────────────────────────────────

    def artifact(self, role, language):
        from groups import question_versions

        cache_key = (role, language)
        if cache_key not in self._artifacts:
            self._artifacts[cache_key] = question_versions.version_artifact(
                self.version, role, language)
        return self._artifacts[cache_key]

    def statement_html(self):
        statement = self.spec.statement or {}
        parts = [statement.get("narrative") or "",
                 statement.get("io_description") or ""]
        return "".join(f"<p>{html.escape(part.strip())}</p>"
                       for part in parts if part.strip())

    def starters(self):
        """{language: starter} for the ELIGIBLE languages only."""
        return {key: self.artifact("starter", key)
                for key in self.eligible_languages}

    def sample_case(self):
        """
        The stdin of the first PUBLIC example, encoded as the harness reads
        it; None when the spec declares none. A hidden case is never used.
        """
        from groups import canonical_grading
        from groups.canonical import spec as canonical_spec

        by_id = {case.id: case for case in self.spec.cases}
        examples = [by_id[case_id]
                    for case_id in (self.spec.statement or {}).get(
                        "examples", []) if case_id in by_id]
        examples += [case for case in self.spec.cases
                     if case.visibility == canonical_spec.VISIBILITY_SAMPLE]
        public = [case for case in examples
                  if case.visibility == canonical_spec.VISIBILITY_SAMPLE]
        if not public:
            return None
        return {"stdin": canonical_grading.stdin_for(self.spec, public[0])}

    def languages_payload(self):
        """The `languages` block NextProblemView already returns."""
        return {
            "ready": self.eligible_languages,
            "blocked": {key: message(state.code)
                        for key, state in self.languages.items()
                        if not state.eligible},
        }

    # ── execution, through the ONE canonical seam ────────────────

    def executable(self, language, raw_code):
        from groups import canonical_grading

        key = language_registry.canonical(language)
        return canonical_grading.build(self.artifact("harness", key), key,
                                       raw_code)

    def stored_code(self, language, raw_code):
        from groups import canonical_grading

        key = language_registry.canonical(language)
        if key == "java":
            return canonical_grading._JAVA_IMPORT.sub("", raw_code or "")
        return raw_code

    def grade(self, language, raw_code, runner):
        """
        A `services.GradeResult` for `raw_code` against the version's spec,
        through `canonical_grading` (the seam certification uses). A provider
        failure on any case raises `GradingUnavailable` (nothing graded); an
        unrefused language is the caller's job (`refusal`).
        """
        from groups import (canonical_grading, execution_identity,
                            execution_status, grading_deadline)
        from groups.services import GradeResult, GradingUnavailable

        key = language_registry.canonical(language)
        source = self.executable(key, raw_code)
        cases = list(self.spec.cases)
        results, records, passed = [], [], 0
        with grading_deadline.shared() as deadline:
            for index, case in enumerate(cases, 1):
                if deadline.expired():
                    raise GradingUnavailable(
                        f"grading deadline reached before canonical case "
                        f"{index} of {len(cases)}",
                        outcome=execution_status.PROVIDER_UNAVAILABLE,
                        category=execution_status.CATEGORY_GRADING_DEADLINE,
                        case_index=index)
                verdict = runner(source, key,
                                 canonical_grading.stdin_for(self.spec, case))
                run = execution_status.classify_judge0(verdict)
                if not run.attributable:
                    raise GradingUnavailable.from_run(run, case_index=index)
                outcome = canonical_grading.judge(self.spec, case,
                                                  verdict).outcome
                if outcome == execution_status.ACCEPTED:
                    passed += 1
                # No expected value, input or output is kept: grading data
                # never leaves the server, and these results are not
                # serialised anywhere a learner reads.
                results.append({"test_case": index,
                                "passed": outcome == execution_status.ACCEPTED,
                                "outcome": outcome,
                                "status": verdict.get("status"),
                                "status_id": verdict.get("status_id"),
                                "time": verdict.get("time"),
                                "memory": verdict.get("memory")})
                records.append(execution_identity.case_record(
                    index, outcome, verdict))
        return GradeResult(
            stored_code=self.stored_code(key, raw_code),
            final_status=execution_status.final_status(
                r["outcome"] for r in results),
            passed=passed, total=len(cases), results=results,
            case_records=records)

    def provenance(self, language):
        """`CodeSubmission` fields that name what graded it."""
        from groups.canonical import bindings

        key = language_registry.canonical(language)
        harness = self.artifact("harness", key) or ""
        return {
            "question_version": self.version,
            "question_content_digest": None,
            "harness_digest": hashlib.sha256(
                harness.encode("utf-8")).hexdigest(),
            "harness_generator_digest": bindings.generator_digest(key),
        }


def _gradable(spec):
    from groups.canonical import kinds as k

    return hasattr(spec.kind, "graded_type") and not isinstance(
        spec.kind, (k.OperationsKind, k.IoStreamKind))


def _undeliverable(question_ids, using):
    """
    The ids among `question_ids` that fail a deliverability quarantine every
    served question must pass (review E-12): a placeholder statement, or a
    declared structure its contract cannot build
    (`deliverability.undeliverable_ids`, M17). GR-124 is checked by status.
    The legacy "has hidden test cases" quarantine is NOT applied: a
    canonical question is graded from its version's spec, not its legacy
    suite.
    """
    from groups import deliverability
    from groups.models import Question

    rows = Question.objects.using(using).filter(pk__in=list(question_ids))
    bad = set(rows.filter(content__icontains=Question.PLACEHOLDER_MARKER)
              .values_list("pk", flat=True))
    bad |= set(deliverability.undeliverable_ids(rows))
    return bad


def serving_for(question, using="default", *, version=None,
                undeliverable=None):
    """
    None for a question this module does not govern (legacy); otherwise the
    `Serving` of its canonical-current version. With the flag OFF it is
    always withheld and nothing is evaluated. `undeliverable`: the ids
    already known to fail deliverability (a batch caller computes it once).
    """
    from groups import question_versions
    from groups.canonical import bindings
    from groups.coding_views import NOT_SERVABLE_STATUSES

    if version is None:
        version = current_version_for(question.pk, using)
    if version is None:
        return None
    serving = Serving(question=question, version=version)
    if not enabled():
        serving.code = WITHHELD_FLAG_OFF
        return serving
    if question.status in NOT_SERVABLE_STATUSES:
        serving.code = STATUS_NOT_SERVABLE
        return serving
    if undeliverable is None:
        undeliverable = _undeliverable([question.pk], using)
    if question.pk in undeliverable:
        serving.code = NOT_DELIVERABLE
        return serving
    spec, _problem = question_versions.spec_for(version, using)
    if spec is None:
        serving.code = SPEC_INVALID
        return serving
    serving.spec = spec
    if not _gradable(spec):
        serving.code = KIND_NOT_GRADABLE
        return serving
    support = spec.language_support()
    for key in bindings.CERTIFIABLE_LANGUAGES:
        supported, reasons = support.get(key, (False, ["not in the spec"]))
        if not supported or not serving.artifact("starter", key) \
                or not serving.artifact("harness", key):
            serving.languages[key] = LanguageState(
                key, False, LANGUAGE_UNSUPPORTED,
                list(reasons) or ["the version has no binding for it"])
            continue
        eligible, why, code = language_eligibility(version, key, using)
        serving.languages[key] = LanguageState(key, eligible, code, why)
    if not serving.eligible_languages:
        serving.code = NO_CERTIFIED_LANGUAGE
    return serving


def withheld_code(question_id, using="default"):
    """The refusal code of a canonical-current question, else None."""
    from groups.models import Question

    question = Question.objects.using(using).filter(pk=question_id).first()
    if question is None:
        return None
    serving = serving_for(question, using)
    return None if serving is None else serving.code


# ═════════════════════════════════════════════════════════════
# The serving predicate, applied to `_servable_questions()`
# ═════════════════════════════════════════════════════════════

def restrict(legacy_queryset, using="default"):
    """
    `coding_views._servable_questions()`'s final step.

    No canonical-current question: `legacy_queryset` itself, unchanged.
    Otherwise every canonical-current question leaves the legacy set (its
    legacy columns are not current), and with the flag ON the ones with at
    least one eligible language come back, served from their version.
    """
    from groups.models import Question

    current = canonical_current_versions(using)
    if not current:
        return legacy_queryset
    queryset = legacy_queryset.exclude(pk__in=sorted(current))
    if not enabled():
        return queryset
    versions = {row.pk: row for row in _versions(current.values(), using)}
    # E-12: a re-added canonical question passes the same deliverability
    # quarantines as every legacy one (and GR-124, in `serving_for`).
    undeliverable = _undeliverable(current, using)
    servable = []
    for question in Question.objects.using(using).filter(pk__in=sorted(current)):
        serving = serving_for(question, using,
                              version=versions.get(current[question.pk]),
                              undeliverable=undeliverable)
        if serving is not None and serving.servable:
            servable.append(question.pk)
    if not servable:
        return queryset
    return queryset | Question.objects.using(using).filter(pk__in=servable)


def _versions(version_ids, using):
    from groups.models import QuestionVersion

    return QuestionVersion.objects.using(using).filter(pk__in=list(version_ids))


def onboarding_excluded_ids(using="default"):
    """
    Canonical-current questions onboarding must not mark. Its synthetic row
    claims `python`, so with the flag ON a question is markable only when
    Python is an eligible language. [] when none exists (legacy unchanged).
    """
    from groups.models import Question

    current = canonical_current_versions(using)
    if not current:
        return []
    if not enabled():
        return sorted(current)
    excluded = []
    for question in Question.objects.using(using).filter(pk__in=sorted(current)):
        serving = serving_for(question, using)
        if serving is None or serving.refusal("python") is not None:
            excluded.append(question.pk)
    return sorted(excluded)
