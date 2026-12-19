"""
Record an educational review of one QuestionVersion (QP-G90 Phase 5, S7).

    python manage.py educational_review_record --version 7 \\
        --operator carol --decision accept|revise|reject \\
        --rubric '{"clarity": true, ...}' [--notes "..."] --confirm

A SEPARATE stage from the technical QuestionReview: neither satisfies the
other. A REVISE or REJECT blocks approval, promotion and publication of that
exact version (GR-115); only a new version, reviewed again, resolves it.
The insert takes advisory lock (47033, version) through the 0065 trigger,
so it serialises with publication and promotion.

Refuses: a REVISE/REJECT without notes; a rubric that does not answer every
key with true/false; a reviewer who approved this version; an ACCEPT by a
reviewer who recorded a technical review of this content (GR-153: three
distinct people; an objection is never refused on that ground).

On production the role must be `learnlm_educate_rw`
(`ALLOWED_EDUCATIONAL_ROLES`), hold every grant of
`CANONICAL_COMMAND_GRANTS['educational_review_record']` and none of
`EDUCATIONAL_REVIEW_FORBIDDEN` (GR-155, QP-G95).
"""

import json
import os

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from groups import authoring_evidence
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust
from groups.models import EducationalReview, QuestionApproval, QuestionVersion


class Command(BaseCommand):
    help = "Record an educational review (ACCEPT/REVISE/REJECT) of a version."

    def create_parser(self, prog_name, subcommand, **kwargs):
        # --version names a QuestionVersion here (Phase 5), so it replaces
        # Django's own --version flag instead of conflicting with it.
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser):
        parser.add_argument("--version", type=int, required=True,
                            dest="version_id")
        parser.add_argument("--operator", required=True, metavar="USERNAME")
        parser.add_argument("--decision", required=True,
                            choices=("accept", "revise", "reject"))
        parser.add_argument("--rubric", required=True,
                            help="JSON object, or a path to one")
        parser.add_argument("--notes", default="")
        parser.add_argument("--confirm", action="store_true")
        parser.add_argument("--alias", default="default")

    def handle(self, *args, **options):
        alias = options["alias"]
        decision = options["decision"].upper()
        notes = (options["notes"] or "").strip()
        reviewer = trust.resolve_operator(options["operator"], alias)
        # GR-155 (QP-G95): on production the educational role, its complete
        # proved grant list and none of its deny-list (no technical-review,
        # approval or canonical-evidence write) — before anything is read
        # or written. The three-person rule below is unchanged.
        ops.gate_canonical_writer(
            alias, "educational_review_record",
            allowed=ops.ALLOWED_EDUCATIONAL_ROLES,
            forbidden=ops.EDUCATIONAL_REVIEW_FORBIDDEN)
        if not options["confirm"]:
            raise CommandError("refusing without --confirm: an educational "
                               "review is a permanent, attributed record")
        if decision != EducationalReview.DECISION_ACCEPT and not notes:
            raise CommandError(f"refusing to record {decision} with no "
                               f"--notes: a later author must be able to "
                               f"act on it")
        raw = options["rubric"]
        if os.path.exists(raw):
            with open(raw, encoding="utf-8") as handle:
                raw = handle.read()
        try:
            rubric = json.loads(raw)
        except ValueError as exc:
            raise CommandError(f"refusing: the rubric is not JSON ({exc})")
        if not isinstance(rubric, dict) or any(
                not isinstance(rubric.get(key), bool)
                for key in EducationalReview.RUBRIC_KEYS):
            raise CommandError(
                f"refusing: the rubric must answer every key with true or "
                f"false: {list(EducationalReview.RUBRIC_KEYS)}")
        version = QuestionVersion.objects.using(alias).filter(
            pk=options["version_id"]).first()
        if version is None:
            raise CommandError(f"no such version: {options['version_id']}")
        same_content = authoring_evidence.same_content_version_ids(
            version.pk, using=alias)
        if QuestionApproval.objects.using(alias).filter(
                question_version_id__in=same_content,
                approved_by_id=reviewer.pk).exists():
            raise CommandError(
                f"refusing: user {reviewer.username} approved version "
                f"{version.pk}; the educational reviewer must be another "
                f"account")
        if decision == EducationalReview.DECISION_ACCEPT:
            separation = authoring_evidence.\
                educational_review_separation_problems(version.pk,
                                                       reviewer.pk,
                                                       using=alias)
            if separation:
                raise CommandError("refusing:\n  • "
                                   + "\n  • ".join(separation))
        with transaction.atomic(using=alias):
            # GR-154 (QP-G95, Agent D D-01): EVERY decision takes 47033 on
            # the version AND its identical-content siblings, ascending —
            # the set promotion/publication lock — not only the 0065
            # trigger's single version. For an ACCEPT it is also the GR-153
            # lock: a concurrent technical review by this same person is
            # seen here, or waits and then sees this row.
            authoring_evidence.lock_version_for_educational_review(
                version.pk, using=alias)
            if decision == EducationalReview.DECISION_ACCEPT:
                late = authoring_evidence.\
                    educational_review_separation_problems(
                        version.pk, reviewer.pk, using=alias)
                if late:
                    raise CommandError("refusing:\n  • "
                                       + "\n  • ".join(late))
            review = EducationalReview(version=version,
                                       reviewer_id=reviewer.pk,
                                       decision=decision, rubric=rubric,
                                       notes=notes)
            review.full_clean()
            review.save(using=alias)
        self.stdout.write(self.style.SUCCESS(
            f"Recorded educational review {review.pk} ({decision}) of version "
            f"{version.number} (id {version.pk})."))
        if decision != EducationalReview.DECISION_ACCEPT:
            question = version.question
            stamped = QuestionApproval.objects.using(alias).filter(
                question_version_id__in=same_content,
                promoted_at__isnull=False).exists()
            if stamped or question.status == question.STATUS_PUBLISHED:
                # Review D-06: say what is true. Nothing already done is
                # undone by recording a review.
                self.stdout.write(self.style.WARNING(
                    f"Question {question.pk} is already {question.status} / "
                    f"{question.trust_state}"
                    + (" with a promoted approval of this content" if stamped
                       else "")
                    + ". This review blocks any NEW approval, promotion or "
                      "publication of this content (GR-115), but it does NOT "
                      "withdraw what is already in force. Withdrawing is a "
                      "separate, deliberate act (question_demote / "
                      "question_status) that this command does not take."))
            else:
                self.stdout.write(
                    "This content is now BLOCKED for approval, promotion and "
                    "publication (GR-115). Change it and create a new "
                    "version to resolve it.")
