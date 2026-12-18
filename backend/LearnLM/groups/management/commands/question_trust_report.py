"""
Explain a question's trust, dimension by dimension (D-core Phase 3).

    python manage.py question_trust_report --question 42 [--language java]

READ-ONLY. For the question's latest recorded version it prints the five
DERIVED dimensions — canonical correctness, language certification,
execution assurance, educational readiness, adaptive eligibility — each with
the reasons it holds the state it does, beside the LEGACY state that still
governs serving (status, trust_state, verified_language, and the legacy
predicate's answer). Nothing is written and nothing is decided here: it is
the observability surface an engineer reads to debug a verdict or a trust
question months later.

    python manage.py question_trust_report --version 7 [--language java]

(QP-G91 S8, QP-G94 GR-150) one CANONICAL version: its activation, its
technical approval and promotion and EXACTLY the evidence that approval
cites, its educational reviews — three distinct facts, never merged — and
per language the certification on the CONFIGURED runtime (absent / stale /
incomplete / failed / Judge0, with the header it rests on, which may be
another version's header reused by content address), any stand-in
certification (labelled, never eligible), and the eligibility decision with
its machine-readable reason codes.
"""

import json

from django.core.management.base import BaseCommand, CommandError

from common import languages
from groups import question_versions as qv
from groups import trust_derivation as td
from groups.management.commands._question_trust import (
    VersionFlagMixin, add_version_argument,
)
from groups.models import Question


class Command(VersionFlagMixin, BaseCommand):
    help = "Print a question's derived trust and its reasons. Read-only."

    def add_arguments(self, parser):
        parser.add_argument("--question", type=int)
        add_version_argument(parser)
        parser.add_argument("--language", action="append", default=[])
        parser.add_argument("--alias", default="default")
        parser.add_argument("--json", action="store_true")

    def handle(self, *args, **options):
        alias = options["alias"]
        if options.get("version_id") is not None:
            return self._handle_canonical(options, alias)
        if options.get("question") is None:
            raise CommandError("--question or --version is required")
        question = Question.objects.using(alias).filter(
            pk=options["question"]).first()
        if question is None:
            raise CommandError(f"no such question: {options['question']}")
        wanted = [languages.canonical(name) for name in options["language"]] \
            or list(languages.CANONICAL_KEYS)
        if None in wanted:
            raise CommandError("unknown language")

        version = qv.latest_version(question, alias)
        current = qv.version_for_graded_content(question, alias)
        payload = {
            "question": question.pk,
            "legacy": {
                "status": question.status,
                "trust_state": question.trust_state,
                "verified_language": question.verified_language,
                "adaptive_eligible_for": {
                    lang: question.adaptive_eligible_for(lang)
                    for lang in wanted},
            },
            "latest_version": None if version is None else {
                "number": version.number, "digest": version.digest,
                "origin": version.origin,
                "change_classes": version.change_classes,
                "matches_current_content": current is not None
                and current.pk == version.pk,
            },
            "derived": {},
        }
        if version is not None:
            for lang in wanted:
                derived = td.derive(version, lang, using=alias)
                payload["derived"][lang] = {
                    key: (value.to_json() if hasattr(value, "to_json")
                          else value)
                    for key, value in derived.items()}

        if options["json"]:
            self.stdout.write(json.dumps(payload, indent=2, sort_keys=True,
                                         default=str))
            return
        write = self.stdout.write
        write(self.style.MIGRATE_HEADING(f"TRUST REPORT q{question.pk}"))
        legacy = payload["legacy"]
        write(f"  legacy          status={legacy['status']} "
              f"trust={legacy['trust_state']} "
              f"verified_language={legacy['verified_language']}")
        if version is None:
            write("  no recorded version: nothing can be derived "
                  "(run question_versions)")
            return
        latest = payload["latest_version"]
        write(f"  version         v{latest['number']} {latest['digest'][:16]} "
              f"{latest['origin']} matches-current="
              f"{latest['matches_current_content']}")
        for lang, dims in payload["derived"].items():
            write(f"  [{lang}] legacy-eligible="
                  f"{legacy['adaptive_eligible_for'][lang]}")
            for name in ("canonical_correctness", "language_certification",
                         "execution_assurance", "educational_readiness",
                         "adaptive_eligibility"):
                dim = dims[name]
                write(f"      {name:<24} {dim['state']}")
                for reason in dim["reasons"][:4]:
                    write(f"          - {reason}")

    # ── QP-G91 (S8) / QP-G94 (GR-150): one canonical version ──────────

    #: Per-language labels, exact (tests and readers pin them).
    NO_CERTIFICATION = "NO CERTIFICATION"
    JUDGE0_CERTIFICATION = "JUDGE0 CERTIFICATION"
    STALE_EVIDENCE = "STALE EVIDENCE"
    STALE_CERTIFICATION = "STALE CERTIFICATION"
    INCOMPLETE_CERTIFICATION = "INCOMPLETE CERTIFICATION"
    FAILED_CERTIFICATION = "FAILED CERTIFICATION"
    NO_RUNTIME = "NO CONFIGURED RUNTIME"
    MISSING_REFERENCE = "MISSING REFERENCE"
    UNSUPPORTED_LANGUAGE = "UNSUPPORTED LANGUAGE"
    ELIGIBLE = "ELIGIBLE"
    NOT_ELIGIBLE = "NOT ELIGIBLE"
    MISSING_EDUCATIONAL_REVIEW = "MISSING EDUCATIONAL REVIEW"
    EDUCATIONAL_REVIEW_BLOCKS = "EDUCATIONAL REVIEW BLOCKS"
    MISSING_TECHNICAL_REVIEW = "MISSING TECHNICAL REVIEW"
    INCOMPLETE_QUALITY_CAMPAIGN = "INCOMPLETE QUALITY CAMPAIGN"
    # Version-level, kept DISTINCT (GR-150): activation, technical
    # approval/promotion and educational review are three different facts.
    ACTIVATED = "ACTIVATED"
    NOT_ACTIVATED = "NOT ACTIVATED"
    NO_TECHNICAL_APPROVAL = "NO TECHNICAL APPROVAL"
    APPROVED_NOT_PROMOTED = "TECHNICAL APPROVAL (NOT PROMOTED)"
    APPROVED_PROMOTED = "TECHNICAL APPROVAL PROMOTED"
    APPROVAL_CHAIN_BROKEN = "APPROVAL CHAIN DOES NOT RE-VALIDATE"

    #: certification code -> label (a CERTIFIED state is labelled by the
    #: provider it was measured on, in `_certification_label`).
    CERTIFICATION_LABELS = {
        td.NO_CERTIFICATION: NO_CERTIFICATION,
        td.STALE_CERTIFICATION: STALE_CERTIFICATION,
        td.INCOMPLETE_CERTIFICATION: INCOMPLETE_CERTIFICATION,
        td.FAILED_CERTIFICATION: FAILED_CERTIFICATION,
        td.MISSING_REFERENCE: MISSING_REFERENCE,
        td.NO_RUNTIME: NO_RUNTIME,
        td.UNSUPPORTED_LANGUAGE: UNSUPPORTED_LANGUAGE,
    }

    @staticmethod
    def _reasons_json(reasons):
        return [{"code": td.reason_code(r), "message": str(r)}
                for r in reasons or ()]

    def _certification_entry(self, version, lang, identity, assurance,
                             alias):
        """The certification of (version, lang) on ONE runtime, with the
        header it rests on. Never claims another language's header."""
        from groups.models import LanguageCertification

        state = td.certification_state(version, lang, identity, using=alias)
        entry = {"runtime": identity.pk, "provider": identity.provider,
                 "runtime_language": identity.language_key,
                 "assurance": None if assurance is None else assurance.state,
                 "state": state.state, "code": state.code,
                 "reasons": self._reasons_json(state.reasons[:4]),
                 "header": None}
        if state.state == td.CERTIFIED and state.source is not None:
            header = LanguageCertification.objects.using(alias).get(
                pk=state.source)
            if header.language != lang or identity.language_key != lang:
                # Defensive: certification_state filters by language; a
                # header of another language is never reported as this
                # language's certification.
                entry.update(state=td.NOT_CERTIFIED,
                             code=td.WRONG_RUNTIME, header=None)
                return entry
            entry["header"] = {
                "id": header.pk, "version": header.version_id,
                "reused_from_other_version": header.version_id != version.pk,
                "run_id": str(header.run_id), "verdict": header.verdict,
                "policy_version": header.policy_version,
                "created_at": str(header.created_at)}
        return entry

    def _certification_label(self, entry):
        if entry["state"] == td.CERTIFIED:
            provider = str(entry["provider"])
            label = (self.JUDGE0_CERTIFICATION if provider.startswith("judge0")
                     else f"CERTIFICATION ON {provider}")
            if entry.get("assurance") == "UNKNOWN":
                label += " (ASSURANCE UNKNOWN)"
            return label
        return self.CERTIFICATION_LABELS.get(entry["code"],
                                             self.NO_CERTIFICATION)

    def _activation(self, version, alias):
        from groups.models import VersionActivation

        latest = (VersionActivation.objects.using(alias)
                  .filter(question_id=version.question_id)
                  .order_by("-created_at", "-pk").first())
        if latest is None:
            state = "NO ACTIVATION"
        elif latest.version_id == version.pk:
            state = "THIS VERSION"
        elif latest.version_id is None:
            state = "LEGACY CONTENT"
        else:
            state = "OTHER VERSION"
        return {"state": state,
                "label": (self.ACTIVATED if state == "THIS VERSION"
                          else self.NOT_ACTIVATED),
                "activation": None if latest is None else latest.pk,
                "active_version": None if latest is None
                else latest.version_id,
                "activated_by": None if latest is None
                else latest.activated_by_id,
                "activated_at": None if latest is None
                else str(latest.created_at)}

    def _approval(self, version, alias):
        """The technical approval of THIS version and EXACTLY the evidence
        it cites (run, review, reference, certification header) — not the
        latest of each (GR-150)."""
        from groups import authoring_evidence as evidence
        from groups.models import QualityRun, QuestionReview

        approval = evidence.canonical_approval_for(version, using=alias)
        latest_run = (QualityRun.objects.using(alias)
                      .filter(question_version=version,
                              execution_contract_version=evidence
                              .CANONICAL_CONTRACT)
                      .order_by("-recorded_at", "-pk").first())
        if approval is None:
            return approval, {
                "label": self.NO_TECHNICAL_APPROVAL, "approval": None,
                "latest_quality_run": getattr(latest_run, "pk", None)}
        run, _artifact, problems = evidence.canonical_approval_evidence_problems(
            approval, using=alias)
        review = QuestionReview.objects.using(alias).filter(
            pk=approval.review_id).first()
        cited_run = run or QualityRun.objects.using(alias).filter(
            pk=approval.quality_run_id).first()
        info = {
            "label": (self.APPROVED_PROMOTED if approval.promoted_at
                      else self.APPROVED_NOT_PROMOTED),
            "approval": approval.pk,
            "approved_by": approval.approved_by_id,
            "approved_at": str(approval.approved_at),
            "promoted_at": None if approval.promoted_at is None
            else str(approval.promoted_at),
            "artifact_digest": approval.artifact_digest,
            "cites": {
                "quality_run": approval.quality_run_id,
                "quality_run_runtime": getattr(cited_run,
                                               "runtime_identity_id", None),
                "review": approval.review_id,
                "review_decision": getattr(review, "decision", None),
                "reviewer": getattr(review, "reviewer_id", None),
                "reference": approval.reference_id,
                "reference_source_hash": approval.reference_source_hash,
            },
            "latest_quality_run": getattr(latest_run, "pk", None),
            "chain_problems": list(problems),
        }
        if latest_run is not None and latest_run.pk != approval.quality_run_id:
            info["note"] = (f"quality run {latest_run.pk} is newer than run "
                            f"{approval.quality_run_id}, which the approval "
                            f"cites; the approval rests on run "
                            f"{approval.quality_run_id} only")
        runtime = getattr(cited_run, "runtime_identity", None)
        language = getattr(cited_run, "reference_language", None)
        if runtime is not None and language:
            state = td.certification_state(version, language, runtime,
                                           using=alias)
            info["cites"]["reference_certification"] = {
                "language": language, "runtime": runtime.pk,
                "state": state.state, "code": state.code,
                "header": state.source}
        return approval, info

    def canonical_payload(self, version, wanted, alias):
        """Everything printed, as data. Read-only."""
        from groups import authoring_evidence as evidence
        from groups import certification
        from groups.models import (
            EducationalReview, LanguageCertification, QualityRun,
            QuestionReview,
        )

        spec, problems = evidence.canonical_spec(version, using=alias)
        if spec is None:
            raise CommandError("refusing: " + "; ".join(problems))
        version_labels = []
        activation = self._activation(version, alias)
        version_labels.append({"label": activation["label"], "reasons": [
            f"latest activation {activation['activation']} -> version "
            f"{activation['active_version']} ({activation['state']})"
            if activation["activation"] is not None else
            "the question has no activation; canonical content is not "
            "served and cannot be promoted, published or eligible"]})
        stale = evidence.canonical_version_problems(version, using=alias)
        if stale:
            version_labels.append({"label": self.STALE_EVIDENCE,
                                   "reasons": stale})
        reviews = list(EducationalReview.objects.using(alias)
                       .filter(version=version).order_by("pk"))
        edu = evidence.educational_problems(version.pk, using=alias,
                                            require_accept=True)
        if edu:
            version_labels.append({"label": self.MISSING_EDUCATIONAL_REVIEW
                                   if not reviews
                                   else self.EDUCATIONAL_REVIEW_BLOCKS,
                                   "reasons": edu})
        technical = list(QuestionReview.objects.using(alias)
                         .filter(question_version=version).order_by("pk"))
        if not any(r.decision == QuestionReview.DECISION_ACCEPT
                   for r in technical):
            version_labels.append({"label": self.MISSING_TECHNICAL_REVIEW,
                                   "reasons": ["no ACCEPT technical review "
                                               "of this version"]})
        approval, approval_info = self._approval(version, alias)
        reasons = []
        if approval_info.get("note"):
            reasons.append(approval_info["note"])
        if approval is not None:
            reasons.append(f"approval {approval.pk} cites quality run "
                           f"{approval.quality_run_id}, review "
                           f"{approval.review_id}, reference "
                           f"{approval.reference_id}")
        version_labels.append({"label": approval_info["label"],
                               "reasons": reasons})
        if approval_info.get("chain_problems"):
            version_labels.append({"label": self.APPROVAL_CHAIN_BROKEN,
                                   "reasons": approval_info["chain_problems"]})
        # The run the APPROVAL cites when there is one (GR-150); otherwise
        # the latest canonical run, as the candidate evidence.
        if approval is not None:
            run = (QualityRun.objects.using(alias).select_related(
                "runtime_identity").filter(pk=approval.quality_run_id).first())
        else:
            run = (QualityRun.objects.using(alias)
                   .filter(question_version=version,
                           execution_contract_version=evidence
                           .CANONICAL_CONTRACT)
                   .order_by("-recorded_at", "-pk").first())
        _l, reference, _p = certification.canonical_reference_problems(
            version, alias)
        run_problems = evidence.canonical_quality_run_problems(
            run, version, spec, reference, using=alias) if run is not None \
            else ["no canonical quality run of this version"]
        if run_problems:
            version_labels.append({"label": self.INCOMPLETE_QUALITY_CAMPAIGN,
                                   "reasons": run_problems})
        languages = {}
        support = spec.language_support()
        for lang in wanted:
            entry = {"labels": [], "reasons": [], "reason_codes": []}
            languages[lang] = entry
            supported, why = support.get(lang, (False, ["not certifiable"]))
            if not supported:
                entry["labels"].append(self.UNSUPPORTED_LANGUAGE)
                entry["reasons"] += list(why)
                entry["reason_codes"] = [td.UNSUPPORTED_LANGUAGE]
                entry["labels"].append(self.NOT_ELIGIBLE)
                continue
            if certification.reference_for(version.question_id, lang,
                                           alias) is None:
                entry["labels"].append(self.MISSING_REFERENCE)
            configured, assurance = td.configured_runtime(lang, alias)
            if configured is None:
                entry["configured"] = {"state": td.NOT_CERTIFIED,
                                       "code": td.NO_RUNTIME, "header": None}
                entry["labels"].append(self.NO_RUNTIME)
            else:
                entry["configured"] = self._certification_entry(
                    version, lang, configured, assurance, alias)
                label = self._certification_label(entry["configured"])
                if label not in entry["labels"]:
                    entry["labels"].append(label)
                if entry["configured"]["state"] != td.CERTIFIED:
                    entry["reasons"] += [
                        f"configured runtime: {r['message']}"
                        for r in entry["configured"]["reasons"][:3]]
            standin = certification.existing_standin_identity(lang, alias)
            if standin is not None and LanguageCertification.objects.using(
                    alias).filter(version__question_id=version.question_id,
                                  language=lang,
                                  runtime_identity=standin).exists():
                entry["standin"] = self._certification_entry(
                    version, lang, standin, None, alias)
                if entry["standin"]["state"] == td.CERTIFIED:
                    # D3: stand-in evidence is labelled, never eligible.
                    entry["labels"].append(td.STANDIN_LABEL)
                else:
                    entry["reasons"] += [
                        f"stand-in: {r['message']}"
                        for r in entry["standin"]["reasons"][:3]]
            eligible, reasons = td.canonical_language_eligibility(
                version, lang, using=alias)
            entry["labels"].append(self.ELIGIBLE if eligible
                                   else self.NOT_ELIGIBLE)
            entry["reasons"] += [str(r) for r in reasons]
            entry["reason_codes"] = td.reason_codes(reasons)
            entry["eligibility"] = {"eligible": eligible,
                                    "reasons": self._reasons_json(reasons)}
        return {"question": version.question_id, "version": version.pk,
                "number": version.number, "origin": version.origin,
                "digest": version.digest,
                "activation": activation,
                "technical_approval": approval_info,
                "technical_reviews": [
                    {"id": r.pk, "decision": r.decision,
                     "reviewer": r.reviewer_id,
                     "artifact_digest": r.artifact_digest}
                    for r in technical],
                "educational_reviews": [
                    {"id": r.pk, "decision": r.decision,
                     "reviewer": r.reviewer_id,
                     "rubric_complete": all(
                         (r.rubric or {}).get(key) is True
                         for key in EducationalReview.RUBRIC_KEYS)}
                    for r in reviews],
                "version_labels": version_labels, "languages": languages}

    def _handle_canonical(self, options, alias):
        from groups.canonical import bindings
        from groups.models import QuestionVersion

        version = QuestionVersion.objects.using(alias).filter(
            pk=options["version_id"]).first()
        if version is None:
            raise CommandError(f"no such version: {options['version_id']}")
        wanted = [languages.canonical(name) for name in options["language"]] \
            or list(bindings.CERTIFIABLE_LANGUAGES)
        if None in wanted:
            raise CommandError("unknown language")
        payload = self.canonical_payload(version, wanted, alias)
        if options["json"]:
            self.stdout.write(json.dumps(payload, indent=2, sort_keys=True,
                                         default=str))
            return
        write = self.stdout.write
        write(self.style.MIGRATE_HEADING(
            f"CANONICAL TRUST REPORT q{payload['question']} version "
            f"{payload['number']} (id {payload['version']})"))
        for item in payload["version_labels"]:
            write(f"  {item['label']}")
            for reason in item["reasons"][:4]:
                write(f"      - {reason}")
        activation = payload["activation"]
        write(f"  activation      {activation['state']} (activation "
              f"{activation['activation']}, active version "
              f"{activation['active_version']})")
        approval = payload["technical_approval"]
        write(f"  technical       {approval['label']} (approval "
              f"{approval.get('approval')}; cites "
              f"{approval.get('cites') or '-'})")
        write("  educational     " + (", ".join(
            f"{r['id']}:{r['decision']}"
            + ("" if r["rubric_complete"] else " (rubric incomplete)")
            for r in payload["educational_reviews"]) or "none"))
        for lang, entry in payload["languages"].items():
            write(f"  [{lang}] " + " | ".join(entry["labels"]))
            configured = entry.get("configured") or {}
            if configured.get("header"):
                header = configured["header"]
                write(f"      certification {header['id']} (version "
                      f"{header['version']}"
                      + (", reused by content address" if
                         header["reused_from_other_version"] else "")
                      + f") on runtime {configured.get('runtime')}")
            if entry["reason_codes"]:
                write(f"      codes: {', '.join(entry['reason_codes'])}")
            for reason in entry["reasons"][:6]:
                write(f"      - {reason}")
