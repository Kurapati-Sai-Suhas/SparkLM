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
`--runner judge0` (S12, QP-G91) runs the same probes on the configured
Judge0 deployment through `groups.judge0_certification`:

    python manage.py certify_language --version 7 --language java \
        --operator alice --runner judge0 --plan-only
    python manage.py certify_language --version 7 --language java \
        --operator alice --runner judge0 --max-submissions 36 --record

It prints the plan (submissions per probe, the poll-request range and the
metadata reads) BEFORE any request; `--plan-only` stops there with no
request and no write. A run needs an explicit `--max-submissions N` that
covers the planned submissions (no default, never unlimited) and stops at
the cap. The host must be Judge0 CE on RapidAPI or a self-hosted URL; the
provider's runtime must match `common.languages.EXPECTED_RUNTIMES` exactly.
Any provider failure ends the run INCOMPLETE and nothing is recorded.

Every write is refused on production until the `learnlm_certify_rw` role and
its probe exist (runbook section 3, G12), for both runners.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from common import execution_config
from groups import certification, execution_contract, question_versions
from groups import judge0_certification as j0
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
        # --runner judge0 only (S12).
        parser.add_argument("--max-submissions", type=int, default=None,
                            dest="max_submissions",
                            help="Hard cap on Judge0 submissions for this "
                                 "run; required with --runner judge0.")
        parser.add_argument("--plan-only", action="store_true",
                            dest="plan_only",
                            help="Print the Judge0 plan; no request, no "
                                 "write.")
        parser.add_argument("--deadline-seconds", type=float,
                            default=j0.DEFAULT_DEADLINE_SECONDS,
                            dest="deadline_seconds",
                            help="The one shared deadline of the run.")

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
            return self._judge0(options, alias, language, operator)
        if options["max_submissions"] is not None or options["plan_only"]:
            raise CommandError("--max-submissions and --plan-only apply to "
                               "--runner judge0 only")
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

    # ── --runner judge0 (S12) ────────────────────────────────────────

    def _judge0(self, options, alias, language, operator):
        write = self.stdout.write
        version = QuestionVersion.objects.using(alias).filter(
            pk=options["version_id"]).first()
        if version is None:
            raise CommandError(f"no such version: {options['version_id']}")
        spec, problem = question_versions.spec_for(version, alias)
        if spec is None:
            raise CommandError("refusing to certify: " + (
                problem or "a legacy snapshot is not certifiable"))
        plan = j0.planned_submissions(version, language, spec, alias)
        for line in j0.format_plan(plan):
            write(line)
        try:
            config = execution_config.judge0_config()
        except execution_config.ExecutionConfigError as exc:
            raise CommandError(f"refusing: {exc}") from exc
        host_problems = j0.host_problems(config)
        write(f"  provider            {config.provider} "
              f"({'host refused' if host_problems else 'host allowed'})")
        for problem in host_problems:
            write(self.style.ERROR(f"  ! {problem}"))
        if options["plan_only"]:
            write("PLAN ONLY — no request made, nothing written.")
            return
        if options["max_submissions"] is None:
            raise CommandError(
                "refusing: --runner judge0 (S12) requires an explicit "
                "--max-submissions N covering the planned "
                f"{plan['submissions']} submission(s); there is no default "
                "and no unlimited budget.")
        try:
            budget = j0.validate_budget(options["max_submissions"])
        except j0.Judge0RunRefused as exc:
            raise CommandError(f"refusing: {exc}") from exc
        if plan["problems"]:
            raise CommandError("refusing to certify: "
                               + "; ".join(plan["problems"]))
        if host_problems:
            raise CommandError("refusing: " + "; ".join(host_problems))
        if plan["submissions"] > budget:
            raise CommandError(
                f"refusing: --max-submissions {budget} does not cover the "
                f"planned {plan['submissions']} submission(s); nothing was "
                f"sent.")
        if not options["record"]:
            write("DRY RUN — no request made, nothing written. Re-run with "
                  "--record.")
            return
        try:
            runner = j0.Judge0CertificationRunner(
                language, max_submissions=budget, config=config,
                deadline_seconds=options["deadline_seconds"])
            observed, config_info = runner.observe()
        except j0.Judge0RunRefused as exc:
            raise CommandError(f"refusing: {exc}") from exc
        write(f"  runtime observed    {observed.runtime_name!r} id "
              f"{observed.language_id} on {observed.provider_host} "
              f"(Judge0 {observed.provider_version or '?'})")
        problems = j0.identity_problems(observed, config_info, runner)
        if problems:
            raise CommandError("refusing to certify (nothing recorded): "
                               + "; ".join(problems))
        grading_limits = execution_contract.judge0_resource_limits()
        if grading_limits != runner.limits:
            write(self.style.WARNING(
                f"  ! grading sends limits {grading_limits or 'none'} but "
                f"certification sends {runner.limits}: the certified "
                f"identity is not the one grading records"))
        try:
            with transaction.atomic(using=alias):
                identity = j0.record_identity(
                    observed, alias,
                    {"source": "certify_language --runner judge0",
                     "result_mode": execution_config.RESULT_MODE_POLL})
                pairing = j0.judge0_pairing_problems(runner, identity)
                if pairing:
                    raise CommandError("refusing to certify: "
                                       + "; ".join(pairing))
                header, created, _plan = certification.certify(
                    version, language, runner=runner,
                    runtime_identity=identity, recorded_by=operator,
                    using=alias, record=True)
                if runner.incomplete:
                    # Belt and braces: the strict runner raises first.
                    raise j0.Judge0RunInterrupted("the run is incomplete")
        except j0.Judge0RunInterrupted as exc:
            raise CommandError(
                f"INCOMPLETE — nothing recorded: {exc.reason} "
                f"[{self._counts(runner)}]") from exc
        except j0.Judge0RunRefused as exc:
            raise CommandError(f"refusing: {exc}") from exc
        except certification.CertificationRefused as exc:
            raise CommandError(f"refusing to certify: {exc}") from exc
        write(f"  requests            {self._counts(runner)}")
        self.stdout.write(self.style.SUCCESS(
            f"{'Recorded' if created else 'Already certified:'} "
            f"certification {header.pk} {language} {header.verdict} on "
            f"Judge0 runtime {identity.pk} ({identity.assurance})"))
        for blocker in header.blockers or []:
            self.stdout.write(self.style.ERROR(f"  • {blocker}"))

    @staticmethod
    def _counts(runner):
        counts = runner.counts()
        return (f"{counts['submissions']} submission(s) of a budget of "
                f"{counts['budget']}, {counts['polls']} poll(s), "
                f"{counts['metadata']} metadata read(s)")
