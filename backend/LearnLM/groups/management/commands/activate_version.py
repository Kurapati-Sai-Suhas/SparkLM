"""
Make a canonical QuestionVersion its question's CURRENT content (QP-G94,
GR-144). The ONE writer of `VersionActivation`.

    python manage.py activate_version --version 7 \\
        --reason "v3 replaces the legacy statement" --operator alice \\
        --local --apply --confirm

Dry run unless `--apply`; `--apply` also needs `--confirm` on every
database. Writes exactly one row, a `VersionActivation`; it never promotes,
publishes, approves or changes the serving flag.

── What it re-proves (before the lock, and again under it) ─────────────────

  1. the version exists, is CANONICAL (PIPELINE, with a ProblemSpec that
     parses and validates) and belongs to `--question` when one is given;
  2. it is intact and current (`authoring_evidence.
     activation_content_problems`): manifest digest, artifact links and
     artifact contents recomputed; the manifest REBUILT from the spec now
     equals the recorded one (no generator drift); no newer canonical
     version exists;
  3. the question is not RETIRED or BLOCKED (GR-124);
  4. the idempotency policy (`authoring_evidence.activation_decision`):
     re-activating the active version is a no-op success (no second row);
     a newer version supersedes an older active one; an older version is
     never re-activated over a newer one.

── Atomicity ───────────────────────────────────────────────────────────────

The check and the write share one transaction holding the question row
`FOR UPDATE` — the first lock `question_promote` takes, in the same order,
taken through the SECURITY DEFINER function of migration 0067 so the
activation role needs no UPDATE privilege on the question —
and every check is re-run on what is visible under it. A version recorded
concurrently (`version_record_canonical`) either committed before the lock
(seen, and the stale version refused) or waits for this commit (its row's
FK check needs the question row). Two activations of one question
serialise on the same lock: the second sees the first's row and becomes a
no-op. Append-only and actor identity are enforced by the database
(0065: `groups_versionactivation_append_only_trg`, the question cross-link
and the `activated_by_id` operator-identity trigger).

── What activation does to serving ─────────────────────────────────────────

After activation the question is CANONICAL-CURRENT (`canonical_serving`).
With `SPARKLM_CANONICAL_SERVING` OFF (owner decision D6) it is WITHHELD from
learners on every path: its legacy columns are no longer the current
content and no canonical binding is served. The plan says so; the operator
confirms it. Canonical promotion, publication and eligibility REQUIRE the
activation (review E-01).
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction
from django.utils import timezone

from groups import authoring_evidence as evidence
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust
from groups.models import Question, QuestionVersion, VersionActivation

#: Statuses activation refuses (GR-124), and why.
UNACTIVATABLE_STATUSES = {
    Question.STATUS_RETIRED: (
        "a retired question is withdrawn for good (D-core Phase 0); no "
        "content of it is ever made current again"),
    Question.STATUS_BLOCKED: (
        "a blocked question is held back; its only way out is RETIRED "
        "(Question.STATUS_TRANSITIONS), so no content of it is activated"),
}

# ── Privilege contract ── (owned by `_preimage_ops`, Agent D)
#
# `ALLOWED_ACTIVATION_ROLES`, `ACTIVATION_PROBE`, `ACTIVATION_FORBIDDEN`,
# `ACTIVATION_ROLE_GRANTS` and the lock function's grant live there with
# every other role contract; re-exported here for readers of this command.
ALLOWED_ACTIVATION_ROLES = ops.ALLOWED_ACTIVATION_ROLES
ACTIVATION_PROBE = ops.ACTIVATION_PROBE
ACTIVATION_FORBIDDEN = ops.ACTIVATION_FORBIDDEN

#: The question-row lock, taken through the owner-defined SECURITY DEFINER
#: function of migration 0067: any row lock needs UPDATE on some column of
#: the table, and the activation role holds none on `groups_question`.
LOCK_SQL = "SELECT groups_lock_question_for_activation(%s)"


class Command(trust.VersionFlagMixin, BaseCommand):
    help = ("Make a canonical QuestionVersion its question's current content. "
            "Writes one VersionActivation row and nothing else.")

    def add_arguments(self, parser):
        parser.add_argument(
            "--version", type=int, dest="version_id", required=True,
            metavar="VERSION_ID",
            help="The exact CANONICAL QuestionVersion id to activate.")
        parser.add_argument(
            "--question", type=int, metavar="ID",
            help="Optional cross-check: the version must belong to it.")
        parser.add_argument(
            "--reason", required=True,
            help="Why this content becomes current. Recorded verbatim.")
        parser.add_argument("--operator", required=True, metavar="USERNAME")
        parser.add_argument("--alias", default="default",
                            help="Database connection; the row is written "
                                 "through it, with no fallback.")
        parser.add_argument("--local", action="store_true",
                            help="Target a non-production database. Without "
                                 "it the target must BE production.")
        parser.add_argument("--apply", action="store_true",
                            help="Write. Without it: a dry run that reports "
                                 "the plan and every refusal.")
        parser.add_argument("--confirm", action="store_true",
                            help="Required with --apply, on every database: "
                                 "activation withdraws the legacy content "
                                 "from learners.")
        # Deliberately NO --force, --version-number or --legacy flag: the
        # command activates exactly one named canonical version, or refuses.

    def handle(self, *args, **options):
        alias = options["alias"]
        writing = options["apply"]
        reason = (options["reason"] or "").strip()

        operator, identity = ops.run_gates(
            alias, options["operator"],
            action="activate a question version",
            confirmed=options["confirm"],
            require_production=not options["local"],
            needs_write=writing,
            allowed_roles=ops.ALLOWED_ACTIVATION_ROLES,
            required_privileges=ops.ACTIVATION_PROBE,
            forbidden_privileges=ops.ACTIVATION_FORBIDDEN)
        if writing and not options["confirm"]:
            raise CommandError(
                "refusing to activate without --confirm: activation makes "
                "this version the question's current content and withdraws "
                "its legacy content from learners")
        if not reason:
            raise CommandError("refusing: --reason is blank; an activation "
                               "is a recorded, attributed decision")

        write = self.stdout.write
        write(self.style.MIGRATE_HEADING(
            "VERSION ACTIVATION" + ("" if writing else "  (DRY RUN)")))
        ops.render_identity(self, identity, operator)
        write("")

        version = self._resolve(options, alias)
        question = Question.objects.using(alias).get(pk=version.question_id)
        decision, latest, problems = self._problems(version, question, alias)
        self._render_plan(version, question, latest, decision, problems)

        if not writing:
            write(self.style.WARNING(
                "DRY RUN — nothing was written. Re-run with --apply "
                "--confirm."))
            return
        if problems:
            raise CommandError("refusing to activate:\n  • "
                               + "\n  • ".join(problems))
        if decision == evidence.ALREADY_ACTIVE:
            write(self.style.SUCCESS(
                f"Version {version.number} (id {version.pk}) is already the "
                f"active content of question {question.pk} (activation "
                f"{latest.pk}); nothing written."))
            return

        activation = self._apply(alias, version, operator, reason)
        if activation is None:
            write(self.style.SUCCESS(
                f"Version {version.number} (id {version.pk}) became active "
                f"while this command waited for the lock; nothing written."))
            return
        write(self.style.SUCCESS(
            f"Activated version {version.number} (id {version.pk}) of "
            f"question {question.pk}: activation {activation.pk}."))
        write(f"  activated by    {operator.username}")
        write(f"  version digest  {version.digest}")
        write("Trust, status and the serving flag are UNCHANGED. Canonical "
              "promotion may now be attempted: question_promote --version "
              f"{version.pk}.")

    # ── resolution and checks ─────────────────────────────────────────

    @staticmethod
    def _resolve(options, alias):
        version = QuestionVersion.objects.using(alias).filter(
            pk=options["version_id"]).first()
        if version is None:
            raise CommandError(
                f"refusing: no such version: {options['version_id']}")
        question_id = options.get("question")
        if question_id is not None and question_id != version.question_id:
            raise CommandError(
                f"refusing: version {version.pk} belongs to question "
                f"{version.question_id}, not --question {question_id}")
        if version.origin != QuestionVersion.ORIGIN_PIPELINE:
            raise CommandError(
                f"refusing: version {version.pk} is a {version.origin} "
                f"version, not a canonical one; activate_version never "
                f"activates a legacy snapshot")
        return version

    @staticmethod
    def _problems(version, question, alias):
        """(decision, latest activation, problems) — one list for the dry
        run, the preflight and the under-lock re-check."""
        problems = list(evidence.activation_content_problems(version,
                                                             using=alias))
        if question.status in UNACTIVATABLE_STATUSES:
            problems.append(
                f"question {question.pk} is {question.status}: "
                f"{UNACTIVATABLE_STATUSES[question.status]} (GR-124)")
        decision, latest, policy = evidence.activation_decision(
            version, using=alias)
        problems += policy
        if decision == evidence.ACTIVATE and \
                question.trust_state != Question.TRUST_UNVERIFIED:
            # Trust describes the content it was proven on. Making OTHER
            # content current under it would leave a verified question
            # serving unproven content; withdrawing trust is a separate,
            # deliberate act (question_demote). Canonical promotion needs
            # UNVERIFIED anyway, so this costs the workflow nothing.
            problems.append(
                f"question {question.pk} is {question.trust_state}: its "
                f"trust was proven on content other than version "
                f"{version.number} (id {version.pk}). Demote it first "
                f"(question_demote); activation never makes unproven content "
                f"current under a verified trust state")
        return decision, latest, problems

    # ── the write ─────────────────────────────────────────────────────

    def _apply(self, alias, version, operator, reason):
        """
        Re-prove everything under the question row lock and insert ONE row.
        Returns the activation, or None when the version became active
        meanwhile (a concurrent activation won: no second row). Raises,
        writing nothing, on any other change.
        """
        with transaction.atomic(using=alias):
            # FOR UPDATE of the question row (0067), held to commit, then a
            # fresh read: under READ COMMITTED this statement sees every
            # version or activation committed before the lock was granted.
            with connections[alias].cursor() as cursor:
                cursor.execute(LOCK_SQL, [version.question_id])
            locked = Question.objects.using(alias).get(
                pk=version.question_id)
            current = QuestionVersion.objects.using(alias).get(pk=version.pk)
            decision, _latest, late = self._problems(current, locked, alias)
            if late:
                raise CommandError(
                    "the version stopped being activatable between preflight "
                    "and write:\n  • " + "\n  • ".join(late)
                    + "\nNothing written.")
            if decision == evidence.ALREADY_ACTIVE:
                return None
            # Review G-03: readers order activations by created_at, which
            # is THIS host's clock. A host whose clock is behind the
            # activation in force would write a row that is never in force.
            now = timezone.now()
            if _latest is not None and now <= _latest.created_at:
                raise CommandError(
                    f"refusing: this host's clock ({now.isoformat()}) is not "
                    f"later than activation {_latest.pk} in force (recorded "
                    f"{_latest.created_at.isoformat()}). The new activation "
                    f"would sort before it and never be in force. Correct "
                    f"the clock (NTP) and retry. Nothing written.")
            activation = VersionActivation(
                # Objects read through `alias`, so `full_clean` validates
                # the foreign keys on the connection the row is written to.
                question=locked, version=current,
                # FK by id: the operator is resolved on `default`.
                activated_by_id=operator.pk, reason=reason)
            activation.full_clean()
            activation.save(using=alias)
            # The post-condition, under the same lock: the row just written
            # IS the activation in force; anything else rolls back.
            in_force = evidence.latest_activation(locked.pk, using=alias)
            if in_force is None or in_force.pk != activation.pk:
                raise CommandError(
                    "refusing: the new activation would not be the one in "
                    "force (clock skew between writers); nothing written. "
                    "Correct the clock (NTP) and retry.")
            return activation

    # ── the plan ──────────────────────────────────────────────────────

    def _render_plan(self, version, question, latest, decision, problems):
        write = self.stdout.write
        write(self.style.MIGRATE_HEADING(
            f"Activation plan — question {question.pk}, version "
            f"{version.number} (id {version.pk})"))
        write(f"  version digest      {version.digest}")
        write(f"  origin              {version.origin}")
        write(f"  question status     {question.status} / "
              f"{question.trust_state}")
        write("  active now          "
              + ("none (legacy columns are current)" if latest is None else
                 f"activation {latest.pk} -> "
                 + (f"version {latest.version_id}" if latest.version_id
                    else "legacy content")))
        write("  decision            "
              + ("REFUSED" if problems else
                 "no-op (already active)" if decision ==
                 evidence.ALREADY_ACTIVE else "insert ONE VersionActivation"))
        write("")
        write(self.style.MIGRATE_HEADING("Consequence for serving"))
        write("  The question becomes CANONICAL-CURRENT. With "
              "SPARKLM_CANONICAL_SERVING OFF it is WITHHELD from learners on "
              "every path (its legacy columns are no longer current). This "
              "command does not change the flag, trust, status or any "
              "approval.")
        write("")
        if problems:
            write(self.style.ERROR(
                f"NOT ACTIVATABLE — {len(problems)} reason(s):"))
            for problem in problems:
                write(self.style.ERROR(f"  • {problem}"))
            write("")
