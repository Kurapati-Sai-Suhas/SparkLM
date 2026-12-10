"""
Record legacy snapshot versions of questions (D-core Phase 3).

    python manage.py question_versions --question 42           # dry run
    python manage.py question_versions --all --limit 50        # dry run
    python manage.py question_versions --question 42 --apply   # record

DRY-RUN by default: it computes each question's legacy manifest and reports
whether a new version would be created and with which change classes. With
`--apply` it writes VERSION TABLES ONLY — `QuestionVersion`, `Artifact`,
`QuestionVersionArtifact` — and never a question row.

It REFUSES to write the production database. Phases 0-4 make no production
data changes beyond schema; recording versions in production is a Phase 5
step that needs its own least-privilege role and an explicit approval.
"""

from django.core.management.base import BaseCommand, CommandError

from groups import question_versions as qv
from groups.management.commands import _preimage_ops as ops
from groups.models import Question


class Command(BaseCommand):
    help = ("Compute (and with --apply, record) legacy snapshot versions. "
            "Dry-run by default; never writes production.")

    def add_arguments(self, parser):
        parser.add_argument("--question", type=int, action="append",
                            default=[], metavar="ID")
        parser.add_argument("--all", action="store_true")
        parser.add_argument("--limit", type=int, default=0)
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--alias", default="default")

    def handle(self, *args, **options):
        alias = options["alias"]
        if not options["question"] and not options["all"]:
            raise CommandError("name --question ID (repeatable) or --all")
        target = ops.describe_target(alias)
        if options["apply"] and target["is_production"]:
            raise CommandError(
                "refusing to record versions in the production database "
                "during D-core Phases 0-4; this becomes a Phase 5 step with "
                "its own role and approval")

        queryset = Question.objects.using(alias).order_by("pk")
        if options["question"]:
            queryset = queryset.filter(pk__in=options["question"])
        if options["limit"]:
            queryset = queryset[:options["limit"]]

        write = self.stdout.write
        write(self.style.MIGRATE_HEADING(
            "QUESTION VERSIONS" + ("" if options["apply"] else "  (DRY RUN)")))
        write(f"  database        {target['database']} "
              f"(production={target['is_production']})")
        created = unchanged = 0
        for question in queryset.iterator():
            if options["apply"]:
                version, new = qv.snapshot_legacy(
                    question, label="question_versions", using=alias)
                created += new
                unchanged += not new
                write(f"  q{question.pk:<6} v{version.number} "
                      f"{'created' if new else 'unchanged'} "
                      f"{version.digest[:16]} "
                      f"{','.join(version.change_classes) or '-'}")
                continue
            manifest, _parts = qv.legacy_manifest(question)
            digest = qv.manifest_digest(manifest)
            latest = qv.latest_version(question, alias)
            if latest is not None and latest.digest == digest:
                unchanged += 1
                write(f"  q{question.pk:<6} unchanged (v{latest.number})")
            else:
                created += 1
                errors = manifest["harness_errors"]
                write(f"  q{question.pk:<6} would create "
                      f"v{1 if latest is None else latest.number + 1} "
                      f"{digest[:16]}"
                      + (f"  harness errors: {errors}" if errors else ""))
        verb = "created" if options["apply"] else "would create"
        write(self.style.SUCCESS(f"{verb} {created}; unchanged {unchanged}"))
