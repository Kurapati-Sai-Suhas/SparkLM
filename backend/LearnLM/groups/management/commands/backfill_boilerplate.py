"""
RETIRED (QP-G88, GR-100). Refuses every invocation — `--dry-run` included —
before reading a question or calling any LLM, and writes nothing.

It asked an LLM for every missing Java, C++, JavaScript and C starter and
merged the answers, unreviewed, into every non-placeholder question — the
ones that may hold a live hidden-test suite, an approval and ORACLE_VERIFIED
trust. A starter is a SIGNATURE: under a live suite, a new one changes how
every stored case binds in that language, so grading meaning could change
without one byte of the suite changing (GR-100). Nothing checked the new
starter against the declared Python signature (QP-L1 agreement), and C and C++
were requested as whole programs with `main()`, which is not the approved
C/C++ function-binding contract (GR-90). Even the dry run spent LLM quota.

There is no reviewed starter-authoring route for JavaScript, Java, C or C++
yet (GR-101). Until there is, adding a non-Python starter stays refused, as
the owner's rule for unapproved five-language operations requires. The code
that was here is in Git history.
"""

from django.core.management.base import BaseCommand, CommandError

#: The languages the retired command requested from the LLM. Kept as the
#: record of what it did; `test_qpg86b_legacy_reseed_retired` pins it.
TARGET_LANGUAGES = ("java", "cpp", "javascript", "c")

NOTICE = (
    "backfill_boilerplate is retired (QP-G88, GR-100): it merged LLM-written "
    "Java, C++, JavaScript and C starters, unreviewed, into questions that may "
    "hold live suites and trust. Nothing was read, generated or written. No "
    "reviewed starter-authoring route exists for those languages yet "
    "(GR-101); C and C++ also await the approved function-binding contract "
    "(GR-90).")


class Command(BaseCommand):
    help = ("RETIRED (QP-G88, GR-100). Refuses every invocation, --dry-run "
            "included; calls no LLM and writes nothing.")

    def add_arguments(self, parser):
        # Every legacy flag is still ACCEPTED, so an old script reaches the
        # notice instead of an argument error.
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--limit", type=int, default=None)
        parser.add_argument("--delay", type=float, default=1.5)
        parser.add_argument("--topic", type=str, default=None)

    def handle(self, *args, **options):
        raise CommandError(NOTICE)
