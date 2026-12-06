"""
RETIRED (QP-G88). Refuses every invocation and writes nothing.

It used to overwrite the hidden tests and the per-language wrappers of any
existing question titled like "Remove Element" — whatever its status, trust
or Oracle evidence — with a full `save()`: no pre-image, no role gate, no
audit record and no review. On an ORACLE_VERIFIED question that silently
replaced the grading truth its approval and evidence describe (GR-98, GR-108).

The reviewed routes for that change are `remediate_hidden_tests` (answers),
`remediate_inputs` / `rotate_suite` (inputs) and `expand_hidden_tests`
(additions), each inside a frozen remediation batch. The code that was here is
in Git history.
"""

from django.core.management.base import BaseCommand, CommandError

NOTICE = (
    "seed_problems is retired (QP-G88): it overwrote an existing question's "
    "hidden tests and wrappers with no pre-image, review or audit record. "
    "Nothing was read or written. Use the reviewed remediation commands "
    "(remediate_hidden_tests, remediate_inputs, rotate_suite, "
    "expand_hidden_tests) inside a frozen batch instead.")


class Command(BaseCommand):
    help = "RETIRED (QP-G88). Refuses every invocation; writes nothing."

    def handle(self, *args, **kwargs):
        raise CommandError(NOTICE)
