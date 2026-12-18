"""
Shared plumbing for the question trust commands (M2 P2.7g-3).

`question_review`, `question_approve` and `question_promote` must agree on who
may act, what the artifact is, and what blocks it. Three copies of that logic
would drift, and the drift would show up as one command permitting what
another refuses — with trust promotion on the permissive side.

Nothing here writes.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import CommandError

from django.db import DEFAULT_DB_ALIAS

from groups import question_artifact
from groups.models import Question, QualityRun, QuestionReview
from groups.oracle import canonical_reference, canonical_reference_problem


def resolve_operator(username, alias=None):
    """
    The acting staff user, or a CommandError.

    `is_staff + is_active` — the repository's existing operator flag, the same
    pair `reference_review` uses (M2 P2.7d-2). Deliberately NOT `User.role`,
    which is listed in `UserSerializer.fields` on an AllowAny registration
    endpoint and is therefore self-assignable by anyone with a browser; and
    deliberately not `is_superuser`, which would silently make the approving
    population smaller than the operator population that already approves
    references.

    `alias` is the connection the command writes through. With operator
    identity enforcement on (GR-106, QP-G90), the authenticated database
    login of THAT connection must be mapped to this staff account; without
    an alias the operator is refused (`groups.operator_identity`).
    """
    if not username:
        raise CommandError("--operator is required")
    user = get_user_model().objects.filter(username=username).first()
    if user is None:
        raise CommandError(f"no such user: {username}")
    if not user.is_active:
        raise CommandError(f"{username} is not an active account")
    if not user.is_staff:
        raise CommandError(
            f"{username} is not staff; question approval is an operator "
            f"action")
    from groups import operator_identity

    operator_identity.verify(user, alias)
    return user


def resolve_question(question_id, alias=DEFAULT_DB_ALIAS):
    """
    The question, read through the SELECTED connection.

    `alias` defaults to `default` so existing callers and tests are unaffected;
    the operator commands pass their own. Reading a question from one
    connection and writing its approval to another is how a row ends up
    attached to something that is not there.
    """
    question = Question.objects.using(alias).filter(pk=question_id).first()
    if question is None:
        raise CommandError(f"no such question: {question_id}")
    return question


def resolve_reference(question):
    """The canonical reference, or a CommandError naming why there isn't one."""
    reference = canonical_reference(question)
    if reference is None:
        raise CommandError(
            f"question {question.pk} has no canonical reference: "
            f"{canonical_reference_problem(question) or 'unknown'}")
    return reference


def load_quality_run(run_id, alias=DEFAULT_DB_ALIAS):
    """
    The recorded quality run, read through the SELECTED connection, or None.

    There is deliberately no file reader any more (QP-G87, GR-102). The old
    `load_quality_outcome` read four keys from an operator-supplied JSON file,
    so a hand-typed verdict, a PASS measured on another question and a PASS
    measured on an earlier suite were all accepted. Evidence now comes only
    from a row `quality_gate --record` wrote; whether that row still describes
    the question is `authoring_evidence.quality_run_problems`' job.

    None rather than a raise, so a dry run can report a missing run alongside
    every other refusal.
    """
    if run_id is None:
        return None
    return QualityRun.objects.using(alias).filter(pk=run_id).first()


def load_review(review_id, alias=DEFAULT_DB_ALIAS):
    """The recorded review, through the SELECTED connection, or None."""
    if review_id is None:
        return None
    return QuestionReview.objects.using(alias).filter(pk=review_id).first()


def build(question, reference, quality, using=None):
    """
    The assembled artifact. Reads only.

    `using` names the connection the oracle evidence is read from. Passed
    explicitly by the operator commands so the whole artifact — question,
    reference and provenance — is assembled from ONE database.
    """
    return question_artifact.build_artifact(question, reference, quality,
                                            using=using)


def render_artifact(command, question, reference, artifact, *, show_source=False):
    """
    The reviewer's view of the artifact.

    Reference source is withheld unless explicitly requested, matching the
    `reference_review --show-source` convention: the source is the answer key,
    and printing it into a terminal scrollback by default is how answer keys
    end up in shell history and CI logs.
    """
    style = command.style
    write = command.stdout.write

    write(style.MIGRATE_HEADING(
        f"Question {question.pk} — {question.title}"))
    write(f"  status              {question.status}")
    write(f"  trust_state         {question.trust_state}")
    write(f"  execution contract  {artifact.execution_contract_version}")
    write(f"  languages           "
          f"{', '.join(sorted(artifact.boilerplate_code or {})) or '(none)'}")
    write("")

    write(style.MIGRATE_HEADING("Reference"))
    write(f"  id                  {reference.pk}")
    write(f"  language            {reference.language}")
    write(f"  review_state        {reference.review_state}")
    write(f"  is_active           {reference.is_active}")
    write(f"  source_hash         {reference.source_hash}")
    write(f"  approved_by         {reference.approved_by_id}")
    write(f"  approved_at         {reference.approved_at}")
    if show_source:
        write("")
        write(style.WARNING("  --- reference source (answer key) ---"))
        for line in (reference.source_code or "").splitlines():
            write(f"  | {line}")
    write("")

    write(style.MIGRATE_HEADING(
        f"Oracle evidence — {len(artifact.cases)} case(s)"))
    for index, case in enumerate(artifact.cases, start=1):
        if case.is_oracle_backed:
            label = style.SUCCESS("ORACLE_BACKED")
        elif not case.oracle_output_digest:
            label = style.ERROR("NO EVIDENCE   ")
        else:
            label = style.WARNING("LEGACY/CONFLICT")
        write(f"  case {index:>3}  {label}  "
              f"case={case.case_digest[:12]} "
              f"stored={(case.expected_digest or '-')[:12]} "
              f"oracle={(case.oracle_output_digest or '-')[:12]} "
              f"runs={case.agreeing_runs}")

    legacy = artifact.legacy_cases
    if legacy:
        write("")
        write(style.WARNING(
            f"  {len(legacy)} case(s) are NOT oracle-backed. Their stored "
            f"expected_output predates the oracle or disagrees with it. They "
            f"stay UNVERIFIED — matching a value is not evidence of it."))
    write("")

    quality = artifact.quality
    write(command.style.MIGRATE_HEADING("Quality gate (P2.7h-1)"))
    write(f"  tier 1 kill rate    {quality.tier1_kill_rate}")
    write(f"  tier 2 kill rate    {quality.tier2_kill_rate}")
    write(f"  mutant set digest   {quality.mutant_digest[:16]}")
    write(f"  verdict             "
          f"{'PASS' if quality.passed else 'FAIL'}")
    for blocker in quality.blockers:
        write(style.WARNING(f"    blocker: {blocker}"))
    write("")

    if artifact.blockers:
        write(style.ERROR("BLOCKERS — this artifact cannot be approved:"))
        for blocker in artifact.blockers:
            write(style.ERROR(f"  • {blocker}"))
    else:
        write(style.SUCCESS("No blockers. This artifact is approvable."))
    write("")

    write(style.MIGRATE_HEADING("Artifact digest"))
    write(f"  schema version      {artifact.schema_version}")
    write(f"  digest              {artifact.digest()}")


# ═════════════════════════════════════════════════════════════
# QP-G91 (S8, GR-129): the canonical branch's shared plumbing
# ═════════════════════════════════════════════════════════════

class VersionFlagMixin:
    """`--version` names a QuestionVersion in the canonical branch, so it
    replaces Django's own --version flag instead of conflicting with it
    (as `certify_language` and `educational_review_record` do)."""

    def create_parser(self, prog_name, subcommand, **kwargs):
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)


def add_version_argument(parser):
    parser.add_argument(
        "--version", type=int, dest="version_id", metavar="VERSION_ID",
        help="A CANONICAL QuestionVersion id: run the canonical branch of "
             "this command on exactly that version (QP-G91). Without it the "
             "legacy chain runs on --question.")


def require_question(options):
    if options.get("question") is None:
        raise CommandError("--question is required (or --version for a "
                           "canonical version)")
    return options["question"]


def resolve_canonical(version_id, question_id, alias):
    """(version, spec, question) for a canonical version, or CommandError."""
    from groups import authoring_evidence
    from groups.models import QuestionVersion

    version = QuestionVersion.objects.using(alias).filter(
        pk=version_id).first()
    if version is None:
        raise CommandError(f"refusing: no such version: {version_id}")
    if question_id is not None and question_id != version.question_id:
        raise CommandError(
            f"refusing: version {version.pk} belongs to question "
            f"{version.question_id}, not --question {question_id}")
    spec, problems = authoring_evidence.canonical_spec(version, using=alias)
    if spec is None:
        raise CommandError("refusing: " + "; ".join(problems))
    question = resolve_question(version.question_id, alias)
    return version, spec, question


def resolve_canonical_reference(version, alias):
    """The reference-language reference in force, or CommandError."""
    from groups import certification

    _language, reference, problems = \
        certification.canonical_reference_problems(version, alias)
    if problems:
        raise CommandError("refusing: " + "; ".join(problems))
    return reference


def add_submission_budget_argument(parser):
    parser.add_argument(
        "--max-submissions", type=int, dest="max_submissions",
        metavar="N",
        help="Canonical branch with --runner judge0: the operator-authorised "
             "ceiling of BILLED submissions. Required, and it must cover "
             "the plan the command prints; refused before any request "
             "otherwise (review E-03). Polls are not billed.")


def canonical_runner(kind, language, alias, *, max_submissions=None,
                     authorized=None):
    """
    (runner, runtime identity) for executing canonical evidence.

    `local`: the labelled stand-in runtime, on a test database only (D3); it
    must already exist (certify_language records it), so a refusal writes
    nothing. `judge0`: the CONFIGURED runtime's latest observed identity and
    the same provider seam the legacy Oracle and gate use
    (`coding_views._run_on_judge0`, resolved per call). Either way the
    reference language must be CERTIFIED on that runtime (checked by the
    caller, T6).
    """
    from groups import certification
    from groups import trust_derivation as td

    if kind == "local":
        problems = certification.local_runner_problems(alias)
        if problems:
            raise CommandError("refusing: " + "; ".join(problems))
        runtime = certification.existing_standin_identity(language, alias)
        if runtime is None:
            raise CommandError(
                f"refusing: no {language} stand-in runtime is recorded, so "
                f"nothing can be certified on it; run certify_language "
                f"--language {language} --runner local --record first (T6)")
        return certification.LocalRunner(), runtime
    runtime, _assurance = td.configured_runtime(language, alias)
    if runtime is None:
        raise CommandError(
            f"refusing: no runtime for {language} has been observed on the "
            f"configured provider (runtime_identity); nothing can be "
            f"certified on it")
    # The Judge0 certification runner (Agent B, S12): an explicit
    # submission budget, a bounded deadline, CE host only, and pairing with
    # exactly this configured identity (checked by the caller).
    # Review E-03: the budget is the OPERATOR'S, given explicitly, and must
    # cover the plan — a preview without --record bills submissions too.
    if authorized is None or authorized < (max_submissions or 0):
        raise CommandError(
            f"refusing before any request: this Judge0 run plans up to "
            f"{max_submissions} billed submissions (polls are not billed); "
            f"pass --max-submissions {max_submissions} or more to authorise "
            f"them" + ("" if authorized is None else
                       f" (given: {authorized})"))
    from groups import judge0_certification

    # QP-G94: the runner's hard cap is the OPERATOR's authorised ceiling
    # (>= the plan), not the bare plan, so the interruption reserve the
    # operator authorised is usable by a resume; the durable ledger counts
    # every possibly-billed POST of the run against it across restarts.
    try:
        runner = judge0_certification.Judge0CertificationRunner(
            language, max_submissions=authorized)
    except judge0_certification.Judge0RunRefused as exc:
        raise CommandError(f"refusing: {exc}") from exc
    return runner, runtime


def render_canonical_artifact(command, version, spec, reference, artifact,
                              *, show_source=False, using="default"):
    """The reviewer's view of a schema-2 artifact. Reads only."""
    from groups import certification
    from groups import trust_derivation as td

    style = command.style
    write = command.stdout.write
    write(style.MIGRATE_HEADING(
        f"Canonical version {version.number} (id {version.pk}) of question "
        f"{version.question_id}"))
    write(f"  version digest      {artifact.version_digest}")
    write(f"  spec / graded       {artifact.spec_digest[:16]} / "
          f"{artifact.graded_spec_digest[:16]}")
    write(f"  wire contract       {artifact.wire_contract}")
    write(f"  statement           "
          f"{str(spec.statement.get('narrative', ''))[:70]}")
    write("")
    write(style.MIGRATE_HEADING("Language bindings and certification"))
    for language in sorted(set(artifact.bindings) | set(artifact.unsupported)):
        if language in artifact.unsupported:
            write(f"  {language:<11} UNSUPPORTED: "
                  f"{artifact.unsupported[language][:1]}")
            continue
        starter, harness = artifact.bindings[language]
        line = (f"  {language:<11} starter {starter[:12]} harness "
                f"{harness[:12]}")
        runtime = certification.existing_standin_identity(language, using)
        if runtime is not None:
            state = td.certification_state(version, language, runtime,
                                           using=using)
            line += (f"  stand-in: {state.state} ({td.STANDIN_LABEL})")
        configured, _a = td.configured_runtime(language, using)
        if configured is not None:
            state = td.certification_state(version, language, configured,
                                           using=using)
            line += f"  configured runtime {configured.pk}: {state.state}"
        write(line)
    write("")
    write(style.MIGRATE_HEADING("Reference"))
    write(f"  id / language       {reference.pk} / {reference.language}")
    write(f"  source_hash         {reference.source_hash}")
    if show_source:
        write(style.WARNING("  --- reference source (answer key) ---"))
        for line in (reference.source_code or "").splitlines():
            write(f"  | {line}")
    write(f"  evidence runtime    {artifact.runtime_identity_id}"
          + (f"  [{td.STANDIN_LABEL}]" if artifact.runtime_is_standin
             else ""))
    write(f"  certification       {artifact.certification_id}")
    write("")
    write(style.MIGRATE_HEADING(
        f"Canonical Oracle evidence — {len(artifact.cases)} case(s)"))
    for case in artifact.cases:
        label = ("ORACLE_BACKED" if case.is_oracle_backed else
                 "NO EVIDENCE" if not case.oracle_output_digest else
                 "CONFLICT/UNSETTLED")
        write(f"  {case.case_id:<12} {label:<18} runs={case.runs} "
              f"categories={list(case.categories)}")
    write("")
    campaign = artifact.campaign
    write(style.MIGRATE_HEADING("Quality campaign"))
    write(f"  verdict             {campaign.verdict or '(none)'}")
    write(f"  tier 1 / tier 2     {campaign.tier1_kill_rate} / "
          f"{campaign.tier2_kill_rate}")
    write(f"  campaign digest     {campaign.campaign_digest[:16]}")
    for identifier, tier, _src, outcome in campaign.mutants:
        write(f"    [tier {tier}] {identifier:<28} {outcome}")
    write("")
    if artifact.blockers:
        write(style.ERROR("BLOCKERS — this artifact cannot be approved:"))
        for blocker in artifact.blockers:
            write(style.ERROR(f"  • {blocker}"))
    else:
        write(style.SUCCESS("No blockers. This artifact is approvable."))
    write("")
    write(style.MIGRATE_HEADING("Artifact digest"))
    write(f"  schema version      {artifact.schema_version}")
    write(f"  digest              {artifact.digest()}")
