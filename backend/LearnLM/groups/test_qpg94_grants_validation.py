"""
QP-G94 Agent D (GR-152): the post-grant validation queries of
docs/PRODUCTION_ROLES_AND_GRANTS.md section 6.1 and 6.2, executed as
written against a role built from each production grant list, must report
exactly what the exhaustive per-table check (`held_writes`) finds — so the
owner's validation on Neon is the same check the tests ran.
"""

import pathlib
import re

import pytest
from django.db import connection

from groups.management.commands import _preimage_ops as ops
from groups.test_qpg94_grants_support import held_writes, service_login

pytestmark = pytest.mark.django_db

DOC = (pathlib.Path(__file__).resolve().parents[3] / "docs"
       / "PRODUCTION_ROLES_AND_GRANTS.md")
PATTERN = "r.rolname LIKE 'learnlm\\_%'"


def section_sql(heading, until):
    text = DOC.read_text(encoding="utf-8")
    part = text[text.index(heading):text.index(until)]
    block = re.search(r"```sql\n(.*?)```", part, re.S).group(1)
    return [s.strip() for s in block.split(";") if s.strip()]


def production_roles():
    return sorted({role for role, _g, _w in
                   ops.CANONICAL_COMMAND_GRANTS.values()})


@pytest.mark.parametrize("role", production_roles())
def test_the_documented_validation_queries_match_the_exhaustive_check(role):
    table_level, column_level = section_sql("**6.1", "**6.2")
    (identity,) = section_sql("**6.2", "**6.3")
    for query in (table_level, column_level, identity):
        assert PATTERN in query
    with service_login(ops.production_role_grants(role), "val") as (
            _alias, service, person):
        with connection.cursor() as cursor:
            cursor.execute(table_level.replace(PATTERN, "r.rolname = %s"),
                           [service])
            reported = {(table, privilege)
                        for _r, table, privilege in cursor.fetchall()}
            cursor.execute(column_level.replace(PATTERN, "r.rolname = %s"),
                           [service])
            reported |= {(f"{table}.{column}", privilege)
                         for _r, table, column, privilege in cursor.fetchall()}
            assert reported == held_writes(service), role
            cursor.execute(identity.replace(
                "(r.rolname LIKE 'learnlm\\_%' OR r.rolname LIKE 'op\\_%')",
                "r.rolname IN (%s, %s)"), [service, person])
            assert cursor.fetchall() == [], role
