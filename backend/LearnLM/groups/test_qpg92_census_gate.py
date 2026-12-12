"""
QP-G92 F-D2: the read-only census gate must see COLUMN-level write grants.

`has_table_privilege` is false for a role holding only `UPDATE (status)`,
which is how the production operator roles are scoped, so before the fix
such a role passed the "no write privilege" gate of the GR-97 census.
Roles are created inside the test transaction (CREATE ROLE is
transactional), so nothing survives the test.
"""
import uuid

import pytest
from django.db import connection

from groups.management.commands import _preimage_ops as ops
from groups.management.commands.historical_content_census import (
    CENSUS_FORBIDDEN,
)


def _role_with(*grants):
    role = f"g92census_{uuid.uuid4().hex[:8]}"
    with connection.cursor() as cursor:
        cursor.execute(f'CREATE ROLE "{role}" NOLOGIN')
        cursor.execute(f'GRANT USAGE ON SCHEMA public TO "{role}"')
        cursor.execute(
            f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "{role}"')
        for grant in grants:
            cursor.execute(grant.format(role=role))
        cursor.execute(f'SET LOCAL ROLE "{role}"')
    return role


@pytest.mark.django_db
def test_a_column_level_update_grant_fails_the_census_gate():
    assert ("groups_question", None, "UPDATE") in CENSUS_FORBIDDEN
    _role_with('GRANT UPDATE (status) ON groups_question TO "{role}"')
    with pytest.raises(ops.GateFailure, match="UPDATE on groups_question"):
        ops.gate_no_write_privilege("default", CENSUS_FORBIDDEN)


@pytest.mark.django_db
def test_a_column_level_insert_grant_fails_the_census_gate():
    _role_with('GRANT INSERT (title) ON groups_question TO "{role}"')
    with pytest.raises(ops.GateFailure, match="INSERT on groups_question"):
        ops.gate_no_write_privilege("default", CENSUS_FORBIDDEN)


@pytest.mark.django_db
def test_a_select_only_role_passes_the_census_gate():
    _role_with()
    ops.gate_no_write_privilege("default", CENSUS_FORBIDDEN)
