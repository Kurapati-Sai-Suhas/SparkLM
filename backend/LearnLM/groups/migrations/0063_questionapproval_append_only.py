"""
GR-110 (QP-G90, owner-approved 2026-12-10): QuestionApproval is append-only
in the DATABASE, not only in `save()`.

Since 0042 `QuestionApproval.save()` refused edits, but `QuerySet.update()`,
`.delete()` and raw SQL went straight past it: an approval's reviewer, digest,
quality run or decision could be replaced after the fact.

The trigger refuses every DELETE, and every UPDATE except the one legitimate
transition `question_promote` performs: adding the promotion stamp
(`promoted_at` and `promoted_by_id`, both NULL → both set, once). Every other
column — including any column a later migration adds — is compared as a
whole row (`to_jsonb(NEW) - stamp` vs `to_jsonb(OLD) - stamp`), so a new
column is protected without editing this function.

Not covered (GR-113, documented residual): TRUNCATE (row triggers do not fire;
Django's test flush relies on it), and a table OWNER can disable the trigger.
No application role owns the table or holds TRUNCATE on it. The test-only
bypass is `groups.conftest.bypassing_append_only`.
"""
from django.db import migrations

FORWARD = r"""
CREATE OR REPLACE FUNCTION groups_questionapproval_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION
            'question approval % is append-only evidence and cannot be deleted (GR-110)',
            OLD.id USING ERRCODE = 'check_violation';
    END IF;
    IF (to_jsonb(NEW) - 'promoted_at' - 'promoted_by_id')
       IS DISTINCT FROM (to_jsonb(OLD) - 'promoted_at' - 'promoted_by_id') THEN
        RAISE EXCEPTION
            'question approval % is append-only evidence: only the one-time promotion stamp may be added (GR-110)',
            OLD.id USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.promoted_at IS NOT DISTINCT FROM OLD.promoted_at
       AND NEW.promoted_by_id IS NOT DISTINCT FROM OLD.promoted_by_id THEN
        RETURN NEW;  -- nothing changed
    END IF;
    IF OLD.promoted_at IS NOT NULL OR OLD.promoted_by_id IS NOT NULL
       OR NEW.promoted_at IS NULL OR NEW.promoted_by_id IS NULL THEN
        RAISE EXCEPTION
            'question approval %: the promotion stamp is set once, both fields together, and is never changed or cleared (GR-110)',
            OLD.id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER groups_questionapproval_append_only_trg
    BEFORE UPDATE OR DELETE ON groups_questionapproval
    FOR EACH ROW EXECUTE FUNCTION groups_questionapproval_guard();
"""

REVERSE = r"""
DROP TRIGGER IF EXISTS groups_questionapproval_append_only_trg
    ON groups_questionapproval;
DROP FUNCTION IF EXISTS groups_questionapproval_guard();
"""


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0062_operator_identity"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
    ]
