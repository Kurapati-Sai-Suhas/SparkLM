"""
Run the P2.7h-1 hidden-test quality gate against one question (M2 P2.7h-2).

READ-ONLY unless `--record`. It executes mutants on Judge0 and can write a
JSON report to a file for a human to read; without `--record` it touches no
row in the database, and a test asserts that rather than trusting this
sentence.

    python manage.py quality_gate --question 3309 --alias oracle \\
        --spec quality/q3309.json --operator alice --record --confirm

── `--record`: the only evidence approval accepts (QP-G87, GR-102) ─────────

With `--record`, the run is written as ONE `QualityRun` row, in the same
process that measured it, through the oracle role. That row binds the verdict
to the exact statement, starters, contract, suite and reference that were
measured, and it is the ONLY form of quality evidence `question_review`,
`question_approve` and `question_promote` accept. A report file is no longer
evidence of anything: it is whatever its author typed, and before QP-G87 a
hand-typed one was approved.

── The gap this fills ──────────────────────────────────────────────────────

`hidden_test_quality.evaluate_suite` has existed since P2.7h-1, but nothing
ran it: the gate was a library with no runner, so the approval path could not
be walked even with perfect oracle evidence. This command is that runner and,
with `--record`, the writer of the only quality evidence approval accepts.

── Why a spec file, and why a human writes it ──────────────────────────────

The gate cannot be fully derived from the question. Two of its inputs are
judgements:

  * the INPUT CONTRACT — "negative values" is a real coverage gap for a problem
    over integers and nonsense for one over string lengths, so every generic
    category is gated on a property of THIS problem's inputs;
  * the TIER-1 MUTANTS — realistic algorithmic misconceptions, written by a
    human for this problem. Generating them automatically would measure whether
    the suite catches the mistakes a machine thought of, which is not the
    question being asked.

So the spec is an operator artifact, supplied by file (never inline: mutant
sources are wrong answers to a graded problem, and arguments end up in shell
history). The command reads it, runs the gate, and reports.

── What the report is, and is not ──────────────────────────────────────────

A PASS here is `QUALITY_GATE_PASS` and nothing else. It is not oracle evidence,
not a review, not approval, and not ORACLE_VERIFIED — those are separate
states with separate commands, and a recorded run is one input to the first
of them.
"""

import json
import pathlib

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from groups import authoring_evidence as evidence
from groups import execution_contract
from groups import hidden_test_quality as quality
from groups import oracle as oracle_module
from groups.management.commands import _preimage_ops as ops
from groups.management.commands import _question_trust as trust
from groups.models import Question
from groups.services import GradingService


def trust_harness(version, language, alias):
    from groups import question_versions

    return question_versions.version_artifact(version, "harness", language,
                                              alias)

#: Shape of the human-readable report file. Nothing in the approval path reads
#: it any more (QP-G87, GR-102); approval consumes a recorded `QualityRun`.
REPORT_KEYS = ("tier1_kill_rate", "tier2_kill_rate", "blockers",
               "mutant_identifiers")


class Command(trust.VersionFlagMixin, BaseCommand):
    help = ("Run the hidden-test quality gate for one question and write the "
            "JSON report the approval path consumes. Read-only.")

    def add_arguments(self, parser):
        parser.add_argument("--question", type=int, metavar="ID")
        parser.add_argument("--operator", required=True, metavar="USERNAME")
        trust.add_version_argument(parser)
        trust.add_submission_budget_argument(parser)
        parser.add_argument(
            "--resume", metavar="RUN_ID", default=None,
            help="Canonical branch with --runner judge0: resume an unfinished "
                 "Judge0 ledger run (QP-G94); completed results are "
                 "replayed, pending tokens re-polled, nothing paid twice.")
        parser.add_argument(
            "--runner", choices=("local", "judge0"), default="judge0",
            help="Canonical branch only: `local` = the labelled stand-in "
                 "runtime (test databases only, D3); `judge0` = the "
                 "configured provider. The reference language must be "
                 "CERTIFIED on that runtime (T6).")
        parser.add_argument(
            "--spec", required=True, metavar="PATH",
            help="JSON holding this question's input contract and mutants. "
                 "A file: mutant sources are wrong answers to a graded "
                 "problem and must not enter shell history.")
        parser.add_argument(
            "--report-out", metavar="PATH",
            help="Where to write the QualityOutcome JSON. Omit to print the "
                 "verdict without saving a report.")
        parser.add_argument(
            "--alias", default="default",
            help="Database connection. Without --record it is only read; "
                 "with --record the QualityRun row is written through it, "
                 "with no fallback (`oracle` on production).")
        parser.add_argument(
            "--structural-only", action="store_true",
            help="Skip mutant execution and report only the checks that need "
                 "no runner: contract, structure, duplicates, categories, "
                 "floor. Never produces a PASS.")
        parser.add_argument(
            "--record", action="store_true",
            help="Record this run as ONE QualityRun row bound to what was "
                 "measured — the only quality evidence approval accepts. "
                 "Writes nothing else.")
        parser.add_argument(
            "--confirm", action="store_true",
            help="Required with --record on production.")

    def handle(self, *args, **options):
        alias = options["alias"]
        recording = options["record"]
        operator = trust.resolve_operator(options["operator"], alias)
        identity = ops.describe_target(alias)

        if recording:
            if options["structural_only"]:
                raise CommandError(
                    "refusing to --record a structural-only run: it executes "
                    "no mutant, so it measures nothing an approval could "
                    "rest on")
            # Every gate BEFORE any mutant runs: a refusal must not cost
            # Judge0 executions, and must leave nothing half-done.
            if identity["is_production"]:
                ops.gate_writing_role(alias, allowed=ops.ALLOWED_ORACLE_ROLES)
                ops.gate_write_privilege(alias, required=ops.QUALITY_RUN_PROBE,
                                         forbidden=ops.QUALITY_RUN_FORBIDDEN)
            else:
                ops.gate_write_privilege(alias, required=ops.QUALITY_RUN_PROBE)
            ops.require_confirmation(options["confirm"],
                                     "record a quality-gate run", identity)

        if options.get("version_id") is not None:
            # QP-G94 D-F2 (P2): a canonical gate run bills submissions even
            # as a preview; check the COMPLETE proved grant list (reads
            # included) before the first provider call.
            ops.gate_write_privilege(
                alias, required=ops.CANONICAL_COMMAND_PROBES["quality_gate"])
            return self._handle_canonical(options, alias, operator, identity,
                                          recording)
        trust.require_question(options)
        question = Question.objects.using(alias).filter(
            pk=options["question"]).first()
        if question is None:
            raise CommandError(f"no such question: {options['question']}")

        reference = oracle_module.canonical_reference(question)
        if recording and reference is None:
            raise CommandError(
                f"question {question.pk} has no canonical reference; a "
                f"recorded run is bound to the reference revision an approval "
                f"will rest on, so there is nothing to bind it to")

        spec_bytes = self._spec_bytes(options["spec"])
        contract, mutants, substitutions = self._read_spec(
            options["spec"], question.pk, spec_bytes)

        self.stdout.write(self.style.MIGRATE_HEADING(
            "QUALITY GATE" + ("  (STRUCTURAL ONLY)"
                              if options["structural_only"] else "")))
        ops.render_identity(self, identity, operator)
        self.stdout.write("")

        report = quality.evaluate_suite(
            question.hidden_test_cases or [],
            [] if options["structural_only"] else mutants,
            self._runner(options["structural_only"]),
            contract,
            plan=GradingService.quality_execution_plan(question),
            substitutions=substitutions)

        self._render(question, report, options["structural_only"])

        if options["structural_only"]:
            self.stdout.write(self.style.WARNING(
                "STRUCTURAL ONLY — no mutant was executed, so this run cannot "
                "produce a PASS and no report was written."))
            return

        if options["report_out"]:
            self._write_report(options["report_out"], report, question)

        if recording:
            self._record(alias, question, reference, report, spec_bytes,
                         operator, mutants)

    # ── the one write ─────────────────────────────────────────────────

    def _record(self, alias, question, reference, report, spec_bytes,
                operator, mutants):
        """
        ONE row, bound to the state that was just measured.

        The binding is computed from the question as it was READ for the
        measurement, not re-read afterwards: a suite edited while the mutants
        ran must not be credited with a verdict measured on its predecessor.
        If the row moved in between, approval recomputes the binding from
        live state and refuses — which is the point of binding it.
        """
        # GR-115: the run names the recorded version it measured. Read-only:
        # versions are written by the version writer, never by this role.
        version = evidence.live_version(question, using=alias)
        run = evidence.build_quality_run(
            question, reference, report, spec_bytes=spec_bytes,
            question_version=version,
            # FK by ID: the operator is resolved on `default`, the row is
            # written through `alias`.
            recorded_by_id=operator.pk, recorded_at=timezone.now(),
            # Each result names its mutant's SOURCE digest, so runs on the
            # same state can be compared mutant by mutant (QP-G88, F-01).
            mutant_sources={mutant.identifier: (mutant.language,
                                                mutant.source)
                            for mutant in mutants})
        with transaction.atomic(using=alias):
            # GR-132 (QP-G91): the suite can change while the mutants run.
            # Re-read the question and its reference at RECORD time and
            # refuse when the binding no longer equals what was measured, so
            # a run is never recorded against a suite it did not measure.
            # No lock is held across execution; the window left is the few
            # statements between this re-read and COMMIT, and a run that
            # still slips through is refused downstream (approval recomputes
            # the binding from live state).
            fresh = Question.objects.using(alias).get(pk=question.pk)
            fresh_reference = oracle_module.canonical_reference(fresh)
            if fresh_reference is None or \
                    fresh_reference.pk != reference.pk or \
                    fresh_reference.source_hash != reference.source_hash or \
                    evidence.binding_digest(fresh, fresh_reference) != \
                    run.binding_digest:
                raise CommandError(
                    "refusing to record: the question, its suite or its "
                    "reference changed while the gate ran (GR-132); the "
                    "measurement no longer describes it. Nothing was "
                    "recorded. Re-run the gate.")
            run.full_clean()
            run.save(using=alias)
        self.stdout.write(self.style.SUCCESS(
            f"  quality run {run.pk} recorded ({run.verdict})"))
        self.stdout.write(f"  binding digest      {run.binding_digest}")
        if version is None:
            self.stdout.write(self.style.WARNING(
                "  question version    NONE: the live content is not a "
                "recorded version, so this run cannot support an approval "
                "(GR-115). Snapshot the question and re-run the gate."))
        else:
            self.stdout.write(f"  question version    {version.number} "
                              f"(id {version.pk})")
        self.stdout.write(
            f"  Supply --quality-run {run.pk} to question_review, "
            f"question_review_record and question_approve.")

    # ── the canonical branch (QP-G91, S8) ─────────────────────────────

    def _handle_canonical(self, options, alias, operator, identity,
                          recording):
        """
        `quality_gate --version V`: the same gate on canonical version V.
        Every refusal happens before any mutant runs: V canonical and
        current, the reference in force, the reference language CERTIFIED on
        the runtime (T6), every mutant in the reference language. With
        --record ONE QualityRun bound (binding v3) to V's spec, ordered
        suite, reference-language binding and generator digest, grader
        digest, reference revision, runtime and policy; the complete
        campaign is stored mutant by mutant (GR-120 attribution).
        """
        from groups import certification

        version, spec, question = trust.resolve_canonical(
            options["version_id"], options.get("question"), alias)
        problems = evidence.canonical_version_problems(version, using=alias)
        reference = trust.resolve_canonical_reference(version, alias)
        language = reference.language
        spec_bytes = self._spec_bytes(options["spec"])
        contract, mutants, substitutions = self._read_spec(
            options["spec"], question.pk, spec_bytes)
        structural = options["structural_only"]
        if structural:
            runner, runtime = self._runner(True), None
        else:
            # Budget: every mutant on every case, plus at most one
            # timeout-confirmation run per mutant (GR-120).
            runner, runtime = trust.canonical_runner(
                options["runner"], language, alias,
                max_submissions=len(mutants) * (len(spec.cases) + 1),
                authorized=options.get("max_submissions"))
            _l, _r, _s, more = certification.canonical_oracle_problems(
                version, spec, runtime, runner, alias)
            problems += more
        harness = trust_harness(version, language, alias)
        if harness is None:
            problems.append(f"version {version.pk} records no {language} "
                            f"harness")
        if problems:
            raise CommandError("refusing to run the canonical gate:\n  • "
                               + "\n  • ".join(problems))

        self.stdout.write(self.style.MIGRATE_HEADING(
            f"CANONICAL QUALITY GATE — version {version.number} (id "
            f"{version.pk})" + ("  (STRUCTURAL ONLY)" if structural else "")))
        ops.render_identity(self, identity, operator)
        if runtime is not None and certification.is_standin(runtime):
            from groups import trust_derivation as td
            self.stdout.write(self.style.WARNING(f"  {td.STANDIN_LABEL}"))
        if options.get("resume") and (structural or
                                      options["runner"] != "judge0"):
            raise CommandError("--resume applies to a --runner judge0 "
                               "campaign only")
        store = None
        if not structural:
            store = self._judge0_ledger(options, runner, runtime, version,
                                        spec, reference, spec_bytes,
                                        len(mutants), operator, alias)
        try:
            return self._campaign(options, alias, operator, recording,
                                  structural, version, spec, question,
                                  reference, language, spec_bytes, contract,
                                  mutants, substitutions, runner, runtime,
                                  harness, store)
        finally:
            if store is not None:
                store.release()

    def _judge0_ledger(self, options, runner, runtime, version, spec,
                       reference, spec_bytes, mutant_count, operator, alias):
        """QP-G94: Judge0 runner only — re-observe the live runtime against
        the certified identity (GR-147) and open or resume the durable
        execution ledger (GR-148), before any submission."""
        from groups import judge0_certification as j0
        import hashlib

        if not isinstance(runner, j0.Judge0CertificationRunner):
            return None
        try:
            observed = j0.reobserve(runner, runtime)
            self.stdout.write(
                f"  runtime re-observed {observed.digest()[:16]} == certified "
                f"runtime {runtime.pk} (GR-147)")
            return j0.attach_ledger(
                runner, purpose="QUALITY_GATE", version=version,
                observed=observed, runtime_identity=runtime,
                planned=min(mutant_count * (len(spec.cases) + 1),
                            runner.budget.limit),
                plan={"version": version.pk, "reference": reference.pk,
                      "reference_source_hash": reference.source_hash,
                      "spec_sha256": hashlib.sha256(spec_bytes).hexdigest(),
                      "record": bool(options["record"])},
                operator=operator, using=alias, resume=options.get("resume"))
        except j0.Judge0RunRefused as exc:
            raise CommandError(f"refusing to run the canonical gate "
                               f"(nothing sent): {exc}") from exc

    def _campaign(self, options, alias, operator, recording, structural,
                  version, spec, question, reference, language, spec_bytes,
                  contract, mutants, substitutions, runner, runtime, harness,
                  store):
        from groups import certification

        try:
            report = certification.evaluate_canonical_suite(
                spec, harness, language, [] if structural else mutants,
                runner, contract, substitutions=substitutions)
        except certification.CanonicalGateRefused as exc:
            raise CommandError(f"refusing to run the canonical gate: "
                               f"{exc}") from exc
        self._render(question, report, structural)
        if store is not None and getattr(runner, "incomplete", False):
            from groups import judge0_ledger as jl

            fatal = getattr(runner, "fatal", None)
            if getattr(fatal, "outcome", "") == "LEDGER_FAILURE":
                # GR-157: the DATABASE refused (a missing grant, a closed
                # run, a disk full) — the provider did nothing wrong.
                cause = (f"the execution ledger refused the campaign: "
                         f"{fatal.reason}")
            else:
                cause = ("the provider failed during the campaign. A "
                         "provider failure is never evidence about the "
                         "question")
            raise CommandError(
                f"INCOMPLETE — nothing recorded: {cause}. "
                f"[{runner.counts()}] {jl.next_step(store)}")
        if structural:
            return
        if not recording:
            if store is not None:
                with transaction.atomic(using=alias):
                    store.complete({"artifact": None, "preview": True,
                                    **runner.counts()})
                store.note_completed()
            return
        if getattr(runner, "incomplete", False):
            # Review E-02: a provider failure (HTTP 429, timeout, status
            # 13/14 …) interrupted the campaign. Recording it would store a
            # FAIL whose EXECUTION_ERROR mutants then contradict every later
            # clean run on the same binding (`campaign_problems`), turning a
            # provider fault into lasting negative evidence. Nothing is
            # recorded; re-run the gate when the provider is healthy.
            raise CommandError(
                "refusing to record: the provider failed during the campaign "
                "(the run is INCOMPLETE). A provider failure is never "
                "evidence about the question. Nothing was recorded. Re-run "
                "the gate.")
        run = evidence.build_canonical_quality_run(
            version, spec, reference, runtime, report, spec_bytes=spec_bytes,
            recorded_by_id=operator.pk, recorded_at=timezone.now(),
            mutant_sources={m.identifier: (m.language, m.source)
                            for m in mutants}, using=alias)
        with transaction.atomic(using=alias):
            # GR-132 for a canonical version: the version itself is
            # immutable, but the reference in force, its certification and
            # the generator/grader may move while mutants run. Re-derived at
            # record time; a mismatch records nothing.
            _lang, fresh, late = certification.canonical_reference_problems(
                version, alias)
            late = list(late) + evidence.canonical_version_problems(
                version, using=alias)
            if fresh is None or fresh.pk != reference.pk or \
                    fresh.source_hash != reference.source_hash:
                late.append("the reference in force changed while the gate "
                            "ran")
            elif evidence.canonical_binding_digest(
                    version, spec, fresh, runtime, using=alias) != \
                    run.binding_digest:
                late.append("the binding (generator, grader or harness) "
                            "changed while the gate ran")
            if late:
                raise CommandError(
                    "refusing to record (GR-132): the measurement no longer "
                    "describes the version:\n  • " + "\n  • ".join(late)
                    + "\nNothing was recorded.")
            run.full_clean()
            run.save(using=alias)
            if store is not None:
                store.complete({"artifact": "QualityRun",
                                "quality_run": run.pk, **runner.counts()})
        if store is not None:
            store.note_completed()
            self.stdout.write(f"  ledger run          {store.run.run_id} "
                              f"COMPLETED [{runner.counts()}]")
        self.stdout.write(self.style.SUCCESS(
            f"  quality run {run.pk} recorded ({run.verdict}) on version "
            f"{version.number} (id {version.pk}), runtime {runtime.pk}"))
        self.stdout.write(f"  binding digest      {run.binding_digest}")
        self.stdout.write(
            f"  Supply --version {version.pk} --quality-run {run.pk} to "
            f"question_review, question_review_record and question_approve.")

    # ── inputs ────────────────────────────────────────────────────────

    def _spec_bytes(self, path):
        location = pathlib.Path(path)
        if not location.is_file():
            raise CommandError(f"no such spec: {path}")
        return location.read_bytes()

    def _read_spec(self, path, question_id, raw):
        """Parse the bytes ALREADY read, so the digest names what ran."""
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CommandError(f"{path} is not valid JSON: {exc}")
        if not isinstance(parsed, dict):
            raise CommandError(f"{path} must hold an object")
        if parsed.get("question") != question_id:
            raise CommandError(
                f"{path} names question {parsed.get('question')!r} but "
                f"--question is {question_id}; refusing to measure one "
                f"question's suite against another's mutants")

        try:
            contract = quality.InputContract(**parsed.get("input_contract", {}))
        except TypeError as exc:
            raise CommandError(f"{path}: bad input_contract ({exc})")

        raw_mutants = parsed.get("mutants")
        if not isinstance(raw_mutants, list) or not raw_mutants:
            raise CommandError(
                f"{path} has no mutants. A gate with nothing to kill measures "
                f"nothing; write at least one Tier-1 misconception for this "
                f"problem.")
        try:
            mutants = [quality.Mutant(**entry) for entry in raw_mutants]
        except (TypeError, ValueError) as exc:
            raise CommandError(f"{path}: bad mutant ({exc})")

        try:
            substitutions = tuple(
                quality.CategorySubstitution(**entry)
                for entry in parsed.get("substitutions", []))
        except (TypeError, ValueError) as exc:
            raise CommandError(f"{path}: bad substitution ({exc})")

        return contract, mutants, substitutions

    def _runner(self, structural_only):
        if structural_only:
            def refuse(source, language, stdin=""):
                raise AssertionError(
                    "structural-only run attempted to execute a mutant")
            return refuse

        from groups import coding_views

        def runner(source, language, stdin=""):
            return coding_views._run_on_judge0(source, language, stdin)

        return runner

    def _provenance(self, question, report):
        """What this verdict was measured against, recomputed from live state."""
        from groups import pre_image, provenance as prov

        reference = oracle_module.canonical_reference(question)
        suite = question.hidden_test_cases or []
        return {
            "question_id": question.pk,
            "question_state_digest": pre_image.live_digest(question),
            "execution_contract_version":
                execution_contract.contract_version(question),
            "reference_id": reference.pk if reference else None,
            "reference_source_hash": reference.source_hash if reference else None,
            "reference_language": reference.language if reference else None,
            "case_count": len(suite),
            "case_identities": [prov.case_identity(case.get("stdin", ""))
                                for case in suite],
            "categories": sorted({str(case.get("category", "")).strip()
                                  for case in suite if case.get("category")}),
            "verdict": report.verdict,
            "results": [{"identifier": r.identifier, "tier": r.tier,
                         "outcome": r.outcome,
                         "killed_by_case": r.killed_by_case}
                        for r in sorted(report.results,
                                        key=lambda r: (r.tier, r.identifier))],
        }

    # ── output ────────────────────────────────────────────────────────

    def _render(self, question, report, structural_only):
        write = self.stdout.write
        write(f"  question            {question.pk} — {question.title[:44].strip()}")
        write(f"  hidden tests        {report.total_cases}")
        write(f"  malformed           {report.malformed_count}")
        write(f"  duplicates          {report.duplicate_count}")
        write(f"  missing categories  "
              f"{', '.join(report.missing_required_categories) or 'none'}")

        reference = oracle_module.canonical_reference(question)
        write(f"  canonical reference {('#' + str(reference.pk)) if reference else 'NONE'}")

        if not structural_only:
            write(f"  tier 1 kill rate    {report.tier1_kill_rate}")
            write(f"  tier 2 kill rate    "
                  f"{report.tier2_effective_kill_rate}"
                  f"   (effective: equivalents excluded)")
            for result in report.results:
                write(f"    [{result.tier}] {result.identifier:<28} "
                      f"{result.outcome}"
                      + (f"  case {result.killed_by_case}"
                         if result.killed_by_case else "")
                      + (f"  {result.detail}" if result.detail else ""))

        write("")
        for problem in report.contract_problems:
            write(f"    contract: {problem}")
        for blocker in report.blockers:
            write(self.style.ERROR(f"    BLOCKER: {blocker}"))

        write("")
        verdict = report.verdict
        style = self.style.SUCCESS if verdict == quality.PASS else self.style.ERROR
        write(style(f"  QUALITY_GATE = {verdict}"))
        write("")
        write("  This verdict is QUALITY_GATE_PASS/FAIL only. It is not oracle")
        write("  evidence, not approval, and not ORACLE_VERIFIED — each is a")
        write("  separate state with its own command.")

    def _write_report(self, path, report, question=None):
        """
        The report, plus the provenance that says WHAT it was measured against.

        For a human to read. Since QP-G87 no command accepts this file as
        evidence: a file is whatever its author typed, and binding a hash
        beside an editable report proves nothing about the report. The
        evidence is the `QualityRun` row `--record` writes.
        """
        outcome = {
            "tier1_kill_rate": report.tier1_kill_rate,
            # `QualityOutcome` calls it tier2_kill_rate; the gate calls it
            # tier2_EFFECTIVE_kill_rate because documented equivalents are
            # excluded from the denominator. Same number, mapped once here
            # rather than renamed in either module.
            "tier2_kill_rate": report.tier2_effective_kill_rate,
            "blockers": list(report.blockers),
            "mutant_identifiers": sorted(r.identifier for r in report.results),
        }
        if question is not None:
            outcome["provenance"] = self._provenance(question, report)
        location = pathlib.Path(path)
        location.parent.mkdir(parents=True, exist_ok=True)
        location.write_text(json.dumps(outcome, indent=2, sort_keys=True) + "\n",
                            encoding="utf-8")
        self.stdout.write(f"  report written      {location}")
        self.stdout.write(
            "  This file is for reading only. Approval accepts a recorded "
            "run (--record), never a report file.")
