"""
Record a human's review of one exact grading artifact (QP-G87, GR-104).

Writes exactly one row: a `QuestionReview`. It approves nothing, promotes
nothing and changes no question. `question_review` SHOWS an artifact and
leaves no trace; this records that a named reviewer looked at a named
artifact, under a named quality run and reference, and what they decided.

    python manage.py question_review_record --question 42 --quality-run 7 \\
        --digest <64 hex> --decision accept --operator alice --confirm

    ... --decision reject --findings "case 4 stores false for a valid BST"

── Why it exists ───────────────────────────────────────────────────────────

Before QP-G87 the only evidence anyone had read an artifact was that the
approver could paste its digest — and the approver's own `--dry-run` printed
it. Reviewer and approver were recorded as the same account by construction.
Now approval requires an ACCEPT review recorded here, by a different account,
for the artifact digest as it stands at approval time.

── Staleness ───────────────────────────────────────────────────────────────

A review covers ONE artifact digest. Any change to the statement, starters,
wrappers, contract, suite, expected outputs, oracle evidence, reference or
quality verdict changes the digest, and approval and promotion recompute it
from live state — so a review of something that has since changed is refused
there, by construction, with no list of triggers to keep complete.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from groups import authoring_evidence as evidence
from groups import content_quarantine
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust
from groups.models import QuestionReview

DECISIONS = {"accept": QuestionReview.DECISION_ACCEPT,
             "reject": QuestionReview.DECISION_REJECT}


class Command(trust.VersionFlagMixin, BaseCommand):
    help = ("Record a review of a question's grading artifact. Writes one "
            "QuestionReview row and nothing else.")

    def add_arguments(self, parser):
        parser.add_argument("--question", type=int, metavar="ID")
        trust.add_version_argument(parser)
        parser.add_argument("--operator", required=True, metavar="USERNAME",
                            help="The REVIEWER. Approval must be recorded by "
                                 "a different account.")
        parser.add_argument("--quality-run", type=int, required=True,
                            metavar="ID")
        parser.add_argument(
            "--digest", required=True, metavar="SHA256",
            help="The artifact digest question_review showed. Checked against "
                 "a freshly recomputed one; a mismatch aborts.")
        parser.add_argument("--decision", required=True,
                            choices=sorted(DECISIONS))
        parser.add_argument("--findings", default="",
                            help="What the review found. Required to reject.")
        parser.add_argument("--confirm", action="store_true",
                            help="Required. A review is a permanent, "
                                 "attributed statement.")
        parser.add_argument("--alias", default="default",
                            help="Database connection. `approve` on "
                                 "production; the row is written through it.")

    def handle(self, *args, **options):
        alias = options["alias"]
        reviewer = trust.resolve_operator(options["operator"], alias)
        decision = DECISIONS[options["decision"]]
        findings = (options["findings"] or "").strip()

        identity = ops.describe_target(alias)
        if identity["is_production"]:
            ops.gate_writing_role(alias, allowed=ops.ALLOWED_APPROVAL_ROLES)
            ops.gate_write_privilege(alias, required=ops.REVIEW_RECORD_PROBE,
                                     forbidden=ops.REVIEW_RECORD_FORBIDDEN)
        else:
            ops.gate_write_privilege(alias, required=ops.REVIEW_RECORD_PROBE)

        if not options["confirm"]:
            raise CommandError(
                "refusing to record a review without --confirm: it is a "
                "permanent, attributed statement about this answer key")
        if decision == QuestionReview.DECISION_REJECT and not findings:
            raise CommandError(
                "refusing to record a rejection with no --findings: a later "
                "reader must be able to act on it")

        if options.get("version_id") is not None:
            return self._handle_canonical(options, alias, reviewer, decision,
                                          findings)
        question = trust.resolve_question(trust.require_question(options),
                                          alias)
        reference = trust.resolve_reference(question)
        run = trust.load_quality_run(options["quality_run"], alias)
        if run is None or run.question_id != question.pk:
            raise CommandError(
                f"quality run {options['quality_run']} is not a recorded run "
                f"of question {question.pk}")

        quality = evidence.outcome_of(run)
        artifact = trust.build(question, reference, quality, using=alias)
        recomputed = artifact.digest()

        problems = []
        supplied = (options["digest"] or "").strip().lower()
        if supplied != recomputed:
            problems.append(
                f"digest mismatch: you supplied {supplied or '(none)'}, the "
                f"artifact recomputes to {recomputed}. Re-run question_review "
                f"and review what is there now.")
        if decision == QuestionReview.DECISION_ACCEPT:
            # Accepting an artifact that cannot be approved would put a
            # review on record that no approval may rest on. A REJECTION of a
            # broken artifact is, by contrast, exactly what should be written.
            problems.extend(evidence.quality_run_problems(run, question,
                                                          reference))
            problems.extend(evidence.campaign_problems(run, using=alias))
            problems.extend(artifact.blockers)
            quarantine = content_quarantine.blocker_for(question.pk)
            if quarantine is not None:
                problems.append(quarantine)

        # GR-115: the review names the recorded version it covered.
        version = evidence.live_version(question, using=alias)
        problems += self._separation(decision, version, reviewer, alias)
        if problems:
            raise CommandError(
                "refusing to record this review:\n  • "
                + "\n  • ".join(problems))

        review = QuestionReview(
            question_version=version,
            # Objects read through `alias`, so the row is bound to that
            # connection and `full_clean` validates its foreign keys
            # there, not on `default`.
            question=question,
            artifact_digest=recomputed,
            artifact_schema_version=artifact.schema_version,
            quality_run=run,
            reference=reference,
            reference_source_hash=reference.source_hash or "",
            # FK by ID: the reviewer is resolved on `default`, the row is
            # written through `alias`.
            reviewer_id=reviewer.pk,
            decision=decision,
            findings=findings,
            reviewed_at=timezone.now(),
            **evidence.review_identity(question, artifact))
        self._write(alias, review, decision, version, reviewer)

        self.stdout.write(self.style.SUCCESS(
            f"Recorded review {review.pk} ({decision}) of question "
            f"{question.pk}."))
        self.stdout.write(f"  artifact digest  {recomputed}")
        self.stdout.write(f"  quality run      {run.pk}")
        self.stdout.write(f"  reviewer         {reviewer.username}")
        if decision == QuestionReview.DECISION_ACCEPT:
            self.stdout.write(
                "\nApproval must now be recorded by a DIFFERENT operator:\n\n"
                f"  python manage.py question_approve --question {question.pk} "
                f"--quality-run {run.pk} --review {review.pk} \\\n"
                f"      --digest {recomputed} --operator <approver> "
                f"--confirm\n")

    def _handle_canonical(self, options, alias, reviewer, decision, findings):
        """
        `question_review_record --version V`: ONE QuestionReview of the
        schema-2 artifact of exactly canonical version V (question_version =
        V). Append-only; a REJECT needs findings (CHECK too). An ACCEPT is
        recorded only when the artifact is approvable and the run is bound;
        a REJECT of a broken artifact is exactly what should be written.
        Separate from the educational review: neither satisfies the other.
        """
        from groups import question_artifact

        version, spec, question = trust.resolve_canonical(
            options["version_id"], options.get("question"), alias)
        reference = trust.resolve_canonical_reference(version, alias)
        run = trust.load_quality_run(options["quality_run"], alias)
        if run is None or run.question_id != question.pk or \
                run.question_version_id != version.pk:
            raise CommandError(
                f"refusing: quality run {options['quality_run']} is not a "
                f"recorded run of version {version.pk}")
        artifact = question_artifact.build_canonical_artifact(
            version, spec, reference, run, using=alias)
        recomputed = artifact.digest()
        problems = []
        supplied = (options["digest"] or "").strip().lower()
        if supplied != recomputed:
            problems.append(
                f"digest mismatch: you supplied {supplied or '(none)'}, the "
                f"artifact recomputes to {recomputed}. Re-run "
                f"question_review --version {version.pk}.")
        if decision == QuestionReview.DECISION_ACCEPT:
            problems += evidence.canonical_version_problems(version,
                                                            using=alias)
            problems += evidence.canonical_quality_run_problems(
                run, version, spec, reference, using=alias)
            problems += evidence.campaign_problems(run, using=alias)
            problems += artifact.blockers
            quarantine = content_quarantine.blocker_for(question.pk)
            if quarantine is not None:
                problems.append(quarantine)
        problems += self._separation(decision, version, reviewer, alias)
        if problems:
            raise CommandError("refusing to record this review:\n  • "
                               + "\n  • ".join(problems))
        starters = evidence.digest_of(
            [evidence._frame(f"binding:{language}", list(pair))
             for language, pair in sorted(artifact.bindings.items())])
        review = QuestionReview(
            question_version=version, question=question,
            artifact_digest=recomputed,
            artifact_schema_version=artifact.schema_version,
            quality_run=run, reference=reference,
            reference_source_hash=reference.source_hash or "",
            reviewer_id=reviewer.pk, decision=decision,
            findings=findings, reviewed_at=timezone.now(),
            statement_digest=evidence.canonical_statement_digest(spec),
            starter_digest=starters,
            execution_contract_version=evidence.CANONICAL_CONTRACT,
            suite_digest=spec.suite_digest(),
            oracle_evidence_digest=evidence.digest_of(
                [evidence._frame("case", [c.case_id,
                                          c.oracle_output_digest,
                                          c.agreeing])
                 for c in artifact.cases]))
        self._write(alias, review, decision, version, reviewer)
        self.stdout.write(self.style.SUCCESS(
            f"Recorded review {review.pk} ({decision}) of version "
            f"{version.number} (id {version.pk})."))
        self.stdout.write(f"  artifact digest  {recomputed}")
        self.stdout.write(f"  quality run      {run.pk}")
        self.stdout.write(f"  reviewer         {reviewer.username}")

    @staticmethod
    def _separation(decision, version, reviewer, alias):
        """GR-153 (QP-G94): a technical ACCEPT by someone who reviewed this
        content educationally, or approved it, is refused. A REJECT is an
        objection and is never refused on these grounds."""
        if decision != QuestionReview.DECISION_ACCEPT or version is None:
            return []
        return evidence.technical_review_separation_problems(
            version.pk, reviewer.pk, using=alias)

    @classmethod
    def _write(cls, alias, review, decision, version, reviewer):
        """
        The ONE write of this command (both branches): one row. The
        separation rule is re-checked under the educational advisory lock
        (47033, the version and its identical-content siblings) that every
        EducationalReview insert also takes (0065), so a concurrent
        educational review by the same person either is seen here or
        waits and then sees this review.
        """
        with transaction.atomic(using=alias):
            if decision == QuestionReview.DECISION_ACCEPT and \
                    version is not None:
                evidence.lock_version_for_educational_review(version.pk,
                                                             using=alias)
                late = cls._separation(decision, version, reviewer, alias)
                if late:
                    raise CommandError(
                        "refusing to record this review:\n  • "
                        + "\n  • ".join(late))
            review.full_clean()
            review.save(using=alias)
