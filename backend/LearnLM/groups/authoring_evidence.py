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
QUALITY_POLICY_VERSION = "quality-gate/v1"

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
    cases = question.hidden_test_cases
    cases = cases if isinstance(cases, list) else []
    encoded = sorted((b"".join(_case_frames(case)) for case in cases))
    yield _frame("case_count", len(cases))
    yield from encoded


def suite_digest(question):
    return digest_of(_suite_frames(question))


def case_identities(question):
    cases = question.hidden_test_cases
    cases = cases if isinstance(cases, list) else []
    return [provenance.case_identity(case.get("stdin", ""))
            if isinstance(case, dict) else None for case in cases]


def binding_frames(question, reference):
    """
    Everything a quality verdict depends on, in the ONE order that defines
    binding version `QUALITY_BINDING_VERSION`.
    """
    yield _frame("binding_version", QUALITY_BINDING_VERSION)
    yield _frame("question_id", question.pk)
    yield _frame("statement", statement_digest(question))
    yield _frame("starters", starter_digest(question))
    yield _frame("execution_contract_version", _contract(question))
    yield _frame("suite", suite_digest(question))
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
                      recorded_by_id, recorded_at, mutant_sources):
    """
    The unsaved row for one gate execution. The caller saves it, on its own
    alias, inside its own transaction.
    """
    from groups import pre_image

    return QualityRun(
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
                    approver_id):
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
    if review.artifact_schema_version != ARTIFACT_SCHEMA_VERSION:
        problems.append(
            f"review {review.pk} was made under artifact schema "
            f"v{review.artifact_schema_version}; this code computes "
            f"v{ARTIFACT_SCHEMA_VERSION}")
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
