"""
Read-only canonicalisation census of the bank (D-core Phase 4).

    python manage.py canonical_census                          # whole bank
    python manage.py canonical_census --questions 1 98 121
    python manage.py canonical_census --out C:/tmp/census.json \
        --summary-out docs/canonical_census/aggregates.json

Classifies every question as CANONICAL_ALREADY, SAFELY_CONVERTIBLE,
HUMAN_REVIEW_REQUIRED, UNSUPPORTED or QUARANTINE (see
`groups.canonical_census`), with the legacy QP1/QP-L1 verdict beside it.

READ-ONLY, three ways over, exactly as `question_readiness`:

  1. the census connection gates run first: against production the role
     must hold no write privilege, or nothing runs;
  2. a statement guard refuses any statement that is not a read;
  3. the census has no write path.

The D-core version tables are read only where they exist (`to_regclass`);
production has not been migrated past the Phase 0-3 schema, so there the
census reports `version_tables: absent` and CANONICAL_ALREADY is 0 by
construction, not by measurement.

The per-question report (`--out`) holds hidden-input ranges and refusal
reasons, so it is grading data: it is refused inside the repository. The
aggregates (`--summary-out`) are counts only.
"""

import contextlib
import json
import pathlib
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from groups import canonical_census as census
from groups import census_gates
from groups import question_readiness as readiness
from groups.management.commands.question_readiness import (
    ReadOnlyViolation, _StatementGuard)
from groups.models import Question


def consistent_snapshot():
    """
    Make every read of this run see ONE moment of the database.

    The census reads questions, references, Oracle rows and versions in
    separate queries; under READ COMMITTED a write landing between them
    yields a report no single database state ever matched (audit: snapshot
    consistency). Must be the first statement of a transaction the census
    opened itself; inside a caller's transaction the caller decides.
    """
    with connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, "
                       "READ ONLY")


def _inside_repository(path):
    """Whether `path` falls inside the repository this code lives in."""
    root = pathlib.Path(settings.BASE_DIR).resolve()
    while root.parent != root and not (root / ".git").exists():
        root = root.parent
    if not (root / ".git").exists():
        root = pathlib.Path(settings.BASE_DIR).resolve()
    try:
        pathlib.Path(path).resolve().relative_to(root)
    except ValueError:
        return False
    return True


class Command(BaseCommand):
    help = ("Read-only canonicalisation census: one class per question, "
            "per-language status, ambiguities and aggregates.")

    def add_arguments(self, parser):
        parser.add_argument("--questions", nargs="+", type=int, metavar="ID")
        parser.add_argument("--limit", type=int, default=0)
        parser.add_argument("--out", metavar="PATH",
                            help="Per-question JSON (grading data; refused "
                                 "inside the repository).")
        parser.add_argument("--summary-out", metavar="PATH",
                            help="Aggregate JSON (counts only).")
        parser.add_argument("--json", action="store_true",
                            help="Print the aggregates as JSON.")
        parser.add_argument("--no-legacy", action="store_true",
                            help="Skip the legacy QP1/QP-L1 verdict.")
        parser.add_argument("--allow-non-production", action="store_true")
        parser.add_argument("--allow-write-role", action="store_true",
                            help="Test databases only; the statement guard "
                                 "still refuses every write.")

    def handle(self, *args, **options):
        if options["out"] and _inside_repository(options["out"]):
            raise CommandError(
                "--out holds grading data (hidden-input ranges, refusal "
                "reasons) and is refused inside the repository; write it "
                "elsewhere")
        try:
            identity = census_gates.run_all(
                "default",
                allow_non_production=options["allow_non_production"],
                require_read_only=not options["allow_write_role"])
        except census_gates.GateFailure as failure:
            raise CommandError(f"CONNECTION GATE FAILED - nothing was read."
                               f"\n\n{failure}")

        guard = _StatementGuard()
        self.snapshot = "caller's transaction"
        started = time.monotonic()
        # A transaction of its own only when the caller has none: inside one,
        # a nested block would issue SAVEPOINT, which the guard (rightly)
        # refuses as not-a-read, and the outer transaction decides anyway.
        opened = not connection.in_atomic_block
        own = (transaction.atomic(using="default") if opened
               else contextlib.nullcontext())
        with connection.execute_wrapper(guard), own:
            if opened:
                consistent_snapshot()
                self.snapshot = "REPEATABLE READ, READ ONLY"
            reports, errors, context = self._assess(options)
        elapsed = time.monotonic() - started

        summary = census.aggregate(reports)
        summary.update({
            "generated_at": timezone.now().isoformat(),
            "database": {k: identity.get(k) for k in (
                "database", "role", "is_production", "read_only",
                "latest_migration")},
            "snapshot": self.snapshot,
            "version_tables": "present" if context.version_tables
            else "absent",
            "filters": {"questions": options["questions"],
                        "limit": options["limit"]},
            "errors": len(errors),
            "measurements": {"elapsed_seconds": round(elapsed, 1),
                             "queries": guard.count},
        })
        if options["summary_out"]:
            pathlib.Path(options["summary_out"]).write_text(
                json.dumps(summary, indent=1, sort_keys=True,
                           ensure_ascii=False), encoding="utf-8")
        if options["out"]:
            pathlib.Path(options["out"]).write_text(
                json.dumps({"summary": summary, "errors": errors,
                            "reports": [r.as_dict() for r in reports]},
                           indent=1, sort_keys=True, default=str,
                           ensure_ascii=False), encoding="utf-8")
        if options["json"]:
            self.stdout.write(json.dumps(summary, indent=1, sort_keys=True,
                                         ensure_ascii=False))
        else:
            self._render(summary)
        if errors:
            raise CommandError(
                f"{len(errors)} question(s) could not be assessed: "
                f"{[e['question_id'] for e in errors][:20]}")

    def _assess(self, options):
        queryset = Question.objects.select_related("topic").order_by("pk")
        question_ids = None
        if options["questions"]:
            question_ids = sorted(set(options["questions"]))
            queryset = queryset.filter(pk__in=question_ids)
        if options["limit"]:
            question_ids = list(queryset.values_list(
                "pk", flat=True)[:options["limit"]])
            queryset = queryset.filter(pk__in=question_ids)

        bank = readiness.BankContext.load(question_ids=question_ids)
        context = census.CensusContext.load(
            servable_ids=bank.servable_ids, question_ids=question_ids)
        reports, errors = [], []
        for question in queryset.iterator(chunk_size=200):
            try:
                legacy = None
                if not options["no_legacy"]:
                    verdict = readiness.assess(question, bank)
                    legacy = {
                        "category": verdict.category,
                        "stage": verdict.stage,
                        "blockers": [b.as_dict() for b in verdict.blockers],
                        "states": {lr.language: lr.state
                                   for lr in verdict.language_readiness}}
                reports.append(census.assess(question, context, legacy))
            except ReadOnlyViolation:
                raise
            except Exception as exc:                          # noqa: BLE001
                errors.append({"question_id": question.pk,
                               "error": repr(exc)[:300]})
        return reports, errors, context

    def _render(self, summary):
        write = self.stdout.write
        write(self.style.MIGRATE_HEADING(
            "CANONICALISATION CENSUS (D-core Phase 4) - READ-ONLY"))
        db = summary["database"]
        write(f"  database {db['database']}  role {db['role']}  production "
              f"{db['is_production']}  read-only role {db['read_only']}  "
              f"version tables {summary['version_tables']}")
        m = summary["measurements"]
        write(f"  questions {summary['questions']}   errors "
              f"{summary['errors']}   elapsed {m['elapsed_seconds']}s   "
              f"queries {m['queries']}")
        write("\nStatus")
        for name, n in summary["canonicalization_status"].items():
            write(f"  {name:24} {n:6}")
        write("\nPrimary repair class")
        for name, n in summary["repair_class_primary"].items():
            if n:
                write(f"  {name:34} {n:6}")
        write("\nAmbiguities (questions)")
        for name, n in summary["ambiguity_codes"].items():
            write(f"  {name:34} {n:6}")
        write("\nUnsupported (questions)")
        for name, n in summary["unsupported_codes"].items():
            write(f"  {name:34} {n:6}")
        write("\nPer-language status")
        order = census.LANGUAGE_STATUSES
        write("  " + "language".ljust(12)
              + "".join(f"{census.SYMBOLS[s] + ' ' + s:>18}" for s in order))
        for lang, counts in summary["languages"].items():
            write("  " + lang.ljust(12)
                  + "".join(f"{counts[s]:18}" for s in order))
        cases = summary["cases"]
        write(f"\nCases  total {cases.get('total', 0)}  convertible "
              f"{cases.get('convertible', 0)}  ambiguous "
              f"{cases.get('ambiguous', 0)}  refused "
              f"{cases.get('refused', 0)}")
