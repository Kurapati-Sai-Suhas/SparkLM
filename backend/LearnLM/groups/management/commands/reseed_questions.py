"""
Django management command: reseed_questions.py

Location this file should live at:
    <your_app>/management/commands/reseed_questions.py

Usage:
    python manage.py reseed_questions                              # full run
    python manage.py reseed_questions --dry-run                    # preview only, no writes
    python manage.py reseed_questions --limit 10                   # only process first 10 matches
    python manage.py reseed_questions --delay 1.5                  # seconds between AI calls
    python manage.py reseed_questions --topic "Arrays"              # only reseed questions under a topic
    python manage.py reseed_questions --retry-failed failures.json  # only reprocess a prior failure list

Changes in this version (based on the actual production run logs):
    1. FIXED a real validation bug: empty-string `expected_output` (e.g. "" for
       "Longest Common Prefix" with no common prefix) was being rejected as invalid.
       An empty string can be a legitimate correct answer — only a *missing* key
       (not present, or None) is now treated as invalid.
    2. Fixed the recurring `psycopg.OperationalError: consuming input failed` crash.
       The DB connection was sitting idle for the several seconds each AI call takes,
       and got dropped by an intermediary (OS socket layer / pgbouncer / Postgres
       idle timeout) before the write. We now proactively close the connection before
       every AI call (forcing Django to open a fresh one for the save) and retry the
       save once on a connection error before giving up on that question.
    3. On any validation failure, the raw AI response is now logged (truncated to
       2000 chars) so truncated/malformed JSON (e.g. the "N-Queens" case, which was
       missing starter_code and hidden_test_cases entirely) can actually be diagnosed
       instead of just seeing "missing keys".
    4. Failed questions are now written to a JSON failure file as they happen, and
       --retry-failed <file> lets you reprocess just that list instead of rescanning
       thousands of rows again.
    5. Question titles are stripped of leading/trailing whitespace before being sent
       to the AI (source data had leading spaces like " Longest Common Prefix").

Review pass (code-review request — real gaps found and fixed):
    6. FIXED: validation only ran AFTER _generate_with_retry returned, so a
       schema-invalid-but-non-empty response (e.g. missing hidden_test_cases)
       was treated as "success" by the retry loop and never got a second
       attempt — the retry budget only ever covered outright API failures,
       not the malformed-JSON case it's needed for most. Validation now runs
       inside the retry loop, so a bad response actually gets re-rolled.
    7. FIXED a real crash risk: stdin/expected_output were only checked for
       None, not for being strings. An LLM returning an unquoted number
       (e.g. "stdin": 5 instead of "5") passed validation, then crashed a
       real user's submission later with AttributeError('int' object has no
       attribute 'replace') in the grading path (services.py). Both fields
       are now required to be strings.
    8. FIXED a staleness gap in --retry-failed: it reprocessed every ID in
       the failure file unconditionally, even ones already fixed by other
       means (e.g. hand-edited in admin) since the file was written —
       silently re-burning quota and risking clobbering a manual fix. It now
       re-applies the placeholder-content filter and reports how many were
       already resolved and skipped.
    9. Added "c" to the starter-code languages the LLM is asked for
       (ai_services.generate_full_question) — the frontend's LanguageSelector
       offers Python/Java/C++/C/JavaScript, but C was never requested by any
       generation path. Coverage of java/cpp/javascript/c stays best-effort
       here (only python is a hard requirement — see note below); backfill_
       boilerplate's job is to guarantee full coverage after the fact, and
       it still does that ~5x cheaper per question than a full regeneration.
       This run also logs which of the 4 bonus languages actually came back,
       so thin coverage is visible without a separate audit pass.

Deliberately NOT changed: starter_code validation still only requires
"python". Requiring all 5 languages here would make every reseed call ~5x
more expensive in tokens (see backfill_boilerplate's docstring) purely to
guarantee something a cheaper, dedicated second pass already guarantees —
that would fight the two-phase design, not fix a bug in it.

QP-G86 — this command never creates grading truth (2026-12-01):
    An LLM-generated expected output never becomes grading truth. This
    command's only source of cases is an LLM, so it no longer arms a suite.
    A question with no hidden tests is REFUSED as a whole — statement,
    starter and suite — before any database write, so it keeps its
    placeholder and stays a candidate for the P2.7 workflow, which requires
    a live placeholder marker. A question whose stored suite holds any
    `llm_unverified` case is refused too: writing a real statement over it
    would make that suite servable. Over a suite that came through an
    approved path, the statement and starter are still written, and the
    `hidden_test_cases` column is no longer part of the write at all.
    Expected outputs come from an approved reference executed through the
    Oracle (oracle_execute → question_approve → question_promote) or from a
    reviewed, ledgered repair (remediate_hidden_tests, expand_hidden_tests,
    rotate_suite). Cases this command stored BEFORE QP-G86 are untouched:
    finding and deciding about them is a separate, authorized task.

Known pre-existing limitation, NOT fixed here (out of scope for this file):
    C and C++ have no generic execution harness (services.py) — a question
    without an admin-authored hidden_wrapper_code entry can show a C/C++
    starter template that will never actually compile+run, because raw
    Solution-only code has no main(). This was already true for C++; adding
    "c" to the generation prompt makes the same limitation now visible for
    C too, but does not create it. Fixing it means either hand-authoring
    wrappers per question or building a generic C/C++ harness — a services.py
    change, not a reseed_questions.py one.
"""

import json
import logging
import re
import time
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction, connection, OperationalError

from groups import hidden_tests
from groups.models import Question
from groups.ai_services import generate_full_question, DailyQuotaExhausted
from groups.utils import normalize_output

logger = logging.getLogger("reseed_questions")

PLACEHOLDER_MARKER = Question.PLACEHOLDER_MARKER

# The coverage FLOOR, raised 2 -> 12 (M2 P2.7b). Twelve is the minimum a
# proposal must clear, NOT evidence of coverage: twelve near-identical cases
# are worse than two honest ones, because the count looks satisfied. Whether a
# suite is actually adequate is decided by the mutation gate in P2.7d, not
# here. This constant only stops a question being armed with a suite that is
# obviously too thin to be worth verifying.
MIN_TEST_CASES = hidden_tests.MIN_HIDDEN_TESTS
MAX_RETRIES = 3
MAX_RAW_LOG_CHARS = 2000

#: Every case this generator proposes is tagged with its provenance. The
#: value is deliberately blunt: an LLM produced the expected output and
#: NOTHING has executed a trusted reference against it. Since QP-G86 a case
#: carrying it is never stored by this command; the tag is the evidence the
#: refusal reads. Suites this command stored before QP-G86 still carry it,
#: so a downstream consumer can tell them apart without guessing.
#:
#: `source` is already an optional field in the P2.5 hidden-test contract, so
#: recording this needs no schema change and no migration.
SOURCE_LLM_UNVERIFIED = "llm_unverified"


def tag_unverified(cases):
    """
    Stamp proposed cases with their provenance, without altering their values.

    Deliberately does NOT touch `stdin` or `expected_output`. reseed proposes;
    it does not decide what is correct.
    """
    tagged = []
    for case in cases:
        if isinstance(case, dict):
            case = {**case, "source": SOURCE_LLM_UNVERIFIED}
        tagged.append(case)
    return tagged


# ── QP-G86: refusing to create grading truth ─────────────────────────────

#: Refusal codes, shown to the operator and recorded in the failure file.
LLM_EXPECTED_OUTPUT = "LLM_EXPECTED_OUTPUT"
LLM_SUITE_ACTIVATION = "LLM_SUITE_ACTIVATION"
PROVENANCE_MISSING = "PROVENANCE_MISSING"
PROVENANCE_UNKNOWN = "PROVENANCE_UNKNOWN"
NO_CASES = "NO_CASES"

#: Provenances under which THIS command may store an expected output.
#: Empty by design. Reviewed and Oracle-derived outputs are written by other
#: commands and never pass through this one, so a case here claiming either
#: is unverifiable — and refused. Fail closed: there is no default to allow.
PERSISTABLE_SOURCES = frozenset()

#: Where grading truth comes from instead. Named in every refusal.
SAFE_WORKFLOW = (
    "arm the question through the P2.7 workflow (reseed_orchestrate: "
    "statement, signature, contract) and the Oracle (oracle_execute -> "
    "question_approve -> question_promote)")


class GradingTruthRefused(Exception):
    """
    This command may not write the question: doing so would create, or make
    servable, grading truth it cannot vouch for. Raised before any write.
    """

    def __init__(self, code, reason):
        super().__init__(f"{code}: {reason}")
        self.code = code
        self.reason = reason


def _source(case):
    return case.get("source") if isinstance(case, dict) else None


def provenance_refusal(cases):
    """
    (code, reason) refusing to store `cases` as an executable suite, or None.

    Reads only each case's `source` tag — never its stdin or expected output —
    so no reason can carry hidden-test data. Fails closed: an LLM tag, a
    missing or blank tag, and any other tag are all refused.
    """
    if not isinstance(cases, list) or not cases:
        return NO_CASES, "there are no cases to store"
    for index, case in enumerate(cases):
        source = _source(case)
        if source == SOURCE_LLM_UNVERIFIED:
            return (LLM_EXPECTED_OUTPUT,
                    f"case {index} has an LLM-generated expected output "
                    f"(source: {SOURCE_LLM_UNVERIFIED})")
        if not isinstance(source, str) or not source.strip():
            return (PROVENANCE_MISSING,
                    f"case {index} records no provenance")
        if source not in PERSISTABLE_SOURCES:
            return (PROVENANCE_UNKNOWN,
                    f"case {index} claims a provenance this command cannot "
                    f"verify")
    return None


def grading_truth_refusal(existing_cases, proposed_cases):
    """
    (code, reason) refusing this question, or None to proceed.

    `existing_cases` is the stored suite; `proposed_cases` is what would be
    stored if there is none. A stored suite is never written. But writing a
    real statement over a placeholder makes the question servable, so a
    stored suite holding any LLM-generated case is refused as well.
    """
    if isinstance(existing_cases, list) and existing_cases:
        if any(_source(case) == SOURCE_LLM_UNVERIFIED
               for case in existing_cases):
            return (LLM_SUITE_ACTIVATION,
                    "the stored suite holds LLM-generated expected outputs, "
                    "and a real statement would make them servable")
        return None
    return provenance_refusal(proposed_cases)

DEFAULT_FAILURE_FILE = "reseed_failures.json"

# Every language the frontend actually offers
# (studysphere-ai-11/src/components/LanguageSelector.tsx). Only "python" is
# a hard validation requirement (see the module docstring for why) — the
# rest are tracked here purely so a successful save can report real
# coverage instead of that being invisible until a separate audit.
BONUS_LANGUAGES = ("java", "cpp", "javascript", "c")


class Command(BaseCommand):
    help = ("Rewrites the statement and starter code of placeholder questions whose hidden tests came "
            "through an approved path. Never creates hidden tests: a question that would need LLM-generated "
            "expected outputs is refused before any write (QP-G86).")

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true",
                             help="Generate and validate content but do not write anything to the database.")
        parser.add_argument("--limit", type=int, default=None,
                             help="Only process the first N matching questions.")
        parser.add_argument("--delay", type=float, default=1.5,
                             help="Seconds to sleep between AI calls. Default 1.5s.")
        parser.add_argument("--topic", type=str, default=None,
                             help="Only reseed questions belonging to a topic whose name contains this string.")
        parser.add_argument("--failure-file", type=str, default=DEFAULT_FAILURE_FILE,
                             help=f"Where to write failed question IDs/titles/reasons. Default: {DEFAULT_FAILURE_FILE}")
        parser.add_argument("--retry-failed", type=str, default=None,
                             help="Path to a previously written failure file. Only reprocesses those question IDs.")

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        limit = options["limit"]
        delay = options["delay"]
        topic_filter = options["topic"]
        failure_file = Path(options["failure_file"])
        retry_failed_path = options["retry_failed"]

        questions = self._build_queryset(topic_filter, retry_failed_path)
        questions = questions.order_by("id")
        total = questions.count()

        if total == 0:
            self.stdout.write(self.style.SUCCESS("No matching questions found. Nothing to do."))
            return

        if limit:
            total = min(total, limit)
            questions = questions[:limit]

        mode_label = "DRY RUN — no writes will occur" if dry_run else "LIVE RUN"
        self.stdout.write(self.style.WARNING(f"Found {total} question(s) to process. Mode: {mode_label}"))
        self.stdout.write(self.style.WARNING("Press Ctrl+C to stop gracefully.\n"))

        processed = 0
        success = 0
        failed = 0
        refused = 0
        interrupted = False
        failures = []  # collected as we go, written out at the end (and on interrupt)

        try:
            question_ids = list(questions.values_list('id', flat=True))
            for q_id in question_ids:
                q = Question.objects.get(id=q_id)
                title = q.title.strip()
                self.stdout.write(f"[{processed + 1}/{total}] Generating for: {title!r} ...")

                try:
                    ai_data, last_error = self._generate_with_retry(title, delay)
                except DailyQuotaExhausted as e:
                    # Every remaining question would hit the same wall —
                    # stop cleanly. Untouched questions still carry the
                    # placeholder marker, so the next run resumes here.
                    self.stdout.write(self.style.ERROR(
                        f"\n🛑 Daily LLM token quota exhausted — stopping. "
                        f"Remaining questions resume automatically on the next run.\n({e})"
                    ))
                    break
                processed += 1

                if ai_data is None:
                    # _generate_with_retry already validates every attempt,
                    # so a None here means either every attempt raised (no
                    # validation error recorded) or every attempt was
                    # schema-invalid (last_error holds the specific reason).
                    msg = last_error or "AI generation failed after retries"
                    self.stdout.write(self.style.ERROR(f"  ❌ {msg}: {title}"))
                    logger.error("id=%s title=%r reason=%s", q.id, title, msg)
                    failures.append({"id": q.id, "title": title, "reason": msg})
                    failed += 1
                    continue

                examples_block = self._build_examples_block(ai_data["hidden_test_cases"])
                new_content = f"{ai_data['content'].strip()}\n\n{examples_block}"

                if dry_run:
                    # The same decision `_save_question` enforces, reported
                    # without writing. A refused question shows no preview:
                    # its cases would have become hidden tests.
                    refusal = self._refusal(q, ai_data)
                    if refusal:
                        self._report_refusal(q, title, *refusal, failures, dry_run=True)
                        refused += 1
                        continue
                    self.stdout.write(self.style.SUCCESS(f"  ✅ [DRY RUN] Would update: {title}"))
                    self.stdout.write(f"     Preview:\n{self._indent(examples_block)}")
                    self.stdout.write(f"     Bonus language coverage: {self._bonus_language_summary(ai_data)}")
                    success += 1
                    continue

                try:
                    saved = self._save_question(q, ai_data, new_content)
                except GradingTruthRefused as refusal:
                    self._report_refusal(q, title, refusal.code, refusal.reason, failures, dry_run=False)
                    refused += 1
                    continue
                if not saved:
                    self.stdout.write(self.style.ERROR(f"  ❌ DB write failed for: {title}"))
                    failures.append({"id": q.id, "title": title, "reason": "db_write_failed"})
                    failed += 1
                    continue

                self.stdout.write(self.style.SUCCESS(f"  ✅ Updated: {title}"))
                self.stdout.write(f"     Bonus language coverage: {self._bonus_language_summary(ai_data)}")
                success += 1

        except KeyboardInterrupt:
            interrupted = True
            self.stdout.write(self.style.ERROR("\n🛑 Interrupted by user."))

        if failures:
            self._write_failure_file(failure_file, failures)

        self._print_summary(processed, success, failed, total, interrupted, dry_run, failure_file, len(failures),
                            refused)

    # ------------------------------------------------------------------
    # QP-G86. `_refusal` is the one decision; `_save_question` enforces it
    # before its first write, and the dry-run reports it.
    # ------------------------------------------------------------------
    def _refusal(self, q, ai_data):
        return grading_truth_refusal(q.hidden_test_cases,
                                     tag_unverified(ai_data["hidden_test_cases"]))

    def _report_refusal(self, q, title, code, reason, failures, *, dry_run):
        """Codes, a reason and the safe route. Never a case's stdin or output."""
        verb = "[DRY RUN] Would REFUSE" if dry_run else "REFUSED"
        self.stdout.write(self.style.ERROR(f"  ⛔ {verb} ({code}): {title} — nothing was written."))
        self.stdout.write(f"     {reason}. An LLM-generated expected output is never grading truth; {SAFE_WORKFLOW}.")
        logger.warning("refused id=%s code=%s dry_run=%s", q.id, code, dry_run)
        failures.append({"id": q.id, "title": title, "reason": f"refused: {code}"})

    # ------------------------------------------------------------------
    def _build_queryset(self, topic_filter, retry_failed_path):
        if retry_failed_path:
            path = Path(retry_failed_path)
            if not path.exists():
                raise SystemExit(f"Failure file not found: {path}")
            data = json.loads(path.read_text())
            ids = [entry["id"] for entry in data]
            # Re-apply the placeholder filter: a question logged as a
            # failure may have since been fixed by other means (e.g. a
            # hand-edit in admin). Reprocessing it unconditionally would
            # burn quota for nothing and could clobber that fix.
            qs = Question.objects.filter(id__in=ids, content__icontains=PLACEHOLDER_MARKER)
            resolvable = qs.count()
            skipped = len(ids) - resolvable
            self.stdout.write(self.style.WARNING(f"Retry mode: reprocessing {resolvable} question(s) from {path}"))
            if skipped:
                self.stdout.write(self.style.WARNING(
                    f"({skipped} of {len(ids)} already resolved since the failure file was written — skipped)"
                ))
            return qs

        qs = Question.objects.filter(content__icontains=PLACEHOLDER_MARKER)
        if topic_filter:
            qs = qs.filter(topic__name__icontains=topic_filter)
        return qs

    # ------------------------------------------------------------------
    # AI call with retry/backoff. Connection is closed before each call so
    # Django is forced to open a fresh one for the DB write that follows,
    # instead of reusing a connection that may have been dropped while we
    # were waiting on the AI response.
    #
    # Validation happens INSIDE this loop, not after it returns. A response
    # that is well-formed JSON but fails schema validation (e.g. missing
    # hidden_test_cases) used to count as "success" here — the retry budget
    # only ever covered outright API/parse failures, never the malformed-
    # but-present case it exists for. Returns (ai_data, None) on success or
    # (None, last_validation_error) once retries are exhausted, so the
    # caller can report the real reason instead of a generic failure.
    # ------------------------------------------------------------------
    def _generate_with_retry(self, title, delay):
        last_validation_error = None
        for attempt in range(1, MAX_RETRIES + 1):
            # Never close inside an atomic block (e.g. under test runners).
            if not connection.in_atomic_block:
                connection.close()
            try:
                ai_data = generate_full_question(title)
                time.sleep(delay)
                if ai_data:
                    validation_error = self._validate_ai_payload(ai_data)
                    if validation_error is None:
                        return ai_data, None
                    last_validation_error = validation_error
                    logger.warning(
                        "Invalid AI response for %r (attempt %d/%d): %s raw=%r",
                        title, attempt, MAX_RETRIES, validation_error,
                        str(ai_data)[:MAX_RAW_LOG_CHARS],
                    )
                else:
                    logger.warning("Empty AI response for %r (attempt %d/%d)", title, attempt, MAX_RETRIES)
            except DailyQuotaExhausted:
                raise  # handled by the main loop — retrying is pointless
            except Exception as e:
                logger.warning("AI call raised for %r (attempt %d/%d): %s", title, attempt, MAX_RETRIES, e)
                time.sleep(delay)

            if attempt < MAX_RETRIES:
                backoff = delay * (2 ** attempt)
                self.stdout.write(self.style.WARNING(f"  Retrying in {backoff:.1f}s..."))
                time.sleep(backoff)

        return None, last_validation_error

    # ------------------------------------------------------------------
    # Saves the question, retrying once if the connection was dropped while
    # we were off doing the (slow) AI call.
    # ------------------------------------------------------------------
    def _save_question(self, q, ai_data, new_content):
        # QP-G86: decided before the first write, and outside the retry
        # loop, whose broad `except` would otherwise swallow the refusal.
        refusal = self._refusal(q, ai_data)
        if refusal:
            raise GradingTruthRefused(*refusal)
        for attempt in range(2):
            try:
                starter = ai_data["starter_code"]
                if not isinstance(starter, dict):
                    # A plain string is the legacy python-only shape. It used
                    # to become the WHOLE boilerplate dict, silently deleting
                    # java/cpp/js/c — and since the editor derives its language
                    # picker from these keys, a five-language question became a
                    # python-only one with no error (M2 P2.7b).
                    starter = {"python": starter}

                # MERGE, never replace. Same semantic as backfill_boilerplate,
                # which has always done this correctly:
                #     q.boilerplate_code = {**(q.boilerplate_code or {}), **stubs}
                merged_boilerplate = {**(q.boilerplate_code or {}), **starter}

                # Hidden tests are GRADING TRUTH, and this command never writes
                # them (QP-G86). Reaching here means the refusal above found a
                # stored suite from an approved path; it is left exactly as
                # it is, and its column is not even part of the write.
                # Regenerating it is the Oracle pipeline's job, behind the
                # approval gate.
                self.stdout.write(self.style.WARNING(
                    "     hidden tests already present — left untouched "
                    "(regeneration requires the oracle pipeline)"
                ))

                with transaction.atomic():
                    q.content = new_content
                    q.boilerplate_code = merged_boilerplate
                    # execution_contract_version is deliberately ABSENT from
                    # update_fields: reseed must never migrate a question
                    # between grading contracts.
                    q.save(update_fields=["content", "boilerplate_code"])
                return True
            except OperationalError:
                logger.warning("DB connection error saving id=%s, attempt %d/2 — reconnecting", q.id, attempt + 1)
                connection.close()
                if attempt == 1:
                    logger.exception("DB save failed permanently for id=%s title=%r", q.id, q.title)
            except Exception:
                logger.exception("DB save failed for id=%s title=%r", q.id, q.title)
                return False
        return False

    # ------------------------------------------------------------------
    # Schema + content-quality validation.
    #
    # IMPORTANT: an empty string is a *valid* expected_output for some problems
    # (e.g. "Longest Common Prefix" returning "" when there's no common prefix).
    # We only reject a test case when the key is truly absent or None — not when
    # it holds a legitimate falsy value.
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Per-language starter validation (M2 P2.7b).
    #
    # The generator was producing templates that CANNOT run under the
    # execution model they are for: `class Solution { ... };` for C++ and a
    # bare `int methodName(...)` for C. Both languages are self-contained —
    # `_build_executable` runs them raw with no wrapper — so a template with
    # no main() has no entry point and cannot link. Every C/C++ starter it
    # has ever produced is unusable.
    #
    # Python is also checked for parameter annotations, because the v2
    # contract types arguments from the signature; without them it falls back
    # to a heuristic where a single-token line is a scalar, which is wrong for
    # a valid one-element array. The annotation belongs in the template, not
    # in a guess at grading time.
    # ------------------------------------------------------------------
    SELF_CONTAINED = ("c", "cpp", "c++")
    REFLECTION = ("python", "java", "javascript", "js")

    def _validate_starter_code(self, starter):
        if isinstance(starter, str):
            starter = {"python": starter}
        if not isinstance(starter, dict):
            return "starter_code is neither a string nor an object"

        for language, template in starter.items():
            key = str(language).lower()
            if not isinstance(template, str) or not template.strip():
                return f"starter_code[{key}] is empty"

            if key in self.SELF_CONTAINED:
                if "main" not in template:
                    return (
                        f"starter_code[{key}] has no main(); {key} is "
                        f"self-contained and runs with no wrapper, so a "
                        f"Solution-class template cannot link"
                    )
            elif key in self.REFLECTION:
                if "Solution" not in template:
                    return (
                        f"starter_code[{key}] has no Solution class; the "
                        f"{key} harness resolves the method by reflection"
                    )
                if key == "python" and not self._python_is_annotated(template):
                    return (
                        "starter_code[python] has unannotated parameters; the "
                        "v2 contract types arguments from the signature"
                    )

            # Whatever the readiness predicate can prove (M2 P2.38 / M6).
            #
            # The checks above look for a Solution class and for annotations
            # BEING PRESENT. Neither parses the template, and neither asks
            # whether the annotation names resolve — so this validator has
            # always accepted `nums: List[int]` with no import, which raises
            # NameError before the learner's first line, and a starter whose
            # newlines were lost, which does not parse at all. 84 and 21
            # questions in the bank respectively.
            #
            # Delegated rather than restated: `language_readiness` is the one
            # definition of "can this execute", and a second partial copy here
            # is how the two answers drift.
            problem = self._readiness_blocker(key, template)
            if problem:
                return f"starter_code[{key}] {problem}"
        return None

    @staticmethod
    def _readiness_blocker(language, template):
        """
        The readiness refusal for this starter, or None.

        `structural_type` is deliberately allowed through. A signature naming
        TreeNode/ListNode genuinely cannot execute today, but that is the
        M5 structural-input gap, not a generation defect — rejecting it here
        would make every tree and linked-list question ungeneratable while
        M5 is still undecided. It stays visible in
        `language_readiness_report` instead of being blocked at the source.
        """
        from groups import language_readiness

        result = language_readiness.assess_source(template, language)
        if result.ready or result.cause == language_readiness.STRUCTURAL_TYPE:
            return None
        return result.reason

    @staticmethod
    def _python_is_annotated(template):
        """
        Every parameter besides `self` carries an annotation.

        Reads the signature rather than guessing from names: a heuristic over
        identifiers ("nums must be a list") is exactly the fragile inference
        this check exists to remove.
        """
        match = re.search(r"def\s+\w+\s*\(([^)]*)\)", template)
        if not match:
            return False
        params = [p.strip() for p in match.group(1).split(",") if p.strip()]
        for param in params:
            if param in ("self", "cls") or param.startswith("*"):
                continue
            if ":" not in param:
                return False
        return True

    def _validate_ai_payload(self, ai_data):
        if not isinstance(ai_data, dict):
            return "AI response is not a JSON object"

        required_keys = ("content", "starter_code", "hidden_test_cases")
        missing = [k for k in required_keys if k not in ai_data]
        if missing:
            return f"missing keys: {missing}"

        if not isinstance(ai_data["content"], str) or len(ai_data["content"].strip()) < 20:
            return "content is empty or too short"

        starter_problem = self._validate_starter_code(ai_data["starter_code"])
        if starter_problem:
            return starter_problem

        # starter_code may be a plain string (legacy: python only) or an
        # object keyed by language. Either way python must be present.
        starter = ai_data["starter_code"]
        if isinstance(starter, dict):
            python_starter = starter.get("python", "")
            if not isinstance(python_starter, str) or not python_starter.strip():
                return "starter_code object missing a python entry"
        elif not isinstance(starter, str) or not starter.strip():
            return "starter_code is empty"

        test_cases = ai_data["hidden_test_cases"]
        if not isinstance(test_cases, list) or len(test_cases) < MIN_TEST_CASES:
            got = len(test_cases) if isinstance(test_cases, list) else "non-list"
            return f"need at least {MIN_TEST_CASES} test cases, got {got}"

        for i, tc in enumerate(test_cases):
            if not isinstance(tc, dict):
                return f"test case {i} is not an object"
            if "stdin" not in tc or "expected_output" not in tc:
                return f"test case {i} missing stdin/expected_output key"
            stdin_val = tc["stdin"]
            expected_val = tc["expected_output"]
            if stdin_val is None or expected_val is None:
                # None means the AI didn't provide a value at all.
                # An empty string "" is a legitimate value and is NOT rejected here.
                return f"test case {i} has a null stdin/expected_output"
            # The grading path (services.py) calls .replace()/.strip() on
            # these unconditionally. An LLM returning an unquoted number
            # (e.g. "stdin": 5 instead of "5") passes a None-check but
            # crashes a real submission later with AttributeError — reject
            # it here instead, where it's cheap to just retry the call.
            if not isinstance(stdin_val, str) or not isinstance(expected_val, str):
                return (
                    f"test case {i} stdin/expected_output must be strings, got "
                    f"{type(stdin_val).__name__}/{type(expected_val).__name__}"
                )

        # Duplicate inputs (M2 P2.7b). A repeated stdin inflates the count
        # toward the floor while testing nothing new — precisely how a
        # generator asked for twelve cases reaches twelve cheaply. Compared on
        # NORMALISED text so trailing-whitespace variants of one input do not
        # read as two distinct cases.
        seen = {}
        for i, tc in enumerate(test_cases):
            key = normalize_output(tc["stdin"])
            if key in seen:
                return (
                    f"test case {i} duplicates the input of test case "
                    f"{seen[key]} — {len(test_cases)} cases but fewer distinct "
                    f"inputs"
                )
            seen[key] = i

        # (The previous check here rejected only the fully-degenerate case —
        # every input identical. It is now unreachable: the pairwise check
        # above fires on ANY repeat, including that one, and catches the case
        # it missed, which is eleven distinct inputs plus one duplicate
        # padding the count to the floor.)

        return None

    # ------------------------------------------------------------------
    # Only "python" is validated as required (see module docstring), so
    # this is purely visibility: which of java/cpp/javascript/c did the
    # LLM actually include this time, without a separate audit command.
    # Real coverage gaps are closed later by backfill_boilerplate.
    # ------------------------------------------------------------------
    def _bonus_language_summary(self, ai_data):
        starter = ai_data.get("starter_code")
        if not isinstance(starter, dict):
            return "none (starter_code was not multi-language)"
        present = [lang for lang in BONUS_LANGUAGES if isinstance(starter.get(lang), str) and starter[lang].strip()]
        missing = [lang for lang in BONUS_LANGUAGES if lang not in present]
        if not missing:
            return f"all present ({', '.join(present)})"
        if not present:
            return f"none — missing {', '.join(missing)} (backfill_boilerplate will pick these up)"
        return f"{', '.join(present)} present; missing {', '.join(missing)} (backfill_boilerplate will pick these up)"

    # ------------------------------------------------------------------
    def _build_examples_block(self, test_cases, max_examples=3):
        lines = ["### Examples\n"]
        for i, tc in enumerate(test_cases[:max_examples], start=1):
            lines.append(f"**Input {i}:** `{tc['stdin']}`")
            lines.append(f"**Output {i}:** `{tc['expected_output']}`")
            if tc.get("explanation"):
                lines.append(f"**Explanation:** {tc['explanation']}")
            lines.append("")
        return "\n".join(lines).strip()

    @staticmethod
    def _indent(text, prefix="     "):
        return "\n".join(prefix + line for line in text.splitlines())

    def _write_failure_file(self, path, failures):
        path.write_text(json.dumps(failures, indent=2))
        self.stdout.write(self.style.WARNING(f"\nWrote {len(failures)} failure(s) to {path}"))
        self.stdout.write(self.style.WARNING(f"Re-run just these with: --retry-failed {path}"))

    # ------------------------------------------------------------------
    def _print_summary(self, processed, success, failed, total, interrupted, dry_run, failure_file, n_failures,
                       refused=0):
        self.stdout.write("")
        if interrupted:
            self.stdout.write(self.style.ERROR(
                f"⏸  Interrupted early. Processed {processed}/{total} ({success} succeeded, {failed} failed, "
                f"{refused} refused)."
            ))
        else:
            verb = "would be updated" if dry_run else "updated"
            self.stdout.write(self.style.SUCCESS(
                f"🎉 Finished. {success}/{processed} questions {verb}. {failed} failed. {refused} refused."
            ))
        if refused:
            self.stdout.write(self.style.WARNING(
                f"{refused} question(s) refused: an LLM-generated expected output is never grading truth; "
                f"{SAFE_WORKFLOW}."))
        if dry_run and success > 0:
            self.stdout.write(self.style.WARNING("Dry run — no database rows were changed."))
        if n_failures:
            self.stdout.write(self.style.WARNING(f"Failures logged to {failure_file} — retry with --retry-failed {failure_file}"))
