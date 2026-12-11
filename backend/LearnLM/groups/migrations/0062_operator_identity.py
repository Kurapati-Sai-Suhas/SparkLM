"""
GR-106 (QP-G90): operator identity bound to the authenticated database login.

1. `groups_operatoridentity`: personal login → staff account (one active
   login per account; a login name is never re-pointed).
2. `groups_operatoridentitypolicy`: one row, owner-written, deciding whether
   identity is ENFORCED. An environment flag can only turn enforcement on.
3. SECURITY DEFINER lookups, so operator roles need no privilege on either
   table nor on the user table:
     groups_operator_identity_enforced()        -> boolean
     groups_operator_identity_session_user_id() -> the staff id mapped to
                                                   session_user, or NULL
4. Enforcement IN THE DATABASE: while enforced, a BEFORE trigger refuses any
   evidence row whose actor column is not the staff account mapped to the
   connection's authenticated login (`session_user`, and refused outright when
   `session_user` differs from `pg_stat_activity.usename`, i.e. after SET
   SESSION AUTHORIZATION). So editing the Python client cannot record an act
   under another person's account. Tables/columns:
     QuestionReview.reviewer, QuestionApproval.approved_by (insert) and
     .promoted_by (when set), EducationalReview.reviewer,
     QualityRun.recorded_by, RemediationAction.applied_by,
     RemediationBatch.created_by (insert) and .frozen_by (when set),
     ReferenceSolution.approved_by (when set).
   Limits (documented, GR-106/GR-113): a superuser or table owner can switch
   triggers off; a login identifies a person only if one person holds it.

Reverse: refused while any active mapping exists or enforcement is on;
otherwise drops the triggers, functions and tables (configuration only).
"""
from django.conf import settings
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError
import django.db.models.deletion

#: (table, actor column, event) — event INSERT, or UPDATE (fires only when the
#: actor column is newly set).
GUARDED = (
    ("groups_questionreview", "reviewer_id", "INSERT"),
    ("groups_questionapproval", "approved_by_id", "INSERT"),
    ("groups_questionapproval", "promoted_by_id", "UPDATE"),
    ("groups_educationalreview", "reviewer_id", "INSERT"),
    ("groups_qualityrun", "recorded_by_id", "INSERT"),
    ("groups_remediationaction", "applied_by_id", "INSERT"),
    ("groups_remediationbatch", "created_by_id", "INSERT"),
    ("groups_remediationbatch", "frozen_by_id", "UPDATE"),
    ("groups_referencesolution", "approved_by_id", "UPDATE"),
    ("groups_referencesolution", "approved_by_id", "INSERT"),
    # QP-G90 review D-08: attribution columns no four-eyes rule reads yet,
    # guarded so the record cannot name someone else either.
    ("groups_questionversion", "created_by_id", "INSERT"),
    ("groups_questionpreimage", "captured_by_id", "INSERT"),
)

FUNCTIONS = r"""
CREATE OR REPLACE FUNCTION groups_operator_identity_enforced() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT COALESCE(
        (SELECT enforced FROM groups_operatoridentitypolicy WHERE id = 1),
        false)
$$;

CREATE OR REPLACE FUNCTION groups_operator_identity_session_user_id()
RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT user_id FROM groups_operatoridentity
     WHERE db_role = session_user AND revoked_at IS NULL
$$;

CREATE OR REPLACE FUNCTION groups_operator_identity_check() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    actor bigint;
    authenticated name;
BEGIN
    -- Fail loudly, enforced or not, if the guarded column is not on the
    -- row (a rename or a typo would otherwise switch the guard off:
    -- QP-G90 review D-07).
    IF NOT (to_jsonb(NEW) ? TG_ARGV[0]) THEN
        RAISE EXCEPTION
            'operator identity (GR-106): trigger on % names column %, which the row does not have',
            TG_TABLE_NAME, TG_ARGV[0] USING ERRCODE = 'undefined_column';
    END IF;
    IF NOT groups_operator_identity_enforced() THEN
        RETURN NEW;
    END IF;
    actor := (to_jsonb(NEW) ->> TG_ARGV[0])::bigint;
    IF actor IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT usename INTO authenticated
      FROM pg_stat_activity WHERE pid = pg_backend_pid();
    IF authenticated IS DISTINCT FROM session_user THEN
        RAISE EXCEPTION
            'operator identity (GR-106): session % is not the login that authenticated (%)',
            session_user, authenticated USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF groups_operator_identity_session_user_id() IS DISTINCT FROM actor THEN
        RAISE EXCEPTION
            'operator identity (GR-106): login % may not record %.% as staff account %',
            session_user, TG_TABLE_NAME, TG_ARGV[0], actor
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$$;
"""


def _trigger_name(table, column, event):
    return f"{table}_{column}_{event.lower()}_identity_trg"[:63]


def triggers_sql():
    statements = []
    for table, column, event in GUARDED:
        name = _trigger_name(table, column, event)
        when = (f" WHEN (NEW.{column} IS NOT NULL AND NEW.{column} IS DISTINCT "
                f"FROM OLD.{column})" if event == "UPDATE" else "")
        statements.append(
            f"CREATE TRIGGER {name} BEFORE {event} ON {table} FOR EACH ROW"
            f"{when} EXECUTE FUNCTION groups_operator_identity_check('{column}');")
    return "\n".join(statements)


def drop_sql():
    statements = [f"DROP TRIGGER IF EXISTS {_trigger_name(t, c, e)} ON {t};"
                  for t, c, e in GUARDED]
    statements += [
        "DROP FUNCTION IF EXISTS groups_operator_identity_check();",
        "DROP FUNCTION IF EXISTS groups_operator_identity_session_user_id();",
        "DROP FUNCTION IF EXISTS groups_operator_identity_enforced();",
    ]
    return "\n".join(statements)


def noop(apps, schema_editor):
    pass


def refuse_reversal_while_configured(apps, schema_editor):
    identity = apps.get_model("groups", "OperatorIdentity")
    policy = apps.get_model("groups", "OperatorIdentityPolicy")
    alias = schema_editor.connection.alias
    active = identity.objects.using(alias).filter(revoked_at__isnull=True)
    if active.exists() or policy.objects.using(alias).filter(
            enforced=True).exists():
        raise IrreversibleError(
            "0062 (GR-106): operator identity is configured (an active "
            "mapping or enforcement is on). Reversing would silently drop "
            "every mapping and turn enforcement off. Revoke the mappings and "
            "disable enforcement deliberately first.")


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0061_dcore_reverse_guard"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OperatorIdentity",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("db_role", models.CharField(max_length=63, unique=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("note", models.TextField(blank=True, default="")),
                ("user", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="operator_identities",
                    to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("revoked_at__isnull", True)),
                        fields=("user",),
                        name="operator_identity_one_active_login_per_user"),
                    models.CheckConstraint(
                        condition=models.Q(("db_role__regex", "^\\s*$"),
                                           _negated=True),
                        name="operator_identity_role_is_named"),
                ],
            },
        ),
        migrations.CreateModel(
            name="OperatorIdentityPolicy",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("enforced", models.BooleanField(default=False)),
                ("changed_at", models.DateTimeField(auto_now=True)),
                ("note", models.TextField(blank=True, default="")),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("id", 1)),
                        name="operator_identity_policy_singleton"),
                ],
            },
        ),
        migrations.RunSQL(FUNCTIONS + "\n" + triggers_sql(), drop_sql()),
        # Listed LAST so that, on reversal, it runs FIRST.
        migrations.RunPython(noop, refuse_reversal_while_configured),
    ]
