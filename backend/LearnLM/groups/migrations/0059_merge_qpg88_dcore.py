"""
Merge node: the QP-G87/QP-G88 chain and the D-core chain (QP-G89).

Both lines branch from `0054_contract_migration_action_class`:

    0054 ─┬─ 0055_quality_run_question_review ── 0056_qpg88_evidence_guards ─┐
          └─ 0055_dcore_phase0_safety ── … ── 0058_dcore_audit_integrity_guards ┴─ 0059

No migration is renamed or renumbered: a database that already applied either
chain keeps its history. The two chains share no table, trigger, function or
constraint name (checked in QP-G89, Agent C), so applying them in either
order yields the same schema.

FORWARD: nothing. This node only gives the graph one leaf.

REVERSE (Variant A′): refused while any QualityRun or QuestionReview row
exists. Django unapplies 0054's children in name order, so a reversal to 0054
would otherwise unapply — and commit — the whole D-core chain BEFORE
`0056_qpg88_evidence_guards` reached its own reverse guard (QP-G88, F-11),
leaving a half-reversed database. Every backward plan unapplies this node
first, so the evidence guard now runs before anything is dropped. Unapplying
only this node while evidence exists therefore needs `--fake`: a deliberate
act, never a side effect of `migrate`.

SCOPE (QP-G89, Agent E M5; GR-125): the guard protects QP-G87/QP-G88
evidence only. D-core's own reverses (0055–0058) carry no data guard: on a
database with no QualityRun or QuestionReview row, reversing below this node
drops D-core's submission provenance, ExecutionFailure, idempotency keys,
QuestionVersion and EducationalReview rows without refusal. No production
reversal is authorized.
"""

from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError


def refuse_reversal_while_evidence_exists(apps, schema_editor):
    """The reverse of this node: refuses before either chain is touched."""
    alias = schema_editor.connection.alias
    runs = apps.get_model("groups", "QualityRun").objects.using(alias).count()
    reviews = apps.get_model("groups", "QuestionReview").objects.using(
        alias).count()
    if runs or reviews:
        raise IrreversibleError(
            f"refusing to reverse 0059_merge_qpg88_dcore: this database holds "
            f"{runs} quality run(s) and {reviews} review(s). A reversal past "
            f"this node would unapply the D-core chain and then drop the "
            f"evidence tables (QP-G88 F-11, QP-G89). Export the evidence and "
            f"remove it deliberately first.")


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0056_qpg88_evidence_guards"),
        ("groups", "0058_dcore_audit_integrity_guards"),
    ]

    operations = [
        migrations.RunPython(migrations.RunPython.noop,
                             refuse_reversal_while_evidence_exists),
    ]
