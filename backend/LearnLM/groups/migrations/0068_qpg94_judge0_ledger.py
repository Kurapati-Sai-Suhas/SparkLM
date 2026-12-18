"""
QP-G94 (GR-146, GR-148): the durable Judge0 execution ledger.

Two new tables, models in `groups/judge0_ledger.py`:

  * `groups_judge0ledgerrun`   one Judge0 run (certify, Oracle, quality
    gate): the observation it was checked against, its limits, its budget;
  * `groups_judge0ledgerevent` append-only facts about each execution:
    intent before the POST, the POST outcome (token / not submitted /
    unknown), polls, the classified result, operator reconciliation, and
    the single COMPLETED or ABANDONED event that closes a run.

RunSQL (each reversible):

1. Append-only at the database for both tables, reusing 0056's
   `groups_dcore_append_only()` (no UPDATE, no DELETE, ever).
2. Operator identity (GR-106) on both actor columns, reusing 0062's
   `groups_operator_identity_check()` (inert unless enforcement is on;
   NULL actors pass).

Reverse guard LAST (0061/0065/0066 shape): on reverse it runs FIRST and
refuses while any ledger run exists, because unapplying this node drops the
tables — the only record of submissions that were (possibly) paid for.
"""

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError

TABLES = ("groups_judge0ledgerrun", "groups_judge0ledgerevent")

APPEND_ONLY = "\n".join(
    f"CREATE TRIGGER {table}_append_only_trg BEFORE UPDATE OR DELETE ON "
    f"{table} FOR EACH ROW EXECUTE FUNCTION groups_dcore_append_only();"
    for table in TABLES)

DROP_APPEND_ONLY = "\n".join(
    f"DROP TRIGGER IF EXISTS {table}_append_only_trg ON {table};"
    for table in TABLES)

IDENTITY_GUARDED = (("groups_judge0ledgerrun", "recorded_by_id"),
                    ("groups_judge0ledgerevent", "recorded_by_id"))

IDENTITY = "\n".join(
    f"CREATE TRIGGER {table}_{column}_insert_identity_trg BEFORE INSERT ON "
    f"{table} FOR EACH ROW EXECUTE FUNCTION "
    f"groups_operator_identity_check('{column}');"
    for table, column in IDENTITY_GUARDED)

DROP_IDENTITY = "\n".join(
    f"DROP TRIGGER IF EXISTS {table}_{column}_insert_identity_trg ON {table};"
    for table, column in IDENTITY_GUARDED)


def refuse_reversal_while_ledger_runs_exist(apps, schema_editor):
    Run = apps.get_model("groups", "Judge0LedgerRun")
    held = Run._base_manager.using(schema_editor.connection.alias).count()
    if held:
        raise IrreversibleError(
            f"refusing to reverse 0068_qpg94_judge0_ledger: {held} Judge0 "
            f"ledger run(s) exist — the only record of submissions that "
            f"were (possibly) billed, their tokens and their results. "
            f"Unapplying would drop them. Export them and remove them "
            f"deliberately first; to unapply only the triggers, use --fake.")


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0067_qpg94_activation"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Judge0LedgerRun",
            fields=[
                ("id", models.BigAutoField(auto_created=True,
                                           primary_key=True,
                                           serialize=False,
                                           verbose_name="ID")),
                ("run_id", models.UUIDField(default=uuid.uuid4,
                                            editable=False, unique=True)),
                ("purpose", models.CharField(choices=[
                    ("CERTIFY", "certify_language --runner judge0"),
                    ("ORACLE", "oracle_execute --version"),
                    ("QUALITY_GATE", "quality_gate --version")],
                    max_length=20)),
                ("language", models.CharField(max_length=20)),
                ("provider", models.CharField(max_length=40)),
                ("provider_host", models.CharField(max_length=255)),
                ("language_id", models.IntegerField()),
                ("observed_identity_digest",
                 models.CharField(max_length=64)),
                ("observation", models.JSONField(default=dict)),
                ("limits", models.JSONField(default=dict)),
                ("max_submissions", models.PositiveIntegerField()),
                ("planned_submissions", models.PositiveIntegerField()),
                ("plan_digest", models.CharField(max_length=64)),
                ("plan", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("recorded_by", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="judge0_ledger_runs",
                    to=settings.AUTH_USER_MODEL)),
                ("runtime_identity", models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="judge0_ledger_runs",
                    to="groups.runtimeidentity")),
                ("version", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="judge0_ledger_runs",
                    to="groups.questionversion")),
            ],
        ),
        migrations.CreateModel(
            name="Judge0LedgerEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True,
                                           primary_key=True,
                                           serialize=False,
                                           verbose_name="ID")),
                ("kind", models.CharField(choices=[
                    ("INTENT", "INTENT"), ("POST_ACCEPTED", "POST_ACCEPTED"),
                    ("POST_TERMINAL", "POST_TERMINAL"),
                    ("POST_NOT_SUBMITTED", "POST_NOT_SUBMITTED"),
                    ("POST_UNKNOWN", "POST_UNKNOWN"), ("POLLED", "POLLED"),
                    ("RESULT", "RESULT"), ("STOPPED", "STOPPED"),
                    ("RECONCILED", "RECONCILED"), ("COMPLETED", "COMPLETED"),
                    ("ABANDONED", "ABANDONED")], max_length=20)),
                ("source_sha256", models.CharField(blank=True, default="",
                                                   max_length=64)),
                ("stdin_sha256", models.CharField(blank=True, default="",
                                                  max_length=64)),
                ("occurrence", models.PositiveIntegerField(default=0)),
                ("attempt", models.PositiveIntegerField(default=0)),
                ("token", models.CharField(blank=True, default="",
                                           max_length=64)),
                ("result_class", models.CharField(blank=True, default="",
                                                  max_length=8)),
                ("outcome", models.CharField(blank=True, default="",
                                             max_length=40)),
                ("status_id", models.IntegerField(blank=True, null=True)),
                ("category", models.CharField(blank=True, default="",
                                              max_length=40)),
                ("verdict", models.JSONField(blank=True, default=dict)),
                ("detail", models.JSONField(blank=True, default=dict)),
                ("polls", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("recorded_by", models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="judge0_ledger_events",
                    to=settings.AUTH_USER_MODEL)),
                ("run", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="events", to="groups.judge0ledgerrun")),
            ],
        ),
        migrations.AddConstraint(
            model_name="judge0ledgerrun",
            constraint=models.CheckConstraint(
                condition=models.Q(("max_submissions__gte", 1),
                                   ("max_submissions__lte", 500)),
                name="judge0_ledger_run_budget_bounded"),
        ),
        migrations.AddConstraint(
            model_name="judge0ledgerrun",
            constraint=models.CheckConstraint(
                condition=models.Q(("planned_submissions__lte",
                                    models.F("max_submissions"))),
                name="judge0_ledger_run_budget_covers_plan"),
        ),
        migrations.AddConstraint(
            model_name="judge0ledgerrun",
            constraint=models.CheckConstraint(
                condition=models.Q(("observed_identity_digest__regex",
                                    "^[0-9a-f]{64}$")),
                name="judge0_ledger_run_names_an_observation"),
        ),
        migrations.AddIndex(
            model_name="judge0ledgerevent",
            index=models.Index(fields=["run", "kind"],
                               name="judge0_ledger_run_kind"),
        ),
        migrations.AddConstraint(
            model_name="judge0ledgerevent",
            constraint=models.UniqueConstraint(
                condition=models.Q(("kind__in", ["COMPLETED", "ABANDONED"])),
                fields=("run",), name="judge0_ledger_one_terminal_event"),
        ),
        migrations.AddConstraint(
            model_name="judge0ledgerevent",
            constraint=models.UniqueConstraint(
                condition=models.Q(("kind", "INTENT")),
                fields=("run", "source_sha256", "stdin_sha256",
                        "occurrence", "attempt"),
                name="judge0_ledger_one_intent_per_attempt"),
        ),
        migrations.AddConstraint(
            model_name="judge0ledgerevent",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("kind__in", ["RECONCILED", "ABANDONED"]),
                             _negated=True),
                    ("recorded_by__isnull", False), _connector="OR"),
                name="judge0_ledger_operator_decisions_are_attributed"),
        ),
        migrations.AddConstraint(
            model_name="judge0ledgerevent",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("kind", "RESULT"), _negated=True),
                    ("result_class__in", ["DONE", "REPOLL", "CLOSED"]),
                    _connector="OR"),
                name="judge0_ledger_result_is_classified"),
        ),
        migrations.AddConstraint(
            model_name="judge0ledgerevent",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("kind__in", ["INTENT", "POST_ACCEPTED",
                                           "POST_TERMINAL",
                                           "POST_NOT_SUBMITTED",
                                           "POST_UNKNOWN", "RESULT"]),
                             _negated=True),
                    models.Q(("source_sha256__regex", "^[0-9a-f]{64}$"),
                             ("stdin_sha256__regex", "^[0-9a-f]{64}$"),
                             ("occurrence__gte", 1), ("attempt__gte", 1)),
                    _connector="OR"),
                name="judge0_ledger_execution_events_are_keyed"),
        ),
        migrations.RunSQL(APPEND_ONLY, DROP_APPEND_ONLY),
        migrations.RunSQL(IDENTITY, DROP_IDENTITY),
        # LAST, as in 0061/0065/0066: on reverse it runs FIRST, while the
        # tables still exist.
        migrations.RunPython(migrations.RunPython.noop,
                             refuse_reversal_while_ledger_runs_exist),
    ]
