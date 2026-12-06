"""
RETIRED (QP-G88). Refuses every invocation and writes nothing.

It used `Question.objects.update_or_create(title="Two Sum (Optimal)", ...)`:
on a database that already held that question, it OVERWROTE its statement,
starters and hidden tests in place — whatever its status, trust or evidence —
with no pre-image, role gate, audit record or review (GR-98, GR-108).

New questions enter through the P2.7 authoring route; existing ones change
only through the reviewed remediation commands. The code that was here is in
Git history.
"""

from django.core.management.base import BaseCommand, CommandError

NOTICE = (
    "seed_leetcode is retired (QP-G88): it overwrote an existing question's "
    "statement, starters and hidden tests with no pre-image, review or audit "
    "record. Nothing was read or written. Author new questions through the "
    "P2.7 route (see `manage.py reseed_questions`, which prints it) and change "
    "existing ones only through the reviewed remediation commands.")


class Command(BaseCommand):
    help = "RETIRED (QP-G88). Refuses every invocation; writes nothing."

    def handle(self, *args, **kwargs):
        raise CommandError(NOTICE)
