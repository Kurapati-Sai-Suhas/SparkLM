"""
The GR-97 historical content census (QP-G88; hardened QP-G96). READ-ONLY;
prepared, not run on production.

    python manage.py historical_content_census --alias census \\
        --production-read-authorized \\
        --json-out <outside-repo>/historical_census.json

Writes one JSON evidence file (format: `groups/census_schemas/
historical_content_census.v1.json`) and nothing else — no database row, no
question field, no trust. Every statement it sends is a SELECT or a SET
TRANSACTION; a test asserts it.

── Production ──────────────────────────────────────────────────────────────

Production read access for this census has NOT been authorized (QP-G88). On
a production target the command refuses unless `--production-read-authorized`
is passed — a flag an operator should pass only once the owner has
authorized this read. It also refuses there:

  * `--alias default` (QP-G96, D96-01). On Render `default` is the web
    application's own login; on an operator machine it is whatever `.env`
    says. The census runs through the explicit `census` alias (CENSUS_*,
    `common/operator_aliases.py`), never an implicit default;
  * a login whose `default_transaction_read_only` is not `on`;
  * a caller-held transaction (it needs its own REPEATABLE READ snapshot).

── Every target (QP-G96, D96-01..04) ───────────────────────────────────────

The role checks run on EVERY target, not only on a database named `neondb`
(a Neon branch, or production under another name, is not recognisable by
name). The connected role must hold no write of any kind on any relation in
`public` — table- or column-level — nor CREATE on the schema or database
(`census_gates.gate_census_role`), and must not be able to read either
Judge0 ledger table (provider tokens, GR-159/GR-183). The collection runs in
ONE `REPEATABLE READ READ ONLY` transaction and is refused unless the server
reports `transaction_read_only = on` (`census_gates.read_only_snapshot`).
The flag records intent; the role checks are what the database enforces.
"""

import json
import pathlib

from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, connections

from common import operator_aliases

from groups import census_gates
from groups import historical_census as census
from groups.management.commands import _preimage_ops as ops

#: A census connection must be unable to change anything it reads.
CENSUS_FORBIDDEN = tuple(
    (table, None, privilege)
    for table in ("groups_question", "groups_questionapproval",
                  "groups_qualityrun", "groups_questionreview",
                  "groups_oracleexecution", "groups_referencesolution",
                  "groups_remediationaction", "groups_questionpreimage")
    for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"))


class Command(BaseCommand):
    help = ("Read-only GR-97 census of how each question's content was "
            "produced. Writes a JSON evidence file; never writes the "
            "database. Refuses production without explicit authorization.")

    def add_arguments(self, parser):
        parser.add_argument("--json-out", required=True, metavar="PATH")
        parser.add_argument(
            "--alias", default="default",
            help="Database alias. On production it must be the explicit "
                 "read-only `census` alias (CENSUS_*); `default` is "
                 "refused there (D96-01).")
        parser.add_argument(
            "--production-read-authorized", action="store_true",
            help="Required on production. Pass it only once the owner has "
                 "authorized this read-only census (GR-97).")

    def handle(self, *args, **options):
        alias = options["alias"]
        # F-04 (Agent F): refuse the default alias on a production-looking
        # target BEFORE any query is sent through it. Decided from the
        # settings alone (database name `neondb`, a neon.tech host), with
        # the same rule the canary alias uses; the check after
        # describe_target below stays as the second line.
        if alias == DEFAULT_DB_ALIAS:
            entry = connections.databases.get(alias) or {}
            if operator_aliases.looks_like_production(
                    entry.get("HOST"), entry.get("NAME")):
                raise CommandError(
                    "refusing: the census does not run through the default "
                    "alias on a production target (D96-01, F-04). Configure "
                    "CENSUS_* and pass --alias census.")
        identity = ops.describe_target(alias)
        production = identity["is_production"]
        if production and not options["production_read_authorized"]:
            raise CommandError(
                "refusing: a production read for the GR-97 census is not "
                "authorized. It needs the owner's separate authorization; "
                "pass --production-read-authorized only once it is given.")
        try:
            # D96-09: a pre-0055 schema is refused by name, before any probe
            # could fail on a missing relation.
            census_gates.gate_census_schema(alias)
            # Every target (D96-01): the original eight-table check, then the
            # whole-schema and ledger checks (D96-02, D96-03).
            ops.gate_no_write_privilege(alias, forbidden=CENSUS_FORBIDDEN)
            census_gates.gate_census_role(alias)
            if production:
                if alias == DEFAULT_DB_ALIAS:
                    raise CommandError(
                        "refusing: the census does not run through the "
                        "default alias on production (D96-01). Configure "
                        "CENSUS_* and pass --alias census.")
                census_gates.require_read_only_login(alias)

            with census_gates.read_only_snapshot(
                    alias, require_own_transaction=production) as snapshot:
                doc = census.collect(alias, target=identity)
        except census_gates.GateFailure as failure:
            raise CommandError(f"refusing: {failure}") from None
        problems = census.validate_evidence(doc)
        if problems:
            raise CommandError("the census produced malformed evidence:\n  - "
                               + "\n  - ".join(problems))

        location = pathlib.Path(options["json_out"])
        location.parent.mkdir(parents=True, exist_ok=True)
        location.write_bytes(
            (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8"))

        summary = doc["summary"]
        write = self.stdout.write
        write(self.style.MIGRATE_HEADING("HISTORICAL CONTENT CENSUS (read-only)"))
        write(f"  database / role     {identity['database']} / "
              f"{identity['role']}")
        write("  snapshot            "
              + ("one REPEATABLE READ, READ ONLY transaction"
                 if snapshot["own_transaction"] else
                 "READ ONLY savepoint in the caller's transaction "
                 "(non-production only)"))
        write(f"  questions           {summary['questions']}")
        for origin, count in summary["by_suite_origin"].items():
            write(f"    {origin:<22}{count}")
        write(f"  servable            {summary['servable']}")
        write(f"  trusted             {summary['trusted']}")
        write(f"  servable + LLM-tagged cases   "
              f"{summary['servable_with_llm_unverified_cases']}")
        write(f"  trusted + LLM-tagged cases    "
              f"{summary['trusted_with_llm_unverified_cases']}")
        write(f"  servable, origin unknown      "
              f"{summary['servable_origin_unknown']}")
        write(f"  approvals without bound evidence "
              f"{summary['approvals_without_bound_evidence']}")
        write(f"  evidence written    {location}")
        write("This census certifies nothing, in any language.")
