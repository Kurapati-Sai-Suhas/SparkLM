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
from groups.models import Question


class Command(BaseCommand):
    help = "Print a question's derived trust and its reasons. Read-only."

    def add_arguments(self, parser):
        parser.add_argument("--question", type=int, required=True)
        parser.add_argument("--language", action="append", default=[])
        parser.add_argument("--alias", default="default")
        parser.add_argument("--json", action="store_true")

    def handle(self, *args, **options):
        alias = options["alias"]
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
