"""
Record a human's approval of a question's grading artifact (M2 P2.7g-3).

Writes exactly one row: a `QuestionApproval`. It does not set `trust_state`,
does not publish, does not activate the reference, and does not touch
`hidden_test_cases` or `expected_output`. A structural test enforces every one
of those, because "the command does not do that" is a claim about code, and
claims about code are checkable.

── Why approving does not promote ──────────────────────────────────────────

An approval says "I looked at artifact X and vouch for it". Promotion says
"artifact X is what is in the database right now". Those are different claims,
made at different moments, and collapsing them would mean a mistaken approval
immediately becomes trusted grading truth. Kept apart, the worst outcome of a
mistaken approval is a row that `question_promote` will refuse to act on.

    python manage.py question_approve --question 42 \\
        --digest <64 hex> --quality-run 7 --review 3 \\
        --operator bob --confirm

── What an approval now rests on (QP-G87) ──────────────────────────────────

  * a RECORDED quality run (`quality_gate --record`) still bound to the live
    statement, starters, contract, suite and reference — not a report file
    (GR-102);
  * a RECORDED, ACCEPTING review (`question_review_record`) of exactly this
    artifact digest and this quality run, by a DIFFERENT account from the
    approver (GR-104).

The approval row names both, so promotion can re-validate them.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from groups import authoring_evidence as evidence
from groups import content_quarantine, pre_image
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust
from groups.models import OracleExecution, QuestionApproval


class Command(trust.VersionFlagMixin, BaseCommand):
    help = ("Record approval of a question's grading artifact. Writes a "
            "QuestionApproval row and nothing else — never trust_state.")

    def add_arguments(self, parser):
        parser.add_argument("--question", type=int, metavar="ID")
        trust.add_version_argument(parser)
        parser.add_argument("--operator", required=True, metavar="USERNAME",
                            help="The APPROVER. Must not be the reviewer.")
        parser.add_argument(
            "--quality-run", type=int, required=True, metavar="ID",
            help="The QualityRun recorded by `quality_gate --record`.")
        parser.add_argument(
            "--review", type=int, required=True, metavar="ID",
            help="The ACCEPT review recorded by `question_review_record`.")
        parser.add_argument(
            "--digest", required=True, metavar="SHA256",
            help="The digest shown by question_review. Checked against a "
                 "freshly recomputed one; a mismatch aborts.")
        parser.add_argument(
            "--confirm", action="store_true",
            help="Required. Approval is a permanent, attributed statement.")
        parser.add_argument(
            "--alias", default="default",
            help="Database connection. `approve` on production; the approval "
                 "row is written through it, with no fallback.")
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report the plan and every reason it would be refused, "
                 "then exit. Opens no transaction and writes nothing.")

    def handle(self, *args, **options):
        alias = options["alias"]
        dry_run = options["dry_run"]
        operator = trust.resolve_operator(options["operator"], alias)

        # Which database this IS, so the production contract applies on
        # production while the command stays usable on a test database.
        identity = ops.describe_target(alias)

        # ── Refusals ────────────────────────────────────────────────────
        #
        # Collected rather than raised one at a time, so `--dry-run` can
        # report ALL of them and an operator fixes the situation once instead
        # of discovering the next reason on the next run.
        #
        # The apply path refuses on exactly this list — there is no condition
        # the dry-run tolerates and the write does not, which is the failure
        # mode a separate "planner" implementation would eventually develop.
        problems = []

        try:
            if identity["is_production"]:
                ops.gate_writing_role(alias, allowed=ops.ALLOWED_APPROVAL_ROLES)
                ops.gate_write_privilege(alias, required=ops.APPROVAL_PROBE,
                                         forbidden=ops.APPROVAL_FORBIDDEN)
            else:
                ops.gate_write_privilege(alias, required=ops.APPROVAL_PROBE)
        except ops.GateFailure as exc:
            # A dry-run that refuses before printing anything cannot tell the
            # operator what is wrong. The verdict is reported instead — and
            # still enforced, below, for a real approval.
            if not dry_run:
                raise
            problems.append(str(exc))

        if not options["confirm"] and not dry_run:
            raise CommandError(
                "refusing to approve without --confirm: this records a "
                "permanent, attributed statement that you vouch for this "
                "question's answer key")

        if options.get("version_id") is not None:
            return self._handle_canonical(options, alias, operator, identity,
                                          problems, dry_run)
        question = trust.resolve_question(trust.require_question(options),
                                          alias)
        reference = trust.resolve_reference(question)

        # The quality evidence: a recorded run, re-bound to live state
        # (GR-102). Its outcome is taken from the RUN — never from a file —
        # so the numbers digested below are the numbers that were measured.
        run = trust.load_quality_run(options["quality_run"], alias)
        problems.extend(evidence.quality_run_problems(run, question,
                                                      reference))
        # No cherry-picked campaign (QP-G88, F-01).
        problems.extend(evidence.campaign_problems(run, using=alias))
        quality = evidence.outcome_of(
            run if run is not None and run.question_id == question.pk
            else None)
        artifact = trust.build(question, reference, quality, using=alias)

        # Every blocker the artifact knows about: missing oracle evidence,
        # nondeterminism on record, legacy or conflicting expected outputs, a
        # failing quality gate, an unknown execution contract.
        problems.extend(artifact.blockers)

        # Content review outstanding (Phase 1 M9). A milestone that executes
        # real content sometimes finds that the CONTENT is wrong rather than
        # the code — q98's fourth case stores `false` for a tree that is a
        # valid BST. The artifact cannot see that: every stored output is
        # internally consistent, and only running the question against a
        # reference reveals it.
        #
        # An ADDITIONAL blocker, never a bypass. It cannot approve anything;
        # it can only refuse, and it is removed by resolving the finding
        # rather than by editing this list.
        quarantine = content_quarantine.blocker_for(question.pk)
        if quarantine is not None:
            problems.append(quarantine)

        recomputed = artifact.digest()
        supplied = (options["digest"] or "").strip().lower()
        if supplied != recomputed:
            # The artifact moved between review and approval, or the operator
            # is approving something they did not read. Both are refusals.
            problems.append(
                f"digest mismatch: you supplied {supplied or '(none)'}, the "
                f"artifact recomputes to {recomputed}. The artifact has "
                f"changed since it was reviewed, or this is not the artifact "
                f"you reviewed. Re-run question_review.")

        # The recorded, independent review (GR-104). Checked against the
        # RECOMPUTED digest, not the supplied one: a review of what the
        # operator typed is not a review of what is in the database.
        review = trust.load_review(options["review"], alias)
        problems.extend(evidence.review_problems(
            review, question=question, reference=reference,
            artifact_digest=recomputed, run=run, approver_id=operator.pk))
        # A recorded REJECT of this exact artifact is not outvoted by
        # another reviewer's ACCEPT (QP-G88, F-02).
        problems.extend(evidence.rejection_problems(question, recomputed,
                                                    using=alias))

        # ── GR-115: the exact version ───────────────────────────────────
        #
        # The approval binds the recorded version whose content is what the
        # question holds now (the D-core legacy snapshot). The run and the
        # review must name that same version, and no EducationalReview may
        # have REJECTED or REVISED it. A separate stage: an ACCEPTING
        # technical review does not satisfy the educational one, nor the
        # reverse.
        version = evidence.live_version(question, using=alias)
        if version is None:
            problems.append(
                f"question {question.pk}'s live content is not a recorded "
                f"QuestionVersion (GR-115): an approval binds an exact "
                f"version. Snapshot it (question_versions --question "
                f"{question.pk} --apply), re-run the gate and re-review on "
                f"that version, then approve.")
        else:
            problems.extend(evidence.evidence_version_problems(
                version, run, review))
            # GR-153: technical reviewer, educational reviewer and approver
            # are three different people.
            problems.extend(evidence.educational_problems(
                version.pk, using=alias, approver_id=operator.pk,
                technical_reviewer_id=self._reviewer_of(review)))

        # ── Already approved ────────────────────────────────────────────
        #
        # Scoped to THIS digest, not to the question. The model is append-only
        # and supersession is expressed by recording a new approval, so
        # refusing "any approval exists" would break the documented way to
        # re-approve a changed artifact. What is refused is the redundant
        # case: the same artifact, vouched for twice. That row would add no
        # evidence and a second `approved_by` for the same digest is exactly
        # what an accidental re-run produces.
        duplicate = (QuestionApproval.objects.using(alias)
                     .filter(question=question, artifact_digest=recomputed)
                     .order_by("-approved_at", "-pk").first())
        if duplicate is not None:
            problems.append(
                f"approval {duplicate.pk} already records this exact artifact "
                f"({recomputed[:16]}…), approved by user "
                f"{duplicate.approved_by_id} at {duplicate.approved_at}. "
                f"Nothing has changed, so a second approval would add no "
                f"evidence. To supersede, re-approve a CHANGED artifact.")

        executed_by, executed_at = self._execution_provenance(
            question, reference, alias)

        if dry_run:
            self._render_plan(question, reference, artifact, recomputed,
                              operator, executed_by, executed_at, identity,
                              alias, problems, run, review)
            return

        if problems:
            raise CommandError(
                "refusing to approve:\n  • " + "\n  • ".join(problems))

        with transaction.atomic(using=alias):
            # An educational REJECT recorded while this command ran is seen
            # here or waits for this commit (0065 advisory lock, GR-115).
            evidence.lock_version_for_educational_review(version.pk,
                                                         using=alias)
            late = evidence.educational_problems(
                version.pk, using=alias, approver_id=operator.pk,
                technical_reviewer_id=self._reviewer_of(review))
            if late:
                raise CommandError(
                    "refusing to approve:\n  • " + "\n  • ".join(late))
            approval = QuestionApproval(
                question_version_id=version.pk,
                question=question,
                reference=reference,
                reference_source_hash=reference.source_hash,
                artifact_digest=recomputed,
                artifact_schema_version=artifact.schema_version,
                quality_outcome=quality.as_dict(),
                # FK by ID: the operator is resolved on `default` while the
                # approval is written through the operator alias, and Django
                # refuses to relate objects it believes live on different
                # databases.
                executed_by_id=executed_by.pk if executed_by else None,
                executed_at=executed_at,
                # The reviewer is the RECORDED reviewer (QP-G87, GR-104), not
                # the approver. Until QP-G87 both columns were the operator,
                # because `question_review` left no row; decision B5 kept the
                # columns apart so this rule could become a constraint, and it
                # now is one (`approval_review_is_independent`).
                reviewed_by_id=review.reviewer_id,
                reviewed_at=review.reviewed_at,
                approved_by_id=operator.pk,
                approved_at=timezone.now(),
                quality_run_id=run.pk,
                review_id=review.pk,
            )
            approval.full_clean(exclude=["quality_outcome"])
            approval.save(using=alias)

        self.stdout.write(self.style.SUCCESS(
            f"Recorded approval {approval.pk} for question {question.pk}."))
        self.stdout.write(f"  digest      {recomputed}")
        self.stdout.write(f"  approved by {operator.username}")
        self.stdout.write("")
        self.stdout.write(
            "Question trust_state is UNCHANGED — approval does not promote. "
            f"It is still {question.trust_state}.\n"
            "Promotion is a separate operation that independently re-derives "
            "this digest from live state:\n\n"
            f"  python manage.py question_promote --question {question.pk} "
            f"--operator <you> --confirm\n")

    # ── the canonical branch (QP-G91, S8) ─────────────────────────────

    def _handle_canonical(self, options, alias, operator, identity, problems,
                          dry_run):
        """
        `question_approve --version V`: ONE QuestionApproval binding exactly
        canonical version V (artifact schema 2). It rests on, all re-derived
        here: V is the current canonical version; the reference in force;
        a canonical QualityRun of V bound to live state with a complete,
        consistent campaign (GR-112, GR-120, F-01); the schema-2 artifact
        digest the operator supplies, which also binds the canonical Oracle
        evidence and the reference-language certification (T6); an ACCEPT
        technical review of that digest and run, by another account; no
        technical REJECT of that digest; an educational ACCEPT with a
        complete rubric (D4) and no REJECT/REVISE of the content, by an
        account other than the approver (GR-115, D-02, D-03). Writes only
        the approval; trusts nothing (promotion is separate).
        """
        from groups import question_artifact

        version, spec, question = trust.resolve_canonical(
            options["version_id"], options.get("question"), alias)
        reference = trust.resolve_canonical_reference(version, alias)
        problems = list(problems)
        problems += evidence.canonical_version_problems(version, using=alias)
        run = trust.load_quality_run(options["quality_run"], alias)
        problems += evidence.canonical_quality_run_problems(
            run, version, spec, reference, using=alias)
        problems += evidence.campaign_problems(run, using=alias)
        bound_run = (run if run is not None
                     and run.question_version_id == version.pk else None)
        artifact = question_artifact.build_canonical_artifact(
            version, spec, reference, bound_run, using=alias)
        problems += artifact.blockers
        quarantine = content_quarantine.blocker_for(question.pk)
        if quarantine is not None:
            problems.append(quarantine)
        recomputed = artifact.digest()
        supplied = (options["digest"] or "").strip().lower()
        if supplied != recomputed:
            problems.append(
                f"digest mismatch: you supplied {supplied or '(none)'}, the "
                f"artifact recomputes to {recomputed}. Re-run question_review "
                f"--version {version.pk}.")
        review = trust.load_review(options["review"], alias)
        problems += evidence.review_problems(
            review, question=question, reference=reference,
            artifact_digest=recomputed, run=run, approver_id=operator.pk,
            schema_version=question_artifact.CANONICAL_ARTIFACT_SCHEMA_VERSION)
        problems += evidence.rejection_problems(question, recomputed,
                                                using=alias)
        problems += evidence.evidence_version_problems(version, run, review)
        problems += evidence.educational_problems(
            version.pk, using=alias, require_accept=True,
            approver_id=operator.pk,
            technical_reviewer_id=self._reviewer_of(review))
        duplicate = (QuestionApproval.objects.using(alias)
                     .filter(question=question, question_version=version,
                             artifact_digest=recomputed)
                     .order_by("-pk").first())
        if duplicate is not None:
            problems.append(
                f"approval {duplicate.pk} already records this exact "
                f"artifact of version {version.pk}; a second approval adds "
                f"no evidence")
        write = self.stdout.write
        if dry_run:
            write(self.style.MIGRATE_HEADING(
                f"DRY RUN — canonical approval plan for version "
                f"{version.number} (id {version.pk})"))
            write(f"  artifact digest     {recomputed} (schema 2)")
            write(f"  evidence runtime    {artifact.runtime_identity_id}"
                  + ("  [STAND-IN]" if artifact.runtime_is_standin else ""))
            for problem in problems:
                write(self.style.ERROR(f"  • {problem}"))
            write(self.style.SUCCESS("READY") if not problems else
                  self.style.ERROR(f"NOT READY — {len(problems)} reason(s)"))
            return
        if problems:
            raise CommandError("refusing to approve:\n  • "
                               + "\n  • ".join(problems))
        with transaction.atomic(using=alias):
            evidence.lock_version_for_educational_review(version.pk,
                                                         using=alias)
            late = evidence.educational_problems(
                version.pk, using=alias, require_accept=True,
                approver_id=operator.pk,
                technical_reviewer_id=self._reviewer_of(review))
            late += evidence.canonical_version_problems(version, using=alias)
            if late:
                raise CommandError("refusing to approve:\n  • "
                                   + "\n  • ".join(late))
            approval = QuestionApproval(
                question_version_id=version.pk, question=question,
                reference=reference,
                reference_source_hash=reference.source_hash or "",
                artifact_digest=recomputed,
                artifact_schema_version=artifact.schema_version,
                quality_outcome=artifact.quality.as_dict(),
                # GR-133: the Oracle operator is free-form executor JSON and
                # is never copied into an attributed column here.
                executed_by_id=None, executed_at=None,
                reviewed_by_id=review.reviewer_id,
                reviewed_at=review.reviewed_at,
                approved_by_id=operator.pk, approved_at=timezone.now(),
                quality_run_id=run.pk, review_id=review.pk)
            approval.full_clean(exclude=["quality_outcome"])
            approval.save(using=alias)
        write(self.style.SUCCESS(
            f"Recorded approval {approval.pk} of canonical version "
            f"{version.number} (id {version.pk})."))
        write(f"  digest      {recomputed} (schema 2)")
        write(f"  approved by {operator.username}")
        write(f"Trust is UNCHANGED. Promotion is separate: question_promote "
              f"--version {version.pk}.")

    @staticmethod
    def _reviewer_of(review):
        """The technical reviewer this approval would rest on, or None."""
        return review.reviewer_id if review is not None else None

    def _render_plan(self, question, reference, artifact, recomputed,
                     operator, executed_by, executed_at, identity, alias,
                     problems, run, review):
        """
        The read-only approval plan.

        Everything the write would rest on, plus — explicitly — the fields it
        will not touch. "This command does not change the answer key" is a
        claim about code; the plan states it, `_MUTABLE_AFTER_CREATION` and a
        structural test enforce it.
        """
        write = self.stdout.write
        style = self.style

        write(style.MIGRATE_HEADING(
            f"DRY RUN — approval plan for question {question.pk}"))
        write(f"  alias / database    {alias} → {identity['database']} "
              f"as {identity['role']}")
        write(f"  production target   {identity['is_production']}")
        write(f"  operator            {operator.username} (id {operator.pk})")
        write("")

        write(style.MIGRATE_HEADING("What is being vouched for"))
        write(f"  question state      {pre_image.live_digest(question)}")
        write(f"  artifact digest     {recomputed}")
        write(f"  artifact schema     v{artifact.schema_version}")
        write(f"  execution contract  {artifact.execution_contract_version}")
        write(f"  status / trust      {question.status} / {question.trust_state}")
        write(f"  canonical reference #{reference.pk} {reference.language} "
              f"{reference.review_state} active={reference.is_active}")
        write(f"  reference hash      {reference.source_hash}")
        write("")

        backed = sum(1 for case in artifact.cases if case.is_oracle_backed)
        runs = sorted({case.agreeing_runs for case in artifact.cases})
        write(style.MIGRATE_HEADING("Oracle coverage"))
        write(f"  cases               {len(artifact.cases)}")
        write(f"  oracle-backed       {backed}/{len(artifact.cases)}")
        write(f"  agreeing runs       {runs}")
        write(f"  executed by         "
              f"{executed_by.username if executed_by else '(unknown)'}")
        write(f"  first executed at   {executed_at or '(none)'}")
        write("")

        quality = artifact.quality
        write(style.MIGRATE_HEADING("Quality gate"))
        write(f"  tier 1 / tier 2     {quality.tier1_kill_rate} / "
              f"{quality.tier2_kill_rate}")
        write(f"  verdict             {'PASS' if quality.passed else 'FAIL'}")
        write(f"  quality run         "
              f"{('#' + str(run.pk)) if run else '(none found)'}")
        write("")

        write(style.MIGRATE_HEADING("Recorded review"))
        if review is None:
            write("  review              (none found)")
        else:
            write(f"  review              #{review.pk} {review.decision}")
            write(f"  reviewer            user {review.reviewer_id}")
            write(f"  reviewed digest     {review.artifact_digest}")
        write("")

        write(style.MIGRATE_HEADING("Proposed QuestionApproval row"))
        for name, value in (
                ("question_id", question.pk),
                ("reference_id", reference.pk),
                ("reference_source_hash", reference.source_hash),
                ("artifact_digest", recomputed),
                ("artifact_schema_version", artifact.schema_version),
                ("quality_outcome", "frozen verdict "
                    f"({'PASS' if quality.passed else 'FAIL'}, "
                    f"{len(quality.blockers)} blocker(s))"),
                ("executed_by_id", executed_by.pk if executed_by else None),
                ("executed_at", executed_at),
                ("quality_run_id", run.pk if run else None),
                ("review_id", review.pk if review else None),
                ("reviewed_by_id", review.reviewer_id if review else None),
                ("approved_by_id", operator.pk),
                ("promoted_at", "NULL — set only by question_promote"),
                ("promoted_by_id", "NULL — set only by question_promote")):
            write(f"  {name:<24}{value}")
        write("")

        write(style.MIGRATE_HEADING("Fields that will change"))
        write("  groups_questionapproval   1 row INSERTed")
        write("")
        write(style.MIGRATE_HEADING("Fields guaranteed unchanged"))
        for name in pre_image.CAPTURED_FIELDS:
            write(f"  groups_question.{name}")
        write("  groups_referencesolution  (no write privilege on this role)")
        write("  groups_oracleexecution    (no write privilege on this role)")
        write("")

        if problems:
            write(style.ERROR(
                f"NOT READY — {len(problems)} reason(s) this approval would "
                f"be refused:"))
            for problem in problems:
                write(style.ERROR(f"  • {problem}"))
        else:
            write(style.SUCCESS(
                "READY — re-run without --dry-run and with --confirm to "
                "record this approval."))

    def _execution_provenance(self, question, reference, alias):
        """
        Who ran the oracle for this reference revision, and when.

        Read on the same connection as the artifact's evidence, not `default`
        — the row this names is the row the digest was computed from.

        Best-effort: `executor` is free-form JSON written by `oracle_execute`,
        and older rows may predate the operator key. Recorded as NULL rather
        than guessed — an unknown actor is a fact, an invented one is not.
        """
        execution = (OracleExecution.objects.using(alias)
                     .filter(question=question,
                             reference_source_hash=reference.source_hash)
                     .order_by("executed_at", "pk").first())
        if execution is None:
            return None, None

        username = (execution.executor or {}).get("operator")
        user = None
        if username:
            from django.contrib.auth import get_user_model
            user = get_user_model().objects.filter(username=username).first()
        return user, execution.executed_at
