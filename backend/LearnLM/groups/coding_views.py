import base64
import dataclasses
import logging
import re
import time

import requests
from datetime import timedelta

from django.core.cache import cache
from django.db.models import (
    Case, Count, Exists, F, Func, IntegerField, Max, OuterRef, Subquery, Value,
    When,
)
from django.db.models.functions import Coalesce, Floor
from django.utils import timezone

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from common import execution_config, languages
from common.throttling import ClientIPScopedRateThrottle
from groups import (
    canonical_serving, deliverability, execution_contract, execution_failures,
    execution_status, grading_deadline, judge0_diagnostics,
    language_readiness, submission_idempotency,
)

# Import Models
from .models import (
    CodingPortal, Topic, Question, UserCodingProfile, CodeSubmission, UserBadge, Badge,
    UserTopicMastery, AgenticCoachLog, RecommendationLog, ExecutionFailure,
)
from .serializers import CodeSubmitSerializer, CodingPortalSerializer
from .models import CodingPortal

# Import AI Engines & Services
from .hybrid_router import (
    ROUTING_POLICY_VERSION,
    HierarchicalEngine,
    compute_routing_telemetry, get_mastered_topic_names,
    log_routing_decision,
)
from .services import (
    ExecutionContractError, GradingService, GradingUnavailable,
    ProgressionService,
)
# GR-160: read through the module so the ONE predicate is what every learner
# path consults (and what a test can replace).
from groups import services as grading_services
# `generate_test_cases` is deliberately NOT imported here (M2 P2.5). Grading
# data must never be produced inside a learner request; see the note in
# AdaptiveProblemView where the fallback used to live.
from .engines.tensor_builder import TensorBuilder


logger = logging.getLogger(__name__)


# Derived from common.languages (M4 Phase B) rather than hand-maintained.
# This map and the serializer's allowed set drifted twice: 'js' was here
# without 'javascript' (breaking every JS submission), and 'c' was in here
# but missing from the serializer (breaking every C submission). One
# registry, so they cannot disagree again. Name kept for existing call
# sites and tests.
LANGUAGE_IDS = languages.LANGUAGE_IDS

# Host, base URL and key come from `common.execution_config`, the ONE source
# (D-core Phase 0). These module names are kept because the test isolation
# plugin and its pin read them; they are a snapshot taken at import, exactly
# as before, and `_run_on_judge0` builds its headers from the same config.
_JUDGE0_CONFIG = execution_config.judge0_config()
JUDGE0_HOST = _JUDGE0_CONFIG.host
JUDGE0_BASE = _JUDGE0_CONFIG.base_url
JUDGE0_KEY  = _JUDGE0_CONFIG.api_key

# Learner-facing verdict text (M2 P2.5). Deliberately says nothing about WHICH
# hidden case failed or what it expected — naming the case is itself a leak,
# because repeated submissions would let a learner bisect the suite.
#: Learner-facing bodies when the provider cannot execute (GR-75). Generic on
#: purpose: provider diagnostics stay in the operator log, sanitized. The keys
#: `error`/`details` match the previous Submit 503 shape so clients need no
#: change; Run's client reads `error`.
GRADING_UNAVAILABLE_MESSAGE = {
    "error": "Code Execution Service Unavailable",
    "details": ("Your code could not be graded right now, and nothing was "
                "recorded. Please try again in a moment."),
}
EXECUTION_UNAVAILABLE_MESSAGE = {
    "error": ("The code execution service is temporarily unavailable. "
              "Please try again in a moment."),
}

SUBMIT_VERDICT_MESSAGES = {
    "accepted":      "Accepted: your solution passed every hidden test.",
    "wrong_answer":  "Wrong Answer: your solution failed one or more hidden tests.",
    "time_limit":    "Time Limit Exceeded: your solution was too slow on one or more hidden tests.",
    "compile_error": "Compilation Error: your code did not compile.",
    "runtime_error": "Runtime Error: your code crashed on one or more hidden tests.",
    "memory_limit":  "Memory Limit Exceeded: your solution used too much memory on one or more hidden tests.",
}


def _provider_failure_response(exc):
    """
    The Submit 503 for a provider failure (D-core Phase 0 + GR-75, reconciled
    in QP-G89). The generic text, plus two coarse fields a client can act on:
    the outcome class and whether retrying can help. Never the provider's
    text (D-core returned `exc.details`, which can name hosts, paths and
    tokens — GR-75), and never which hidden case was running.
    """
    return Response({**GRADING_UNAVAILABLE_MESSAGE,
                     "outcome": exc.outcome,
                     "retryable": bool(exc.retryable)}, status=503)


#: Statuses that are never served, recommended, run or graded (GR-124).
#: The ONE definition: every serving and grading path derives from
#: `_servable_questions()`, and the agent, serializer and onboarding paths
#: that check a question themselves use this set.
NOT_SERVABLE_STATUSES = (Question.STATUS_RETIRED, Question.STATUS_BLOCKED)


def _servable_questions():
    """
    Base queryset of questions eligible to be served by the recommender.

    Three quarantines, same idea: content that cannot deliver the full solve
    loop never reaches a user. Placeholder rows lack real descriptions;
    beyond those, ~1,100 CSV-imported rows carry a genuine description but
    ZERO judge test cases (they look seeded, so reseed skips them) — serving
    one yields an empty sample case and a guaranteed submit failure. Both
    stay invisible until the content pipeline arms them.

    The third (Phase 1 M17): a signature declaring a structure its contract
    does not build — a v1 `TreeNode` receives the raw string `"[1,2,3]"` — so
    a correct solution is graded wrong. `deliverability` owns that rule; see
    its docstring for why it is NOT a status or trust filter. DRAFT content
    that can be graded stays servable as practice, as before.
    """
    deliverable = Question.objects.exclude(
        content__icontains=Question.PLACEHOLDER_MARKER
    ).exclude(hidden_test_cases=[]).exclude(hidden_test_cases__isnull=True)
    # RETIRED (D-core Phase 0) is the replacement for deletion, so it must
    # disappear from every serving path exactly as a deleted row would have.
    # Every path derives from this one predicate.
    # BLOCKED (GR-124, QP-G90, owner-approved 2026-12-10): a question someone
    # blocked is not served, recommended, run or graded either. Its only
    # transition is to RETIRED (Question.STATUS_TRANSITIONS).
    deliverable = deliverable.exclude(status__in=NOT_SERVABLE_STATUSES)
    legacy = deliverable.exclude(
        pk__in=deliverability.undeliverable_ids(deliverable))
    # S10 (QP-G91): canonical-current questions (an activated canonical
    # version) are withheld unless SPARKLM_CANONICAL_SERVING is on AND at
    # least one language passes the shared eligibility predicate. With no
    # canonical-current question this returns `legacy` itself, unchanged.
    return canonical_serving.restrict(legacy)


def _as_int(value):
    """`value` as an int, or None — for logging an id the client sent."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _servable_question(problem_id):
    """
    The question behind `problem_id` IF it is servable, else None (M2 P2.7h-13).

    The recommendation path has always filtered on `_servable_questions()`,
    but the direct-id endpoints re-fetched with a bare
    `Question.objects.get(id=...)` — so knowing an integer was enough to reach
    a question the selector deliberately excludes. Run built and executed its
    wrapper; Submit graded against its hidden tests and wrote a
    `CodeSubmission`. The quarantine was real for the recommendation path and
    decorative everywhere else.

    Derived from `_servable_questions()` rather than restating its exclusions,
    so the predicate has ONE definition. Restating it is how the two paths
    disagreed in the first place, and a future change to the serving rule
    (P2.7h-12 left `status == PUBLISHED` open) must not need finding again.
    """
    try:
        return _servable_questions().filter(pk=problem_id).first()
    except (ValueError, TypeError):
        # A malformed id is "not a servable question", not a 500. `None` needs
        # no special case: Django renders it as `pk IS NULL`, which matches
        # nothing. An explicit blank-id guard here as well would be a second
        # mechanism for the same outcome — and a mutation sweep proved it
        # unkillable, which is how a redundant check hides a missing one.
        return None


#: How long a failed question stays demoted (M2 P2.8a).
#:
#: PROVISIONAL AND NOT DERIVED FROM DATA. There is no telemetry on session
#: length, attempts per problem, or how often a learner returns, so 24 hours is
#: a judgement call, not a measurement. It is a module constant rather than a
#: setting on purpose: a knob invites tuning by feel, and nobody currently has
#: the evidence to tune it. Revisit when P2.7e and real usage telemetry exist.
FAILED_QUESTION_COOLDOWN = timedelta(hours=24)

#: Width of one difficulty tier, for trust-aware exposure (M2 P2.31).
#:
#: NOT a new tuning knob. It is the spacing of the bank's own difficulty
#: ladder — `reseed_generation.DIFFICULTY_BANDS` is
#: {1000: easy, 1300: medium, 1600: hard}, and 983/409/395 of the servable
#: questions sit exactly on those three rungs. Two questions within 300 Elo of
#: each other are on the same or adjacent rung and are, for exposure purposes,
#: comparably hard.
#:
#: Why a band at all, rather than preferring trust on an exact-difficulty tie:
#: it would have accomplished almost nothing. Five of the six verified
#: questions sit at 1000 and 17 of 20 learners sit at the 1200 default, so
#: their |difficulty - elo| is 200 while 983 unverified questions at 1300
#: score 100. Trust would have lost key 1 every time and never been consulted.
EXPOSURE_ELO_BAND = 300.0


def _difficulty_band(elo_diff_expression):
    """
    `elo_diff` bucketed into tiers of `EXPOSURE_ELO_BAND`.

    Integer division, so the result is monotonic non-decreasing in elo_diff.
    That monotonicity is the whole safety argument for the ordering below:
    `test_untrusted_ordering_is_unchanged_by_the_new_policy` pins it, and
    `test_the_exact_difficulty_key_still_separates_questions_in_one_band`
    catches the mutant where the band is left to stand alone.
    """
    return Floor(elo_diff_expression / Value(EXPOSURE_ELO_BAND))


def _candidate_questions(user, topic_name=None, now=None):
    """
    Servable questions for `user`, ordered by the P2.8a policy (M2 P2.8a).

    ONE set-based query. The previous implementation pulled every accepted
    `question_id` into Python and passed it back as `NOT IN (...)`, an IN-list
    that grew without bound for the learner it was meant to serve, and then
    ordered by `ABS(base_difficulty - elo)` alone — with `base_difficulty`
    taking one of three values across the whole bank, that left ties hundreds
    of rows deep, resolved by whatever order PostgreSQL happened to return.
    Same learner, same state, arbitrary and irreproducible answer.

    The exposure terms come from `CodeSubmission` only, served by the existing
    `subm_user_q_ts_idx (user, question, -submitted_at)`. `RecommendationLog`
    is deliberately not consulted: an impression is not an interaction, and a
    learner who was shown a problem and navigated away must still be able to
    receive it.

    ── Ordering ────────────────────────────────────────────────────────────

        1. |base_difficulty - target_elo|   existing intent, preserved
        2. failed within the cooldown       not-in-cooldown first
        3. attempt count                    least-seen first
        4. last attempt                     ascending, NULLs (never tried) first
        5. question id                      terminal, makes the order TOTAL

    Key 5 is not cosmetic. Without a unique final key the ordering is only
    partial, and every guarantee above it is void.

    ── Demote, never exclude ───────────────────────────────────────────────

    Cooldown is an ORDERING TERM. A filter could empty the candidate set and
    force the fallback — the very path that used to cross topics silently — so
    the invariant "cooldown never empties the set" is satisfied structurally
    rather than by a guard somebody has to remember. In the worst case every
    candidate is cooling down and the least-recently-failed one is returned,
    which is the right answer.

    ── Trust boundary ──────────────────────────────────────────────────────

    This reads `status` from submissions that may be UNVERIFIED. That is
    permitted and safe: it decides WHAT WE SHOW, never WHAT WE BELIEVE (P2.7c).
    No rating, mastery, telemetry or tensor value is touched here. And the
    direction is right — if a question's answer key is wrong the learner fails
    it, and moving them off it is exactly the correct response.
    """
    now = now or timezone.now()
    attempts = CodeSubmission.objects.filter(user=user, question=OuterRef("pk"))

    queryset = _servable_questions()
    if topic_name is not None:
        queryset = queryset.filter(topic__name=topic_name)

    return (
        queryset
        .annotate(
            solved=Exists(attempts.filter(status="accepted")),
            attempt_count=Coalesce(
                Subquery(
                    attempts.values("question")
                    .annotate(n=Count("pk"))
                    .values("n")[:1],
                    output_field=IntegerField(),
                ),
                Value(0),
            ),
            last_attempt_at=Subquery(
                attempts.values("question")
                .annotate(latest=Max("submitted_at"))
                .values("latest")[:1]
            ),
        )
        # A question the learner has already solved is gone from the practice
        # route for good. This is the one hard exclusion.
        .filter(solved=False)
        .annotate(
            in_cooldown=Case(
                When(last_attempt_at__gte=now - FAILED_QUESTION_COOLDOWN,
                     then=Value(1)),
                default=Value(0),
                output_field=IntegerField(),
            ),
        )
    )


def _select_question(user, topic_name, target_elo, now=None):
    """
    The single next question for `user` in `topic_name`, or None (M2 P2.8a).

    The whole ordering in one place so both routing branches and every test go
    through the same code rather than two hand-synchronised copies.

    ── Trust-aware exposure (M2 P2.31) ─────────────────────────────────────

    The recommender was trust-blind: `_servable_questions()` filters on
    deliverability, and none of the five ordering keys mentioned trust. Six
    verified questions against 1,788 servable ones is 0.336% of the pool, so
    across the 218 recommendations ever logged the expected number landing on
    verified content was 0.73. Observed: zero. No adaptive-eligible submission
    has ever existed, so Traffic Cop has never received a trustworthy outcome
    and cannot be evaluated. That is the loop this key exists to start.

    Trust enters as an ORDERING TERM, never a filter — the same shape as
    `in_cooldown`, and for the same reason. A trust FILTER would cut the
    candidate set from 1,788 to 6 and collapse the product; an ordering term
    cannot empty it, so the fallback to unverified content is structural
    rather than a guard someone has to remember.

    ── Why it cannot distort difficulty ────────────────────────────────────

    Key 1 is the difficulty BAND and key 3 is the exact difference, so for any
    two questions of EQUAL trust the pair (band, diff) orders exactly as diff
    alone did — `floor(d / 300)` is monotonic in d. The unverified-only
    ordering is therefore unchanged, provably and by test. The single
    behavioural difference is that a verified question overtakes an unverified
    one when both are already in the same difficulty band.

    Trust is read from `is_adaptive_eligible`, the existing definition. This
    function does not re-derive, widen, or cache it, and writes nothing.
    """
    return (
        _candidate_questions(user, topic_name=topic_name, now=now)
        .annotate(
            elo_diff=Func(F("base_difficulty") - target_elo, function="ABS"),
        )
        .annotate(
            elo_band=_difficulty_band(F("elo_diff")),
            # 0 sorts before 1, so ascending order puts trusted first. Named
            # for the value that sorts LAST to keep the direction obvious at
            # the call site.
            untrusted=Case(
                When(Question.adaptive_eligible_q(), then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            ),
        )
        .order_by(
            "elo_band",                              # 1. difficulty tier
            "untrusted",                             # 2. verified first (P2.31)
            "elo_diff",                              # 3. nearest difficulty
            "in_cooldown",                           # 4. not recently failed
            "attempt_count",                         # 5. least seen
            F("last_attempt_at").asc(nulls_first=True),  # 6. longest ago / never
            "id",                                    # 7. TOTAL order
        )
        .first()
    )


#: How many alternatives to offer when a topic runs dry. Small on purpose —
#: this is a signpost, not a recommendation.
SUGGESTED_TOPIC_LIMIT = 5


def _topics_with_candidates(user, limit=SUGGESTED_TOPIC_LIMIT, now=None):
    """
    Topic names that still hold at least one question this learner can attempt.

    Deliberately NOT a ranking. It is the same candidate filter with the topic
    constraint dropped, projected to topic names and sorted alphabetically so
    the list is reproducible. Inventing a cross-topic recommender is P2.9 work;
    this only answers "where else is there anything left?".
    """
    return sorted(
        _candidate_questions(user, now=now)
        .values_list("topic__name", flat=True)
        .distinct()
    )[:limit]


def _run_on_judge0(source_code: str, language: str, stdin: str = "") -> dict:
    """
    Execute `source_code` once and return the provider's verdict dict.

    Always `wait=false` plus token polling under the request's shared grading
    deadline (U2a). QP-G89 kept this runner over D-core's
    `execution_provider.Judge0Provider.execute`, whose default WAIT mode the
    official host refuses (`400 wait not allowed`); `Judge0Provider` remains
    for provider METADATA only (`runtime_identity`). From D-core it takes the
    configuration (`common.execution_config`, the one reader of the
    environment), the rule that the RapidAPI key goes only to a RapidAPI host,
    and the provenance fields of each verdict (`token`, `result_mode`,
    `missing_fields`). This name and signature stay because every test and
    every caller injects or patches it.
    """
    language_id = LANGUAGE_IDS.get(language.lower())
    if not language_id:
        return {"error": f"Unsupported language '{language}'. Use: {list(LANGUAGE_IDS.keys())}"}

    # No `wait` here and `wait=false` in the URL (U2a follow-up): the official
    # host refuses `wait=true` with `400 {"error":"wait not allowed"}`, so a
    # waited submission never ran at all. Create, then poll the token.
    payload = {
        "source_code":    base64.b64encode(source_code.encode()).decode(),
        "language_id":    language_id,
        "stdin":          base64.b64encode(stdin.encode()).decode() if stdin else "",
        "base64_encoded": True,
    }
    # QP-G94 (GR-145): the ONE effective limits policy, always sent
    # (default 5.0 s / 256000 KB; JUDGE0_CPU_TIME_LIMIT / JUDGE0_MEMORY_LIMIT
    # override it). Judge0 rejects a submission exceeding its server-side
    # max_cpu_time_limit / max_memory_limit, which this repository cannot
    # see: confirm the live maxima with `runtime_identity --check` before
    # deploying (GR-158). A rejection becomes GradingUnavailable.
    payload.update(execution_contract.judge0_resource_limits())

    headers = _request_headers()

    # Every call draws on the request's ONE shared deadline (U2a follow-up):
    # inside GradingService.grade this is the deadline of the whole suite;
    # called on its own (Run Code, the oracle command) it opens one for this
    # call only. See groups/grading_deadline.py.
    with grading_deadline.shared() as deadline:
        if deadline.remaining() < MIN_SUBMIT_SECONDS:
            # Refused BEFORE the POST: a submission that cannot finish inside
            # the budget would spend a credit and still end in a 503.
            return _judge0_error(
                execution_status.CATEGORY_GRADING_DEADLINE,
                "grading deadline reached before submission", retryable=True)
        try:
            res = requests.post(
                f"{JUDGE0_BASE}/submissions?base64_encoded=true&wait=false",
                json=payload, headers=headers,
                timeout=min(POST_TIMEOUT_SECONDS, deadline.remaining()),
            )
            res.raise_for_status()
            data = res.json()
        except requests.RequestException as exc:
            # Classified rather than collapsed (M10). `error` keeps its exact
            # meaning for the two existing readers — GradingService and
            # OracleService both raise on its presence — and the diagnosis is
            # ADDED alongside it, so an operator gets a remedy instead of a
            # status code and four milestones do not repeat the mistake of
            # inferring "quota" from a 403.
            return _judge0_transport_error(exc)
        except ValueError:
            # A 2xx whose body is not JSON. Used to escape as an unhandled
            # exception (a 500); it is the provider misbehaving (U2a).
            return _judge0_error(execution_status.CATEGORY_INVALID_RESPONSE,
                                 "submission response is not JSON", retryable=True)

        if not isinstance(data, dict):
            return _judge0_error(execution_status.CATEGORY_INVALID_RESPONSE,
                                 "submission response is not an object", retryable=True)

        # A create response that already carries a terminal status (a host
        # with wait enabled, or a cached result) needs no poll.
        status_id = _status_id_of(data)
        if status_id is not None and status_id not in execution_status.JUDGE0_PENDING_IDS:
            return _decoded_verdict(data)

        # The normal case: `201 {"token": ...}`, or a body still In Queue /
        # Processing. Either way the submission EXISTS: poll it by its token.
        # Never submit again.
        token = data.get("token")
        if isinstance(token, str) and token:
            return _poll_judge0(token, headers, deadline)
        return _judge0_error(
            execution_status.CATEGORY_PROTOCOL_FAILURE,
            "submission accepted without a token or a terminal status",
            retryable=False)


#: Request timeouts for ONE HTTP call; each is further capped by what is left
#: of the shared grading deadline (U2a follow-up).
POST_TIMEOUT_SECONDS = 15.0
POLL_REQUEST_TIMEOUT_SECONDS = 10.0
#: The least budget worth starting a submission with: one POST and at least
#: one poll. Below it the submission is refused rather than created.
MIN_SUBMIT_SECONDS = 3.0
#: Bounded polling of one submission token (U2a). Two limits apply: the
#: attempt count bounds the request volume, the shared deadline bounds the
#: learner's wait. Exhausting either is a provider failure, never a verdict.
POLL_MAX_ATTEMPTS = 20
POLL_INTERVAL_SECONDS = 0.5
_POLL_FIELDS = "token,stdout,stderr,compile_output,status,time,memory"
#: Test seam: polling never really sleeps in tests (the clock is
#: grading_deadline._clock).
_poll_sleep = time.sleep
#: HTTP statuses where polling the same token again cannot help.
_POLL_FATAL_HTTP = frozenset({400, 401, 403, 404, 422})


def _status_id_of(data):
    status = data.get("status")
    if isinstance(status, dict):
        return status.get("id")
    return None


def _decode_b64(val):
    if not val:
        return ""
    try:
        return base64.b64decode(val).decode('utf-8', errors='replace')
    except Exception:
        return val


def _request_headers():
    """
    Headers for one Judge0 call. The RapidAPI key goes ONLY to a RapidAPI host
    (D-core rule, `Judge0Config.headers`); a self-hosted or misconfigured
    `JUDGE0_URL` never receives it. Built from the module names tests patch,
    at call time.
    """
    return dataclasses.replace(
        _JUDGE0_CONFIG, host=JUDGE0_HOST, base_url=JUDGE0_BASE,
        api_key=JUDGE0_KEY or "").headers()


#: Fields of a submission body that hold program output. One missing from a
#: terminal body means the provider cut it down: an Accepted run without its
#: stdout must not be graded as an empty output (D-core audit P2).
_OUTPUT_FIELDS = ("stdout", "stderr", "compile_output")

#: Verdict keys that are provider bookkeeping, never shown by Run.
_RUN_PRIVATE_FIELDS = frozenset({
    "token", "result_mode", "missing_fields", "judge0_category",
    "judge0_detail", "judge0_retryable",
})


def _decoded_verdict(data, token=None):
    """The verdict dict every caller reads, from one Judge0 submission body."""
    status = data.get("status") if isinstance(data.get("status"), dict) else {}
    verdict = {
        "status":         status.get("description", "Unknown"),
        "status_id":      status.get("id"),
        "stdout":         _decode_b64(data.get("stdout")),
        "stderr":         _decode_b64(data.get("stderr")),
        "compile_output": _decode_b64(data.get("compile_output")),
        "time":           data.get("time"),
        "memory":         data.get("memory"),
        # Provenance (D-core `execution_identity.case_record` reads `token`).
        "token":          data.get("token") or token,
        "result_mode":    execution_config.RESULT_MODE_POLL,
    }
    missing = [name for name in _OUTPUT_FIELDS if name not in data]
    if missing:
        verdict["missing_fields"] = missing
    return verdict


def _judge0_error(category, detail, retryable):
    return {
        "error": judge0_diagnostics.describe(category, detail),
        "judge0_category": category,
        "judge0_detail": detail,
        "judge0_retryable": retryable,
    }


def _judge0_transport_error(exc):
    response = getattr(exc, "response", None)
    if isinstance(exc, requests.Timeout):
        category, detail = judge0_diagnostics.classify(transport_error=exc)
        detail = "request timed out"
    elif response is None:
        category, detail = judge0_diagnostics.classify(transport_error=exc)
    else:
        category, detail = judge0_diagnostics.classify(
            status_code=response.status_code, body=response.text)
    return {
        "error": judge0_diagnostics.describe(category, detail),
        "judge0_category": category,
        "judge0_detail": detail,
        "judge0_retryable": judge0_diagnostics.is_retryable(category),
    }


def _poll_judge0(token, headers, deadline):
    """
    GET the SAME submission until it reaches a terminal status (U2a).

    Exactly one poller per execution: this loop is the only reader of the
    token and it never issues a POST. Timeouts, 5xx/429, malformed JSON and
    status-less bodies are retried within the budget; an auth/not-found reply
    stops at once. The budget is the request's shared `deadline`: a poll is
    started only if a whole interval is left, and its HTTP timeout never
    exceeds what remains. On exhaustion the caller receives a provider error.
    """
    url = (f"{JUDGE0_BASE}/submissions/{token}"
           f"?base64_encoded=true&fields={_POLL_FIELDS}")
    last_problem = "still queued or processing"
    attempts = 0
    while attempts < POLL_MAX_ATTEMPTS:
        if deadline.remaining() <= POLL_INTERVAL_SECONDS:
            last_problem = f"grading deadline reached ({last_problem})"
            break
        _poll_sleep(POLL_INTERVAL_SECONDS)
        left = deadline.remaining()
        if left <= 0:
            # A sleep that overran: a zero timeout is a ValueError in
            # requests, which must not be mistaken for a malformed body.
            last_problem = f"grading deadline reached ({last_problem})"
            break
        attempts += 1
        try:
            res = requests.get(
                url, headers=headers,
                timeout=min(POLL_REQUEST_TIMEOUT_SECONDS, left))
            res.raise_for_status()
            data = res.json()
        except requests.Timeout:
            last_problem = "poll timed out"
            continue
        except requests.RequestException as exc:
            response = getattr(exc, "response", None)
            if response is not None and response.status_code in _POLL_FATAL_HTTP:
                return _judge0_transport_error(exc)
            last_problem = f"poll failed ({type(exc).__name__})"
            continue
        except ValueError:
            last_problem = "poll response is not JSON"
            continue
        if not isinstance(data, dict):
            last_problem = "poll response is not an object"
            continue
        status_id = _status_id_of(data)
        if status_id is None:
            last_problem = "poll response carries no status"
            continue
        if status_id in execution_status.JUDGE0_PENDING_IDS:
            last_problem = "still queued or processing"
            continue
        return _decoded_verdict(data, token)

    logger.warning("Judge0 polling exhausted after %d attempts: %s",
                   attempts, last_problem)
    return _judge0_error(
        execution_status.CATEGORY_POLLING_DEADLINE,
        f"no terminal status after {attempts} polls: {last_problem}",
        retryable=True)


class GamificationDashboardView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        # 1. Get current streak
        profile, _ = UserCodingProfile.objects.get_or_create(user=request.user)
        streak = profile.current_streak

        # 2. Get global leaderboard (Top 3 by Elo) — identical for every
        # user viewing the dashboard at any given moment, so it's cached
        # for a short window instead of re-running the ordered query (plus
        # a user lookup per row) on every single dashboard load.
        leaderboard = cache.get("gamification_leaderboard_top3")
        if leaderboard is None:
            top_profiles = UserCodingProfile.objects.select_related('user').order_by('-elo_rating')[:3]
            leaderboard = [
                {
                    "rank": idx + 1,
                    "name": p.user.get_full_name() or p.user.username,
                    "handle": f"@{p.user.username}",
                    "elo": int(p.elo_rating),
                }
                for idx, p in enumerate(top_profiles)
            ]
            cache.set("gamification_leaderboard_top3", leaderboard, timeout=60)

        # 3. Get recent badges
        recent_badges = UserBadge.objects.filter(user=request.user).select_related('badge').order_by('-awarded_at')[:3]
        badges = []
        for ub in recent_badges:
            badges.append({
                "id": ub.badge.badge_id,
                "name": ub.badge.name,
                "description": ub.badge.description,
                "color": ub.badge.color,
                "icon": ub.badge.icon_name
            })
            
        return Response({
            "streak": streak,
            "leaderboard": leaderboard,
            "badges": badges
        })


#: The ONLY verdict keys Run returns (GR-122, QP-G90): the learner's own
#: program's result. An allowlist, not a denylist — a provider field added
#: later (message, exit codes, wall time, host data) is withheld by default.
_RUN_PUBLIC_FIELDS = ("status", "status_id", "stdout", "stderr",
                      "compile_output", "time", "memory")

#: Stands in for a diagnostic line that quotes the harness, not the learner.
RUN_HIDDEN_LINE = "[harness line hidden]"

#: An absolute filesystem path (sandbox, interpreter, library) in a
#: diagnostic: `File "/box/script.py"` -> `File "<path>"`.
_RUN_ABSOLUTE_PATH = re.compile(
    r"(?<![\w.<>])/(?:[\w.+\-]+/)+[\w.+\-]*")
#: A provider submission token (UUID) echoed into program output.
_RUN_TOKEN = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{12}\b")
#: Harness lines shorter than this are matched whole, never as substrings:
#: `}` or `)` would otherwise hide most of a diagnostic.
_RUN_MIN_SUBSTRING = 4


def _hide_harness_lines(text, harness_lines, learner_lines):
    """
    `text` with every line that quotes a HARNESS-ONLY source line replaced.

    Compilers and interpreters quote the offending source line (Python
    tracebacks, javac, gcc's `NN | ` gutter, Node's caret blocks). When that
    line belongs to the hidden wrapper rather than the learner's code, it is
    replaced; the error message, the line numbers and the learner's own lines
    stay — they are what makes Run useful.
    """
    if not text or not harness_lines:
        return text
    long_lines = [line for line in harness_lines
                  if len(line) >= _RUN_MIN_SUBSTRING]
    out = []
    for line in str(text).splitlines(keepends=True):
        stripped = line.strip()
        if stripped and stripped not in learner_lines and (
                stripped in harness_lines
                or any(hidden in line for hidden in long_lines)):
            ending = line[len(line.rstrip("\r\n")):]
            out.append(RUN_HIDDEN_LINE + ending)
        else:
            out.append(line)
    return "".join(out)


def _learner_run_result(result, executable_code, raw_code):
    """
    The Run response body (GR-122): the learner-facing fields only, with
    harness-only source lines hidden from all program output, and internal
    paths and provider tokens removed from the diagnostics. stdout keeps its
    exact bytes apart from harness lines: it is the learner's program's
    output on the learner's own stdin.
    """
    learner_lines = {line.strip() for line in (raw_code or "").splitlines()}
    harness_lines = {line.strip()
                     for line in (executable_code or "").splitlines()
                     if line.strip() and line.strip() not in learner_lines}
    body = {key: result[key] for key in _RUN_PUBLIC_FIELDS if key in result}
    for key in ("stdout", "stderr", "compile_output"):
        if isinstance(body.get(key), str):
            body[key] = _hide_harness_lines(body[key], harness_lines,
                                            learner_lines)
    for key in ("stderr", "compile_output"):
        if isinstance(body.get(key), str):
            body[key] = _RUN_TOKEN.sub(
                "<token>", _RUN_ABSOLUTE_PATH.sub("<path>", body[key]))
    return body


def _harness_refusal(reason, error):
    """
    The 409 body when a question's own wrapper for the language may not be
    executed for a learner (GR-160, QP-G95). Same shape as the canonical
    language refusal; it names nothing hidden — not the wrapper, its digest,
    or a case.
    """
    return {"error": error, "detail": "language_not_available",
            "reason": reason,
            "message": grading_services.LEARNER_HARNESS_MESSAGE}


def _withhold_refused_languages(question, offered):
    """
    The legacy `languages` block with every language whose own wrapper is
    refused for learners (GR-160) moved from `ready` to `blocked`, so the
    editor does not offer a language Run and Submit will refuse.
    """
    refused = {lang.key for lang in languages.REGISTRY
               if grading_services.learner_wrapper_refusal(
                   question, lang.key) is not None}
    if not refused:
        return offered
    blocked = dict(offered.get("blocked") or {})
    blocked.update({key: grading_services.LEARNER_HARNESS_MESSAGE
                    for key in sorted(refused)})
    return {**offered,
            "ready": [key for key in offered.get("ready") or []
                      if key not in refused],
            "blocked": blocked}


class CodeRunView(APIView):
    """
    REQ-3.2: Run code in isolation (Used for the "Run Code" button).
    POST /api/code/run/
    """
    permission_classes = [IsAuthenticated]
    throttle_classes = [ClientIPScopedRateThrottle]
    throttle_scope = 'judge0'

    # GR-149: one eligibility decision per language per request.
    @canonical_serving.per_request
    def post(self, request):
        raw_code = request.data.get('code', '').strip()
        language = request.data.get('language', 'python')
        stdin    = request.data.get('stdin', '')
        problem_id = request.data.get('problem_id', None)
        
        if not raw_code:
            return Response({"error": "code is required"}, status=400)
        # A language the platform does not offer is the CLIENT's error, and
        # stays a 400 (D-core Phase 0): it must not reach the runner, whose
        # refusals are now classified as provider failures (503).
        if not languages.is_supported(language):
            return Response(
                {"error": f"Unsupported language '{language}'. Use: "
                          f"{list(LANGUAGE_IDS.keys())}"}, status=400)

        # Build exactly what Submit would build (M1/P1.2-A).
        #
        # This used to apply ONLY a per-question hidden_wrapper_code entry and
        # fall through to the raw source otherwise. Question.hidden_wrapper_code
        # defaults to {}, so for most questions Run executed a bare
        # `class Solution: ...` — which defines a class, calls nothing, and
        # prints nothing. The learner saw a green status with empty output while
        # Submit, which falls back to the generic harness, graded the same code
        # correctly. Java diverged further: Submit strips imports before
        # wrapping, Run did not, so identical source could compile under Submit
        # and fail under Run.
        #
        # Delegating to GradingService keeps ONE implementation of "what does
        # this source actually execute as". Divergence between Run and Submit is
        # a correctness bug by construction, not something to keep in sync by
        # hand — which is how the two drifted in the first place.
        executable_code = raw_code
        run_label = None
        if problem_id:
            # Unknown, malformed, OR not servable: run the source as written
            # rather than 404 (M2 P2.7h-13). Run is a scratchpad, and refusing
            # to execute would be a behaviour regression for callers that omit
            # a valid id — so an unservable question degrades to exactly the
            # unknown-id path that already existed, with no new status code
            # and no client change.
            #
            # It matters because the question is what supplies the wrapper and
            # starter used to build the executable: without this, a question
            # the selector excludes could still have its harness executed by
            # anyone who knew its id.
            question = _servable_question(problem_id)
            if question is not None:
                serving = canonical_serving.serving_for(question)
                if serving is None:
                    # GR-160: a per-question wrapper that is not a generated
                    # template is refused here, before any provider call. A
                    # learner's program can print its own file, so Run must
                    # never execute text a person wrote around it.
                    try:
                        executable_code, _ = \
                            GradingService.build_learner_executable(
                                question, language, raw_code)
                    except grading_services.CustomWrapperRefused as refused:
                        logger.warning("Run refused: %s", refused.details)
                        return Response(_harness_refusal(
                            refused.reason,
                            "This question cannot be run in this language "
                            "right now."), status=409)
                else:
                    # S10 (flag ON only; flag OFF never reaches here, the
                    # question is not servable). The certified harness is
                    # used ONLY for an eligible language; any other language
                    # runs the learner's source as written, labelled as a
                    # scratchpad run. Run never grades and records nothing.
                    run_refusal = serving.refusal(language)
                    if run_refusal is None:
                        executable_code = serving.executable(language,
                                                             raw_code)
                        run_label = {
                            "run_mode": canonical_serving.RUN_MODE_CANONICAL,
                            "graded": False}
                    else:
                        run_label = {
                            "run_mode": canonical_serving.RUN_MODE_SCRATCHPAD,
                            "graded": False, "reason": run_refusal}

        result = _run_on_judge0(executable_code, language, stdin)

        # Classified like Submit (D-core Phase 0 + U2a, reconciled in QP-G89).
        # A provider failure — no status, In Queue/Processing, Internal Error,
        # Exec Format Error, an unrequested 4, an unknown id, a runner error —
        # is a 503 with a GENERIC body (GR-75), a sanitized operator line and
        # an ExecutionFailure row; never shown as the program's result.
        # (An unsupported language is refused with a 400 above, before any
        # provider call.)
        run = execution_status.classify_judge0(result)
        if not run.attributable:
            failure = GradingUnavailable.from_run(run)
            logger.warning(
                "Run unavailable: outcome=%s category=%s provider_status=%r "
                "language=%s detail=%s",
                failure.outcome, failure.category or "-",
                failure.provider_status_id, language,
                judge0_diagnostics.sanitize(failure.details),
            )
            execution_failures.record(
                ExecutionFailure.CONTEXT_RUN, failure, user=request.user,
                question_id=_as_int(problem_id), language=language)
            return Response(dict(EXECUTION_UNAVAILABLE_MESSAGE), status=503)
        # The learner's own program on the learner's own stdin. Provider
        # bookkeeping (token, result mode, missing fields) is not returned,
        # and neither are the hidden wrapper's own source lines, internal
        # paths or tokens quoted in a diagnostic (GR-122).
        body = _learner_run_result(result, executable_code, raw_code)
        if run_label is not None:
            body.update(run_label)
        return Response(body)


class CodeSubmitView(APIView):
    """
    REQ-3.2 + REQ-3.3: Submit code against hidden test cases, log result, update Elo.
    POST /api/code/submit/

    Thin orchestrator over the service layer (frozen architecture §2.4.6):
    grading, persistence, coaching, and learning updates live in
    groups/services.py. The call order below is the behavioral contract —
    see the services module docstring before reordering anything.
    """
    permission_classes = [IsAuthenticated]
    throttle_classes = [ClientIPScopedRateThrottle]
    throttle_scope = 'judge0'

    # GR-149: one eligibility decision per language per request.
    @canonical_serving.per_request
    def post(self, request):
        serializer = CodeSubmitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        clean = serializer.validated_data

        raw_code   = clean['code']
        language   = clean['language']
        problem_id = clean['problem_id']

        if not Question.objects.filter(pk=problem_id).exists():
            return Response({"error": "Question not found"}, status=404)

        # Servable, or refused — the SAME predicate the recommendation path
        # uses (M2 P2.7h-13). Previously this re-fetched the row directly and
        # checked only for empty hidden tests, so a placeholder question the
        # selector excludes could still be graded by id.
        question = _servable_question(problem_id)
        if question is None:
            # S10: a withheld canonical question says why, as a code that
            # names nothing hidden. Legacy refusals are unchanged.
            withheld = canonical_serving.withheld_code(problem_id)
            if withheld is not None:
                return Response(
                    {"error": "Question misconfigured: not available for "
                              "grading",
                     "detail": "question_not_gradable",
                     "reason": withheld,
                     "message": canonical_serving.message(withheld)},
                    status=409)
            # 409, not 500 (M4 Phase B). An unservable question is a
            # data-integrity condition, not a server fault: the code is
            # behaving correctly and the client can do nothing about it
            # either way. Reporting it as 500 polluted error metrics with a
            # content problem and made real faults harder to see.
            #
            # Reaching this means the client asked for a specific question by
            # id that `_servable_questions()` excludes — no test cases, a
            # placeholder statement, or (M17) a declared structure its
            # contract cannot build. The status and `detail` are unchanged
            # from when this covered only the empty-suite case, so clients
            # that already handle `question_not_gradable` need no change.
            return Response(
                {"error": "Question misconfigured: not available for grading",
                 "detail": "question_not_gradable"},
                status=409,
            )

        # NO language gate here, deliberately (M2 P2.35).
        #
        # The first version of this milestone refused a submission whose
        # language failed `language_readiness`. That judged the learner by the
        # STARTER: readiness describes the code the platform HANDS OUT, and
        # what actually runs is the code the learner wrote. A C++ learner who
        # supplies a complete program with `main` is entitled to be graded
        # even though the shipped starter has none, and 28 existing tests —
        # questions that carry no boilerplate at all — said so immediately.
        #
        # Readiness belongs where the language is CHOSEN, not where code is
        # submitted, so it is reported by `NextProblemView` instead.
        #
        # The canonical exception (S10, flag ON only): a canonical version is
        # graded through a CERTIFIED binding, so only an eligible language is
        # accepted. Refused before any key is claimed or provider called.
        serving = canonical_serving.serving_for(question)
        if serving is not None:
            refusal = serving.refusal(language)
            if refusal is not None:
                return Response(
                    {"error": "Language not available for this question",
                     "detail": "language_not_available",
                     "reason": refusal,
                     "message": canonical_serving.message(refusal),
                     "available_languages": serving.eligible_languages},
                    status=409)
        else:
            # GR-160 (QP-G95): a legacy question whose own wrapper for this
            # language is not a generated template is never executed for a
            # learner. Refused before any key is claimed or provider called;
            # `GradingService.grade` refuses it on its own authority too.
            refusal = grading_services.learner_wrapper_refusal(question,
                                                               language)
            if refusal is not None:
                logger.warning("Submit refused: question=%s language=%s "
                               "reason=%s", question.pk, language, refusal)
                return Response(_harness_refusal(
                    refusal, "Language not available for this question"),
                    status=409)

        # Idempotency (D-core Phase 0). Optional: without the header Submit
        # behaves exactly as before. Claimed only AFTER the request is known
        # to be gradable, so a 404 or 409 above never consumes a key.
        claim = None
        idempotency_key = request.headers.get("Idempotency-Key")
        if idempotency_key is not None:
            try:
                claim = submission_idempotency.claim(
                    request.user, idempotency_key,
                    submission_idempotency.request_digest(
                        problem_id, language, raw_code))
            except submission_idempotency.IdempotencyConflict as conflict:
                return Response({"error": conflict.message,
                                 "detail": conflict.code},
                                status=conflict.status)
            if claim.replay is not None:
                return Response({**claim.replay, "idempotent_replay": True})

        # The claim is freed on every way out of grading - a 503, a 409, an
        # unexpected exception - by `held`, so this view needs no broad
        # `except`; a COMPLETED key is left alone.
        with submission_idempotency.held(claim):
            return self._grade_and_persist(request, question, problem_id,
                                           language, raw_code, claim,
                                           idempotency_key, serving)

    def _grade_and_persist(self, request, question, problem_id, language,
                           raw_code, claim, idempotency_key, serving=None):
        # The runner is resolved from module globals at request time, so
        # the test seam (monkeypatching coding_views._run_on_judge0) keeps
        # working across the service boundary.
        try:
            if serving is None:
                grade = GradingService(runner=_run_on_judge0).grade(question, language, raw_code)
            else:
                grade = serving.grade(language, raw_code, runner=_run_on_judge0)
        except GradingUnavailable as exc:
            # A provider failure, never a verdict (D-core Phase 0 + U2a): no
            # CodeSubmission, no rating, mastery, memory, flywheel or shadow
            # change. Operators get a sanitized line (GR-75) and an
            # ExecutionFailure row (whose detail is sanitized too); `held`
            # frees the idempotency key for a retry.
            logger.warning(
                "Grading unavailable: outcome=%s category=%s provider_status=%r "
                "case=%s question=%s language=%s detail=%s",
                exc.outcome, exc.category or "-", exc.provider_status_id,
                exc.case_index, question.pk, language,
                judge0_diagnostics.sanitize(exc.details),
            )
            execution_failures.record(
                ExecutionFailure.CONTEXT_SUBMIT, exc, user=request.user,
                question_id=question.pk, language=language)
            return _provider_failure_response(exc)
        except ExecutionContractError as exc:
            # 409, for the same reason as the no-test-cases branch above: the
            # question's stored test data cannot be executed as written, which
            # is a data-integrity condition rather than a server fault. 48
            # production questions store a list where text is required.
            #
            # ONLY this exception. A Judge0 outage stays 503 so the client
            # keeps retrying something that will work later, and any other
            # exception stays a 500 — laundering a genuine programming fault
            # into a content-problem label would hide exactly the bugs this
            # status is meant to stop hiding.
            #
            # `exc.details` names the failing case and is logged, never
            # returned: it describes the hidden test data, and grading data
            # never leaves the server (M2 P2.5).
            logger.error(
                "Execution contract failure on question %s (%s): %s",
                question.pk, language, exc.details,
            )
            return Response(
                {"error": "Question misconfigured: test data cannot be executed",
                 "detail": "question_not_gradable"},
                status=409,
            )

        def complete_claim(submission):
            # Inside the submission transaction: the key and the submission
            # commit together or not at all.
            submission_idempotency.complete(claim, submission, {
                "submission_id": submission.pk,
                "status": grade.final_status,
                "passed": grade.passed,
                "total": grade.total,
                "all_passed": grade.all_passed,
            })

        try:
            submission, elo_result, profile = ProgressionService.apply_submission(
                user=request.user,
                question=question,
                language=language,
                difficulty=question.base_difficulty,
                grade=grade,
                on_persisted=complete_claim if claim is not None else None,
                canonical=serving,
            )
        except submission_idempotency.IdempotencyLost:
            # Another request took this key over and completed it first; this
            # one's submission rolled back. Answer with the winner's result.
            replay = submission_idempotency.replay_for(request.user,
                                                       idempotency_key)
            if replay is None:
                return Response(
                    {"error": "a submission with this Idempotency-Key is "
                              "still being graded; retry shortly",
                     "detail": "submission_in_progress"},
                    status=409)
            return Response({**replay, "idempotent_replay": True})
        # Coach webhook strictly after commit — network calls are forbidden
        # inside the learner-state transaction (§2.2).
        agentic_hint = ProgressionService.coach_hint(
            user=request.user, problem_id=problem_id, question=question, grade=grade,
        )

        # `test_results` is deliberately ABSENT (M2 P2.5). It carried, per
        # hidden case, both `expected_output` — the answer key — and
        # `your_output`, which is worse than it looks: a submission of
        # `print(input())` echoes the hidden INPUT back through it, so the
        # pair let any learner reconstruct the entire hidden suite from
        # ordinary API responses. `_sample_case` 200 lines up already states
        # the rule this violated: "Grading data never leaves the server."
        #
        # The full per-case detail still exists server-side — ProgressionService
        # reads timings from it — it simply stops being serialised to the
        # client. It is NOT forwarded to the coach webhook either (U1): the
        # coach receives only the verdict class and explicitly visible cases.
        #
        # No production frontend code read `test_results`; the portal renders
        # all_passed / status / passed / total / agentic_hint.
        body = {
            "submission_id": submission.id,
            "status":        grade.final_status,
            "message":       SUBMIT_VERDICT_MESSAGES.get(
                                 grade.final_status, "Submission graded."),
            "passed":        grade.passed,
            "total":         grade.total,
            "all_passed":    grade.all_passed,
            "runtime_ms":    submission.execution_time_ms,
            "memory_kb":     submission.memory_used_kb,
            "elo_update":    elo_result,
            "success_rate":  profile.success_rate,
            "agentic_hint":  agentic_hint,
        }
        # Best-effort and never raising: the key is already COMPLETED with a
        # summary inside the transaction, so a failure here only shortens a
        # replay.
        submission_idempotency.store_response(claim, body)
        return Response(body)


class CodingProfileView(APIView):
    """
    GET /api/code/profile/ — Returns Elo, stats, and last 10 submissions.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        profile, _ = UserCodingProfile.objects.get_or_create(user=request.user)
        recent = CodeSubmission.objects.filter(user=request.user).order_by('-submitted_at')[:10]

        return Response({
            "elo_rating":             profile.elo_rating,
            "total_submissions":      profile.total_submissions,
            "successful_submissions": profile.successful_submissions,
            "success_rate":           profile.success_rate,
            "recent_submissions": [
                {
                    "problem_id":        s.question_id,
                    "language":          s.language,
                    "status":            s.status,
                    "execution_time_ms": s.execution_time_ms,
                    "memory_used_kb":    s.memory_used_kb,
                    "submitted_at":      s.submitted_at.strftime("%d %b %Y %H:%M"),
                }
                for s in recent
            ],
        })


class NextProblemView(APIView):
    """
    REQ-4.2 & REQ-4.3 & REQ-4.4: The Traffic Cop (Hybrid Routing).
    Routes to GNN for structured topics (DSA), or Elo for unstructured topics (Trivia).
    GET /api/code/next/?topic=Array
    """
    permission_classes = [IsAuthenticated]
    throttle_classes = [ClientIPScopedRateThrottle]
    throttle_scope = 'recommend'

    # GR-149: one eligibility decision per language per request.
    @canonical_serving.per_request
    def get(self, request):
        from .hybrid_router import RoutingClassifier
        profile, _ = UserCodingProfile.objects.get_or_create(user=request.user)
        target_elo = profile.elo_rating
        
        # Default to 'Array' if no topic is provided by the frontend
        topic_name = request.query_params.get('topic', 'Array')
        
        # An unknown topic is a client error, not an invitation to guess
        # (M2 P2.8b — B11).
        #
        # This used to fall back to `Topic.objects.first()` — an arbitrary row
        # in unspecified order — so a typo in the query string silently served
        # a question from some unrelated topic while the portal's badge still
        # showed what had been asked for. A 400 naming the topic is the only
        # answer that lets the caller fix it.
        try:
            topic = Topic.objects.get(name__iexact=topic_name)
        except Topic.DoesNotExist:
            return Response({
                "error": "unknown_topic",
                "message": f"No topic named '{topic_name}'.",
                "requested_topic": topic_name,
            }, status=400)

        # Solved exclusion and exposure ordering are now one set-based query
        # (M2 P2.8a) — see `_candidate_questions`. The unbounded Python
        # NOT IN (...) list this replaced grew with the learner's own history.

        question = None
        xai_explanation = ""
        advanced_data = None 

        # 🚀 ADVANCED ML: Sequence-Based LSTM (Deep Knowledge Tracing)
        # (Disabled for production - experimental code removed to reduce cold starts and memory usage)

        # M7 server-side curriculum gate (staged: enforced only when
        # CURRICULUM_GATE_ENFORCE is on — flipping request behavior right
        # before the demo window is deliberately avoided; the frontend
        # already guards Start on locked topics).
        from django.conf import settings as dj_settings
        if topic and getattr(dj_settings, 'CURRICULUM_GATE_ENFORCE', False):
            from .models import TopicPrerequisite
            prereqs = set(TopicPrerequisite.objects.filter(topic=topic)
                          .values_list('prerequisite__name', flat=True))
            missing = prereqs - set(get_mastered_topic_names(request.user))
            if missing:
                return Response({
                    "error": "topic_locked",
                    "message": f"Complete the prerequisites first: {', '.join(sorted(missing))}.",
                    "missing_prerequisites": sorted(missing),
                }, status=403)

        # 🚥 ML-BASED TRAFFIC COP
        router = RoutingClassifier()
        # FR-RTR-01 v2: mean + runs-test streakiness over the last 20
        # submissions (frozen architecture §6.2).
        avg_acc, runs_z, sample_size = compute_routing_telemetry(request.user)
        # Timed so the structured line can carry routing latency. The clock
        # brackets the decision ONLY — telemetry is already computed above and
        # is not re-read for the log.
        _route_started = time.monotonic()
        route_decision = router.predict_route(avg_acc, runs_z, target_elo / 2000.0)
        log_routing_decision(
            request.user, route_decision, avg_acc, runs_z, sample_size,
            router=router, elo=target_elo,
            latency_ms=(time.monotonic() - _route_started) * 1000.0,
        )

        # ROUTE 1: HIERARCHICAL (DAG PREREQUISITE TRAVERSAL)
        if route_decision == 'hierarchical' and topic:
            logger.info("[Traffic Cop] Routing to Hierarchical DAG engine for %s", topic.name)

            # SRS FR-HRCH-01: mastery = accuracy >= 0.8, shared definition.
            # (The old per-topic elo_rating >= 1300 check could never be
            # satisfied — per-topic Elo is not updated anywhere — so the
            # DAG recommended the root topic forever.)
            mastered_topics = get_mastered_topic_names(request.user)

            portal_name = topic.portal.name if topic.portal else "dsa"
            optimal_node = HierarchicalEngine.get_next_topic(portal_name, mastered_topics)

            target_topic_name = optimal_node.get("recommended_topic") or topic.name
            xai_explanation = optimal_node.get("reason", "")

            question = _select_question(request.user, target_topic_name, target_elo)

        # 🚥 ROUTE 2: FLAT (ELO ENGINE)
        else:
            logger.info("[Traffic Cop] Routing to Flat Elo engine for %s", topic.name if topic else "fallback")
            xai_explanation = f"📈 Matched to your current skill level (Elo: {round(target_elo)})."

            target_topic_name = topic.name if topic else None
            if topic:
                question = _select_question(request.user, topic.name, target_elo)

        if not question:
            # The global `.first()` fallback that used to live here is GONE
            # (M2 P2.8a). It ignored topic AND difficulty, so a learner who
            # exhausted Dynamic Programming silently received an arbitrary Bit
            # Manipulation question while the portal's topic badge still read
            # "Dynamic Programming". Crossing topics is a product decision, not
            # something a `.first()` should make by accident.
            #
            # Two distinct conditions, reported distinctly, because they need
            # completely different responses from the learner:
            if _candidate_questions(request.user).exists():
                return Response({
                    'status': 'topic_exhausted',
                    'message': (
                        f"You've worked through everything available in "
                        f"{target_topic_name or topic_name}. Pick another topic "
                        f"to keep going."
                    ),
                    'requested_topic': topic_name,
                    'served_topic': None,
                    'topic_substituted': False,
                    'suggested_topics': _topics_with_candidates(request.user),
                    'next_problem': None,
                }, status=200)

            return Response({
                'status': 'completed',
                'message': 'You have solved all available problems! New problems coming soon.',
                'mastery_percentage': 100.0,
                'next_problem': None,
            }, status=200)

        # S10: None for every legacy question (all of them today).
        serving = canonical_serving.serving_for(question)

        # 🧠 XAI PAYLOAD — computed once, after the final question is known
        from .engines.hlr_engine import HLREngine
        mastery = UserTopicMastery.objects.filter(user=request.user, topic=question.topic).first()
        if mastery:
            days_since = (timezone.now() - mastery.last_practiced).total_seconds() / 86400.0
            halflife = mastery.hlr_halflife
        else:
            days_since = 0.0
            halflife = 1.0
        hlr_state = HLREngine.calculate_memory_state(days_since, halflife)
        xai_payload = self._compute_xai(request.user, question.topic.name, hlr_state)
        advanced_data = {
            "xai": xai_payload,
            "decay_info": {"decay_percent": round((1.0 - hlr_state) * 100, 1)},
        }

        # 🚀 LOG THE RECOMMENDATION TO THE DATA FLYWHEEL
        prob = advanced_data.get("xai", {}).get("success_probability", None) if advanced_data else None
        RecommendationLog.objects.create(
            user=request.user,
            recommended_topic=question.topic,
            engine_used=route_decision,
            predicted_success_prob=prob,
            problem_id=str(question.pk),
            # M4 Phase B: which policy chose this. Bump
            # ROUTING_POLICY_VERSION in hybrid_router.py when routing
            # behaviour changes — this cannot be backfilled.
            policy_version=ROUTING_POLICY_VERSION,
            # M2 P2.31: was the question we actually served trusted? Read from
            # the same property the submission path freezes, at the moment of
            # exposure, so the answer describes what the learner was shown
            # rather than what the question later became.
            # S10: a canonical version is practice-only (derived eligibility
            # is its only authority, and its policy is uncalibrated).
            served_adaptive_eligible=(question.is_adaptive_eligible
                                      if serving is None else False),
        )

        # The AI test-case fallback that used to live here is GONE (M2 P2.5).
        #
        # It called an LLM during a learner's request and wrote the result to
        # `question.hidden_test_cases` as permanent grading truth. Nothing ever
        # executed a trusted solution against those cases, so the answer key
        # was a language model's guess — and a learner's correct solution could
        # be marked Wrong Answer because the key itself was wrong. A user
        # request must never invent the standard it is about to be judged by.
        #
        # It also made grading non-deterministic in a way no test could catch:
        # the same problem could be graded against different suites depending
        # on which request happened to arm it first.
        #
        # A problem with no hidden tests is now simply not servable.
        # `_servable_questions()` already excludes it from every recommendation
        # path, and CodeSubmitView returns 409 `question_not_gradable` if one
        # is requested by id. Arming problems is the seed/validation
        # pipeline's job, run by an operator, verified against an oracle.
        if serving is None and not question.hidden_test_cases:
            logger.error(
                "Question %s (%s) has no hidden tests and is not gradable; "
                "it must be armed by the seed pipeline, not by a user request",
                question.pk, question.title,
            )

        if question.base_difficulty < 1100: diff_text = "Easy"
        elif question.base_difficulty < 1400: diff_text = "Medium"
        else: diff_text = "Hard"

        # Topic provenance (M2 P2.8a). The hierarchical route may serve a
        # different topic than the caller asked for — the DAG's whole purpose
        # is sequencing — but nothing in the response ever said so, and the
        # portal renders its topic badge from the URL. The badge could
        # therefore disagree with the question underneath it.
        #
        # Selection semantics are UNCHANGED. This reports what happened; it
        # does not alter what happens. Whether an explicit `?topic=` should
        # become a hard constraint is a product question the frontend cannot
        # currently express — it always sends the parameter, defaulting to
        # 'Array', so "chosen" and "defaulted" are indistinguishable server
        # side. Deciding that needs a frontend contract change, not a guess.
        served_topic = question.topic.name
        topic_substituted = served_topic.strip().lower() != topic_name.strip().lower()

        if serving is None:
            description = question.content
            boilerplate = question.boilerplate_code
            sample_case = self._sample_case(question)
            offered = _withhold_refused_languages(question, {
                "ready": language_readiness.ready_languages(question),
                "blocked": language_readiness.blocked_languages(question),
            })
        else:
            # S10 (flag ON only): the VERSION's statement, the starters of the
            # ELIGIBLE languages, a PUBLIC example's input; never a hidden
            # case, the harness or a reference.
            description = serving.statement_html()
            boilerplate = serving.starters()
            sample_case = serving.sample_case()
            offered = serving.languages_payload()

        body = {
            "id": str(question.pk),
            "title": f"[{question.topic.name}] {question.title}",
            "difficulty": diff_text,
            "description": description,
            "explanation": xai_explanation,
            "boilerplate_code": boilerplate,
            "requested_topic": topic_name,
            "served_topic": served_topic,
            "topic_substituted": topic_substituted,
            # Sample INPUT only, for the Run button. The stdin of case 1 is
            # already public in the Examples block, but its expected_output
            # must never ship: for single-case questions it IS the answer
            # key. Grading data never leaves the server.
            "sample_case": sample_case,
            "advanced_xai": advanced_data,
            # M2 P2.25. Serving still FILTERS on deliverability only, so a
            # served question may be unverified. Reported rather than hidden:
            # `servable: true` beside `adaptive_eligible: false` is the whole
            # point.
            #
            # P2.31 update: selection now PREFERS trusted questions within a
            # difficulty band, so this is more often true than it was — but
            # preference is not a guarantee, and the badge must keep telling
            # the learner what they actually got. Read from the question; this
            # line still influences nothing.
            "trust": question.trust_summary(),
            # Which languages this question can actually be attempted in
            # (M2 P2.35). Reported, never enforced here: the client uses it to
            # offer languages that work instead of listing all five and
            # letting a learner discover that the C++ starter has no main().
            #
            # `blocked` carries the reason for each refusal rather than just
            # omitting the language, because a silently shortened list is
            # indistinguishable from a language the platform dropped.
            "languages": offered,
        }
        if serving is not None:
            body["canonical_version"] = serving.version.number
            # Review E-06: canonical submissions are practice-only (they
            # never move Elo or the learner model), so the badge must not
            # say the question counts.
            body["trust"] = {**body["trust"], "adaptive_eligible": False,
                             "practice_only": True}
        return Response(body)
    

    # Concrete techniques to drill per curriculum topic — turns the XAI
    # panel from a diagnosis into actionable advice.
    PRACTICE_TIPS = {
        "Array": "prefix sums and two-pointer sweeps",
        "String": "sliding-window substring patterns",
        "Hash Table": "hash-map lookups that replace nested loops",
        "Two Pointers": "left/right pointer convergence problems",
        "Stack": "monotonic stack problems",
        "Binary Search": "binary search on the answer space",
        "Linked List": "dummy-head and fast/slow pointer techniques",
        "Tree": "recursive DFS with clear return values",
        "Trie": "prefix-tree insert and search implementations",
        "Backtracking": "choose-explore-unchoose templates",
        "Depth-First Search": "grid flood-fill and component counting",
        "Breadth-First Search": "level-order traversal with a queue",
        "Graph": "adjacency-list building plus BFS/DFS traversal",
        "Union Find": "parent-array union/find with path compression",
        "Greedy": "sort-then-sweep with an exchange argument",
        "Divide and Conquer": "merge-sort style splitting",
        "Dynamic Programming": "1-D DP tables before 2-D ones",
        "Math": "modular arithmetic and digit manipulation",
        "Bit Manipulation": "XOR tricks and bit masking",
    }

    FACTOR_TIPS = {
        'Time Complexity': "Watch your time complexity — try replacing nested loops with hash maps or sorting.",
        'Space Complexity': "Watch your memory — reuse structures in place instead of building extra arrays.",
        'Logic Accuracy': "Slow down and trace edge cases (empty input, single element, duplicates) before submitting.",
        'Topic Recency': "You haven't practiced this topic recently — do a quick review problem before advancing.",
    }

    def _build_recommendation(self, user, dominant):
        """
        The student's weakest reviewed topics plus a concrete technique to
        drill for each. Returns (weak_topics, recommendation_text).
        """
        weak_rows = (
            UserTopicMastery.objects.filter(user=user, reviews__gte=1, accuracy__lt=0.8)
            .select_related('topic')
            .order_by('accuracy')[:3]
        )
        weak_topics = [
            {'topic': m.topic.name, 'accuracy_pct': round(m.accuracy * 100, 1)}
            for m in weak_rows
        ]

        parts = []
        if weak_topics:
            primary = weak_topics[0]
            tip = self.PRACTICE_TIPS.get(primary['topic'], "the fundamentals of this topic")
            parts.append(
                f"📌 Your weakest area is {primary['topic']} ({primary['accuracy_pct']}% accuracy) — practice {tip}."
            )
            if len(weak_topics) > 1:
                others = ", ".join(w['topic'] for w in weak_topics[1:])
                parts.append(f"Also needs work: {others}.")
        else:
            parts.append("💪 No weak topics detected yet — keep advancing through the curriculum.")

        factor_tip = self.FACTOR_TIPS.get(dominant)
        if factor_tip:
            parts.append(factor_tip)

        return weak_topics, " ".join(parts)

    def _compute_xai(self, user, topic_name, hlr_state):
        """
        The explainability payload behind /api/code/next/.

        Single path since M1/P1.1. A SHAP-over-GCN branch used to sit in
        front of this one, selected by ENABLE_SHAP_XAI. It could never run
        in production: `render.yaml` installs requirements.txt only, so
        torch, shap and the GCN artifacts were absent from the web tier,
        and the flag shipped `false`. Every response the frontend has ever
        rendered came from the heuristic below.

        The RESPONSE SCHEMA is the contract and is unchanged — the key set
        the SPA reads (`dominant_factor`, `success_probability`,
        `shap_values`, plus `weak_topics` / `recommendation` added below)
        is byte-identical to before. `shap_values` keeps its name despite
        no longer having anything to do with SHAP: renaming it would break
        AdaptiveCodingPortal's radar chart for no gain. `source` stays too,
        so a client can still tell which engine answered.
        """
        features = TensorBuilder.build_user_feature_tensor(user, topic_name)

        time_score = round(features[0] * 100, 1)
        space_score = round(features[1] * 100, 1)
        logic_score = round(features[2] * 100, 1)
        recency_score = round(features[3] * 100, 1)

        if hlr_state < 0.50:
            dominant = 'Topic Recency'
        else:
            scores = {
                'Time Complexity': time_score,
                'Space Complexity': space_score,
                'Logic Accuracy': logic_score,
                'Topic Recency': recency_score,
            }
            dominant = max(scores, key=scores.get)

        payload = {
            'source': 'heuristic',
            'dominant_factor': dominant,
            'success_probability': round(logic_score * hlr_state, 1),
            'shap_values': [
                {'subject': 'Time Complexity', 'A': time_score, 'fullMark': 100},
                {'subject': 'Space Complexity', 'A': space_score, 'fullMark': 100},
                {'subject': 'Logic Accuracy', 'A': logic_score, 'fullMark': 100},
                {'subject': 'Topic Recency', 'A': recency_score, 'fullMark': 100},
            ],
        }

        # Actionable layer, on top of whichever engine produced the payload
        weak_topics, recommendation = self._build_recommendation(user, payload['dominant_factor'])
        payload['weak_topics'] = weak_topics
        payload['recommendation'] = recommendation
        return payload

    @staticmethod
    def _sample_case(question):
        """First case's stdin only — defensive against malformed JSON rows
        (hidden_test_cases has no schema enforcement at the DB layer)."""
        cases = question.hidden_test_cases
        if isinstance(cases, list) and cases and isinstance(cases[0], dict):
            return {"stdin": cases[0].get("stdin", "")}
        return None

class CodingOnboardingView(APIView):
    """
    POST /api/code/onboard/
    Saves the topics a user already knows so the GNN skips them.
    """
    permission_classes = [IsAuthenticated]

    # GR-149: one eligibility decision per language per request.
    @canonical_serving.per_request
    def post(self, request):
        known_topics = request.data.get('known_topics', [])
        # Learner-state mutation lives in the service under the profile
        # lock (§2.2) — onboarding's unconditional elo write would
        # otherwise race with a concurrent submission's Elo update.
        theta_guess = ProgressionService.apply_onboarding(
            user=request.user, known_topics=known_topics
        )
        return Response({"message": f"Onboarding complete! IRT Theta calibrated to {theta_guess:.2f}."})
    

class CodingPortalListView(APIView):
    """
    GET /api/coding-portals/
    Returns a list of all active global coding courses (e.g., DSA, OS).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        portals = CodingPortal.objects.filter(is_active=True)
        serializer = CodingPortalSerializer(portals, many=True)
        return Response(serializer.data)