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

On production (GR-155, QP-G95) `--runner judge0 --record` / `--resume`
passes ONE complete gate before the provider is contacted at all: the role
must be `learnlm_certify_rw` (`ALLOWED_CERTIFY_ROLES`), hold every grant of
`CANONICAL_COMMAND_GRANTS['certify_language']` and none of
`CERTIFY_FORBIDDEN`. `--plan-only` and the dry run make no request and no
write. `--runner local` is refused on production outright (D3).
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from common import execution_config
from groups import certification, question_versions
from groups import judge0_certification as j0
from groups.canonical import bindings
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust
from groups.models import QuestionVersion


def gate_canonical_probe(alias, name):
    """Refuse before any provider call unless the role holds every grant
    the command was proved to need (`_preimage_ops.CANONICAL_COMMAND_PROBES`,
    QP-G94 GR-152 / D-F2) — and, on production (GR-155, QP-G95), unless it
    is the certification role (`ALLOWED_CERTIFY_ROLES`) holding none of
    `CERTIFY_FORBIDDEN`. ONE complete check, before the provider's metadata
    is read and before the first billed submission."""
    try:
        ops.gate_canonical_writer(alias, name,
                                  allowed=ops.ALLOWED_CERTIFY_ROLES,
                                  forbidden=ops.CERTIFY_FORBIDDEN)
    except ops.GateFailure as exc:
        raise ops.GateFailure(
            f"refusing before any Judge0 request: {exc}") from exc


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
        parser.add_argument("--resume", metavar="RUN_ID", default=None,
                            help="Resume an unfinished Judge0 ledger run "
                                 "(QP-G94): completed results are replayed, "
                                 "pending tokens re-polled, never re-POSTed.")
        parser.add_argument(
            "--accept-identity-change", action="store_true",
            dest="accept_identity_change",
            help="--runner judge0 --record: record even when the observed "
                 "runtime differs from a CERTIFIED configured identity "
                 "(withdraws eligibility on it until re-certification).")
        parser.add_argument("--deadline-seconds", type=float,
                            default=j0.DEFAULT_DEADLINE_SECONDS,
                            dest="deadline_seconds",
                            help="The one shared deadline of the run.")

    def handle(self, *args, **options):
        alias = options["alias"]
        language = options["language"]
        operator = trust.resolve_operator(options["operator"], alias)
        if options["runner"] != "judge0" and \
                ops.describe_target(alias)["is_production"]:
            # D3: stand-in evidence is test-database only — never run (not
            # even as a dry run) against production.
            raise CommandError(
                "refusing: the local stand-in runner never runs against "
                "production (owner decision D3); certification on production "
                "is --runner judge0 only")
        if options["runner"] == "judge0":
            if options["record"] or options["resume"]:
                # QP-G94 D-F2 (P2): gate on the COMPLETE proved grant list,
                # reads included, before the first billed submission.
                gate_canonical_probe(alias, "certify_language")
            return self._judge0(options, alias, language, operator)
        if options["max_submissions"] is not None or options["plan_only"] \
                or options["resume"]:
            raise CommandError("--max-submissions, --plan-only and --resume "
                               "apply to --runner judge0 only")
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
        """
        QP-G94 (GR-146/147/148). Validate and plan with no request; read
        the provider's metadata; open (or resume) the durable execution
        ledger in its own committed transaction; run every probe with NO
        transaction open, each POST preceded by a committed INTENT and
        followed by its committed outcome; then ONE short transaction
        records the runtime identity, the evidence, the header and the
        ledger's COMPLETED event together — or none of them.
        """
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
            limits = execution_config.judge0_limits()
        except execution_config.ExecutionConfigError as exc:
            raise CommandError(f"refusing: {exc}") from exc
        write(f"  limits              {limits} (GR-145: the one policy "
              f"grading sends too)")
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
                limits=limits, deadline_seconds=options["deadline_seconds"])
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
        # G-07: recording this run records an observation of `observed`,
        # which becomes the CONFIGURED runtime of every question in the
        # language. Moving it away from a certified identity is a
        # deliberate event, refused here — before any submission — unless
        # the operator accepts it (as `runtime_identity --record` does).
        from groups.management.commands.runtime_identity import (
            Command as RuntimeIdentityCommand,
        )

        changes = RuntimeIdentityCommand._certified_changes([observed], alias)
        for change in changes:
            write(self.style.WARNING(f"  ! {change}"))
        if changes and not options["accept_identity_change"]:
            raise CommandError(
                "refusing (nothing sent): recording this certification "
                "would move the configured runtime away from a CERTIFIED "
                "identity, withdrawing eligibility from every question "
                "certified on it until re-certification. Restore the "
                "previous configuration, or pass --accept-identity-change "
                "to make the change deliberately (QP-G94 review G-07).")
        candidate = j0.unsaved_identity(observed, alias)
        try:
            prepared = certification.prepare_certification(
                version, language, runner=runner,
                runtime_identity=candidate, using=alias)
        except certification.CertificationRefused as exc:
            raise CommandError(f"refusing to certify: {exc}") from exc
        if prepared["reusable"] is not None:
            header = prepared["reusable"]
            self.stdout.write(self.style.SUCCESS(
                f"Already certified: certification {header.pk} {language} "
                f"{header.verdict} on Judge0 runtime "
                f"{header.runtime_identity_id}; nothing sent."))
            return
        ledger_plan = {"version": version.pk, "language": language,
                       "digests": prepared["digests"],
                       "reference": prepared["plan"]["reference"],
                       "limits": runner.limits}
        try:
            store = j0.attach_ledger(
                runner, purpose="CERTIFY", version=version,
                observed=observed, runtime_identity=None,
                planned=plan["submissions"], plan=ledger_plan,
                operator=operator, using=alias, resume=options["resume"])
        except j0.Judge0RunRefused as exc:
            raise CommandError(f"refusing (nothing sent): {exc}") from exc
        run_id = store.run.run_id
        write(f"  ledger run          {run_id}"
              + (" (resumed)" if options["resume"] else ""))
        try:
            try:
                rows, blockers = certification.run_probes(
                    version, prepared["spec"], language, runner,
                    prepared["reference"], alias)
            except j0.Judge0RunInterrupted as exc:
                raise CommandError(self._incomplete(exc.reason, runner,
                                                    run_id, store)) from exc
            if runner.incomplete:
                raise CommandError(self._incomplete("the run is incomplete",
                                                    runner, run_id, store))
            header = self._write(prepared, rows, blockers, observed, runner,
                                 store, operator, alias)
        finally:
            store.release()
        write(f"  requests            {self._counts(runner)}")
        self.stdout.write(self.style.SUCCESS(
            f"Recorded certification {header.pk} {language} "
            f"{header.verdict} on Judge0 runtime {header.runtime_identity_id}"
            f" ({header.runtime_identity.assurance}); ledger run {run_id} "
            f"COMPLETED"))
        for blocker in header.blockers or []:
            self.stdout.write(self.style.ERROR(f"  \u2022 {blocker}"))

    def _write(self, prepared, rows, blockers, observed, runner, store,
               operator, alias):
        """ONE short transaction: identity + observation + evidence +
        header + the ledger's COMPLETED event. A failure records none of
        them and the ledger keeps every paid-for result for a resume."""
        from groups import judge0_ledger as jl

        run_id = store.run.run_id
        try:
            with transaction.atomic(using=alias):
                identity = j0.record_identity(
                    observed, alias,
                    {"source": "certify_language --runner judge0",
                     "result_mode": execution_config.RESULT_MODE_POLL,
                     "ledger_run": str(run_id)})
                if identity.identity_digest != \
                        store.run.observed_identity_digest:
                    raise CommandError(
                        "refusing to record: the identity differs from the "
                        "observation the run was checked against")
                late = (j0.judge0_pairing_problems(runner, identity)
                        + certification.binding_changes(prepared, alias))
                if late:
                    raise CommandError(
                        "refusing to record (nothing recorded; the ledger "
                        "keeps the results): " + "; ".join(late))

                def close(header):
                    store.complete({"artifact": "LanguageCertification",
                                    "certification": header.pk,
                                    "runtime_identity": identity.pk,
                                    **runner.counts()})

                header = certification.write_certification(
                    prepared, rows, blockers, runtime_identity=identity,
                    recorded_by=operator, using=alias, before_commit=close)
        except CommandError:
            raise
        except jl.RunClosed as exc:
            raise CommandError(
                f"WRITE FAILED — nothing recorded: ledger run {run_id} was "
                f"closed ({exc.kind}) by an operator while this process "
                f"executed it. It can no longer be resumed or recorded (its "
                f"events stay for audit); a new run is required "
                f"[{self._counts(runner)}]") from exc
        except Exception as exc:                             # noqa: BLE001
            raise CommandError(
                f"WRITE FAILED — nothing recorded ({type(exc).__name__}). "
                f"Every submission's result is in ledger run {run_id}; "
                f"re-run with --resume {run_id} to record them WITHOUT new "
                f"submissions [{self._counts(runner)}]") from exc
        store.note_completed()
        return header

    def _incomplete(self, reason, runner, run_id, store=None):
        from groups import judge0_ledger as jl

        if store is not None:
            return (f"INCOMPLETE — nothing recorded: {reason} "
                    f"[{self._counts(runner)}]. {jl.next_step(store)}")
        return (f"INCOMPLETE — nothing recorded: {reason} "
                f"[{self._counts(runner)}]. Ledger run {run_id} keeps every "
                f"submission made; resume with --resume {run_id} (completed "
                f"results are replayed, pending tokens re-polled, nothing "
                f"paid twice), or close it with `judge0_ledger abandon --run "
                f"{run_id}`.")

    @staticmethod
    def _counts(runner):
        counts = runner.counts()
        return (f"{counts['submissions']} submission(s) of a budget of "
                f"{counts['budget']}, {counts['polls']} poll(s), "
                f"{counts['metadata']} metadata read(s)"
                + (f", {counts['replayed']} replayed from the ledger, "
                   f"{counts['billed_in_run']} possibly billed in the run"
                   if "billed_in_run" in counts else ""))
