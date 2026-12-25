"""
Record a canonical QuestionVersion for a NEW canonical question (QP-G90
Phase 5, S3).

    python manage.py version_record_canonical --question 42 \\
        --spec spec.json --operator alice [--reference-language python] \\
        [--apply]

Dry-run by default. Writes version tables only (Artifact, QuestionVersion,
QuestionVersionArtifact); never a question column, and never
`execution_contract_version` (GR-94: the wire contract `canonical-1` lives
in the manifest).

Refuses: an invalid spec; a question with a legacy hidden suite or legacy
trust (converting an EXISTING question is the S11 route,
`canonicalize_question`, with TypeConfirmation — runbook section 7); a
question trusted through its canonical versions (demote it first). The trust
refusal is worded by origin and re-checked under the question lock before
the version commits, so a promotion that lands while this command runs is
seen and nothing is written (GR-182, QP-G96).

On production `--apply` passes the version writer's gate (GR-155, QP-G95):
the connected role must be `learnlm_version_rw` (`ALLOWED_VERSION_ROLES`),
hold every grant of `CANONICAL_COMMAND_GRANTS['version_record_canonical']`
and none of `VERSION_RECORD_FORBIDDEN`. A dry run is read-only.
"""

import json

from django.core.management.base import BaseCommand, CommandError

from groups import question_versions
from groups.canonical import bindings
from groups.canonical.kinds import CANONICAL_WIRE_CONTRACT
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust


class Command(BaseCommand):
    help = "Record a canonical (PIPELINE) version of a new canonical question."

    def add_arguments(self, parser):
        parser.add_argument("--question", type=int, required=True)
        parser.add_argument("--spec", required=True, metavar="PATH")
        parser.add_argument("--operator", required=True, metavar="USERNAME")
        parser.add_argument("--reference-language", default="python",
                            choices=bindings.CERTIFIABLE_LANGUAGES)
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--alias", default="default")

    def handle(self, *args, **options):
        alias = options["alias"]
        operator = trust.resolve_operator(options["operator"], alias)
        if options["apply"]:
            # GR-155 (QP-G95): on production the version role, its complete
            # proved grant list and none of its deny-list; refused before
            # anything is read or written. A dry run writes nothing.
            ops.gate_canonical_writer(
                alias, "version_record_canonical",
                allowed=ops.ALLOWED_VERSION_ROLES,
                forbidden=ops.VERSION_RECORD_FORBIDDEN)
        question = trust.resolve_question(options["question"], alias)
        try:
            with open(options["spec"], encoding="utf-8") as handle:
                content = handle.read()
            json.loads(content)
        except (OSError, ValueError) as exc:
            raise CommandError(f"refusing: the spec is invalid: cannot read "
                               f"it ({exc})") from exc
        spec, problem = question_versions.parse_recorded_spec(content)
        if spec is None:
            raise CommandError(f"refusing: the spec is invalid: {problem}")
        # The unlocked preflight (also what a dry run reports). The same
        # refusal is re-derived inside `record_canonical`, once when its
        # transaction starts and again under the question lock (GR-182).
        refusal = question_versions.canonical_record_refusal(question, alias)
        if refusal:
            raise CommandError(refusal)
        if options["reference_language"] not in [
                language for language, (ok, _r) in
                spec.language_support().items() if ok]:
            raise CommandError(
                f"refusing: the reference language "
                f"{options['reference_language']} is unsupported by this "
                f"spec")

        parts, unsupported = question_versions.canonical_parts(spec)
        write = self.stdout.write
        write(f"canonical version plan for question {question.pk}")
        write(f"  spec digest        {spec.digest()}")
        write(f"  graded digest      {spec.graded_digest()}")
        write(f"  wire contract      {CANONICAL_WIRE_CONTRACT}")
        write(f"  bindings           "
              f"{sorted({p.language for p in parts if p.language})}")
        for language, reasons in sorted(unsupported.items()):
            write(f"  UNSUPPORTED {language}: {reasons}")
        if not options["apply"]:
            write("DRY RUN — nothing written. Re-run with --apply.")
            return
        try:
            version, created = question_versions.record_canonical(
                question, spec, label="version_record_canonical",
                created_by=operator,
                reference_language=options["reference_language"],
                using=alias)
        except question_versions.RecordRefused as exc:
            raise CommandError(str(exc)) from exc
        write(self.style.SUCCESS(
            f"{'Recorded' if created else 'Already recorded'} version "
            f"{version.number} (id {version.pk}) "
            f"classes={version.change_classes}"))
