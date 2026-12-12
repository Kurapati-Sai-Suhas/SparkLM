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

    # ── QP-G91 (S8): one canonical version, per language ───────────────

    #: Per-language labels, exact (tests and readers pin them).
    NO_CERTIFICATION = "NO CERTIFICATION"
    JUDGE0_CERTIFICATION = "JUDGE0 CERTIFICATION"
    STALE_EVIDENCE = "STALE EVIDENCE"
    MISSING_REFERENCE = "MISSING REFERENCE"
    UNSUPPORTED_LANGUAGE = "UNSUPPORTED LANGUAGE"
    ELIGIBLE = "ELIGIBLE"
    NOT_ELIGIBLE = "NOT ELIGIBLE"
    MISSING_EDUCATIONAL_REVIEW = "MISSING EDUCATIONAL REVIEW"
    MISSING_TECHNICAL_REVIEW = "MISSING TECHNICAL REVIEW"
    INCOMPLETE_QUALITY_CAMPAIGN = "INCOMPLETE QUALITY CAMPAIGN"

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
        stale = evidence.canonical_version_problems(version, using=alias)
        if stale:
            version_labels.append({"label": self.STALE_EVIDENCE,
                                   "reasons": stale})
        edu = evidence.educational_problems(version.pk, using=alias,
                                            require_accept=True)
        if edu:
            version_labels.append({"label": self.MISSING_EDUCATIONAL_REVIEW
                                   if not EducationalReview.objects.using(
                                       alias).filter(version=version).exists()
                                   else "EDUCATIONAL REVIEW BLOCKS",
                                   "reasons": edu})
        if not QuestionReview.objects.using(alias).filter(
                question_version=version,
                decision=QuestionReview.DECISION_ACCEPT).exists():
            version_labels.append({"label": self.MISSING_TECHNICAL_REVIEW,
                                   "reasons": ["no ACCEPT technical review "
                                               "of this version"]})
        run = (QualityRun.objects.using(alias)
               .filter(question_version=version,
                       execution_contract_version=evidence.CANONICAL_CONTRACT)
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
            entry = {"labels": [], "reasons": []}
            languages[lang] = entry
            supported, why = support.get(lang, (False, ["not certifiable"]))
            if not supported:
                entry["labels"].append(self.UNSUPPORTED_LANGUAGE)
                entry["reasons"] += list(why)
                entry["labels"].append(self.NOT_ELIGIBLE)
                continue
            if certification.reference_for(version.question_id, lang,
                                           alias) is None:
                entry["labels"].append(self.MISSING_REFERENCE)
            headers = LanguageCertification.objects.using(alias).filter(
                version__question_id=version.question_id, language=lang)
            if not headers.exists():
                entry["labels"].append(self.NO_CERTIFICATION)
            standin = certification.existing_standin_identity(lang, alias)
            if standin is not None and headers.filter(
                    runtime_identity=standin).exists():
                state = td.certification_state(version, lang, standin,
                                               using=alias)
                entry["standin"] = state.to_json()
                if state.state == td.CERTIFIED:
                    entry["labels"].append(td.STANDIN_LABEL)
                else:
                    entry["labels"].append(self.STALE_EVIDENCE)
                    entry["reasons"] += [f"stand-in: {r}"
                                         for r in state.reasons[:3]]
            configured, _assurance = td.configured_runtime(lang, alias)
            if configured is not None and headers.filter(
                    runtime_identity=configured).exists():
                state = td.certification_state(version, lang, configured,
                                               using=alias)
                entry["configured"] = state.to_json()
                if state.state == td.CERTIFIED:
                    # Review E-07: name the provider actually configured;
                    # only a Judge0 provider earns the Judge0 label.
                    entry["labels"].append(
                        self.JUDGE0_CERTIFICATION
                        if str(configured.provider).startswith("judge0")
                        else f"CERTIFICATION ON {configured.provider}")
                else:
                    entry["labels"].append(self.STALE_EVIDENCE)
                    entry["reasons"] += [f"configured runtime: {r}"
                                         for r in state.reasons[:3]]
            eligible, reasons = td.canonical_language_eligibility(
                version, lang, using=alias)
            entry["labels"].append(self.ELIGIBLE if eligible
                                   else self.NOT_ELIGIBLE)
            entry["reasons"] += reasons
        return {"question": version.question_id, "version": version.pk,
                "number": version.number, "origin": version.origin,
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
        for lang, entry in payload["languages"].items():
            write(f"  [{lang}] " + " | ".join(entry["labels"]))
            for reason in entry["reasons"][:6]:
                write(f"      - {reason}")
