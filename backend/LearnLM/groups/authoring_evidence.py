"""
Bound authoring evidence (QP-G87): quality-gate runs (GR-102) and recorded
reviews (GR-104).

ONE definition of "this evidence still describes this question", used by
`quality_gate --record`, `question_review`, `question_review_record`,
`question_approve` and `question_promote`. Five copies of that judgement
would drift, and the copy that drifts permissively is the one in front of
the trust write.

── What "bound" means here, precisely ──────────────────────────────────────

A quality run records a digest over everything the gate's verdict depends on:
the statement, every starter and wrapper, the execution contract, every
case's input, expected output and category label, the reference revision the
approval will rest on, and the gate's own thresholds. Approval and promotion
RECOMPUTE that digest from live state; any difference refuses. So a run
measured on another question, on an earlier suite, under another contract or
against another reference is refused by construction rather than by a list
of triggers someone has to keep complete.

── What it is not ──────────────────────────────────────────────────────────

Not cryptographic. The digests detect change; they do not prove who wrote a
row. Authenticity rests on database privilege: the quality run is inserted by
the oracle role, the review by the approval role, and neither the approver
nor the promoter can insert a quality run. Anyone holding the oracle role's
credentials could fabricate one. That boundary is stated, not hidden.

Reads only. Nothing in this module writes except `record_quality_run`, which
the recording command calls inside its own transaction on its own alias.
"""

import hashlib
import math
import re

from groups import execution_contract, provenance
from groups import hidden_test_quality as gate
from groups.hidden_tests import MIN_HIDDEN_TESTS
from groups.models import (
    QUALITY_BINDING_VERSION, QualityRun, QuestionReview,
)
from groups.question_artifact import (
    ARTIFACT_SCHEMA_VERSION, QualityOutcome, _frame, digest_of,
)
from groups.utils import normalize_output

#: Names the rules `hidden_test_quality.evaluate_suite` applies. Bumped when
#: those rules change, so a run measured under the old rules stops counting
#: instead of being reinterpreted under the new ones. The thresholds are
#: framed into the binding as well, so changing either number invalidates
#: every outstanding run even if nobody remembers to bump this.
#:
#: v2 since QP-G90 (Agent B, GR-120): how mutant kills are attributed
#: changed, so a v1 run measured something the gate no longer means.
QUALITY_POLICY_VERSION = "quality-gate/v2"

#: Outcomes a stored mutant result may carry. Anything else is malformed.
KNOWN_OUTCOMES = frozenset({gate.KILLED, gate.SURVIVED, gate.EQUIVALENT,
                            gate.NOT_APPLICABLE, gate.EXECUTION_ERROR})

#: Float comparison tolerance for re-derived kill rates. The rates are ratios
#: of small integers, so anything beyond this is a different number.
_RATE_TOLERANCE = 1e-9


# ═════════════════════════════════════════════════════════════
# Identities
# ═════════════════════════════════════════════════════════════

def _contract(question):
    """The declared contract, or "" when it is unknown (never a guess)."""
    try:
        return execution_contract.contract_version(question)
    except execution_contract.UnknownExecutionContract:
        return ""


def statement_digest(question):
    return digest_of([_frame("statement", question.content or "")])


def starter_digest(question):
    starters = question.boilerplate_code or {}
    wrappers = question.hidden_wrapper_code or {}
    frames = [_frame(f"starter:{language}", starters[language])
              for language in sorted(starters)]
    frames += [_frame(f"wrapper:{language}", wrappers[language])
               for language in sorted(wrappers)]
    return digest_of(frames)


def _case_frames(case):
    """
    One case: input, expected output and label, in a fixed order.

    The input is bound TWICE (binding v2, QP-G88 review finding F-07): by its
    normalised identity, which is how cases are matched and de-duplicated
    everywhere else, and byte-exact, because the gate executes the raw stdin.
    Under v1 a whitespace-only edit kept the binding while changing what a
    program reading raw input receives — the run then described a suite that
    no longer existed.
    """
    if not isinstance(case, dict):
        return [_frame("case_malformed", case)]
    expected = case.get("expected_output")
    return [
        _frame("case", provenance.case_identity(case.get("stdin", ""))),
        _frame("case_stdin_raw", case.get("stdin", "")),
        _frame("case_expected",
               provenance.output_identity(normalize_output(str(expected)))
               if expected is not None else None),
        _frame("case_category", str(case.get("category") or "").strip()),
    ]


def _suite_frames(question):
    """
    The suite IN STORED ORDER (binding v3, GR-112). v2 sorted the encoded
    cases, so a reordered suite kept its binding although the gate (and a
    learner) meets the cases in order: the first failing case is what a
    submission reports, and an order change is a content change.
    """
    cases = question.hidden_test_cases
    cases = cases if isinstance(cases, list) else []
    yield _frame("case_count", len(cases))
    for index, case in enumerate(cases):
        yield _frame("case_index", index)
        yield b"".join(_case_frames(case))


def suite_digest(question):
    return digest_of(_suite_frames(question))


def case_identities(question):
    cases = question.hidden_test_cases
    cases = cases if isinstance(cases, list) else []
    return [provenance.case_identity(case.get("stdin", ""))
            if isinstance(case, dict) else None for case in cases]


def harness_identity(question, reference):
    """
    The digest of the harness the gate's executions ran inside: the one that
    wraps code in the REFERENCE's language (GR-112). "" when there is no
    reference; `UNBUILDABLE:<error>` when the harness cannot be built — a
    question whose harness cannot be built is bound AS such, never skipped.
    """
    from groups import execution_identity

    language = (getattr(reference, "language", "") or "").strip().lower()
    if not language:
        return ""
    try:
        return execution_identity.harness_digest(question, language)
    except Exception as exc:                                 # noqa: BLE001
        return f"UNBUILDABLE:{type(exc).__name__}"


def grader_identity():
    """
    The digest of the code that builds harnesses AND compares output
    (`execution_identity.harness_generator_digest` covers the templates,
    `_build_executable`, `GradingService.grade`, `normalize_output` and the
    status machine). A comparator change stales every run (GR-112).
    """
    from groups import execution_identity

    return execution_identity.harness_generator_digest()


def binding_frames(question, reference):
    """
    Everything a quality verdict depends on, in the ONE order that defines
    binding version `QUALITY_BINDING_VERSION`.

    v3 (GR-112): the ordered case list, the harness of the reference
    language, the harness-generator/comparator digest and the execution
    contract version. The version row's pk is NOT a frame: content is bound,
    so the run is reusable exactly when what it measured is unchanged.
    """
    yield _frame("binding_version", QUALITY_BINDING_VERSION)
    yield _frame("question_id", question.pk)
    yield _frame("statement", statement_digest(question))
    yield _frame("starters", starter_digest(question))
    yield _frame("execution_contract_version", _contract(question))
    yield _frame("suite", suite_digest(question))
    yield _frame("harness", harness_identity(question, reference))
    yield _frame("grader", grader_identity())
    yield _frame("reference_id", reference.pk if reference else None)
    yield _frame("reference_language",
                 reference.language if reference else None)
    yield _frame("reference_source_hash",
                 reference.source_hash if reference else None)
    yield _frame("policy_version", QUALITY_POLICY_VERSION)
    yield _frame("tier1_required", float(gate.TIER1_REQUIRED_KILL_RATE))
    yield _frame("tier2_required", float(gate.TIER2_REQUIRED_KILL_RATE))
    yield _frame("case_floor", MIN_HIDDEN_TESTS)


def binding_digest(question, reference):
    return digest_of(binding_frames(question, reference))


def oracle_evidence_digest(artifact):
    """What the oracle proved, case by case — the artifact's evidence half."""
    frames = []
    for case in sorted(artifact.cases, key=lambda c: c.case_digest):
        frames += [_frame("case", case.case_digest),
                   _frame("oracle_output", case.oracle_output_digest),
                   _frame("agreeing_runs", case.agreeing_runs)]
    return digest_of(frames)


def spec_digest(raw_bytes):
    return hashlib.sha256(raw_bytes).hexdigest()


# ═════════════════════════════════════════════════════════════
# Quality runs (GR-102)
# ═════════════════════════════════════════════════════════════

#: Outcomes whose recorded reason a reviewer must be able to read: an
#: exclusion or an unmeasured mutant (QP-G88, review finding F-01).
_EXPLAINED = frozenset({gate.EQUIVALENT, gate.NOT_APPLICABLE,
                        gate.EXECUTION_ERROR})

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def mutant_source_digest(language, source):
    """The identity of one mutant's CONTENT, not just its name."""
    return hashlib.sha256(
        f"{language}\0{source}".encode("utf-8")).hexdigest()


def _result_rows(report, mutant_sources):
    """
    One row per mutant: name, tier, outcome, the digest of its SOURCE and,
    for an exclusion or an execution error, the recorded reason.

    The source digest is what makes a mutant comparable across runs: two runs
    on the same state that measured "t1-a" measured the same mutant only if
    their source digests agree (QP-G88, F-01).
    """
    rows = []
    for result in sorted(report.results, key=lambda r: (r.tier, r.identifier)):
        language, source = mutant_sources[result.identifier]
        rows.append({
            "identifier": result.identifier, "tier": result.tier,
            "outcome": result.outcome,
            "killed_by_case": result.killed_by_case,
            "source_sha256": mutant_source_digest(language, source),
            "detail": (str(result.detail or "")
                       if result.outcome in _EXPLAINED else ""),
        })
    return rows


def build_quality_run(question, reference, report, *, spec_bytes,
                      recorded_by_id, recorded_at, mutant_sources,
                      question_version=None):
    """
    The unsaved row for one gate execution. The caller saves it, on its own
    alias, inside its own transaction. `question_version` is the recorded
    version whose content was measured (GR-115); None only when the live
    content is not a recorded version, and such a run supports no approval.
    """
    from groups import pre_image

    return QualityRun(
        question_version=question_version,
        # Objects, not ids: assigning the question read through the
        # operator's alias binds the new row to THAT connection, so
        # `full_clean` validates every foreign key on the connection the row
        # is written through — not silently on `default` (found by the grant
        # minimality test, QP-G87).
        question=question,
        reference=reference,
        reference_source_hash=reference.source_hash or "",
        reference_language=reference.language or "",
        execution_contract_version=_contract(question),
        binding_version=QUALITY_BINDING_VERSION,
        binding_digest=binding_digest(question, reference),
        statement_digest=statement_digest(question),
        suite_digest=suite_digest(question),
        case_count=len(question.hidden_test_cases or []),
        case_identities=case_identities(question),
        question_state_digest=pre_image.live_digest(question),
        spec_digest=spec_digest(spec_bytes),
        policy_version=QUALITY_POLICY_VERSION,
        mutant_results=_result_rows(report, mutant_sources),
        tier1_kill_rate=report.tier1_kill_rate,
        tier2_kill_rate=report.tier2_effective_kill_rate,
        blockers=sorted(str(blocker) for blocker in report.blockers),
        verdict=(QualityRun.VERDICT_PASS if report.verdict == gate.PASS
                 else QualityRun.VERDICT_FAIL),
        recorded_by_id=recorded_by_id,
        recorded_at=recorded_at,
    )


def _rederive(results):
    """
    (tier1_rate, tier2_rate, problems) recomputed from stored results, under
    exactly the gate's own rules (`_summarise_tier` and the two tier rules).
    """
    problems = []
    if not isinstance(results, list) or not results:
        return None, None, ["the run records no mutant results: a missing "
                            "mutation campaign is not a pass"]

    seen = set()
    counts = {1: dict.fromkeys(KNOWN_OUTCOMES, 0),
              2: dict.fromkeys(KNOWN_OUTCOMES, 0)}
    for index, row in enumerate(results, start=1):
        if not isinstance(row, dict):
            problems.append(f"mutant result {index} is not an object")
            continue
        identifier, tier, outcome = (row.get("identifier"), row.get("tier"),
                                     row.get("outcome"))
        if not isinstance(identifier, str) or not identifier.strip():
            problems.append(f"mutant result {index} has no identifier")
            continue
        if identifier in seen:
            problems.append(f"mutant {identifier!r} is recorded twice")
        seen.add(identifier)
        if tier not in (1, 2) or isinstance(tier, bool):
            problems.append(f"mutant {identifier!r} has tier {tier!r}")
            continue
        if outcome not in KNOWN_OUTCOMES:
            problems.append(f"mutant {identifier!r} has outcome {outcome!r}")
            continue
        if not _HEX64.match(str(row.get("source_sha256") or "")):
            problems.append(f"mutant {identifier!r} records no source "
                            f"digest: it cannot be compared across runs")
            continue
        counts[tier][outcome] += 1

    if problems:
        return None, None, problems

    tier1, tier2 = counts[1], counts[2]
    if sum(tier1.values()) == 0:
        problems.append("no Tier-1 mutant was measured: a missing curated "
                        "mutation campaign is not a pass")
    if sum(tier2.values()) == 0:
        problems.append("no Tier-2 mutant was measured: an unmeasured kill "
                        "rate is not a satisfied one")
    errors = tier1[gate.EXECUTION_ERROR] + tier2[gate.EXECUTION_ERROR]
    if errors:
        problems.append(f"{errors} mutant(s) could not be executed; an "
                        f"unmeasured mutant is never a pass")

    denominator1 = tier1[gate.KILLED] + tier1[gate.SURVIVED] + tier1[gate.EQUIVALENT]
    rate1 = (tier1[gate.KILLED] / denominator1) if denominator1 else None
    denominator2 = tier2[gate.KILLED] + tier2[gate.SURVIVED]
    rate2 = (tier2[gate.KILLED] / denominator2) if denominator2 else None
    if denominator1 == 0 and sum(tier1.values()):
        problems.append("every Tier-1 mutant was excluded; nothing was "
                        "measured")
    if denominator2 == 0 and sum(tier2.values()):
        problems.append("every Tier-2 mutant was excluded; nothing was "
                        "measured")
    return rate1, rate2, problems


def _same_rate(stored, derived):
    if stored is None or derived is None:
        return stored is None and derived is None
    return math.isclose(float(stored), derived, abs_tol=_RATE_TOLERANCE)


def outcome_of(run):
    """The QualityOutcome an artifact digests — read from the RUN only."""
    if run is None:
        return QualityOutcome()
    results = run.mutant_results if isinstance(run.mutant_results, list) else []
    return QualityOutcome(
        tier1_kill_rate=run.tier1_kill_rate,
        tier2_kill_rate=run.tier2_kill_rate,
        blockers=tuple(sorted(str(b) for b in (run.blockers or ()))),
        mutant_identifiers=tuple(sorted(
            str(row.get("identifier")) for row in results
            if isinstance(row, dict))),
    )


def quality_run_problems(run, question, reference):
    """
    Every reason `run` is not usable evidence for `question` as it stands
    now, against `reference` — [] means bound and passing.

    Fails CLOSED: a missing run, a run for another question, a malformed or
    partial record, a missing mutation campaign, numbers that disagree with
    their own results, and any binding drift are all refusals.
    """
    if run is None:
        return ["no recorded quality run: run `quality_gate --record` and "
                "supply the run it prints (a hand-written report is not "
                "accepted)"]

    problems = []
    if run.question_id != question.pk:
        return [f"quality run {run.pk} measured question {run.question_id}, "
                f"not {question.pk}"]
    if run.binding_version != QUALITY_BINDING_VERSION:
        problems.append(
            f"quality run {run.pk} was bound under binding v"
            f"{run.binding_version}; this code binds v"
            f"{QUALITY_BINDING_VERSION}. Re-run the gate.")
    if run.policy_version != QUALITY_POLICY_VERSION:
        problems.append(
            f"quality run {run.pk} applied policy {run.policy_version!r}; the "
            f"gate now applies {QUALITY_POLICY_VERSION!r}. Re-run the gate.")

    if reference is None:
        problems.append("the question has no canonical reference to bind "
                        "the quality run to")
    else:
        if run.reference_id != reference.pk:
            problems.append(
                f"quality run {run.pk} was bound to reference "
                f"{run.reference_id}; the canonical reference is now "
                f"{reference.pk}")
        elif run.reference_source_hash != (reference.source_hash or ""):
            problems.append(
                f"reference {reference.pk} has changed since quality run "
                f"{run.pk} was measured")
        if run.reference_language != (reference.language or ""):
            problems.append(
                f"quality run {run.pk} was bound to a "
                f"{run.reference_language!r} reference; the canonical one is "
                f"{reference.language!r}")

    if run.binding_digest != binding_digest(question, reference):
        drift = []
        if run.statement_digest != statement_digest(question):
            drift.append("the statement")
        if run.suite_digest != suite_digest(question):
            drift.append(f"the hidden-test suite ({run.case_count} case(s) "
                         f"measured, {len(question.hidden_test_cases or [])} "
                         f"now)")
        if run.execution_contract_version != _contract(question):
            drift.append(f"the execution contract "
                         f"({run.execution_contract_version!r} measured, "
                         f"{_contract(question)!r} now)")
        problems.append(
            f"STALE QUALITY RUN: quality run {run.pk} no longer describes this "
            f"question — "
            + (", ".join(drift) if drift
               else "its starters, wrappers or reference")
            + " changed since it was measured. Re-run the gate.")

    problems.extend(run_result_problems(run))
    return problems


def run_result_problems(run):
    """
    What a run's OWN record says against it, whatever it measured: a
    malformed or incomplete campaign (GR-120: an unmeasured mutant is never
    a pass), rates that disagree with the results, blockers, a non-PASS
    verdict. Shared by the legacy and the canonical branch.
    """
    problems = []
    rate1, rate2, result_problems = _rederive(run.mutant_results)
    problems.extend(result_problems)
    if not result_problems:
        if not (_same_rate(run.tier1_kill_rate, rate1)
                and _same_rate(run.tier2_kill_rate, rate2)):
            problems.append(
                f"quality run {run.pk} records kill rates "
                f"{run.tier1_kill_rate}/{run.tier2_kill_rate} but its own "
                f"results give {rate1}/{rate2}; the record is inconsistent")

    if not isinstance(run.blockers, list):
        problems.append(f"quality run {run.pk} has malformed blockers")
    elif run.blockers:
        problems.append(f"quality run {run.pk} recorded "
                        f"{len(run.blockers)} gate blocker(s)")
    if run.verdict != QualityRun.VERDICT_PASS:
        problems.append(f"quality run {run.pk} did not pass "
                        f"(verdict {run.verdict})")
    elif not outcome_of(run).passed:
        problems.append(f"quality run {run.pk} says PASS but its rates do "
                        f"not meet the thresholds")
    return problems


def campaign_problems(run, *, using):
    """
    Every way `run` disagrees with the OTHER runs recorded on the same state
    — [] if it is consistent with all of them (QP-G88, review finding F-01).

    The defect: the binding names what was measured, not which mutants. An
    operator could record a FAIL run whose hard mutant survived, then a PASS
    run with only easy mutants, on the identical binding — and cite the PASS.
    Two rules close that:

    * no dropping: every mutant (by name AND source digest) any run on this
      binding measured must appear in the cited run;
    * no disagreement: the same mutant on the same state must have the same
      outcome in every run. Different outcomes mean nondeterminism or a
      manipulated record; either way the evidence is not usable.

    A mutant the cited run ADDS is fine: a stronger campaign is welcome.
    """
    if run is None:
        return []
    mine = {(row.get("identifier"), row.get("source_sha256")): row.get(
        "outcome") for row in (run.mutant_results or [])
        if isinstance(row, dict)}
    problems = []
    others = (QualityRun.objects.using(using)
              .filter(question_id=run.question_id,
                      binding_digest=run.binding_digest)
              .exclude(pk=run.pk).order_by("pk"))
    for other in others:
        for row in other.mutant_results or []:
            if not isinstance(row, dict):
                continue
            key = (row.get("identifier"), row.get("source_sha256"))
            if key not in mine:
                problems.append(
                    f"quality run {other.pk} measured mutant {key[0]!r} on "
                    f"this same state, and quality run {run.pk} omits it: a "
                    f"passing run may not drop a measured mutant")
            elif mine[key] != row.get("outcome"):
                problems.append(
                    f"mutant {key[0]!r} was {row.get('outcome')} in quality "
                    f"run {other.pk} and {mine[key]} in quality run {run.pk} "
                    f"on the same state: the evidence disagrees with itself")
    return problems


def rejection_problems(question, artifact_digest, *, using):
    """
    A recorded REJECT of this exact artifact blocks it (QP-G88, review
    finding F-02). Before, another reviewer's ACCEPT simply outvoted it, and a
    REJECT recorded after approval stopped nothing. A rejection is resolved by
    changing the artifact — which changes its digest — not by finding a
    different reviewer.
    """
    rejected = (QuestionReview.objects.using(using)
                .filter(question_id=question.pk,
                        artifact_digest=artifact_digest,
                        decision=QuestionReview.DECISION_REJECT)
                .order_by("pk"))
    return [f"review {review.pk} (user {review.reviewer_id}) REJECTED this "
            f"exact artifact: {review.findings.strip()[:200]}. Change the "
            f"artifact to address it; another reviewer's ACCEPT does not "
            f"override a rejection." for review in rejected]


# ═════════════════════════════════════════════════════════════
# GR-115: the exact version, and the educational stage
# ═════════════════════════════════════════════════════════════

#: Advisory-lock namespace shared with the EducationalReview INSERT trigger
#: (migration 0065). Publication and promotion hold it for the version they
#: act on, so a REJECT/REVISE either commits first (and is seen) or waits.
EDUCATIONAL_LOCK_NAMESPACE = 47033


def same_content_version_ids(version_id, *, using):
    """
    `version_id` and every other version of the same question with the same
    content digest, ascending. An educational REJECT/REVISE judges CONTENT:
    reverting to byte-identical content under a new version number must not
    escape it (QP-G90 review D-02), as a technical REJECT of an artifact
    digest already cannot.
    """
    from groups.models import QuestionVersion

    if version_id is None:
        return []
    row = (QuestionVersion.objects.using(using).filter(pk=version_id)
           .values("question_id", "digest").first())
    if row is None:
        return [version_id]
    return sorted(set(QuestionVersion.objects.using(using)
                      .filter(question_id=row["question_id"],
                              digest=row["digest"])
                      .values_list("pk", flat=True)) | {version_id})


def lock_version_for_educational_review(version_id, *, using):
    """
    Serialise with EducationalReview inserts (0065 locks the reviewed
    version) on `version_id` AND its identical-content siblings, in
    ascending order, since a REJECT of any of them blocks this one.
    """
    from django.db import connections

    if version_id is None:
        return
    with connections[using].cursor() as cursor:
        for sibling in same_content_version_ids(version_id, using=using):
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                           [EDUCATIONAL_LOCK_NAMESPACE, int(sibling)])


def live_version(question, *, using):
    """The recorded version the question's live content IS, or None."""
    from groups import question_versions

    return question_versions.bound_version(question, using=using)


def educational_problems(version_id, *, using, require_accept=False,
                         approver_id=None, technical_reviewer_id=None):
    """
    GR-115: an EducationalReview REJECT or REVISE of THIS exact version —
    or of any version of the question with byte-identical content (review
    D-02) — blocks approval, promotion and publication of it; only NEW
    content, reviewed again, resolves it. `require_accept` (owner default
    D4, for canonical PIPELINE versions) additionally demands an ACCEPT of
    this exact version whose rubric affirms every key. Separate from
    QuestionReview: neither substitutes for the other.

    Three distinct people (GR-153, owner policy QP-G94): the approver
    (`approver_id`) and the technical reviewer the approval rests on
    (`technical_reviewer_id`) may not have recorded ANY educational review
    of this content; with `review_problems`' reviewer != approver rule, the
    technical reviewer, the educational reviewer and the approver are
    three different accounts. Refused, never weakened.
    """
    from groups.models import EducationalReview

    if version_id is None:
        return []
    reviews = list(EducationalReview.objects.using(using)
                   .filter(version_id=version_id).order_by("pk"))
    blocking = (EducationalReview.objects.using(using)
                .filter(version_id__in=same_content_version_ids(
                            version_id, using=using),
                        decision__in=(EducationalReview.DECISION_REJECT,
                                      EducationalReview.DECISION_REVISE))
                .order_by("pk"))
    problems = [
        f"educational review {review.pk} (user {review.reviewer_id}) "
        f"decided {review.decision} on version {review.version_id}"
        f"{'' if review.version_id == version_id else ' (identical content)'}"
        f": {(review.notes or '').strip()[:200]}. A {review.decision} blocks "
        f"this content (GR-115); change the content, create a new version, "
        f"have it reviewed, and approve that one."
        for review in blocking]
    if approver_id is not None:
        # Four eyes across the two stages (QP-G90 review D-03): whoever
        # recorded the educational review of this content does not approve
        # it, whichever of the two was recorded first.
        problems.extend(
            f"user {approver_id} recorded educational review {review.pk} of "
            f"version {review.version_id}; the approver must be a different "
            f"person from the educational reviewer"
            for review in EducationalReview.objects.using(using).filter(
                version_id__in=same_content_version_ids(version_id,
                                                        using=using),
                reviewer_id=approver_id).order_by("pk"))
    if technical_reviewer_id is not None:
        problems.extend(
            f"user {technical_reviewer_id} recorded the technical review "
            f"this rests on AND educational review {review.pk} of version "
            f"{review.version_id}; the technical reviewer, the educational "
            f"reviewer and the approver must be three different people "
            f"(GR-153)"
            for review in EducationalReview.objects.using(using).filter(
                version_id__in=same_content_version_ids(version_id,
                                                        using=using),
                reviewer_id=technical_reviewer_id).order_by("pk"))
    if require_accept and not problems:
        complete = [review for review in reviews
                    if review.decision == EducationalReview.DECISION_ACCEPT
                    and all((review.rubric or {}).get(key) is True
                            for key in EducationalReview.RUBRIC_KEYS)]
        if not complete:
            problems.append(
                f"version {version_id} has no educational ACCEPT with a "
                f"complete rubric {list(EducationalReview.RUBRIC_KEYS)}; a "
                f"canonical version is not promoted without one (D4).")
    return problems


def current_canonical_version(question, using="default"):
    """
    The canonical version that is current for `question`: the latest
    VersionActivation's version when one exists (None when that activation
    selected legacy content), else the newest PIPELINE version. None for a
    question with no canonical version. Agrees with
    `trust_derivation.current_version_id` (QP-G90 review D-10).
    """
    from groups.models import QuestionVersion, VersionActivation

    activation = (VersionActivation.objects.using(using)
                  .filter(question_id=question.pk)
                  .order_by("-created_at", "-pk").first())
    if activation is not None:
        if activation.version_id is None:
            return None
        return QuestionVersion.objects.using(using).get(
            pk=activation.version_id)
    return (QuestionVersion.objects.using(using)
            .filter(question_id=question.pk,
                    origin=QuestionVersion.ORIGIN_PIPELINE)
            .order_by("-number").first())


def _is_canonical(version):
    from groups.models import QuestionVersion

    return version is not None and \
        version.origin == QuestionVersion.ORIGIN_PIPELINE


def evidence_version_problems(version, run, review):
    """The run and the review must name exactly `version` (GR-115)."""
    if version is None:
        return []
    problems = []
    if run is not None and run.question_version_id != version.pk:
        problems.append(
            f"quality run {run.pk} measured "
            + (f"version {run.question_version_id}"
               if run.question_version_id else "no recorded version")
            + f", not version {version.number} (id {version.pk}) being "
              f"approved. Re-run the gate on version {version.number}.")
    if review is not None and review.question_version_id != version.pk:
        problems.append(
            f"review {review.pk} covered "
            + (f"version {review.question_version_id}"
               if review.question_version_id else "no recorded version")
            + f", not version {version.number} (id {version.pk}). Re-review "
              f"on version {version.number}.")
    return problems


def approval_version_problems(approval, question, *, using):
    """
    Every GR-115 reason `approval` does not bind what would be promoted or
    published. Fails closed on a pre-GR-115 approval (no version): it is
    KEPT, never rewritten, and never grandfathered.
    """
    from groups.models import QuestionVersion

    live = live_version(question, using=using)
    target = (f"version {live.number}" if live is not None else
              "a recorded version (snapshot the question first)")
    if approval.question_version_id is None:
        return [f"approval {approval.pk} predates version binding (GR-115) "
                f"and names no QuestionVersion; it is kept but cannot be "
                f"promoted or published. Re-review and re-approve on "
                f"{target}."]
    version = (QuestionVersion.objects.using(using)
               .filter(pk=approval.question_version_id).first())
    if version is None or version.question_id != question.pk:
        return [f"approval {approval.pk} names version "
                f"{approval.question_version_id}, which is not a version of "
                f"question {question.pk}"]
    problems = []
    if _is_canonical(version):
        latest = current_canonical_version(question, using=using)
        if latest is None:
            problems.append(
                f"STALE APPROVAL: approval {approval.pk} vouches for "
                f"canonical version {version.number} (id {version.pk}), but "
                f"no canonical version is current for question "
                f"{question.pk} (the latest activation selected legacy "
                f"content).")
        elif latest.pk != version.pk:
            problems.append(
                f"STALE APPROVAL: approval {approval.pk} vouches for "
                f"canonical version {version.number} (id {version.pk}), but "
                f"the current canonical version is {latest.number} (id "
                f"{latest.pk}). A new version needs its own review and "
                f"approval (GR-115, D1).")
    elif live is None or live.pk != version.pk:
        problems.append(
            f"STALE APPROVAL: approval {approval.pk} vouches for version "
            f"{version.number} (id {version.pk}), but the live content is "
            + (f"version {live.number} (id {live.pk})" if live else
               "not a recorded version")
            + f". Re-review and re-approve on {target}.")
    problems.extend(educational_problems(
        version.pk, using=using, require_accept=_is_canonical(version),
        approver_id=approval.approved_by_id,
        technical_reviewer_id=approval_technical_reviewer_id(approval,
                                                            using=using)))
    return problems


def approval_technical_reviewer_id(approval, *, using):
    """The account whose technical review `approval` rests on: the
    recorded review's reviewer (the approval's `reviewed_by` copies it at
    approval time), or None for a pre-QP-G87 approval with neither."""
    if approval.review_id is not None:
        reviewer = (QuestionReview.objects.using(using)
                    .filter(pk=approval.review_id)
                    .values_list("reviewer_id", flat=True).first())
        if reviewer is not None:
            return reviewer
    return approval.reviewed_by_id


# ═════════════════════════════════════════════════════════════
# GR-153 (QP-G94): three distinct people, checked when a judgement is
# RECORDED. Promotion and publication re-check through
# `approval_version_problems` -> `educational_problems`.
# ═════════════════════════════════════════════════════════════

def technical_review_separation_problems(version_id, reviewer_id, *, using):
    """
    Why `reviewer_id` may not record a technical ACCEPT of this content
    (any version with the same content digest): they recorded an
    educational review of it, or approved it. An objection (REJECT) is
    never refused on these grounds: refusing it could only weaken.
    """
    from groups.models import EducationalReview, QuestionApproval

    if version_id is None:
        return []
    same = same_content_version_ids(version_id, using=using)
    problems = [
        f"user {reviewer_id} recorded educational review {review.pk} of "
        f"version {review.version_id}; the technical reviewer must be a "
        f"different person from the educational reviewer (GR-153: three "
        f"distinct people)"
        for review in EducationalReview.objects.using(using).filter(
            version_id__in=same, reviewer_id=reviewer_id).order_by("pk")]
    problems += [
        f"user {reviewer_id} approved this content (approval "
        f"{approval.pk}); the technical reviewer must be a different person "
        f"from the approver (GR-153: three distinct people)"
        for approval in QuestionApproval.objects.using(using).filter(
            question_version_id__in=same,
            approved_by_id=reviewer_id).order_by("pk")]
    return problems


def educational_review_separation_problems(version_id, reviewer_id, *,
                                           using):
    """
    Why `reviewer_id` may not record an educational ACCEPT of this content:
    they recorded a technical review (QuestionReview) bound to it. (The
    approver is refused for every decision already, QP-G90 D-03.)
    """
    if version_id is None:
        return []
    same = same_content_version_ids(version_id, using=using)
    return [
        f"user {reviewer_id} recorded technical review {review.pk} "
        f"({review.decision}) of version {review.question_version_id}; the "
        f"educational reviewer must be a different person from the "
        f"technical reviewer (GR-153: three distinct people)"
        for review in QuestionReview.objects.using(using).filter(
            question_version_id__in=same,
            reviewer_id=reviewer_id).order_by("pk")]


# ═════════════════════════════════════════════════════════════
# What an approval rests on, re-validated (promotion and publication)
# ═════════════════════════════════════════════════════════════

def approval_evidence_problems(approval, question, reference, quality, *,
                               using):
    """
    (run, problems) for the quality run and review `approval` names, checked
    against live state. ONE function for `question_promote` and
    `question_status --to PUBLISHED`, so the two acts that make a question
    count can never disagree about what an approval rests on.

    Fails CLOSED on a pre-QP-G87 approval: one with no recorded quality run
    or no recorded review rests on a typed verdict and a self-review, and is
    refused rather than grandfathered.
    """
    problems = []
    if approval.quality_run_id is None:
        problems.append(
            f"approval {approval.pk} names no recorded quality run; its "
            f"quality verdict cannot be traced to a measurement. Record the "
            f"gate (quality_gate --record), review and re-approve.")
    if approval.review_id is None:
        problems.append(
            f"approval {approval.pk} names no recorded review; an "
            f"independent review must be recorded (question_review_record) "
            f"and the artifact re-approved.")
    if problems:
        return None, problems

    run = QualityRun.objects.using(using).filter(
        pk=approval.quality_run_id).first()
    problems.extend(quality_run_problems(run, question, reference))
    problems.extend(campaign_problems(run, using=using))
    problems.extend(rejection_problems(question, approval.artifact_digest,
                                       using=using))
    if run is not None and outcome_of(run) != quality:
        problems.append(
            f"approval {approval.pk} froze a quality verdict that is not the "
            f"one quality run {run.pk} recorded; the approval's quality "
            f"evidence has been substituted.")

    review = QuestionReview.objects.using(using).filter(
        pk=approval.review_id).first()
    problems.extend(review_problems(
        review, question=question, reference=reference,
        artifact_digest=approval.artifact_digest, run=run,
        approver_id=approval.approved_by_id))

    # GR-115: the exact version, its run and review, and no educational
    # objection to it.
    version_problems = approval_version_problems(approval, question,
                                                 using=using)
    problems.extend(version_problems)
    if approval.question_version_id is not None:
        from groups.models import QuestionVersion

        version = (QuestionVersion.objects.using(using)
                   .filter(pk=approval.question_version_id).first())
        problems.extend(evidence_version_problems(version, run, review))
    return run, problems


# ═════════════════════════════════════════════════════════════
# Recorded reviews (GR-104)
# ═════════════════════════════════════════════════════════════

def review_identity(question, artifact):
    """The denormalised identity columns a review records beside the digest."""
    return {
        "statement_digest": statement_digest(question),
        "starter_digest": starter_digest(question),
        "execution_contract_version": artifact.execution_contract_version,
        "suite_digest": suite_digest(question),
        "oracle_evidence_digest": oracle_evidence_digest(artifact),
    }


def review_problems(review, *, question, reference, artifact_digest, run,
                    approver_id, schema_version=ARTIFACT_SCHEMA_VERSION):
    """
    Every reason `review` cannot support an approval of `artifact_digest` —
    [] means it can.

    `approver_id` is the account about to approve (or, at promotion, the one
    that did). The reviewer must be a different account: an approval does not
    substitute for a review, and a review does not substitute for itself.
    """
    if review is None:
        return ["no recorded review: an independent reviewer must record one "
                "with `question_review_record` before approval"]
    if review.question_id != question.pk:
        return [f"review {review.pk} is of question {review.question_id}, "
                f"not {question.pk}"]

    problems = []
    if review.decision != QuestionReview.DECISION_ACCEPT:
        problems.append(f"review {review.pk} REJECTED this artifact: "
                        f"{review.findings.strip()[:200]}")
    if review.artifact_schema_version != schema_version:
        problems.append(
            f"review {review.pk} was made under artifact schema "
            f"v{review.artifact_schema_version}; this code computes "
            f"v{schema_version}")
    if review.artifact_digest != artifact_digest:
        problems.append(
            f"STALE REVIEW: review {review.pk} covered artifact "
            f"{review.artifact_digest}, but the artifact is now "
            f"{artifact_digest}. Something it reviewed has changed; it must "
            f"be reviewed again.")
    if run is None or review.quality_run_id != run.pk:
        problems.append(
            f"review {review.pk} rests on quality run {review.quality_run_id}, "
            f"not {run.pk if run else 'none'}")
    if reference is not None and (
            review.reference_id != reference.pk
            or review.reference_source_hash != (reference.source_hash or "")):
        problems.append(
            f"review {review.pk} covered reference {review.reference_id}; the "
            f"canonical reference is now {reference.pk} at another revision"
            if review.reference_id != reference.pk else
            f"reference {reference.pk} has changed since review {review.pk}")
    if approver_id is not None and review.reviewer_id == approver_id:
        problems.append(
            f"review {review.pk} was recorded by the approving account "
            f"(user {approver_id}). Approval requires an independent "
            f"reviewer; an approval cannot stand in for a review.")
    return problems



# ═════════════════════════════════════════════════════════════
# QP-G91 (S8, GR-129): the CANONICAL branch of the same chain
# ═════════════════════════════════════════════════════════════
#
# One canonical QuestionVersion carried through the official commands. The
# rows are the SAME models (QualityRun, QuestionReview, QuestionApproval,
# OracleExecution) and the same rules (GR-102/104/110/112/115/120/121); what
# differs is WHAT is bound: the version's immutable spec and bindings
# instead of the question's legacy columns.

#: The wire contract every canonical run binds (owner default D7).
CANONICAL_CONTRACT = "canonical-1"


def canonical_spec(version, *, using):
    """(spec, problems) for a version that must be canonical."""
    from groups import question_versions
    from groups.models import QuestionVersion

    if version is None:
        return None, ["no such version"]
    spec, problem = question_versions.spec_for(version, using)
    if version.origin != QuestionVersion.ORIGIN_PIPELINE or spec is None:
        return None, [problem or (
            f"version {version.pk} is a {version.origin} version, not a "
            f"canonical one; use the legacy chain (no --version) for it")]
    return spec, []


def canonical_version_problems(version, *, using):
    """
    The version must be the question's CURRENT canonical version: evidence
    for a superseded version can never be approved (D1), so it is refused
    before anything is executed or written.
    """
    from groups.models import Question

    question = Question.objects.using(using).get(pk=version.question_id)
    current = current_canonical_version(question, using=using)
    if current is None:
        return [f"STALE VERSION: no canonical version is current for "
                f"question {question.pk} (the latest activation selected "
                f"legacy content)"]
    if current.pk != version.pk:
        return [f"STALE VERSION: version {version.number} (id {version.pk}) "
                f"is stale: superseded by version {current.number} (id "
                f"{current.pk}); a new version needs its own evidence, "
                f"review and approval (GR-115, D1)"]
    return []


def canonical_statement_digest(spec):
    return digest_of([_frame("statement", spec.statement)])


def _canonical_suite_frames(spec):
    """The cases IN SPEC ORDER (GR-112), as the harness receives them."""
    from groups import canonical_grading as grading

    yield _frame("case_count", len(spec.cases))
    for index, case in enumerate(spec.cases):
        yield _frame("case_index", index)
        yield _frame("case_id", case.id)
        yield _frame("case_stdin_wire", grading.stdin_for(spec, case))
        yield _frame("case_expected", case.expected)
        yield _frame("case_categories", list(case.categories))


def canonical_binding_frames(version, spec, reference, runtime_identity, *,
                             using):
    """
    Everything a CANONICAL quality verdict depends on (binding v3, GR-112),
    in one fixed order: the contract `canonical-1`, the graded-spec digest,
    the statement, the ORDERED suite, the reference language's starter and
    harness artifacts and its per-language generator digest, the grader
    (comparator + status machine) digest, the reference revision, the
    runtime the mutants ran on, the gate policy and thresholds. Content
    only — the version pk is bound by the run's FK, compared separately.
    """
    from groups import canonical_grading as grading
    from groups import question_versions
    from groups.canonical import bindings

    language = getattr(reference, "language", "") or ""
    yield _frame("binding_version", QUALITY_BINDING_VERSION)
    yield _frame("question_id", version.question_id)
    yield _frame("contract", CANONICAL_CONTRACT)
    yield _frame("graded_spec", spec.graded_digest())
    yield _frame("statement", canonical_statement_digest(spec))
    yield _frame("suite", digest_of(_canonical_suite_frames(spec)))
    yield _frame("reference_language", language or None)
    for role in ("starter", "harness"):
        content = question_versions.version_artifact(version, role, language,
                                                     using) if language \
            else None
        yield _frame(f"binding_{role}",
                     None if content is None
                     else hashlib.sha256(content.encode("utf-8")).hexdigest())
    try:
        generator = bindings.generator_digest(language) if language else None
    except Exception as exc:                                 # noqa: BLE001
        generator = f"UNBUILDABLE:{type(exc).__name__}"
    yield _frame("generator", generator)
    yield _frame("grader", grading.grader_digest())
    yield _frame("reference_id", reference.pk if reference else None)
    yield _frame("reference_source_hash",
                 reference.source_hash if reference else None)
    yield _frame("runtime_identity",
                 getattr(runtime_identity, "identity_digest", None))
    yield _frame("policy_version", QUALITY_POLICY_VERSION)
    yield _frame("tier1_required", float(gate.TIER1_REQUIRED_KILL_RATE))
    yield _frame("tier2_required", float(gate.TIER2_REQUIRED_KILL_RATE))
    yield _frame("case_floor", MIN_HIDDEN_TESTS)


def canonical_binding_digest(version, spec, reference, runtime_identity, *,
                             using):
    return digest_of(canonical_binding_frames(
        version, spec, reference, runtime_identity, using=using))


def build_canonical_quality_run(version, spec, reference, runtime_identity,
                                report, *, spec_bytes, recorded_by_id,
                                recorded_at, mutant_sources, using):
    """The unsaved canonical QualityRun row; the caller saves it."""
    from groups import pre_image
    from groups.models import Question

    question = Question.objects.using(using).get(pk=version.question_id)
    return QualityRun(
        question_version=version, question=question, reference=reference,
        runtime_identity=runtime_identity,
        reference_source_hash=reference.source_hash or "",
        reference_language=reference.language or "",
        execution_contract_version=CANONICAL_CONTRACT,
        binding_version=QUALITY_BINDING_VERSION,
        binding_digest=canonical_binding_digest(
            version, spec, reference, runtime_identity, using=using),
        statement_digest=canonical_statement_digest(spec),
        suite_digest=spec.suite_digest(),
        case_count=len(spec.cases),
        case_identities=[case.id for case in spec.cases],
        question_state_digest=pre_image.live_digest(question),
        spec_digest=spec_digest(spec_bytes),
        policy_version=QUALITY_POLICY_VERSION,
        mutant_results=_result_rows(report, mutant_sources),
        tier1_kill_rate=report.tier1_kill_rate,
        tier2_kill_rate=report.tier2_effective_kill_rate,
        blockers=sorted(str(blocker) for blocker in report.blockers),
        verdict=(QualityRun.VERDICT_PASS if report.verdict == gate.PASS
                 else QualityRun.VERDICT_FAIL),
        recorded_by_id=recorded_by_id, recorded_at=recorded_at)


def canonical_quality_run_problems(run, version, spec, reference, *, using):
    """
    Every reason `run` is not usable canonical quality evidence for exactly
    `version` against `reference` NOW — [] means bound and passing. Fails
    closed: another question or VERSION (a run for one version never
    approves another), a legacy run, a v2 run, another policy, another
    reference, no runtime, any binding drift (suite, statement, binding,
    generator, grader, runtime), an incomplete or inconsistent campaign
    (GR-120), and a reference language no longer CERTIFIED on the run's
    runtime (T6).
    """
    from groups import trust_derivation as td

    if run is None:
        return ["no recorded canonical quality run: run `quality_gate "
                "--version` with --record and supply the run it prints"]
    if run.question_id != version.question_id:
        return [f"quality run {run.pk} measured question {run.question_id}, "
                f"not {version.question_id}"]
    problems = []
    if run.question_version_id != version.pk:
        problems.append(
            f"quality run {run.pk} measured "
            + (f"version {run.question_version_id}"
               if run.question_version_id else "no recorded version")
            + f", not version {version.number} (id {version.pk}). A run for "
              f"one version never stands for another; re-run the gate on "
              f"version {version.number}.")
    if run.execution_contract_version != CANONICAL_CONTRACT:
        problems.append(
            f"quality run {run.pk} is a legacy run (contract "
            f"{run.execution_contract_version!r}); a canonical version needs "
            f"a run under {CANONICAL_CONTRACT!r}")
    if run.binding_version != QUALITY_BINDING_VERSION:
        problems.append(
            f"quality run {run.pk} was bound under binding v"
            f"{run.binding_version}; this code binds v"
            f"{QUALITY_BINDING_VERSION}. Re-run the gate.")
    if run.policy_version != QUALITY_POLICY_VERSION:
        problems.append(
            f"quality run {run.pk} applied policy {run.policy_version!r}; the "
            f"gate now applies {QUALITY_POLICY_VERSION!r}. Re-run the gate.")
    if reference is None:
        problems.append("no reference in force to bind the run to")
    elif run.reference_id != reference.pk:
        problems.append(f"quality run {run.pk} was bound to reference "
                        f"{run.reference_id}; the reference in force is "
                        f"{reference.pk}")
    elif run.reference_source_hash != (reference.source_hash or ""):
        problems.append(f"reference {reference.pk} has changed since quality "
                        f"run {run.pk} was measured")
    runtime = run.runtime_identity
    if runtime is None:
        problems.append(f"quality run {run.pk} names no runtime")
    if run.binding_digest != canonical_binding_digest(
            version, spec, reference, runtime, using=using):
        drift = []
        if run.suite_digest != spec.suite_digest():
            drift.append("the suite")
        if run.statement_digest != canonical_statement_digest(spec):
            drift.append("the statement")
        problems.append(
            f"STALE QUALITY RUN: quality run {run.pk} is stale: it no "
            f"longer describes this version — "
            + (", ".join(drift) if drift else
               "its reference-language binding, generator, grader, harness, "
               "reference or runtime")
            + " changed since it was measured. Re-run the gate.")
    if runtime is not None and reference is not None:
        state = td.certification_state(version, reference.language, runtime,
                                       using=using)
        if state.state != td.CERTIFIED:
            problems.append(
                f"the reference language {reference.language} is "
                f"{state.state} on runtime {runtime.pk} (T6): "
                f"{state.reasons[:2]}")
    problems.extend(run_result_problems(run))
    return problems


def canonical_activation_problems(version_id, *, using):
    """
    QP-G92 review E-01 (BLOCKER): a canonical version may make its question
    trusted, published or eligible only when it is the question's current
    content BY ACTIVATION — the rule serving uses (`canonical_serving`). The
    trust columns (`trust_state`, `verified_language`, status) belong to the
    question, and without an activation serving still serves the question's
    LEGACY columns, which no canonical evidence ever measured; promoting
    then would make unmeasured legacy content count for the adaptive model.
    The one writer of activations is `activate_version` (QP-G94, GR-144).
    """
    from groups.models import QuestionVersion

    if version_id is None:
        return ["the evidence names no canonical version"]
    question_id = (QuestionVersion.objects.using(using)
                   .filter(pk=version_id)
                   .values_list("question_id", flat=True).first())
    latest = latest_activation(question_id, using=using)
    if latest is None or latest.version_id != version_id:
        return [f"canonical version {version_id} is not ACTIVATED as its "
                f"question's current content (latest activation: "
                f"{getattr(latest, 'version_id', None) or 'none'}); until "
                f"it is, learners are served the question's legacy content, "
                f"which this evidence never measured, so it cannot make the "
                f"question trusted, published or eligible (review E-01). "
                f"Activate it with `activate_version --version {version_id}`."]
    return []


# ═════════════════════════════════════════════════════════════
# QP-G94 (GR-144): what `activate_version` checks, read-only
# ═════════════════════════════════════════════════════════════

def latest_activation(question_id, *, using):
    """The question's latest VersionActivation (the one in force), or None.
    The same ordering serving and trust derivation use."""
    from groups.models import VersionActivation

    if question_id is None:
        return None
    return (VersionActivation.objects.using(using)
            .filter(question_id=question_id)
            .order_by("-created_at", "-pk").first())


def activation_content_problems(version, *, using):
    """
    Every reason `version` is not, right now, its question's CURRENT and
    COMPLETE canonical content — [] means it may be activated. Read-only;
    `activate_version` runs it before its lock and again under it.

    Recomputed, never trusted from the row:

      * canonical: a PIPELINE version whose linked ProblemSpec parses and
        validates (a legacy snapshot is never activated by this writer);
      * intact: the stored manifest hashes to the stored digest, and the
        artifact links are EXACTLY the manifest's entries, each artifact
        present and hashing to its digest (nothing missing, nothing extra);
      * reproducible: the manifest rebuilt NOW from the recorded spec (the
        starter and harness per language, the generator digests, the graded
        spec digest) hashes to the stored digest — a version recorded under
        another binding generator is not what learners would be graded
        against, so it is refused rather than activated;
      * current: no NEWER canonical version of the question exists (a
        superseded version is stale; activate the newest one).
    """
    from groups import question_versions
    from groups.models import Artifact, QuestionVersion, QuestionVersionArtifact

    if version is None:
        return ["no such version"]
    if version.origin != QuestionVersion.ORIGIN_PIPELINE:
        return [f"version {version.pk} is a {version.origin} version, not a "
                f"canonical (PIPELINE) one; activate_version activates "
                f"canonical content only"]
    spec, problem = question_versions.spec_for(version, using)
    if spec is None:
        return [f"INCOMPLETE VERSION: version {version.pk} has no usable "
                f"canonical spec: {problem or 'no problem_spec artifact is linked'}"]

    problems = []
    manifest = version.manifest if isinstance(version.manifest, dict) else {}
    stored = question_versions.manifest_digest(manifest)
    if stored != version.digest:
        problems.append(
            f"DIGEST MISMATCH: version {version.pk}'s manifest hashes to "
            f"{stored}, not its recorded digest {version.digest}")

    entries = manifest.get("artifacts")
    entries = entries if isinstance(entries, list) else []
    declared = {(str(e.get("role")), str(e.get("language") or ""),
                 str(e.get("digest"))) for e in entries if isinstance(e, dict)}
    linked = set(QuestionVersionArtifact.objects.using(using)
                 .filter(version_id=version.pk)
                 .values_list("role", "language", "artifact_id"))
    missing = sorted(declared - linked)
    extra = sorted(linked - declared)
    if missing:
        problems.append(
            f"INCOMPLETE VERSION: version {version.pk} declares "
            f"{len(missing)} artifact(s) it does not link: "
            f"{[(r, l) for r, l, _d in missing][:5]}")
    if extra:
        problems.append(
            f"INCOMPLETE VERSION: version {version.pk} links {len(extra)} "
            f"artifact(s) its manifest does not declare: "
            f"{[(r, l) for r, l, _d in extra][:5]}")
    digests = {d for _r, _l, d in declared}
    contents = dict(Artifact.objects.using(using).filter(digest__in=digests)
                    .values_list("digest", "content"))
    absent = sorted(digests - set(contents))
    if absent:
        problems.append(f"INCOMPLETE VERSION: {len(absent)} artifact(s) of "
                        f"version {version.pk} are missing")
    corrupt = sorted(d for d, text in contents.items()
                     if question_versions.sha256_text(text or "") != d)
    if corrupt:
        problems.append(f"DIGEST MISMATCH: {len(corrupt)} artifact(s) of "
                        f"version {version.pk} no longer hash to their digest")

    try:
        parts, _unsupported = question_versions.canonical_parts(spec)
        rebuilt = question_versions.canonical_manifest(
            spec, parts,
            reference_language=manifest.get("reference_language") or "python")
        rebuilt_digest = question_versions.manifest_digest(rebuilt)
    except Exception as exc:                                 # noqa: BLE001
        rebuilt_digest = f"UNBUILDABLE:{type(exc).__name__}"
    if rebuilt_digest != version.digest:
        problems.append(
            f"DIGEST MISMATCH: version {version.pk} rebuilt from its spec now "
            f"is {rebuilt_digest}, not its recorded {version.digest}: the "
            f"bindings (starter/harness generator) changed since it was "
            f"recorded. Record a new version (version_record_canonical) and "
            f"activate that.")

    newer = (QuestionVersion.objects.using(using)
             .filter(question_id=version.question_id,
                     origin=QuestionVersion.ORIGIN_PIPELINE,
                     number__gt=version.number)
             .order_by("-number").first())
    if newer is not None:
        problems.append(
            f"STALE VERSION: version {version.number} (id {version.pk}) is "
            f"superseded by canonical version {newer.number} (id "
            f"{newer.pk}); only the newest canonical version is activated")
    return problems


#: `activation_decision` outcomes.
ACTIVATE = "ACTIVATE"
ALREADY_ACTIVE = "ALREADY_ACTIVE"


def activation_decision(version, *, using):
    """
    (decision, latest, problems) — the idempotency policy (GR-144):

      * the latest activation already names `version`  -> ALREADY_ACTIVE
        (a no-op: no second row);
      * no activation, or one naming legacy content (NULL) or an OLDER
        version                                         -> ACTIVATE
        (first activation / supersession);
      * the latest activation names a NEWER version     -> refused: an
        older version is never re-activated over a newer one.
    """
    from groups.models import QuestionVersion

    latest = latest_activation(version.question_id, using=using)
    if latest is None or latest.version_id is None:
        return ACTIVATE, latest, []
    if latest.version_id == version.pk:
        return ALREADY_ACTIVE, latest, []
    active = (QuestionVersion.objects.using(using)
              .filter(pk=latest.version_id).values("number").first())
    if active is not None and active["number"] > version.number:
        return None, latest, [
            f"OLDER VERSION: activation {latest.pk} made version "
            f"{active['number']} (id {latest.version_id}) current; version "
            f"{version.number} (id {version.pk}) is older and is never "
            f"re-activated over it"]
    return ACTIVATE, latest, []


def canonical_promotion_runtime_problems(run, *, using):
    """
    Owner decision D3, enforced at the trust write: canonical evidence
    measured on the LOCAL STAND-IN — or on any runtime that is not the
    CONFIGURED grading runtime, freshly observed — never makes a question
    trusted. Promotion and publication refuse it; approval does not need
    this (an approval trusts nothing by itself).
    """
    from groups import certification
    from groups import trust_derivation as td

    runtime = getattr(run, "runtime_identity", None) if run else None
    if runtime is None:
        return ["the evidence names no runtime; nothing measured on an "
                "unnamed runtime is trusted"]
    if certification.is_standin(runtime):
        return [f"{td.STANDIN_LABEL}: the quality campaign, the Oracle "
                f"evidence and the reference-language certification were "
                f"recorded on the local stand-in runtime {runtime.pk} "
                f"({runtime.runtime_name}). Stand-in evidence is adapter "
                f"evidence on a test database (D3) and never makes a "
                f"question trusted; re-run the chain on the configured "
                f"grading runtime."]
    activation = canonical_activation_problems(run.question_version_id,
                                               using=using)
    if activation:
        return activation
    configured, assurance = td.configured_runtime(runtime.language_key,
                                                  using)
    if configured is None or configured.pk != runtime.pk:
        return [f"runtime {runtime.pk} is not the configured grading runtime "
                f"for {runtime.language_key} (configured: "
                f"{getattr(configured, 'pk', None)}); evidence from another "
                f"runtime does not vouch for the one learners are graded on"]
    if assurance.state == td.execution_identity.ASSURANCE_UNKNOWN:
        return [f"the configured runtime {runtime.pk} has assurance UNKNOWN "
                f"({assurance.reasons[:1]}); observe it again first"]
    return []


def canonical_approval_for(version, *, using):
    """The latest approval bound to exactly `version`, or None."""
    from groups.models import QuestionApproval

    return (QuestionApproval.objects.using(using)
            .filter(question_version_id=version.pk)
            .order_by("-approved_at", "-pk").first())


def canonical_approval_evidence_problems(approval, *, using):
    """
    (run, artifact, problems): everything a CANONICAL approval rests on,
    re-derived from live state — ONE function for promotion, publication
    and `trust_derivation.canonical_language_eligibility`, so the acts that
    make a canonical question count can never disagree. Fails closed on a
    legacy (schema 1) or NULL-version approval, on a version that is not
    the current canonical one, and on any drift.
    """
    from groups import question_artifact
    from groups import certification
    from groups.models import Question, QuestionVersion

    if approval.question_version_id is None:
        return None, None, [
            f"approval {approval.pk} predates version binding (GR-115) and "
            f"names no QuestionVersion; it is kept but never supports a "
            f"canonical promotion"]
    version = QuestionVersion.objects.using(using).filter(
        pk=approval.question_version_id).first()
    spec, problems = canonical_spec(version, using=using)
    if spec is None:
        return None, None, problems
    if approval.artifact_schema_version != \
            question_artifact.CANONICAL_ARTIFACT_SCHEMA_VERSION:
        return None, None, [
            f"approval {approval.pk} was computed under artifact schema "
            f"v{approval.artifact_schema_version}; a canonical version is "
            f"approved under v"
            f"{question_artifact.CANONICAL_ARTIFACT_SCHEMA_VERSION}. A "
            f"legacy approval never stands for a canonical version: "
            f"re-review and re-approve with --version {version.pk}."]
    question = Question.objects.using(using).get(pk=version.question_id)
    _language, reference, ref_problems = \
        certification.canonical_reference_problems(version, using)
    problems += ref_problems
    if reference is None:
        return None, None, problems
    if reference.pk != approval.reference_id or \
            (reference.source_hash or "") != approval.reference_source_hash:
        problems.append(
            f"the reference in force is #{reference.pk} at "
            f"{(reference.source_hash or '')[:12]}, but approval "
            f"{approval.pk} was granted against #{approval.reference_id} at "
            f"{approval.reference_source_hash[:12]}; re-review")
    run = QualityRun.objects.using(using).select_related(
        "runtime_identity").filter(pk=approval.quality_run_id).first()
    problems += canonical_quality_run_problems(run, version, spec, reference,
                                               using=using)
    problems += campaign_problems(run, using=using)
    frozen = question_artifact.QualityOutcome.from_mapping(
        approval.quality_outcome or {})
    if run is not None and outcome_of(run) != frozen:
        problems.append(
            f"approval {approval.pk} froze a quality verdict that is not the "
            f"one quality run {run.pk} recorded; the approval's quality "
            f"evidence has been substituted.")
    if not frozen.passed:
        problems.append(f"approval {approval.pk} froze a FAILING quality "
                        f"verdict")
    artifact = question_artifact.build_canonical_artifact(
        version, spec, reference, run, using=using)
    problems += artifact.blockers
    recomputed = artifact.digest()
    if recomputed != approval.artifact_digest:
        problems.append(
            f"STALE APPROVAL: approval {approval.pk} is stale: approved "
            f"{approval.artifact_digest}, recomputed {recomputed}. The "
            f"version's evidence (Oracle runs, "
            f"certification, campaign, reference or runtime) changed since "
            f"approval {approval.pk}. Re-review and re-approve.")
    problems += rejection_problems(question, approval.artifact_digest,
                                   using=using)
    review = QuestionReview.objects.using(using).filter(
        pk=approval.review_id).first()
    problems += review_problems(
        review, question=question, reference=reference,
        artifact_digest=approval.artifact_digest, run=run,
        approver_id=approval.approved_by_id,
        schema_version=question_artifact.CANONICAL_ARTIFACT_SCHEMA_VERSION)
    problems += evidence_version_problems(version, run, review)
    problems += approval_version_problems(approval, question, using=using)
    return run, artifact, problems


def canonical_promoted_approval_problems(version, *, using):
    """
    [] only when `version` has a PROMOTED schema-2 approval whose whole
    chain re-validates now, the question is ORACLE_VERIFIED, and the
    evidence is on the configured, non-stand-in runtime. Read-only; the
    approval half of `canonical_language_eligibility`.
    """
    from groups.models import Question

    approval = canonical_approval_for(version, using=using)
    if approval is None:
        return [f"no approval is bound to version {version.pk}"]
    problems = []
    if approval.promoted_at is None:
        problems.append(f"approval {approval.pk} of version {version.pk} has "
                        f"not been promoted")
    question = Question.objects.using(using).get(pk=version.question_id)
    if question.trust_state != Question.TRUST_ORACLE_VERIFIED:
        problems.append(f"question {question.pk} is {question.trust_state}, "
                        f"not ORACLE_VERIFIED")
    run, _artifact, chain = canonical_approval_evidence_problems(
        approval, using=using)
    problems += chain
    problems += canonical_promotion_runtime_problems(run, using=using)
    return problems
