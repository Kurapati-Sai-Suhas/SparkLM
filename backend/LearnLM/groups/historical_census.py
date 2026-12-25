"""
The GR-97 historical content census: what the bank holds that no reviewed,
evidence-bearing route produced (QP-G88). PREPARED, NOT RUN on production.

Production read access has not been authorized. This module and the
`historical_content_census` command exist so that, once it is, the census is
a reviewed, tested, read-only program with a fixed evidence format — not an
ad-hoc query written against a live database under time pressure.

── What it measures, per question ──────────────────────────────────────────

  * suite origin: EMPTY, LLM_UNVERIFIED (any case tagged by the retired
    generator), ORACLE_BACKED (every stored answer equals an agreeing Oracle
    execution of the CURRENT canonical reference), PARTLY_ORACLE_BACKED, or
    ORIGIN_UNKNOWN (cases nothing can trace — the untagged legacy suites of
    the writers active 2026-06-03 → 2026-08-11);
  * whether it is SERVABLE (the recommender's own rule, reproduced on the
    census connection: deliverable content, not structurally undeliverable,
    and NOT RETIRED or BLOCKED — `coding_views.NOT_SERVABLE_STATUSES`, pinned
    by a test; QP-G96 D96-06 added the status half, which the census had
    missed since D-core Phase 0 / GR-124) and whether it is TRUSTED. It does
    not apply the canonical-serving restriction (S10): a question whose
    activated canonical version is withheld while SPARKLM_CANONICAL_SERVING
    is off still reads `servable: true`. Production holds no activation until
    `activate_version` runs, and the census role is not granted
    `groups_versionactivation`;
  * statements that carry an Examples block (GR-99 candidates);
  * starters per language — present, never "certified" (the census certifies
    nothing in any language);
  * approvals, split into those that name a quality run AND a review
    (QP-G87) and those that do not (sizes GR-107's re-approval work);
  * how many remediation actions touched it.

── Read-only by construction ───────────────────────────────────────────────

Every statement is a SELECT; a test asserts it. The command additionally
refuses a production connection unless the owner's authorization flag is
given, and even then refuses one whose role holds any write privilege.
"""

import datetime
import pathlib
import re
from collections import Counter, defaultdict

from django.db.models import Count, Q

from groups import deliverability, provenance
from groups.models import (
    OracleExecution, Question, QuestionApproval, ReferenceSolution,
    RemediationAction,
)
from groups.question_artifact import REQUIRED_AGREEING_RUNS
from groups.utils import normalize_output

SCHEMA_VERSION = "historical-content-census/v1"
SCHEMA_PATH = (pathlib.Path(__file__).parent / "census_schemas"
               / "historical_content_census.v1.json")

#: The tag the retired legacy generator wrote (one definition: `pre_image`).
from groups.pre_image import SOURCE_LLM_UNVERIFIED_TAG  # noqa: E402

#: Statuses never served, recommended, run or graded. Restated, not imported:
#: `coding_views` pulls in the whole serving stack, and the census must stay a
#: small read-only program. A test pins it to `coding_views.
#: NOT_SERVABLE_STATUSES` (D96-06).
NOT_SERVABLE_STATUSES = (Question.STATUS_RETIRED, Question.STATUS_BLOCKED)

SUITE_ORIGINS = ("EMPTY", "LLM_UNVERIFIED", "ORACLE_BACKED",
                 "PARTLY_ORACLE_BACKED", "ORIGIN_UNKNOWN")

REQUIRED_TOP = ("schema_version", "generated_at", "target", "read_only",
                "summary", "questions")

#: Every row field and its JSON type(s). The schema file mirrors this; a test
#: holds them together.
ROW_FIELDS = {
    "question_id": (int,),
    "title": (str,),
    "status": (str,),
    "trust_state": (str,),
    "verified_language": (str,),
    "servable": (bool,),
    "placeholder": (bool,),
    "execution_contract_version": (str,),
    "case_count": (int,),
    "llm_unverified_cases": (int,),
    "untagged_cases": (int,),
    "oracle_backed_cases": (int,),
    "suite_origin": (str,),
    "canonical_reference_language": (str, type(None)),
    "approvals": (int,),
    "bound_approvals": (int,),
    "remediation_actions": (int,),
    "statement_has_examples": (bool,),
    "starter_languages": (list,),
}

#: Statement text that presents worked examples (GR-99): an "Example"
#: heading or an "Example 1:" style label.
_EXAMPLES = re.compile(r"<h\d[^>]*>\s*examples?\b|\bexample\s*\d*\s*:",
                       re.IGNORECASE)


def _oracle_backed(question, reference, executions):
    """How many stored answers equal an agreeing Oracle output."""
    if reference is None:
        return 0
    backed = 0
    for case in question.hidden_test_cases or []:
        if not isinstance(case, dict) or case.get("expected_output") is None:
            continue
        digest = provenance.case_identity(case.get("stdin", ""))
        outputs = executions.get((question.pk, reference.source_hash, digest))
        if not outputs:
            continue
        agreeing = Counter(outputs)
        if len(agreeing) != 1:
            continue
        output, runs = agreeing.most_common(1)[0]
        expected = provenance.output_identity(
            normalize_output(str(case["expected_output"])))
        if runs >= REQUIRED_AGREEING_RUNS and output == expected:
            backed += 1
    return backed


def _origin(case_count, tagged, backed):
    if case_count == 0:
        return "EMPTY"
    if tagged:
        return "LLM_UNVERIFIED"
    if backed == case_count:
        return "ORACLE_BACKED"
    if backed:
        return "PARTLY_ORACLE_BACKED"
    return "ORIGIN_UNKNOWN"


def collect(using, *, target):
    """The evidence document. SELECT statements only."""
    questions = list(Question.objects.using(using).order_by("pk"))

    deliverable = Question.objects.using(using).exclude(
        content__icontains=Question.PLACEHOLDER_MARKER).exclude(
        hidden_test_cases=[]).exclude(hidden_test_cases__isnull=True).exclude(
        status__in=NOT_SERVABLE_STATUSES)
    undeliverable = set(deliverability.undeliverable_ids(deliverable))
    servable = set(deliverable.values_list("pk", flat=True)) - undeliverable

    # Canonical = approved, active, unchanged (`ReferenceSolution.
    # is_canonical`, the property `oracle._canonical_candidates` uses), and
    # exactly one per question — applied in one query, not one per question.
    canonical = {}
    for reference in ReferenceSolution.objects.using(using).filter(
            is_active=True, review_state=ReferenceSolution.REVIEW_APPROVED):
        if reference.is_canonical:
            canonical.setdefault(reference.question_id, []).append(reference)
    canonical = {pk: rows[0] for pk, rows in canonical.items()
                 if len(rows) == 1}

    executions = defaultdict(list)
    for row in OracleExecution.objects.using(using).filter(
            status=OracleExecution.STATUS_SUCCESS).values_list(
            "question_id", "reference_source_hash", "case_digest",
            "output_digest"):
        executions[row[:3]].append(row[3])

    approvals = {row["question_id"]: row for row in
                 QuestionApproval.objects.using(using).values("question_id")
                 .annotate(total=Count("pk"),
                           bound=Count("pk", filter=Q(
                               quality_run__isnull=False,
                               review__isnull=False)))}
    actions = dict(RemediationAction.objects.using(using)
                   .values("question_id").annotate(total=Count("pk"))
                   .values_list("question_id", "total"))

    rows = []
    for question in questions:
        cases = question.hidden_test_cases if isinstance(
            question.hidden_test_cases, list) else []
        tagged = sum(1 for case in cases if isinstance(case, dict)
                     and case.get("source") == SOURCE_LLM_UNVERIFIED_TAG)
        untagged = sum(1 for case in cases if isinstance(case, dict)
                       and "source" not in case)
        reference = canonical.get(question.pk)
        backed = _oracle_backed(question, reference, executions)
        approval = approvals.get(question.pk, {})
        rows.append({
            "question_id": question.pk,
            "title": question.title or "",
            "status": question.status,
            "trust_state": question.trust_state,
            "verified_language": question.verified_language or "",
            "servable": question.pk in servable,
            "placeholder": Question.PLACEHOLDER_MARKER in (
                question.content or ""),
            "execution_contract_version": (
                question.execution_contract_version or ""),
            "case_count": len(cases),
            "llm_unverified_cases": tagged,
            "untagged_cases": untagged,
            "oracle_backed_cases": backed,
            "suite_origin": _origin(len(cases), tagged, backed),
            "canonical_reference_language": (
                reference.language if reference else None),
            "approvals": approval.get("total", 0),
            "bound_approvals": approval.get("bound", 0),
            "remediation_actions": actions.get(question.pk, 0),
            "statement_has_examples": bool(_EXAMPLES.search(
                question.content or "")),
            "starter_languages": sorted(
                language for language, source in
                (question.boilerplate_code or {}).items()
                if isinstance(source, str) and source.strip()),
        })

    trusted = Question.TRUST_ORACLE_VERIFIED
    summary = {
        "questions": len(rows),
        "by_suite_origin": {origin: sum(1 for r in rows
                                        if r["suite_origin"] == origin)
                            for origin in SUITE_ORIGINS},
        "servable": sum(r["servable"] for r in rows),
        "trusted": sum(r["trust_state"] == trusted for r in rows),
        "placeholders": sum(r["placeholder"] for r in rows),
        "servable_with_llm_unverified_cases": sum(
            r["servable"] and r["llm_unverified_cases"] > 0 for r in rows),
        "trusted_with_llm_unverified_cases": sum(
            r["trust_state"] == trusted and r["llm_unverified_cases"] > 0
            for r in rows),
        "servable_origin_unknown": sum(
            r["servable"] and r["suite_origin"] == "ORIGIN_UNKNOWN"
            for r in rows),
        "statements_with_examples": sum(
            r["statement_has_examples"] for r in rows),
        "approvals_without_bound_evidence": sum(
            r["approvals"] - r["bound_approvals"] for r in rows),
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.datetime.now(
            datetime.timezone.utc).isoformat(),
        "target": {key: target[key] for key in
                   ("database", "role", "is_production")},
        "read_only": True,
        "summary": summary,
        "questions": rows,
    }


def validate_evidence(doc):
    """Every way `doc` departs from the v1 evidence format — [] if none."""
    problems = []
    if not isinstance(doc, dict):
        return ["the evidence is not an object"]
    for key in REQUIRED_TOP:
        if key not in doc:
            problems.append(f"missing {key!r}")
    if problems:
        return problems
    if doc["schema_version"] != SCHEMA_VERSION:
        problems.append(f"schema_version is {doc['schema_version']!r}")
    if doc["read_only"] is not True:
        problems.append("read_only must be true")
    if not isinstance(doc["questions"], list):
        return problems + ["questions is not a list"]
    for index, row in enumerate(doc["questions"]):
        for field, kinds in ROW_FIELDS.items():
            if field not in row:
                problems.append(f"row {index}: missing {field!r}")
            elif not isinstance(row[field], kinds) or (
                    bool not in kinds and isinstance(row[field], bool)):
                problems.append(f"row {index}: {field!r} has the wrong type")
        if row.get("suite_origin") not in SUITE_ORIGINS:
            problems.append(f"row {index}: unknown suite_origin")
    if doc["summary"].get("questions") != len(doc["questions"]):
        problems.append("summary.questions does not match the rows")
    return problems
