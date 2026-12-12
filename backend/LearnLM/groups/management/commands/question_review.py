"""
Review a question's grading artifact (M2 P2.7g-3).

READ-ONLY, unconditionally. There is no --apply, no --approve and no flag that
writes anything; the command has no import that can reach a write path, and a
structural test asserts that rather than trusting this sentence.

Its whole job is to show a human everything they are about to vouch for, and
to print the artifact digest they will supply when they RECORD their review
(`question_review_record`, QP-G87). Showing is not recording: this command
leaves no trace, so on its own it is not evidence that anyone looked.

    python manage.py question_review --question 42 --quality-run 7 \\
        --operator alice

── Quality evidence (QP-G87, GR-102) ───────────────────────────────────────

`--quality-run` names a row `quality_gate --record` wrote. It replaced
`--quality-report`, which read four numbers from a file anyone could type.
The run's binding to this question's statement, starters, contract, suite
and reference is re-checked here, and any drift is shown as a blocker.
"""

from django.core.management.base import BaseCommand

from groups import authoring_evidence as evidence
from groups.management.commands import _question_trust as trust


class Command(trust.VersionFlagMixin, BaseCommand):
    help = ("Show a question's complete grading artifact and its digest. "
            "Read-only; writes nothing.")

    def add_arguments(self, parser):
        parser.add_argument("--question", type=int, metavar="ID")
        trust.add_version_argument(parser)
        parser.add_argument("--operator", required=True, metavar="USERNAME")
        parser.add_argument(
            "--quality-run", type=int, required=True, metavar="ID",
            help="The QualityRun recorded by `quality_gate --record`.")
        parser.add_argument(
            "--alias", default="default",
            help="Database connection for the READ. This command writes "
                 "nothing; the alias only decides where the artifact is read "
                 "from.")
        parser.add_argument(
            "--show-source", action="store_true",
            help="Also print the reference source. It is the answer key — "
                 "withheld by default, as in reference_review.")

    def handle(self, *args, **options):
        # Staff is required even to LOOK. The artifact discloses per-case
        # output digests and, with --show-source, the answer key itself.
        alias = options["alias"]
        trust.resolve_operator(options["operator"], alias)
        if options.get("version_id") is not None:
            return self._handle_canonical(options, alias)

        question = trust.resolve_question(trust.require_question(options),
                                          alias)
        reference = trust.resolve_reference(question)
        run = trust.load_quality_run(options["quality_run"], alias)
        run_problems = (evidence.quality_run_problems(run, question, reference)
                        + evidence.campaign_problems(run, using=alias))
        quality = evidence.outcome_of(
            run if run is not None and run.question_id == question.pk
            else None)
        artifact = trust.build(question, reference, quality, using=alias)
        # Rejections already on record for THIS artifact, shown before anyone
        # records another review of it (QP-G88, review finding F-02).
        run_problems += evidence.rejection_problems(
            question, artifact.digest(), using=alias)

        trust.render_artifact(self, question, reference, artifact,
                              show_source=options["show_source"])

        write = self.stdout.write
        write(self.style.MIGRATE_HEADING("Quality run binding (GR-102)"))
        write(f"  quality run         "
              f"{('#' + str(run.pk)) if run else 'NOT FOUND'}")
        if run is not None:
            write(f"  recorded            {run.recorded_at} by user "
                  f"{run.recorded_by_id}")
            write(f"  binding digest      {run.binding_digest}")
            write(f"  measured            {run.case_count} case(s), "
                  f"contract {run.execution_contract_version!r}, "
                  f"reference #{run.reference_id}")
        # What was measured, mutant by mutant, with every exclusion's
        # recorded reason: a reviewer accepts THESE, not two rates
        # (QP-G88, review finding F-01).
        for row in (run.mutant_results if run is not None else []) or []:
            if isinstance(row, dict):
                write(f"    [tier {row.get('tier')}] "
                      f"{str(row.get('identifier')):<28} "
                      f"{row.get('outcome')}"
                      + (f"  — {row.get('detail')}" if row.get('detail')
                         else ""))
        for problem in run_problems:
            write(self.style.ERROR(f"  • {problem}"))
        if not run_problems:
            write(self.style.SUCCESS("  bound to the live artifact"))
        write("")

        if artifact.blockers or run_problems:
            write(self.style.ERROR(
                "This artifact is NOT approvable. Resolve the blockers above; "
                "the digest will change when you do."))
            return

        digest = artifact.digest()
        write(
            "To record your review, supply this digest back — it is checked "
            "against a freshly recomputed one:\n\n"
            f"  python manage.py question_review_record --question "
            f"{question.pk} --quality-run {run.pk} \\\n"
            f"      --digest {digest} --decision accept "
            f"--operator <you> --confirm\n\n"
            "Approval is then recorded by a DIFFERENT operator, naming your "
            "review:\n\n"
            f"  python manage.py question_approve --question {question.pk} "
            f"--quality-run {run.pk} \\\n"
            f"      --review <review id> --digest {digest} "
            f"--operator <approver> --confirm\n")

    def _handle_canonical(self, options, alias):
        """
        `question_review --version V`: show the schema-2 artifact of
        canonical version V — spec, every binding and its certification
        (stand-in labelled), the canonical Oracle evidence by case id, the
        reference, the complete campaign — and its digest. Writes nothing.
        """
        from groups import question_artifact

        version, spec, question = trust.resolve_canonical(
            options["version_id"], options.get("question"), alias)
        reference = trust.resolve_canonical_reference(version, alias)
        run = trust.load_quality_run(options["quality_run"], alias)
        problems = (evidence.canonical_version_problems(version, using=alias)
                    + evidence.canonical_quality_run_problems(
                        run, version, spec, reference, using=alias)
                    + evidence.campaign_problems(run, using=alias))
        artifact = question_artifact.build_canonical_artifact(
            version, spec, reference,
            run if run is not None and run.question_version_id == version.pk
            else None, using=alias)
        problems += evidence.rejection_problems(question, artifact.digest(),
                                                using=alias)
        problems += evidence.educational_problems(version.pk, using=alias)
        trust.render_canonical_artifact(self, version, spec, reference,
                                        artifact,
                                        show_source=options["show_source"],
                                        using=alias)
        write = self.stdout.write
        for problem in problems:
            write(self.style.ERROR(f"  • {problem}"))
        if artifact.blockers or problems:
            write(self.style.ERROR(
                "This canonical artifact is NOT approvable. Resolve the "
                "blockers above; the digest will change when you do."))
            return
        digest = artifact.digest()
        write(
            "To record your technical review (a separate stage from the "
            "educational review):\n\n"
            f"  python manage.py question_review_record --version "
            f"{version.pk} --quality-run {run.pk} \\\n"
            f"      --digest {digest} --decision accept --operator <you> "
            f"--confirm\n")
