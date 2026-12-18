"""
QP-G94 (GR-144): the row lock of the canonical activation writer.

`activate_version` re-proves a version under the question row lock
`FOR UPDATE` (the first lock `question_promote` takes, same row, same
order). PostgreSQL grants ANY row lock only to a role holding UPDATE on at
least one column of the table, and one column grant is also a real write of
that column (proved by `groups/test_qpg94_grants_locking.py`, Agent D). So
the activation role holds NO UPDATE on `groups_question`; it takes the lock
through this owner-defined SECURITY DEFINER function instead:

  * `groups_lock_question_for_activation(qid bigint)`: `SELECT ... FOR
    UPDATE` of exactly that question row, held until the CALLER's
    transaction ends; raises when the row does not exist. It returns
    nothing and writes nothing.
  * `search_path` pinned (pg_catalog, public), the table schema-qualified:
    the definer's privileges cannot be redirected to another relation.
  * EXECUTE revoked from PUBLIC. Production grants it to the activation
    role only (`_preimage_ops.ACTIVATION_LOCK_GRANT`).

Additive and reversible: no table, column or row changes; reversing drops
the function (no evidence depends on it).
"""

from django.db import migrations

LOCK_FUNCTION = """
CREATE OR REPLACE FUNCTION groups_lock_question_for_activation(qid bigint)
RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, public AS $$
BEGIN
    PERFORM 1 FROM public.groups_question WHERE id = qid FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such question: %', qid USING ERRCODE = '23503';
    END IF;
END;
$$;
REVOKE ALL ON FUNCTION groups_lock_question_for_activation(bigint)
    FROM PUBLIC;
"""

DROP_LOCK_FUNCTION = """
DROP FUNCTION IF EXISTS groups_lock_question_for_activation(bigint);
"""


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0066_qpg91_canonical_chain"),
    ]

    operations = [
        migrations.RunSQL(LOCK_FUNCTION, DROP_LOCK_FUNCTION),
    ]
