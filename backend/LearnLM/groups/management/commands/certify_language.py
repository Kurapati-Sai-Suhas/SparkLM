"""
Certify one language binding of a canonical version (QP-G90 Phase 5, S5).

    python manage.py certify_language --version 7 --language java \\
        --operator alice --runner local --record

Evidence, not approval. Runs the cert-policy-1 probes (ROUND_TRIP per case,
STARTER_COMPILE, NEGATIVE_PROBE, LANGUAGE_REFERENCE per case) through
`canonical_grading` and records CertificationEvidence rows plus one
LanguageCertification header.

`--runner local` executes on local toolchains and is recorded against a
LABELLED stand-in runtime (provider `local-standin`, assurance UNKNOWN):
adapter evidence, refused on any non-test database (D3), never eligible.
`--runner judge0` is S12 and is refused until Judge0 capacity and the
`learnlm_certify_rw` role probe exist (GR-11, runbook section 3). Every
write is refused on production for the same reason.
"""

from django.core.management.base import BaseCommand, CommandError

from groups import certification
from groups.canonical import bindings
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust
from groups.models import QuestionVersion


class Command(BaseCommand):
    help = "Certify a language binding of a canonical version."

    def create_parser(self, prog_name, subcommand, **kwargs):
        # --version names a QuestionVersion here (Phase 5), so it replaces
        # Django's own --version flag instead of conflicting with it.
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser):
        parser.add_argument("--version", type=int, required=True,
                            dest="version_id")
        parser.add_argument("--language", required=True,
                            choices=bindings.CERTIFIABLE_LANGUAGES)
        parser.add_argument("--operator", required=True, metavar="USERNAME")
        parser.add_argument("--runner", required=True,
                            choices=("local", "judge0"))
        parser.add_argument("--record", action="store_true")
        parser.add_argument("--alias", default="default")

    def handle(self, *args, **options):
        alias = options["alias"]
        language = options["language"]
        operator = trust.resolve_operator(options["operator"], alias)
        if ops.describe_target(alias)["is_production"]:
            raise CommandError(
                "refusing: certification writes are refused on production "
                "until the learnlm_certify_rw role and its probe exist "
                "(runbook section 3, G12)")
        if options["runner"] == "judge0":
            raise CommandError(
                "refusing: the Judge0 certification runner is S12 and is not "
                "built; Judge0 capacity is 0/0 and the key is refused "
                "(GR-11). Use --runner local on a test database for adapter "
                "evidence.")
        problems = certification.local_runner_problems(alias)
        if problems:
            raise CommandError("refusing: " + "; ".join(problems))
        version = QuestionVersion.objects.using(alias).filter(
            pk=options["version_id"]).first()
        if version is None:
            raise CommandError(f"no such version: {options['version_id']}")

        runtime = certification.standin_identity(language, alias)
        self.stdout.write(self.style.WARNING(
            f"LOCAL STAND-IN runtime {runtime.pk}: {runtime.runtime_name} — "
            f"adapter evidence on this machine, NOT Judge0; certification "
            f"may be CERTIFIED, eligibility stays NOT_ELIGIBLE."))
        try:
            header, created, plan = certification.certify(
                version, language, runner=certification.LocalRunner(),
                runtime_identity=runtime, recorded_by=operator, using=alias,
                record=options["record"])
        except certification.CertificationRefused as exc:
            raise CommandError(f"refusing to certify: {exc}") from exc
        for key, value in plan.items():
            self.stdout.write(f"  {key:<20}{value}")
        if header is None:
            self.stdout.write("DRY RUN — nothing executed or written. "
                              "Re-run with --record.")
            return
        self.stdout.write(self.style.SUCCESS(
            f"{'Recorded' if created else 'Already certified:'} "
            f"certification {header.pk} {language} {header.verdict}"))
        for blocker in header.blockers or []:
            self.stdout.write(self.style.ERROR(f"  • {blocker}"))
