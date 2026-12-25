"""
QP-G96 (lead decision on finding C-01, option A): one staff account may hold
SEVERAL active personal logins, one per function.

Why. 0062 allowed at most one ACTIVE login per staff account
(`operator_identity_one_active_login_per_user`). The operator aliases
(GR-156, common/operator_aliases.py) require one login per function, so the
approver (approve, activate, promote, status) and the author (version,
oracle, certify) need several logins each. Under the old constraint all but
one of a person's logins would be refused once identity is enforced.

What changes.
1. The partial unique constraint is dropped. `db_role` stays UNIQUE for all
   time (0062 field constraint): a login name is mapped once, to one staff
   account, and a revoked name is never reused.
2. NEW, compensating: the mapping becomes append-only IN THE DATABASE. Until
   now "never re-pointed, never deleted" was a documented rule only. The
   trigger refuses every DELETE and every UPDATE except
     * the one-time revocation (`revoked_at` NULL -> set, never changed or
       cleared afterwards), and
     * extending `note` (the new note must start with the old one).
   `db_role`, `user_id`, `created_at` and any column a later migration adds
   are compared as a whole row, so a new column is protected too.

Unchanged: who may write the table (only its owner; every technical role's
deny-list names it, `OPERATOR_IDENTITY_FORBIDDEN`), the SECURITY DEFINER
lookups, and the 0062/0065/0068 actor triggers. The three-person rule
compares STAFF ACCOUNTS (groups/authoring_evidence.py), so several logins of
one account are still one person.

Not covered (GR-113, documented residual, as for every append-only table):
TRUNCATE (row triggers do not fire; Django's test flush relies on it), and a
table OWNER can disable the trigger.

Reverse: refused while any staff account holds more than one ACTIVE mapping
(re-adding the old constraint would then fail half-way, or force a choice of
which login to revoke). Otherwise drops the trigger and re-adds the
constraint.
"""
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError

OLD_CONSTRAINT = "operator_identity_one_active_login_per_user"

FORWARD = r"""
CREATE OR REPLACE FUNCTION groups_operatoridentity_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION
            'operator identity mapping % (%) is append-only and cannot be deleted; revoke it instead (QP-G96)',
            OLD.id, OLD.db_role USING ERRCODE = 'check_violation';
    END IF;
    IF (to_jsonb(NEW) - 'revoked_at' - 'note')
       IS DISTINCT FROM (to_jsonb(OLD) - 'revoked_at' - 'note') THEN
        RAISE EXCEPTION
            'operator identity mapping % (%) is never re-pointed, renamed or re-dated; revoke it and map a new login (QP-G96)',
            OLD.id, OLD.db_role USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.revoked_at IS DISTINCT FROM OLD.revoked_at
       AND (OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL) THEN
        RAISE EXCEPTION
            'operator identity mapping % (%) is revoked once and never re-activated or re-dated (QP-G96)',
            OLD.id, OLD.db_role USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.note IS DISTINCT FROM OLD.note
       AND (NEW.note IS NULL
            OR left(NEW.note, length(COALESCE(OLD.note, ''))) <> COALESCE(OLD.note, '')) THEN
        RAISE EXCEPTION
            'operator identity mapping % (%): the note may only be extended, never rewritten (QP-G96)',
            OLD.id, OLD.db_role USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER groups_operatoridentity_append_only_trg
    BEFORE UPDATE OR DELETE ON groups_operatoridentity
    FOR EACH ROW EXECUTE FUNCTION groups_operatoridentity_guard();
"""

REVERSE = r"""
DROP TRIGGER IF EXISTS groups_operatoridentity_append_only_trg
    ON groups_operatoridentity;
DROP FUNCTION IF EXISTS groups_operatoridentity_guard();
"""


def noop(apps, schema_editor):
    pass


def refuse_reversal_while_an_account_has_several_logins(apps, schema_editor):
    identity = apps.get_model("groups", "OperatorIdentity")
    alias = schema_editor.connection.alias
    crowded = (identity.objects.using(alias)
               .filter(revoked_at__isnull=True)
               .values("user_id")
               .annotate(active=models.Count("id"))
               .filter(active__gt=1))
    if crowded.exists():
        raise IrreversibleError(
            "0069 (QP-G96): a staff account holds several active operator "
            "logins. Re-adding the one-active-login constraint would fail "
            "or force a choice of which login to revoke. Revoke the extra "
            "mappings deliberately first.")


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0068_qpg94_judge0_ledger"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="operatoridentity",
            name=OLD_CONSTRAINT,
        ),
        migrations.RunSQL(FORWARD, REVERSE),
        # Listed LAST so that, on reversal, it runs FIRST.
        migrations.RunPython(
            noop, refuse_reversal_while_an_account_has_several_logins),
    ]
