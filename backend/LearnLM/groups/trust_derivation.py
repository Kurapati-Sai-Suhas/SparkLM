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


@dataclass
class Derived:
    state: str
    reasons: list = field(default_factory=list)
    #: For a CERTIFIED binding: when the last probe it rests on was recorded.
    #: Evidence produced through the binding counts only from then on (T6).
    since: object = None

    def to_json(self):
        return {"state": self.state, "reasons": list(self.reasons),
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
        return Derived(UNSUPPORTED, list(support_reasons))
    if runtime_identity_id is None:
        return Derived(NOT_CERTIFIED, ["no runtime identity to certify on"])
    relevant = [e for e in evidence
                if e.get("runtime_identity_id") == runtime_identity_id
                and e.get("harness_digest") == harness_digest
                and e.get("generator_digest") == generator_digest]
    if any(e.get("outcome") == "FAIL" for e in relevant):
        return Derived(FAILED, [
            f"{e['probe']} failed{' for case ' + e['case_id'] if e.get('case_id') else ''}"
            for e in relevant if e.get("outcome") == "FAIL"])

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
        return Derived(NOT_CERTIFIED, reasons)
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
        return Derived(NOT_CERTIFIED, [problem or "a legacy snapshot is not "
                                                  "certifiable"])
    supported, reasons = spec.language_support()[language]
    if not supported:
        return Derived(UNSUPPORTED, list(reasons))
    if runtime_identity is None:
        return Derived(NOT_CERTIFIED, ["no runtime identity to certify on"])
    drift = certification.binding_problems(version, spec, language, alias)
    if drift:
        return Derived(NOT_CERTIFIED, drift)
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
        if differing:
            excluded.append(f"certification {header.pk} (version "
                            f"{header.version_id}) is stale: {differing[0]} "
                            f"changed")
            continue
        if (header.verdict == LanguageCertification.VERDICT_PASS
                and not certification.reference_matches(header, reference)):
            excluded.append(
                f"certification {header.pk} (version {header.version_id}) "
                f"is stale: the {language} reference it measured is no "
                f"longer the approved, active reference"
                if reference is not None else
                f"certification {header.pk} (version {header.version_id}) "
                f"cannot stand: no approved, active {language} reference")
            continue
        if header.verdict != LanguageCertification.VERDICT_PASS:
            rows = CertificationEvidence.objects.using(alias).filter(
                version_id=header.version_id, language=language,
                detail__run_id=str(header.run_id))
            if rows.filter(outcome="FAIL").exists():
                return Derived(FAILED, list(header.blockers or [])
                               or [f"certification {header.pk} failed"])
            excluded.append(f"certification {header.pk} did not pass: "
                            f"{(header.blockers or ['?'])[0]}")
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
            return state
        excluded.append(f"certification {header.pk}: {state.reasons[:1]}")
    return Derived(NOT_CERTIFIED, excluded or [
        f"no {CERT_POLICY_VERSION} certification of {language} on runtime "
        f"{runtime_identity.pk}"])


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
