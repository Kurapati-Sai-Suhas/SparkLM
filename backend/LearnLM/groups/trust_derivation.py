"""
Trust, DERIVED from evidence (D-core Phase 3). Issues nothing.

Five separate dimensions, each a pure function of stored evidence — none is
a field anyone writes:

    canonical_correctness   the version's expected answers are confirmed:
                            for EVERY case, at least two sources of DIFFERENT
                            independence classes (one human-authored; an
                            LLM-authored source never counts at all), each
                            deterministic across runs, agree with the
                            spec's expected value; and a passing adequacy
                            report (mutation through the declared comparator,
                            validator self-test) under the CURRENT policy.
    language_certification  per (version, language, runtime): every case
                            round-trips through the harness, a negative probe
                            is rejected, the starter compiles — on THAT
                            runtime, with THAT harness and generator digest;
                            tier 3 also needs a reference in the language.
    execution_assurance     PINNED / MONITORED / UNKNOWN for the runtime.
    educational_readiness   the latest human review of THIS version accepted
                            it with a complete rubric.
    adaptive_eligibility    the conjunction: published, the version is
                            current, correct, certified, assurance the policy
                            allows, educationally ready — and the policy
                            calibrated.

── Why nothing can become eligible yet ─────────────────────────────────────

`POLICY.calibrated` is False: adequacy thresholds are calibrated in Phase 5
on the pilot, and an uncalibrated policy cannot vouch for anything. The
allowed assurance is PINNED only until a person decides whether MONITORED
(RapidAPI) suffices (decision H6). And this derivation is not wired into
serving or grading: the legacy predicate `Question.adaptive_eligible_for`
still governs the six questions trusted today, unchanged.
"""

from dataclasses import dataclass, field

from groups import execution_identity

POLICY = {
    "version": "dcore-policy-0",
    "calibrated": False,
    "allowed_assurance": ("PINNED",),
    "min_sources_per_case": 2,
    "min_runs_per_source": 2,
}

NOT_CANONICAL = "NOT_CANONICAL"
UNVERIFIED = "UNVERIFIED"
VERIFIED = "VERIFIED"

UNSUPPORTED = "UNSUPPORTED"
NOT_CERTIFIED = "NOT_CERTIFIED"
FAILED = "FAILED"
CERTIFIED = "CERTIFIED"

NOT_REVIEWED = "NOT_REVIEWED"
NOT_READY = "NOT_READY"
READY = "READY"

ELIGIBLE = "ELIGIBLE"
NOT_ELIGIBLE = "NOT_ELIGIBLE"

SOURCE_HUMAN, SOURCE_LLM = "H", "L"


# ═══════════════════════════════════════════════════════════════════════
# QP-G94: machine-readable reason codes
# ═══════════════════════════════════════════════════════════════════════
#
# Every reason the certification and eligibility readers give is a `Reason`:
# the human sentence (a `str`, so every reader and test that reads text keeps
# working) PLUS the `code` of the check that produced it. A code is attached
# where the check runs — never inferred afterwards from the wording (QP-G91
# matched the substring "is stale"; one rephrased sentence would have
# silently changed a serving decision's label). Consumers branch on codes.

# ── certification of (version, language, runtime) ──
NO_CERTIFICATION = "NO_CERTIFICATION"
STALE_CERTIFICATION = "STALE_CERTIFICATION"
INCOMPLETE_CERTIFICATION = "INCOMPLETE_CERTIFICATION"
FAILED_CERTIFICATION = "FAILED_CERTIFICATION"
MISSING_REFERENCE = "MISSING_REFERENCE"
UNSUPPORTED_LANGUAGE = "UNSUPPORTED_LANGUAGE"
NO_RUNTIME = "NO_RUNTIME"
NOT_CANONICAL_VERSION = "NOT_CANONICAL"
# ── the runtime eligibility is decided on ──
STANDIN_ONLY = "STANDIN_ONLY"
WRONG_RUNTIME = "WRONG_RUNTIME"
ASSURANCE_UNKNOWN = "ASSURANCE_UNKNOWN"
# ── the version / question ──
NO_VERSION = "NO_VERSION"
NOT_CURRENT = "NOT_CURRENT"
NOT_ACTIVATED = "NOT_ACTIVATED"
NOT_PUBLISHED = "NOT_PUBLISHED"
STATUS_NOT_SERVABLE = "STATUS_NOT_SERVABLE"
# ── the approval chain ──
NO_PROMOTED_APPROVAL = "NO_PROMOTED_APPROVAL"
NOT_ORACLE_VERIFIED = "NOT_ORACLE_VERIFIED"
EDUCATIONAL_BLOCK = "EDUCATIONAL_BLOCK"
TECHNICAL_REJECTION = "TECHNICAL_REJECTION"
APPROVAL_CHAIN_INVALID = "APPROVAL_CHAIN_INVALID"
#: A reason with no code (a plain string from an older or foreign reader).
UNCODED = "UNCODED"

#: Codes that describe the LANGUAGE's certification on its runtime.
CERTIFICATION_CODES = frozenset({
    NO_CERTIFICATION, STALE_CERTIFICATION, INCOMPLETE_CERTIFICATION,
    FAILED_CERTIFICATION, MISSING_REFERENCE, NO_RUNTIME, STANDIN_ONLY,
    WRONG_RUNTIME, ASSURANCE_UNKNOWN})
#: Codes that describe the VERSION/QUESTION (the same in every language).
VERSION_CODES = frozenset({
    NOT_CANONICAL_VERSION, NO_VERSION, NOT_CURRENT, NOT_ACTIVATED,
    NOT_PUBLISHED, STATUS_NOT_SERVABLE, NO_PROMOTED_APPROVAL,
    NOT_ORACLE_VERIFIED, EDUCATIONAL_BLOCK, TECHNICAL_REJECTION,
    APPROVAL_CHAIN_INVALID})
ALL_CODES = CERTIFICATION_CODES | VERSION_CODES | {UNSUPPORTED_LANGUAGE}


class Reason(str):
    """A human-readable reason that also carries a machine-readable `code`."""

    __slots__ = ("code",)

    def __new__(cls, code, text):
        obj = super().__new__(cls, str(text))
        obj.code = code
        return obj

    def __reduce__(self):
        return (Reason, (self.code, str(self)))

    def __repr__(self):
        return f"Reason({self.code!r}, {str(self)!r})"

    def to_json(self):
        return {"code": self.code, "message": str(self)}


def reason_code(reason):
    """The code of one reason; UNCODED for a plain string."""
    return getattr(reason, "code", None) or UNCODED


def reason_codes(reasons):
    """The codes of `reasons`, in order, without duplicates."""
    seen = []
    for reason in reasons or ():
        code = reason_code(reason)
        if code not in seen:
            seen.append(code)
    return seen


def coded(code, reasons):
    """Each of `reasons` as a `Reason` with `code` (an existing code is
    kept: the innermost check that produced a reason names it)."""
    return [reason if isinstance(reason, Reason) else Reason(code, reason)
            for reason in reasons or ()]


@dataclass
class Derived:
    state: str
    reasons: list = field(default_factory=list)
    #: For a CERTIFIED binding: when the last probe it rests on was recorded.
    #: Evidence produced through the binding counts only from then on (T6).
    since: object = None
    #: For a CERTIFIED certification state: the LanguageCertification
    #: header that certifies it (QP-G91: the artifact a canonical approval
    #: binds names it). None otherwise.
    source: object = None
    #: QP-G94: the primary machine-readable code of a non-success state
    #: (e.g. NO_CERTIFICATION vs STALE_CERTIFICATION), None on success.
    code: str = None

    def to_json(self):
        return {"state": self.state, "reasons": list(self.reasons),
                "code": self.code,
                "reason_codes": reason_codes(self.reasons),
                "since": None if self.since is None else str(self.since)}


def _binding_certified_before(run, certified_bindings):
    """
    Whether `run` was produced through a binding certified on its OWN runtime
    before it ran (T3: evidence is bound to its runtime; T6: certification
    precedes Oracle evidence). A run without a language, a runtime or a time
    proves nothing about how it was carried, so it never counts.
    """
    key = (run.get("language"), run.get("runtime_identity_id"))
    if None in key or run.get("executed_at") is None:
        return False
    since = (certified_bindings or {}).get(key)
    return since is not None and run["executed_at"] >= since


def _execution_identity(run):
    """What makes two evidence rows the SAME execution."""
    return run.get("token") or (run.get("language"),
                                run.get("runtime_identity_id"),
                                run.get("executed_at"),
                                run.get("output_digest"))


def canonical_correctness(case_ids, expected_digests, runs, adequacy,
                          policy=POLICY, certified_bindings=None):
    """
    `case_ids`: the spec's cases, or None for a legacy snapshot (no spec).
    `expected_digests`: case_id -> digest of the encoded expected value, or
    None for a checker-graded case.
    `runs`: dicts {case_id, source_class, output_digest, status,
    checker_accepted, language, runtime_identity_id, executed_at} — Oracle
    executions of THIS version.
    `adequacy`: the latest adequacy report as a dict, or None.
    `certified_bindings`: {(language, runtime_identity_id): certified_since}.
    Missing means NO binding is certified, so no run counts — fail closed
    (audit F10: runs used to count however they were carried).
    """
    if case_ids is None:
        return Derived(NOT_CANONICAL, [
            "a legacy snapshot has no ProblemSpec; canonical correctness is "
            "defined only for a canonical version"])
    reasons = []
    if not case_ids:
        reasons.append("the spec has no cases")
    for case_id in case_ids:
        by_class = {}
        uncarried = 0
        for run in runs:
            if run.get("case_id") == case_id and run.get("status") == \
                    "SUCCESS" and run.get("source_class"):
                if not _binding_certified_before(run, certified_bindings):
                    uncarried += 1
                    continue
                by_class.setdefault(run["source_class"], []).append(run)
        if uncarried:
            reasons.append(f"case {case_id}: {uncarried} run(s) excluded: "
                           f"not produced through a binding certified on "
                           f"its runtime before it ran")
        agreeing = set()
        for source_class, class_runs in by_class.items():
            # Distinct EXECUTIONS, not rows (red-team attack 18): a replayed
            # or copied evidence row is the same run, and must not satisfy
            # "two deterministic runs" on its own.
            class_runs = list({_execution_identity(r): r
                               for r in class_runs}.values())
            if source_class == SOURCE_LLM:
                # Never an independent confirmation (D-core gate, Part K):
                # an LLM-authored implementation counts only after a person
                # reviews and adopts it — and is then recorded as B or H.
                continue
            digests = {r.get("output_digest") for r in class_runs}
            if len(class_runs) < policy["min_runs_per_source"]:
                continue
            if len(digests) != 1:
                reasons.append(f"case {case_id}: source {source_class} is "
                               f"nondeterministic")
                continue
            expected = expected_digests.get(case_id)
            if expected is None:
                if all(r.get("checker_accepted") for r in class_runs):
                    agreeing.add(source_class)
            elif digests == {expected}:
                agreeing.add(source_class)
            else:
                reasons.append(f"case {case_id}: source {source_class} "
                               f"disagrees with the expected value")
        if len(agreeing) < policy["min_sources_per_case"]:
            reasons.append(f"case {case_id}: {len(agreeing)} agreeing "
                           f"independent source(s), "
                           f"{policy['min_sources_per_case']} required")
        elif SOURCE_HUMAN not in agreeing:
            reasons.append(f"case {case_id}: no human-authored source")
    if adequacy is None:
        reasons.append("no adequacy report")
    else:
        if adequacy.get("policy_version") != policy["version"]:
            reasons.append(f"the adequacy report was made under policy "
                           f"{adequacy.get('policy_version')!r}, not the "
                           f"current {policy['version']!r}")
        if adequacy.get("verdict") != "PASS":
            reasons.append("the adequacy report did not pass")
        if (adequacy.get("validator_self_test") or {}).get("fail", 1) != 0:
            reasons.append("the validator self-test did not pass cleanly")
    return Derived(UNVERIFIED if reasons else VERIFIED, reasons)


def language_certification(supported, support_reasons, evidence, case_ids,
                           *, harness_digest, generator_digest,
                           runtime_identity_id, risk_tier,
                           require_reference=False):
    """`evidence`: dicts {probe, case_id, outcome, harness_digest,
    generator_digest, runtime_identity_id} for one (version, language).
    `require_reference` (cert-policy-1, owner default D2): a passing
    LANGUAGE_REFERENCE per case whatever the risk tier."""
    if require_reference:
        risk_tier = 3
    if not supported:
        return Derived(UNSUPPORTED,
                       coded(UNSUPPORTED_LANGUAGE, support_reasons),
                       code=UNSUPPORTED_LANGUAGE)
    if runtime_identity_id is None:
        return Derived(NOT_CERTIFIED, [Reason(
            NO_RUNTIME, "no runtime identity to certify on")], code=NO_RUNTIME)
    relevant = [e for e in evidence
                if e.get("runtime_identity_id") == runtime_identity_id
                and e.get("harness_digest") == harness_digest
                and e.get("generator_digest") == generator_digest]
    if any(e.get("outcome") == "FAIL" for e in relevant):
        return Derived(FAILED, [
            Reason(FAILED_CERTIFICATION,
                   f"{e['probe']} failed{' for case ' + e['case_id'] if e.get('case_id') else ''}")
            for e in relevant if e.get("outcome") == "FAIL"],
            code=FAILED_CERTIFICATION)

    def passing(probe, case_id=None):
        return [e for e in relevant
                if e.get("probe") == probe and e.get("outcome") == "PASS"
                and (case_id is None or e.get("case_id") == case_id)]

    def passed(probe, case_id=None):
        return bool(passing(probe, case_id))

    reasons = []
    for case_id in case_ids or ():
        if not passed("ROUND_TRIP", case_id):
            reasons.append(f"no passing round trip for case {case_id}")
        if risk_tier == 3 and not passed("LANGUAGE_REFERENCE", case_id):
            reasons.append(f"tier 3: no language reference for case "
                           f"{case_id}")
    if not case_ids:
        reasons.append("no cases to certify")
    if not passed("NEGATIVE_PROBE"):
        reasons.append("no negative probe showed the comparator rejects a "
                       "wrong answer")
    if not passed("STARTER_COMPILE"):
        reasons.append("the starter has not been shown to compile")
    if reasons:
        # Some probe evidence on this exact binding, but not all of it:
        # INCOMPLETE; none at all: NO_CERTIFICATION.
        code = INCOMPLETE_CERTIFICATION if relevant else NO_CERTIFICATION
        return Derived(NOT_CERTIFIED, coded(code, reasons), code=code)
    # Certified from the moment the LAST required probe first passed.
    needed = [passing("NEGATIVE_PROBE"), passing("STARTER_COMPILE")]
    needed += [passing("ROUND_TRIP", c) for c in case_ids]
    if risk_tier == 3:
        needed += [passing("LANGUAGE_REFERENCE", c) for c in case_ids]
    times = [min((e["created_at"] for e in rows if e.get("created_at")),
                 default=None) for rows in needed]
    since = None if None in times else max(times)
    return Derived(CERTIFIED, [], since=since)


def execution_assurance(identity, observed_at, now):
    if identity is None or observed_at is None:
        return Derived(execution_identity.ASSURANCE_UNKNOWN,
                       ["no observed runtime identity"])
    if now - observed_at > execution_identity.MONITOR_WINDOW:
        return Derived(execution_identity.ASSURANCE_UNKNOWN,
                       ["the last observation is older than the monitor "
                        "window"])
    return Derived(identity.assurance, [])


def educational_readiness(reviews, rubric_keys):
    """`reviews`: dicts {decision, rubric, created_at} for THIS version."""
    if not reviews:
        return Derived(NOT_REVIEWED, ["no educational review of this "
                                      "version"])
    # Any REJECT or REVISE of THIS version blocks it, whatever came after
    # (QP-G89: QP-G88's F-02 rule, applied to the educational stage too). A
    # rejection is resolved by revising the question — a new version — not
    # by a later reviewer's ACCEPT of the same one.
    objections = sorted({r["decision"] for r in reviews
                         if r["decision"] in ("REJECT", "REVISE")})
    if objections:
        return Derived(NOT_READY, [f"a review of this version decided "
                                   f"{decision}" for decision in objections])
    latest = max(reviews, key=lambda r: r["created_at"])
    if latest["decision"] != "ACCEPT":
        return Derived(NOT_READY, [f"the latest review decided "
                                   f"{latest['decision']}"])
    missing = [key for key in rubric_keys
               if (latest.get("rubric") or {}).get(key) is not True]
    if missing:
        return Derived(NOT_READY, [f"rubric not affirmed: {missing}"])
    return Derived(READY, [])


def adaptive_eligibility(*, published, is_current, correctness,
                         certification, assurance, educational,
                         policy=POLICY):
    reasons = []
    if not policy["calibrated"]:
        reasons.append(f"policy {policy['version']} is not calibrated")
    if not published:
        reasons.append("the question is not PUBLISHED")
    if not is_current:
        reasons.append("this is not the current version")
    if correctness.state != VERIFIED:
        reasons.append(f"canonical correctness is {correctness.state}")
    if certification.state != CERTIFIED:
        reasons.append(f"language certification is {certification.state}")
    if assurance.state not in policy["allowed_assurance"]:
        reasons.append(f"execution assurance {assurance.state} is not "
                       f"allowed by the policy")
    if educational.state != READY:
        reasons.append(f"educational readiness is {educational.state}")
    return Derived(NOT_ELIGIBLE if reasons else ELIGIBLE, reasons)


# ═══════════════════════════════════════════════════════════════════════
# Loading evidence for one version and language (read-only)
# ═══════════════════════════════════════════════════════════════════════

def _current_binding(spec, language):
    """
    (supported, reasons, harness_digest, generator_digest) for `language`
    under the CURRENT generator — never the digests recorded on the version.
    A generator or harness change is an environment change that creates no
    version; certification must notice it (L3, audit F9).
    """
    import hashlib

    from groups.canonical import bindings

    supported, reasons = spec.language_support()[language]
    generator = bindings.generator_digest()
    if not supported:
        return False, reasons, None, generator
    try:
        _starter, harness = bindings.generate(spec.kind, language)
    except bindings.LanguageUnsupported as exc:
        return False, [str(exc)], None, generator
    return (True, [], hashlib.sha256(harness.encode("utf-8")).hexdigest(),
            generator)


#: The certification policy whose headers `certification_state` reads.
CERT_POLICY_VERSION = "cert-policy-1"

#: The digests a LanguageCertification header binds (content address).
HEADER_DIGESTS = ("graded_spec_digest", "suite_digest", "wire_contract",
                  "starter_digest", "harness_digest", "generator_digest",
                  "grader_digest")


def certification_state(version, language, runtime_identity, using=None):
    """
    Phase 5 (S6): the certification of (`version`, `language`) on
    `runtime_identity`, read from LanguageCertification HEADERS.

    Content-addressed reuse: a PASS header of ANY version of the same
    question counts when every bound digest equals this version's CURRENT
    value (graded spec, ordered suite, wire contract, starter and harness
    artifacts of this version, the per-language generator digest, the grader
    digest) and the runtime is the same. Its own probe rows (detail.run_id)
    are then re-derived under cert-policy-1. Anything else is excluded,
    with the first differing digest as the reason. Read-only.
    """
    from groups import certification, question_versions
    from groups.models import CertificationEvidence, LanguageCertification

    alias = using or "default"
    spec, problem = question_versions.spec_for(version, alias)
    if spec is None:
        return Derived(NOT_CERTIFIED, [Reason(
            NOT_CANONICAL_VERSION,
            problem or "a legacy snapshot is not certifiable")],
            code=NOT_CANONICAL_VERSION)
    supported, reasons = spec.language_support()[language]
    if not supported:
        return Derived(UNSUPPORTED, coded(UNSUPPORTED_LANGUAGE, reasons),
                       code=UNSUPPORTED_LANGUAGE)
    if runtime_identity is None:
        return Derived(NOT_CERTIFIED, [Reason(
            NO_RUNTIME, "no runtime identity to certify on")], code=NO_RUNTIME)
    drift = certification.binding_problems(version, spec, language, alias)
    if drift:
        # The version's own binding no longer matches the generator: any
        # certification of it is stale (re-record, then re-certify).
        return Derived(NOT_CERTIFIED, coded(STALE_CERTIFICATION, drift),
                       code=STALE_CERTIFICATION)
    current = certification.current_digests(version, spec, language, alias)
    # The reference in force now is part of the content address (review
    # D-01): a header measured against a retired or replaced reference, or
    # with no reference in force at all, no longer certifies.
    reference = certification.reference_for(version.question_id, language,
                                            alias)
    headers = list(LanguageCertification.objects.using(alias)
                   .filter(version__question_id=version.question_id,
                           language=language,
                           runtime_identity=runtime_identity,
                           policy_version=CERT_POLICY_VERSION)
                   .order_by("-created_at", "-pk"))
    excluded = []
    for header in headers:
        differing = [key for key in HEADER_DIGESTS
                     if getattr(header, key) != current[key]]
        content = [key for key in differing if key in CONTENT_DIGESTS]
        if content and header.version_id != version.pk:
            # GR-150 / E-07: a header of ANOTHER version that measured
            # different CONTENT never certified this version. It is not
            # "stale" for this version — this version has no certification
            # (unless another header applies).
            excluded.append(Reason(
                NO_CERTIFICATION,
                f"certification {header.pk} (version {header.version_id}) "
                f"measured other content and does not apply to version "
                f"{version.pk}: {content[0]} changed"))
            continue
        if differing:
            excluded.append(Reason(
                STALE_CERTIFICATION,
                f"certification {header.pk} (version {header.version_id}) "
                f"is stale: {differing[0]} changed"))
            continue
        if (header.verdict == LanguageCertification.VERDICT_PASS
                and not certification.reference_matches(header, reference)):
            excluded.append(
                Reason(STALE_CERTIFICATION,
                       f"certification {header.pk} (version "
                       f"{header.version_id}) is stale: the {language} "
                       f"reference it measured is no longer the approved, "
                       f"active reference")
                if reference is not None else
                Reason(MISSING_REFERENCE,
                       f"certification {header.pk} (version "
                       f"{header.version_id}) cannot stand: no approved, "
                       f"active {language} reference"))
            continue
        if header.verdict != LanguageCertification.VERDICT_PASS:
            rows = CertificationEvidence.objects.using(alias).filter(
                version_id=header.version_id, language=language,
                detail__run_id=str(header.run_id))
            if rows.filter(outcome="FAIL").exists():
                return Derived(FAILED, coded(
                    FAILED_CERTIFICATION, list(header.blockers or [])
                    or [f"certification {header.pk} failed"]),
                    code=FAILED_CERTIFICATION)
            excluded.append(Reason(
                INCOMPLETE_CERTIFICATION,
                f"certification {header.pk} did not pass: "
                f"{(header.blockers or ['?'])[0]}"))
            continue
        evidence = [
            {"probe": e.probe, "case_id": e.case_id, "outcome": e.outcome,
             "harness_digest": e.harness_digest,
             "generator_digest": e.generator_digest,
             "runtime_identity_id": e.runtime_identity_id,
             "created_at": e.created_at}
            for e in CertificationEvidence.objects.using(alias).filter(
                version_id=header.version_id, language=language,
                detail__run_id=str(header.run_id))]
        state = language_certification(
            True, [], evidence, [c.id for c in spec.cases],
            harness_digest=current["harness_digest"],
            generator_digest=current["generator_digest"],
            runtime_identity_id=runtime_identity.pk, risk_tier=None,
            require_reference=True)
        if state.state == CERTIFIED:
            state.source = header.pk
            return state
        excluded.append(Reason(
            INCOMPLETE_CERTIFICATION,
            f"certification {header.pk}: {state.reasons[:1]}"))
    if not excluded:
        excluded = [Reason(
            NO_CERTIFICATION,
            f"no {CERT_POLICY_VERSION} certification of {language} on "
            f"runtime {runtime_identity.pk}")]
    return Derived(NOT_CERTIFIED, excluded,
                   code=_primary_certification_code(excluded))


#: The digests that describe the VERSION's own content (graded spec, suite,
#: generated starter and harness). A header of another version differing in
#: one of these certified different content. The others (wire contract,
#: generator, grader) are the environment: a difference there means the
#: certification went STALE.
CONTENT_DIGESTS = ("graded_spec_digest", "suite_digest", "starter_digest",
                   "harness_digest")

#: When no header certifies, the state is the most advanced one any header
#: reached: a header that matched the content but is incomplete beats a
#: stale one, which beats a missing reference, which beats none at all.
_CERTIFICATION_PRECEDENCE = (INCOMPLETE_CERTIFICATION, STALE_CERTIFICATION,
                             MISSING_REFERENCE, NO_CERTIFICATION)


def _primary_certification_code(reasons):
    codes = set(reason_codes(reasons))
    for code in _CERTIFICATION_PRECEDENCE:
        if code in codes:
            return code
    return NO_CERTIFICATION


def current_version_id(question, alias):
    """VersionActivation's latest row wins; else the legacy content match."""
    from groups import question_versions
    from groups.models import VersionActivation

    activation = (VersionActivation.objects.using(alias)
                  .filter(question_id=question.pk)
                  .order_by("-created_at", "-pk").first())
    if activation is not None:
        return activation.version_id
    served = question_versions.version_for_graded_content(question, alias)
    return None if served is None else served.pk


def derive(version, language, using=None, now=None, policy=POLICY,
           runtime_identity=None):
    """
    All five dimensions for (`version`, `language`), from the database.
    Read-only. For a legacy snapshot every technical dimension is
    NOT_CANONICAL / NOT_CERTIFIED with its reason; a version whose recorded
    spec is invalid is never treated as legacy — it is refused.
    """
    from django.utils import timezone

    from groups import execution_identity as ei
    from groups import question_versions
    from groups.models import (
        AdequacyReport, CertificationEvidence, EducationalReview,
        OracleExecution, Question,
    )

    alias = using or "default"
    now = now or timezone.now()
    spec, spec_problem = question_versions.spec_for(version, alias)
    case_ids = None if spec is None else [c.id for c in spec.cases]

    adequacy_row = (AdequacyReport.objects.using(alias)
                    .filter(version=version).order_by("-created_at").first())
    adequacy = None if adequacy_row is None else {
        "policy_version": adequacy_row.policy_version,
        "verdict": adequacy_row.verdict,
        "validator_self_test": adequacy_row.validator_self_test}

    def certification_for(lang, runtime_identity_id):
        if spec is None:
            return Derived(NOT_CERTIFIED, [spec_problem or (
                "a legacy snapshot is not certifiable: certification binds "
                "a canonical spec's cases to a generated harness")])
        supported, reasons, harness, generator = _current_binding(spec, lang)
        evidence = [
            {"probe": e.probe, "case_id": e.case_id, "outcome": e.outcome,
             "harness_digest": e.harness_digest,
             "generator_digest": e.generator_digest,
             "runtime_identity_id": e.runtime_identity_id,
             "created_at": e.created_at}
            for e in CertificationEvidence.objects.using(alias).filter(
                version=version, language=lang)]
        return language_certification(
            supported, reasons, evidence, case_ids,
            harness_digest=harness, generator_digest=generator,
            runtime_identity_id=runtime_identity_id,
            risk_tier=adequacy_row.risk_tier if adequacy_row else None)

    # Oracle runs carry no canonical case id yet (Phase 5 defines how a
    # canonical Oracle run names its case), so none can confirm a case: the
    # dimension stays UNVERIFIED, with its reasons, until that exists.
    runs = [
        {"case_id": None, "source_class": row.source_class,
         "output_digest": row.output_digest, "status": row.status,
         "language": row.language,
         "runtime_identity_id": row.runtime_identity_id,
         "executed_at": row.executed_at}
        for row in OracleExecution.objects.using(alias).filter(
            question_version=version)]
    certified = {}
    for key in {(r["language"], r["runtime_identity_id"]) for r in runs
                if r["runtime_identity_id"] is not None}:
        binding = certification_for(*key)
        if binding.state == CERTIFIED and binding.since is not None:
            certified[key] = binding.since
    if spec_problem:
        correctness = Derived(UNVERIFIED, [spec_problem])
    else:
        correctness = canonical_correctness(case_ids, {}, runs, adequacy,
                                            policy,
                                            certified_bindings=certified)

    # The runtime that GRADES this language now (F7): configured provider,
    # host and language id — not any observation for the language. A caller
    # may name another runtime (Phase 5: the labelled local stand-in); its
    # own observation decides assurance, and a stand-in is UNKNOWN.
    if runtime_identity is None:
        observation = ei.latest_observation(language, alias)
    else:
        from groups.models import RuntimeObservation

        observation = (RuntimeObservation.objects.using(alias)
                       .select_related("identity")
                       .filter(identity=runtime_identity)
                       .order_by("-observed_at").first())
    identity = runtime_identity or (
        None if observation is None else observation.identity)
    assurance = execution_assurance(
        identity, None if observation is None else observation.observed_at,
        now)
    from groups.models import LanguageCertification

    if spec is not None and identity is not None and \
            LanguageCertification.objects.using(alias).filter(
                version__question_id=version.question_id,
                language=language).exists():
        certification = certification_state(version, language, identity,
                                            using=alias)
    else:
        certification = certification_for(
            language, None if identity is None else identity.pk)

    reviews = [{"decision": r.decision, "rubric": r.rubric,
                "created_at": r.created_at}
               for r in EducationalReview.objects.using(alias).filter(
                   version=version)]
    educational = educational_readiness(reviews,
                                        EducationalReview.RUBRIC_KEYS)

    # Current means SERVED (R2, audit F8): the version whose content is what
    # a learner is graded against right now — not merely the newest row. A
    # question edited after its last snapshot has no current version at all.
    # Phase 5 (G4): an activated version is current; with no activation,
    # the legacy content match decides as before.
    question = Question.objects.using(alias).get(pk=version.question_id)
    is_current = current_version_id(question, alias) == version.pk
    eligibility = adaptive_eligibility(
        published=question.status == Question.STATUS_PUBLISHED,
        is_current=is_current, correctness=correctness,
        certification=certification, assurance=assurance,
        educational=educational, policy=policy)
    return {"canonical_correctness": correctness,
            "language_certification": certification,
            "execution_assurance": assurance,
            "educational_readiness": educational,
            "adaptive_eligibility": eligibility,
            "policy": dict(policy)}


# ═══════════════════════════════════════════════════════════════════════
# QP-G91 (S8): may (version, language) be served as TRUSTED?
# ═══════════════════════════════════════════════════════════════════════

#: The label every surface prints for evidence recorded on the local
#: stand-in runtime (owner decision D3). Exact text; tests pin it.
STANDIN_LABEL = "LOCAL STAND-IN — ASSURANCE UNKNOWN — NOT ELIGIBLE"


def eligibility_reason_code(reason):
    """
    The stable code of one eligibility reason: the `code` the check that
    produced it attached (QP-G94). UNCODED for a plain string — no wording
    is ever inspected (the QP-G91 substring table is gone).
    """
    return reason_code(reason)


def configured_runtime(language, using="default"):
    """
    (RuntimeIdentity or None, assurance Derived) of the runtime that GRADES
    `language` now: the configured provider/host/language id, never "any
    observation" (F7). Read-only; never the local stand-in, whose provider
    is not the configured one.
    """
    from django.utils import timezone

    observation = execution_identity.latest_observation(language, using)
    identity = None if observation is None else observation.identity
    assurance = execution_assurance(
        identity, None if observation is None else observation.observed_at,
        timezone.now())
    return identity, assurance


def canonical_language_eligibility(version, language, *,
                                   runtime_identity=None, using="default",
                                   require_published=True):
    """
    STABLE INTERFACE (QP-G91, for serving — Agent C). READ-ONLY.

    (eligible: bool, reasons: list[Reason]) — whether canonical `version`
    may be served as TRUSTED in `language`. `eligible` is True only when
    EVERY reason list is empty. Each reason is a `Reason` (a `str`) whose
    `code` names the check that produced it (QP-G94); consumers branch on
    codes, never on wording.

      1. `version` is a canonical (PIPELINE) version with a valid spec, and
         `language` is supported by the spec          [NOT_CANONICAL,
                                                       UNSUPPORTED_LANGUAGE];
      2. `version` is the question's CURRENT canonical version
         (`authoring_evidence.current_canonical_version`)      [NOT_CURRENT]
         and is ACTIVATED (review E-01)                       [NOT_ACTIVATED];
      3. the question is PUBLISHED (unless `require_published=False`)
         [NOT_PUBLISHED] and is not RETIRED/BLOCKED (GR-124)
         [STATUS_NOT_SERVABLE];
      4. the runtime — `runtime_identity`, else the CONFIGURED runtime for
         `language` (`configured_runtime`) — exists [NO_RUNTIME], is NOT
         the local stand-in (`STANDIN_LABEL`, never eligible, D3)
         [STANDIN_ONLY], is for this language [WRONG_RUNTIME], and its
         latest observation is fresh [ASSURANCE_UNKNOWN];
      5. `language` is CERTIFIED on that runtime for this version
         (`certification_state`, content-addressed, cert-policy-1) — the
         reason carries the certification's own code [NO_CERTIFICATION,
         STALE_CERTIFICATION, INCOMPLETE_CERTIFICATION,
         FAILED_CERTIFICATION, MISSING_REFERENCE];
      6. a schema-2 QuestionApproval bound to exactly this version exists,
         is PROMOTED [NO_PROMOTED_APPROVAL], the question is
         ORACLE_VERIFIED [NOT_ORACLE_VERIFIED], and the whole chain it rests
         on re-validates NOW
         (`authoring_evidence.canonical_promoted_approval_problems`, the ONE
         composition promotion and publication use — its decision is never
         re-implemented here). Its reasons are coded by WHICH sub-check
         produced them: an educational REJECT/REVISE or missing ACCEPT
         [EDUCATIONAL_BLOCK], a technical REJECT of the artifact
         [TECHNICAL_REJECTION], anything else [APPROVAL_CHAIN_INVALID].

    Never raises for a missing piece; every gap is a reason. Database errors
    propagate (a reader that cannot read must not answer "eligible").
    Stricter than nothing and weaker than `derive()`'s
    `adaptive_eligibility`, which additionally demands a calibrated policy,
    two independent correctness sources and a PINNED runtime (H6) — none of
    which exists today.
    """
    from groups import authoring_evidence, certification, question_versions
    from groups.models import Question, QuestionVersion

    alias = using or "default"
    reasons = []
    if version is None:
        return False, [Reason(NO_VERSION, "no version")]
    spec, problem = question_versions.spec_for(version, alias)
    if version.origin != QuestionVersion.ORIGIN_PIPELINE or spec is None:
        return False, [Reason(
            NOT_CANONICAL_VERSION,
            problem or f"version {version.pk} is not a canonical version (a "
                       f"legacy snapshot is served by the legacy predicate "
                       f"only)")]
    support = spec.language_support()
    if language not in support:
        return False, [Reason(UNSUPPORTED_LANGUAGE,
                              f"{language!r} is not a certifiable language")]
    supported, why = support[language]
    if not supported:
        return False, [Reason(UNSUPPORTED_LANGUAGE,
                              f"{language} is UNSUPPORTED by this spec: "
                              f"{why}")]

    question = Question.objects.using(alias).get(pk=version.question_id)
    current = authoring_evidence.current_canonical_version(question, alias)
    if current is None or current.pk != version.pk:
        reasons.append(Reason(
            NOT_CURRENT,
            f"version {version.pk} is not the current canonical version of "
            f"question {question.pk} (current: "
            f"{getattr(current, 'pk', None)})"))
    activation = authoring_evidence.canonical_activation_problems(
        version.pk, using=alias)
    reasons.extend(coded(NOT_ACTIVATED, activation))
    if question.status in (Question.STATUS_RETIRED, Question.STATUS_BLOCKED):
        reasons.append(Reason(
            STATUS_NOT_SERVABLE,
            f"question {question.pk} is {question.status} and is never "
            f"served (GR-124)"))
    elif require_published and question.status != Question.STATUS_PUBLISHED:
        reasons.append(Reason(
            NOT_PUBLISHED,
            f"question {question.pk} is {question.status}, not PUBLISHED"))

    if runtime_identity is None:
        identity, assurance = configured_runtime(language, alias)
    else:
        from django.utils import timezone

        from groups.models import RuntimeObservation

        identity = runtime_identity
        observation = (RuntimeObservation.objects.using(alias)
                       .filter(identity=identity)
                       .order_by("-observed_at").first())
        assurance = execution_assurance(
            identity, None if observation is None else observation.observed_at,
            timezone.now())
    if identity is None:
        reasons.append(Reason(
            NO_RUNTIME,
            f"no runtime for {language} has been observed on the configured "
            f"provider; nothing can be certified on it"))
    elif certification.is_standin(identity):
        reasons.append(Reason(
            STANDIN_ONLY,
            f"{STANDIN_LABEL}: runtime {identity.pk} is the local stand-in "
            f"({identity.runtime_name})"))
    else:
        if identity.language_key != language:
            reasons.append(Reason(
                WRONG_RUNTIME,
                f"runtime {identity.pk} is for {identity.language_key}, not "
                f"{language}"))
        if assurance.state == execution_identity.ASSURANCE_UNKNOWN:
            reasons.append(Reason(
                ASSURANCE_UNKNOWN,
                f"runtime {identity.pk} assurance is UNKNOWN: "
                f"{assurance.reasons[:1]}"))
        state = certification_state(version, language, identity,
                                    using=alias)
        if state.state != CERTIFIED:
            reasons.append(Reason(
                state.code or NO_CERTIFICATION,
                f"{language} is {state.state} on runtime {identity.pk}: "
                f"{[str(r) for r in state.reasons[:2]]}"))
    reasons.extend(_approval_chain_reasons(version, question, alias,
                                           already=reasons))
    return (not reasons), reasons


def _approval_chain_reasons(version, question, alias, *, already=()):
    """
    `authoring_evidence.canonical_promoted_approval_problems(version)` — the
    ONE decision promotion and publication use — with each reason coded by
    the sub-check that produced it. A reason is matched to a sub-check by
    EXACT equality with that sub-check's own output for the same inputs
    (the same function, called again, returns the same sentence), never by
    a substring. A reason already given (e.g. the activation refusal, which
    the chain repeats) is not repeated.
    """
    from groups import authoring_evidence
    from groups.models import Question

    problems = authoring_evidence.canonical_promoted_approval_problems(
        version, using=alias)
    if not problems:
        return []
    approval = authoring_evidence.canonical_approval_for(version, using=alias)
    by_check = {}

    def tag(code, sentences):
        for sentence in sentences or ():
            by_check.setdefault(str(sentence), code)

    # The composition's documented order: no approval -> one sentence;
    # else "not promoted" (if so), then "not ORACLE_VERIFIED" (if so), then
    # the chain. Pinned by test_qpg94_trust_codes.
    index = 0
    if approval is None:
        tag(NO_PROMOTED_APPROVAL, problems[:1])
    else:
        if approval.promoted_at is None:
            tag(NO_PROMOTED_APPROVAL, problems[index:index + 1])
            index += 1
        if question.trust_state != Question.TRUST_ORACLE_VERIFIED:
            tag(NOT_ORACLE_VERIFIED, problems[index:index + 1])
    tag(NOT_ACTIVATED, authoring_evidence.canonical_activation_problems(
        version.pk, using=alias))
    if approval is not None:
        # The same call the chain makes (review G-10): without the
        # technical reviewer the GR-153 sentence never matched and was
        # coded APPROVAL_CHAIN_INVALID.
        tag(EDUCATIONAL_BLOCK, authoring_evidence.educational_problems(
            version.pk, using=alias, require_accept=True,
            approver_id=approval.approved_by_id,
            technical_reviewer_id=authoring_evidence
            .approval_technical_reviewer_id(approval, using=alias)))
        tag(TECHNICAL_REJECTION, authoring_evidence.rejection_problems(
            question, approval.artifact_digest, using=alias))
    given = {str(reason) for reason in already}
    return [Reason(by_check.get(str(problem), APPROVAL_CHAIN_INVALID),
                   problem)
            for problem in problems if str(problem) not in given]


# ═══════════════════════════════════════════════════════════════════════
# QP-G94 (GR-149): what an eligibility decision depends on
# ═══════════════════════════════════════════════════════════════════════

#: Bump when the fingerprint's composition changes (old entries then miss).
#: elig-fp-2 (QP-G94 review G-01): per-language inputs cover the reference
#: language and the quality campaign's runtime language too.
FINGERPRINT_VERSION = "elig-fp-2"


def eligibility_fingerprint(version, language, using="default"):
    """
    (key, expires_at) — a cache key covering EVERY input of
    `canonical_language_eligibility(version, language)` with the configured
    runtime, and the instant after which a decision must not be reused.
    READ-ONLY. Raises on any database error (the caller then bypasses the
    cache: fail closed).

    The key holds, in order:
      * the fingerprint and trust-policy identity: FINGERPRINT_VERSION,
        cert-policy-1, the quality policy version, the canonical contract,
        the derivation policy version, the wire contract, the grader digest
        and this language's generator digest;
      * the exact version: id, digest, origin; the newest canonical version
        of its question (a newer one makes this one not current);
      * the question: status and trust state (publication, GR-124
        withdrawal, promotion/demotion);
      * the ACTIVATION in force: its id and version id;
      * every APPROVAL bound to the version: id and promotion stamp;
      * EDUCATIONAL reviews of the version and its identical-content
        siblings (a REJECT/REVISE of either blocks it): max id and count;
      * TECHNICAL reviews of the question (ACCEPT or REJECT of the
        artifact): max id and count;
      * quality runs and Oracle executions of the version: max id and count;
      * every reference of the question: id, language, active flag, review
        state, source hash, approval time (references are mutable rows);
      * per DEPENDENT language — this language, the version's reference
        language, and the language of every runtime a quality run of the
        version measured on (the approval chain every language re-derives
        reads the reference language's certification and the campaign
        runtime's configured state; QP-G94 review G-01) — the certification
        headers and probe rows for the question (max id and count) and the
        CONFIGURED runtime (latest observation's id and identity).

    Every evidence table is append-only, so a new row changes a max id; the
    mutable inputs (question status, references, promotion stamp) are read
    by value. `expires_at` is the EARLIEST moment any dependent language's
    latest observation leaves the monitor window (assurance then becomes
    UNKNOWN by the passage of time alone, with no row changing), or None
    when nothing was observed (a negative decision, which time cannot make
    positive).
    """
    from django.db.models import Count, Max

    from groups import authoring_evidence, certification
    from groups import canonical_grading
    from groups.canonical import bindings
    from groups.models import (
        CertificationEvidence, EducationalReview, LanguageCertification,
        OracleExecution, Question, QualityRun, QuestionApproval,
        QuestionReview, QuestionVersion, ReferenceSolution, VersionActivation,
    )

    alias = using or "default"

    def agg(queryset):
        row = queryset.aggregate(top=Max("pk"), n=Count("pk"))
        return (row["top"], row["n"])

    question_id = version.question_id
    question = (Question.objects.using(alias).filter(pk=question_id)
                .values_list("status", "trust_state").first())
    activation = (VersionActivation.objects.using(alias)
                  .filter(question_id=question_id)
                  .order_by("-created_at", "-pk")
                  .values_list("pk", "version_id").first())
    newest = (QuestionVersion.objects.using(alias)
              .filter(question_id=question_id,
                      origin=QuestionVersion.ORIGIN_PIPELINE)
              .order_by("-number").values_list("pk", flat=True).first())
    stored = (QuestionVersion.objects.using(alias).filter(pk=version.pk)
              .values_list("digest", "origin").first())
    siblings = authoring_evidence.same_content_version_ids(version.pk,
                                                           using=alias)
    approvals = tuple(QuestionApproval.objects.using(alias)
                      .filter(question_version_id=version.pk).order_by("pk")
                      .values_list("pk", "promoted_at"))
    references = tuple(ReferenceSolution.objects.using(alias)
                       .filter(question_id=question_id).order_by("pk")
                       .values_list("pk", "language", "is_active",
                                    "review_state", "source_hash",
                                    "approved_at"))
    from groups.models import RuntimeIdentity

    reference_language = ((stored_manifest(version, alias) or {})
                          .get("reference_language") or "python")
    campaign_languages = set(
        RuntimeIdentity.objects.using(alias)
        .filter(pk__in=QualityRun.objects.using(alias)
                .filter(question_version_id=version.pk,
                        runtime_identity__isnull=False)
                .values("runtime_identity_id"))
        .values_list("language_key", flat=True))
    dependent = sorted({language, reference_language} | campaign_languages)
    per_language = []
    observed = []
    for each in dependent:
        observation = execution_identity.latest_observation(each, alias)
        if observation is not None:
            observed.append(observation.observed_at)
        per_language.append((
            each,
            agg(LanguageCertification.objects.using(alias)
                .filter(version__question_id=question_id, language=each)),
            agg(CertificationEvidence.objects.using(alias)
                .filter(version__question_id=question_id, language=each)),
            None if observation is None else (observation.pk,
                                              observation.identity_id)))
    key = (
        FINGERPRINT_VERSION, CERT_POLICY_VERSION,
        authoring_evidence.QUALITY_POLICY_VERSION,
        authoring_evidence.CANONICAL_CONTRACT, POLICY["version"],
        certification.CANONICAL_WIRE_CONTRACT,
        canonical_grading.grader_digest(),
        bindings.generator_digest(language),
        alias, language,
        version.pk, version.digest, version.origin, stored, newest,
        question, activation, approvals,
        agg(EducationalReview.objects.using(alias)
            .filter(version_id__in=siblings)),
        agg(QuestionReview.objects.using(alias)
            .filter(question_id=question_id)),
        agg(QualityRun.objects.using(alias)
            .filter(question_version_id=version.pk)),
        agg(OracleExecution.objects.using(alias)
            .filter(question_version_id=version.pk)),
        references,
        tuple(per_language),
    )
    expires_at = (min(observed) + execution_identity.MONITOR_WINDOW
                  if observed else None)
    return key, expires_at


def stored_manifest(version, alias):
    """The version's manifest as STORED (the fingerprint must not trust an
    in-memory instance for which language is the reference)."""
    from groups.models import QuestionVersion

    return (QuestionVersion.objects.using(alias).filter(pk=version.pk)
            .values_list("manifest", flat=True).first())
