"""
The GR-97 historical content census (QP-G88). READ-ONLY; prepared, not run
on production.

    python manage.py historical_content_census --production-read-authorized \\
        --json-out reports/historical_census.json

(The `default` alias is the read-only census connection; there is no
`census` alias. Corrected in QP-G92, finding F-D3.)

Writes one JSON evidence file (format: `groups/census_schemas/
historical_content_census.v1.json`) and nothing else — no database row, no
question field, no trust. Every statement it sends is a SELECT; a test
asserts it.

── Production ──────────────────────────────────────────────────────────────

Production read access for this census has NOT been authorized (QP-G88). On
a production target the command therefore refuses unless
`--production-read-authorized` is passed — a flag an operator should pass
only once the owner has authorized this read — and even then it refuses a
connection whose role holds ANY write privilege on the tables it reads. The
flag records intent; the role check is what the database enforces.
"""

import json
import pathlib

from django.core.management.base import BaseCommand, CommandError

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
        parser.add_argument("--alias", default="default")
        parser.add_argument(
            "--production-read-authorized", action="store_true",
            help="Required on production. Pass it only once the owner has "
                 "authorized this read-only census (GR-97).")

    def handle(self, *args, **options):
        alias = options["alias"]
        identity = ops.describe_target(alias)
        if identity["is_production"]:
            if not options["production_read_authorized"]:
                raise CommandError(
                    "refusing: a production read for the GR-97 census is not "
                    "authorized. It needs the owner's separate authorization; "
                    "pass --production-read-authorized only once it is given.")
            ops.gate_no_write_privilege(alias, forbidden=CENSUS_FORBIDDEN)

        doc = census.collect(alias, target=identity)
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
