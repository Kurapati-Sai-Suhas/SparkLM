"""
QP-G94 Agent D (GR-130): the read-only sizing SELECTs of
docs/LEGACY_APPROVAL_CUTOVER.md section 6 run, as written, on the release
schema — through a non-superuser login holding only SELECT, inside a
READ ONLY transaction — so a renamed column or a write sneaking into the
runbook fails here instead of on the Neon branch.
"""

import pathlib
import re

import pytest
from django.db import connections, transaction

from groups.test_qpg94_grants_support import service_login

pytestmark = pytest.mark.django_db(transaction=True)

DOC = (pathlib.Path(__file__).resolve().parents[3] / "docs"
       / "LEGACY_APPROVAL_CUTOVER.md")

TABLES = ("groups_question", "groups_questionapproval",
          "groups_questionversion", "groups_qualityrun",
          "groups_questionreview", "groups_versionactivation")


def statements():
    text = DOC.read_text(encoding="utf-8")
    section = text[text.index("## 6."):text.index("## 7.")]
    block = re.search(r"```sql\n(.*?)```", section, re.S).group(1)
    body = "\n".join(line for line in block.splitlines()
                     if not line.strip().startswith("--"))
    return [s.strip() for s in body.split(";") if s.strip()]


def test_the_cutover_sizing_queries_are_read_only_and_run():
    queries = statements()
    assert len(queries) == 8, queries
    assert all(q.upper().startswith("SELECT") for q in queries)
    grants = [f"GRANT SELECT ON {table} TO {{role}}" for table in TABLES]
    with service_login(grants, "cut") as (alias, _service, _person):
        with transaction.atomic(using=alias):
            with connections[alias].cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
                for query in queries:
                    cursor.execute(query)
                    cursor.fetchall()
