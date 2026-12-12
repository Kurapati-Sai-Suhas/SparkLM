"""
QP-G91 (S8, GR-129): the canonical branch of the authoring chain.

Additive only, no RunPython over existing rows:

  * QualityRun.runtime_identity (nullable FK): the runtime a canonical
    mutant campaign executed on. Framed into the canonical binding, so the
    binding can be recomputed at approval and promotion.
  * CHECK qualityrun_canonical_names_version_and_runtime: a run under the
    canonical wire contract `canonical-1` names its version AND its runtime.
  * CHECK approval_canonical_schema_binds_version /
    review_canonical_schema_binds_version: a schema-2 (canonical) approval or
    review always names the QuestionVersion it binds (GR-115).

The 0056 QualityRun append-only trigger already freezes every column of the
row (UPDATE is refused outright), so the new column needs no trigger. The
0062 identity trigger on `recorded_by` and the 0065 version/question
cross-link are unchanged.

Reverse guard (GR-125 shape): unapplying this node drops the column, so it
refuses while any QualityRun records a runtime identity.
"""

import django.db.models.deletion
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def refuse_reversal_while_canonical_runs_exist(apps, schema_editor):
    QualityRun = apps.get_model("groups", "QualityRun")
    alias = schema_editor.connection.alias
    held = QualityRun._base_manager.using(alias).filter(
        runtime_identity__isnull=False).count()
    if held:
        raise IrreversibleError(
            f"refusing to reverse 0066_qpg91_canonical_chain: "
            f"qualityrun.runtime_identity is set on {held} row(s) (canonical "
            f"quality evidence, QP-G91). Unapplying would drop it. Export it "
            f"and remove it deliberately first; to unapply only the "
            f"constraints, use --fake.")


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0065_phase5_certification_guards"),
    ]

    operations = [
        migrations.AddField(
            model_name="qualityrun",
            name="runtime_identity",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="quality_runs", to="groups.runtimeidentity"),
        ),
        migrations.AddConstraint(
            model_name="qualityrun",
            constraint=models.CheckConstraint(
                condition=(~models.Q(("execution_contract_version",
                                      "canonical-1"))
                           | (models.Q(("question_version__isnull", False))
                              & models.Q(("runtime_identity__isnull",
                                          False)))),
                name="qualityrun_canonical_names_version_and_runtime"),
        ),
        migrations.AddConstraint(
            model_name="questionapproval",
            constraint=models.CheckConstraint(
                condition=(~models.Q(("artifact_schema_version", 2))
                           | models.Q(("question_version__isnull", False))),
                name="approval_canonical_schema_binds_version"),
        ),
        migrations.AddConstraint(
            model_name="questionreview",
            constraint=models.CheckConstraint(
                condition=(~models.Q(("artifact_schema_version", 2))
                           | models.Q(("question_version__isnull", False))),
                name="review_canonical_schema_binds_version"),
        ),
        # LAST, as in 0061/0065: on reverse it runs FIRST, while the column
        # still exists (QP-G91 review, Agent D).
        migrations.RunPython(migrations.RunPython.noop,
                             refuse_reversal_while_canonical_runs_exist),
    ]
