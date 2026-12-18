"""
Oracle execution and reconciliation (M2 P2.7g-2).

Runs the canonical reference against a question's hidden cases, records what
happened, and reports whether the oracle and the stored answers agree.

WHAT THIS COMMAND CANNOT DO
───────────────────────────
It cannot write `expected_output`. Not behind a flag, not with `--force`: the
writer does not exist anywhere in this phase, so there is no argument that
reaches one. It also cannot set `Question.status`, `trust_state` or
`adaptive_eligible`.

That is not caution for its own sake. The chain that ends in a trusted answer
runs

    ... -> RECONCILIATION -> quality gate -> **human question review** ->
    ORACLE_VERIFIED

and the repository contains no human question-review mechanism. P2.7d-2
approves *references*; nothing approves a *question*. Generating authoritative
answers before that boundary exists would mean the system minted its own
grading truth with no human in the loop — which is the specific failure this
whole milestone is meant to prevent.

DEFAULTS
────────
Dry run. `--execute` is required to persist even provenance, and it needs
`--operator` naming an active staff user, so every recorded execution is
attributable to a person.

THE ALIAS (M2 P2.7)
───────────────────
`--alias` selects the DATABASE connection and nothing else. Judge0 is reached
over HTTP and is unaffected by it — the alias decides where the question is
read from and where provenance is written, not where code runs.

Every read and every write is routed through it, with no fallback: before this,
the command used default managers throughout, which on this deployment is the
read-only census connection, so `--execute` could only ever have failed.
"""

import json

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from common import languages
from groups import judge0_certification, oracle_pipeline
from groups.execution_contract import judge0_resource_limits
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust
from groups.models import Question


def certification_module():
    from groups import certification

    return certification


class Command(trust.VersionFlagMixin, BaseCommand):
    help = ("Execute canonical references against hidden tests and reconcile "
            "the results. Dry run unless --execute is given. Never writes "
            "expected_output.")

    def add_arguments(self, parser):
        parser.add_argument("--question", type=int, action="append",
                            dest="questions", metavar="ID",
                            help="Question id; repeatable. Omit for --all.")
        parser.add_argument("--all", action="store_true",
                            help="Every question that has a canonical reference.")
        parser.add_argument("--execute", action="store_true",
                            help="Persist provenance rows. Requires --operator.")
        parser.add_argument("--operator", metavar="USERNAME",
                            help="Active staff user accountable for the run.")
        parser.add_argument("--json", action="store_true",
                            help="Machine-readable report on stdout.")
        parser.add_argument(
            "--alias", default="default",
            help="Database connection. `oracle` on production. Controls Django "
                 "database access only — Judge0 is reached over HTTP.")
        trust.add_version_argument(parser)
        trust.add_submission_budget_argument(parser)
        parser.add_argument(
            "--resume", metavar="RUN_ID", default=None,
            help="Canonical branch with --runner judge0: resume an unfinished "
                 "Judge0 ledger run (QP-G94). Completed results are replayed, "
                 "pending tokens re-polled; nothing is paid twice.")
        parser.add_argument(
            "--runner", choices=("local", "judge0"), default="judge0",
            help="Canonical branch only: `local` executes on this machine "
                 "against the labelled stand-in runtime (test databases "
                 "only, D3); `judge0` uses the configured provider. The "
                 "reference language must be CERTIFIED on that runtime (T6).")

    def handle(self, *args, **options):
        record = options["execute"]
        alias = options["alias"]
        operator = self._resolve_operator(options.get("operator"), record, alias)
        if options.get("version_id") is not None:
            return self._handle_canonical(options, record, alias, operator)
        questions = self._resolve_questions(options, alias)

        if record:
            identity = ops.describe_target(alias)
            if identity["is_production"]:
                ops.gate_writing_role(alias, allowed=ops.ALLOWED_ORACLE_ROLES)
                ops.gate_write_privilege(
                    alias, required=ops.ORACLE_EXECUTE_PROBE,
                    forbidden=ops.ORACLE_FORBIDDEN)
            else:
                ops.gate_write_privilege(alias,
                                         required=ops.ORACLE_EXECUTE_PROBE)
            ops.render_identity(self, identity, operator)
            self.stdout.write("")

        try:
            # QP-G94 (GR-145): the ONE effective limits policy, never empty;
            # a misconfigured value refuses before any request.
            limits = judge0_resource_limits()
        except ValueError as exc:
            raise CommandError(f"refusing before any request: {exc}") \
                from exc
        if record and not limits:
            # An unbounded execution has no defined semantics: a case that
            # "passed" may simply have been given more time than a learner
            # gets. Recording it as evidence would overstate what was proven.
            raise CommandError(
                "refusing to record provenance: no Judge0 CPU/memory limits "
                "are configured, so executions are unbounded and not "
                "reproducible under a known resource policy. Set "
                "JUDGE0_CPU_TIME_LIMIT and JUDGE0_MEMORY_LIMIT first.")

        runner = self._build_runner()
        # WHICH interpreter produced this evidence (M2 P2.7h-12).
        #
        # `language` on the row says "python" and nothing more, so evidence
        # recorded under Judge0's Python 3.8.1 was indistinguishable from
        # evidence recorded under 3.11.2 — in a pipeline whose entire premise
        # is reproducibility. The id is a fact this process controls; the
        # version string is what Judge0 itself reports, looked up once per
        # run and omitted rather than guessed if the lookup fails.
        #
        # Additive keys on an existing JSONField: no migration, no digest
        # change (the artifact digest does not read `executor`), and no
        # existing row is touched — a database trigger makes every column but
        # `is_authoritative` immutable after insert.
        # Language-independent half. The interpreter identity is added per
        # question below, because it depends on which reference is canonical
        # for THAT question and nothing here can know it in advance.
        executor_base = {
            "limits": limits,
            "operator": operator.username if operator else None,
        }

        reports = []
        for question in questions:
            report = oracle_pipeline.run_question(
                question, runner, record=record,
                executor=self._executor_for(question, executor_base),
                using=alias)
            reports.append(report)
            if not options["json"]:
                self._render(report)

        if options["json"]:
            self.stdout.write(json.dumps([r.as_dict() for r in reports], indent=2))
        else:
            self._render_summary(reports, record)

    # ── The canonical branch (QP-G91, S8) ───────────────────────────────

    def _handle_canonical(self, options, record, alias, operator):
        """
        `oracle_execute --version V`: the canonical Oracle on exactly V.
        Every refusal happens BEFORE any execution or row: the version must
        be canonical and current, the reference approved, active, unmodified
        and the one the certification measured, and the reference language
        CERTIFIED on the runtime used (T6). A dry run executes nothing.
        """
        from groups import authoring_evidence as evidence
        from groups import certification

        if options.get("questions") or options["all"]:
            raise CommandError("--version selects the question; do not "
                               "combine it with --question or --all")
        if options.get("resume") and options["runner"] != "judge0":
            raise CommandError("--resume applies to --runner judge0 only")
        version, spec, _question = trust.resolve_canonical(
            options["version_id"], None, alias)
        problems = evidence.canonical_version_problems(version, using=alias)
        language = (version.manifest or {}).get("reference_language")             or "python"
        if record:
            identity = ops.describe_target(alias)
            if identity["is_production"]:
                ops.gate_writing_role(alias, allowed=ops.ALLOWED_ORACLE_ROLES)
                ops.gate_write_privilege(
                    alias, required=ops.ORACLE_EXECUTE_PROBE,
                    forbidden=ops.ORACLE_FORBIDDEN)
            else:
                ops.gate_write_privilege(alias,
                                         required=ops.ORACLE_EXECUTE_PROBE)
            # QP-G94 D-F2 (P2): the COMPLETE canonical grant list, reads
            # included, before the first billed submission.
            ops.gate_write_privilege(
                alias, required=ops.CANONICAL_COMMAND_PROBES["oracle_execute"])
            # No env-limit check here: the Judge0 certification runner sends
            # its own explicit limits, and pairing requires the identity to
            # record exactly those (Agent B, S12).
        _l, _ref, ref_problems = certification.canonical_reference_problems(
            version, alias)
        if ref_problems or problems:
            raise CommandError("refusing to run the canonical Oracle: "
                               + "; ".join(problems + ref_problems))
        # Budget (Agent B): every case runs ORACLE_REQUIRED_RUNS times.
        runner, runtime = trust.canonical_runner(
            options["runner"], language, alias,
            max_submissions=len(spec.cases)
            * certification.ORACLE_REQUIRED_RUNS,
            authorized=options.get("max_submissions"))
        _lang, _reference, _state, more = \
            certification.canonical_oracle_problems(version, spec, runtime,
                                                    runner, alias)
        problems += more
        write = self.stdout.write
        write(self.style.MIGRATE_HEADING(
            f"CANONICAL ORACLE — version {version.number} (id {version.pk}) "
            f"of question {version.question_id}"))
        write(f"  reference language  {language}")
        write(f"  runtime             {runtime.pk} {runtime.provider} "
              f"{runtime.runtime_name}")
        if certification.is_standin(runtime):
            from groups import trust_derivation as td
            write(self.style.WARNING(f"  {td.STANDIN_LABEL}"))
        if problems:
            raise CommandError("refusing to run the canonical Oracle: "
                               + "; ".join(problems))
        if not record:
            write(self.style.WARNING(
                f"  DRY RUN — {len(spec.cases)} case(s) would run "
                f"{certification.ORACLE_REQUIRED_RUNS}x each; nothing "
                f"executed or recorded. Re-run with --execute."))
            return
        store = self._judge0_ledger(options, runner, runtime, version, spec,
                                    operator, alias)
        report = []
        close = None
        if store is not None:
            def _close(recorded):
                store.complete({"artifact": "OracleExecution",
                                "rows": len(recorded),
                                **runner.counts()})
            close = _close
        try:
            rows = certification.oracle_execute_canonical(
                version, runner=runner, runtime_identity=runtime,
                operator=operator, using=alias, report=report,
                before_commit=close)
        except certification.CertificationRefused as exc:
            raise CommandError(f"refusing to run the canonical Oracle: "
                               f"{exc}") from exc
        except judge0_certification.Judge0RunInterrupted as exc:
            run_id = store.run.run_id if store is not None else None
            from groups import judge0_ledger as jl

            advice = (jl.next_step(store) if store is not None else
                      f"Ledger run {run_id} keeps every submission made; "
                      f"resume with --resume {run_id}, or close it with "
                      f"`judge0_ledger abandon --run {run_id}`.")
            raise CommandError(
                f"INCOMPLETE — no Oracle row recorded: {exc.reason} "
                f"[{runner.counts()}]. {advice}") from exc
        finally:
            if store is not None:
                store.release()
        if store is not None:
            store.note_completed()
            write(f"  ledger run          {store.run.run_id} COMPLETED "
                  f"[{runner.counts()}]")
        for case in report:
            line = (f"  case {case['case_id']}: {case['outcome']}"
                    + (f" {case['reconciliation']}"
                       if case["reconciliation"] else "")
                    + (f" — {case['detail']}" if case["detail"] else ""))
            write(self.style.SUCCESS(line) if case["reconciliation"] ==
                  certification.RECON_AGREEMENT else self.style.ERROR(line))
        agreed = sum(1 for c in report
                     if c["reconciliation"] == certification.RECON_AGREEMENT)
        write(f"  {len(rows)} execution(s) recorded; {agreed}/{len(report)} "
              f"case(s) agree with the spec")

    def _judge0_ledger(self, options, runner, runtime, version, spec,
                       operator, alias):
        """
        QP-G94: for the Judge0 runner only — re-observe the live runtime
        and compare it with the certified identity (GR-147), then open or
        resume the durable execution ledger (GR-148). Both happen before
        any submission; a refusal sends nothing and writes nothing but
        (for a ledger already opened) the ledger itself.
        """
        from groups import judge0_certification as j0

        if not isinstance(runner, j0.Judge0CertificationRunner):
            if options.get("resume"):
                raise CommandError("--resume applies to --runner judge0 only")
            return None
        _language, reference, _problems = \
            certification_module().canonical_reference_problems(version,
                                                                alias)
        try:
            observed = j0.reobserve(runner, runtime)
            self.stdout.write(
                f"  runtime re-observed {observed.digest()[:16]} == certified "
                f"runtime {runtime.pk} (GR-147)")
            return j0.attach_ledger(
                runner, purpose="ORACLE", version=version, observed=observed,
                runtime_identity=runtime,
                planned=len(spec.cases)
                * certification_module().ORACLE_REQUIRED_RUNS,
                plan={"version": version.pk, "reference": reference.pk,
                      "reference_source_hash": reference.source_hash,
                      "runs": certification_module().ORACLE_REQUIRED_RUNS,
                      "cases": [case.id for case in spec.cases]},
                operator=operator, using=alias, resume=options.get("resume"))
        except j0.Judge0RunRefused as exc:
            raise CommandError(f"refusing to run the canonical Oracle "
                               f"(nothing sent): {exc}") from exc

    # ── Inputs ────────────────────────────────────────────────────────────

    def _resolve_operator(self, username, record, alias=None):
        if not record:
            return None
        if not username:
            raise CommandError("--execute requires --operator")
        user = get_user_model().objects.filter(username=username).first()
        if user is None:
            raise CommandError(f"no such user: {username}")
        if not (user.is_staff and user.is_active):
            raise CommandError(f"{username} is not an active staff user")
        from groups import operator_identity

        operator_identity.verify(user, alias)   # GR-106, QP-G90
        return user

    def _resolve_questions(self, options, alias):
        ids, want_all = options.get("questions"), options["all"]
        if ids and want_all:
            raise CommandError("--question and --all are mutually exclusive")
        if not ids and not want_all:
            raise CommandError("give --question ID (repeatable) or --all")

        if want_all:
            return list(Question.objects.using(alias).filter(
                reference_solutions__is_active=True).distinct().order_by("pk"))

        questions = list(
            Question.objects.using(alias).filter(pk__in=ids).order_by("pk"))
        missing = set(ids) - {q.pk for q in questions}
        if missing:
            raise CommandError(f"no such question(s): {sorted(missing)}")
        return questions

    #: Judge0 runtime names already looked up this run, keyed by language id.
    _runtime_cache = None

    def _executor_for(self, question, base):
        """
        Provenance for ONE question, stamped with the language actually run.

        Previously `judge0_language_id` was `judge0_id("python")` for every
        row, so a Java or C++ reference would have executed correctly — the
        runner dispatches on `reference.language` — and then recorded evidence
        claiming a Python interpreter produced it. Nothing downstream could
        have detected the lie, because the artifact digest does not read
        `executor`.

        The reference is resolved here as well as inside `run_question`. That
        is a second read of the same rows, deliberately accepted: the
        alternative was threading a callable through the pipeline signature to
        save one query, and provenance that is obviously correct is worth more
        than that. When no single canonical reference exists the language keys
        are omitted entirely — `run_question` reports the blocker and records
        nothing, so an absent key can never be mistaken for a claim.
        """
        from groups.oracle import canonical_reference

        executor = dict(base)
        reference = canonical_reference(question)
        if reference is None:
            return executor

        language_id = languages.judge0_id(reference.language)
        executor["reference_language"] = reference.language
        executor["judge0_language_id"] = language_id
        runtime = self._runtime_description(language_id)
        if runtime:
            executor["runtime"] = runtime
        return executor

    def _runtime_description(self, language_id):
        """
        What Judge0 calls the language with `language_id`, or None.

        Asked rather than assumed: a hardcoded "Python 3.11.2" beside a
        configurable id would be a claim that drifts the moment the id
        changes. A failed lookup records nothing instead of a guess — an
        unknown runtime is a fact, an invented one is not.

        Memoised per id: a batch of questions sharing a reference language
        must not re-ask Judge0 once per question, which matters more now that
        the id varies — and matters most when Judge0 is rate-limiting.
        """
        import requests

        from common import execution_config

        if self._runtime_cache is None:
            self._runtime_cache = {}
        if language_id in self._runtime_cache:
            return self._runtime_cache[language_id]

        # The ONE configuration source (D-core Phase 0). This used to read
        # the environment itself with no host default, so the Oracle and the
        # grader could disagree about which Judge0 product a language id
        # named.
        config = execution_config.judge0_config()
        if not (config.configured and language_id):
            return None

        name = None
        try:
            response = requests.get(
                f"{config.base_url}/languages/{language_id}",
                headers=config.headers(),
                timeout=10)
            response.raise_for_status()
            name = response.json().get("name")
        except Exception:  # noqa: BLE001 — provenance must not block evidence
            name = None

        # A failed lookup is cached too. Judge0 is the service most likely to
        # be rate-limiting when this runs, and re-asking once per question
        # after it has already refused makes that worse, not better.
        self._runtime_cache[language_id] = name
        return name

    def _build_runner(self):
        # Resolved per call rather than bound once, so the established
        # `monkeypatch(coding_views._run_on_judge0)` seam keeps working.
        from groups import coding_views

        def runner(source, language, stdin=""):
            return coding_views._run_on_judge0(source, language, stdin)

        return runner

    # ── Output ────────────────────────────────────────────────────────────

    def _render(self, report):
        head = f"Question {report.question_id}"
        if report.reference_id:
            head += (f"  reference {report.reference_id} "
                     f"[{report.language}] {report.reference_source_hash[:12]}"
                     f"  contract {report.execution_contract_version}")
        self.stdout.write(self.style.MIGRATE_HEADING(head))

        for blocker in report.reference_blockers:
            self.stdout.write(f"  reference: {blocker}")
        for blocker in report.question_blockers:
            self.stdout.write(f"  question:  {blocker}")

        if not report.eligible:
            self.stdout.write(self.style.ERROR("  NOT ELIGIBLE — nothing executed"))
            self.stdout.write("")
            return

        for case in report.cases:
            if case.outcome != oracle_pipeline.CASE_OK:
                self.stdout.write(self.style.ERROR(
                    f"  case {case.case_index + 1}: {case.outcome} — {case.detail}"))
            elif case.reconciliation == oracle_pipeline.RECON_CONFLICT:
                self.stdout.write(self.style.WARNING(
                    f"  case {case.case_index + 1}: CONFLICT "
                    f"(stored {case.existing_output_digest[:12]} != "
                    f"oracle {case.output_digest[:12]})"))
            elif case.reconciliation == oracle_pipeline.RECON_ABSENT:
                self.stdout.write(
                    f"  case {case.case_index + 1}: ABSENT — oracle produced "
                    f"{case.output_digest[:12]}, nothing stored")
            else:
                self.stdout.write(self.style.SUCCESS(
                    f"  case {case.case_index + 1}: AGREEMENT"))

        self.stdout.write(
            f"  {report.agreements} agree, {report.conflicts} conflict, "
            f"{report.absent} absent, {report.failed_cases} unsettled")
        self.stdout.write("")

    def _render_summary(self, reports, record):
        ready = sum(1 for r in reports if r.ready_for_quality_gate)
        conflicts = sum(r.conflicts for r in reports)
        absent = sum(r.absent for r in reports)

        self.stdout.write(self.style.MIGRATE_HEADING("Summary"))
        self.stdout.write(f"  questions examined:        {len(reports)}")
        self.stdout.write(f"  ready for quality gate:    {ready}")
        self.stdout.write(f"  conflicting cases:         {conflicts}")
        self.stdout.write(f"  cases with no stored answer: {absent}")

        if not record:
            self.stdout.write(self.style.WARNING(
                "  DRY RUN — no provenance recorded"))

        if conflicts:
            self.stdout.write(self.style.WARNING(
                "\n  A CONFLICT means the reference and the stored answer "
                "disagree. This command does not decide which is right, and "
                "deliberately provides no flag to overwrite either one."))

        self.stdout.write(
            "\n  'Ready for quality gate' is NOT readiness for ORACLE_VERIFIED. "
            "\n  Still required: the P2.7h-1 hidden-test quality gate, and a "
            "human\n  question-approval step that does not yet exist in this "
            "repository.")
