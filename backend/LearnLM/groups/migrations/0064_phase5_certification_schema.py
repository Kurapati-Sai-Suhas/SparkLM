"""
QP-G90 Phase 5 schema (S2) + GR-112/GR-115 version binding.

Additive only: two new append-only tables, four nullable columns, one blank
column with a database default, indexes and CHECKs. No RunPython over
existing rows: every pre-existing QualityRun, QuestionReview and
QuestionApproval keeps NULL in `question_version` (GR-115: kept, never
rewritten, refused at promotion and publication).

  * QualityRun / QuestionReview / QuestionApproval.question_version
    (GR-115: approvals, reviews and quality runs bind the exact version).
    A QuestionApproval column is set at INSERT only: 0063 makes the table
    append-only except for the promotion stamp.
  * QuestionApproval CHECK approval_version_rests_on_evidence.
  * OracleExecution.case_id (spec section 1.6), db_default "".
  * LanguageCertification (certificate header) and VersionActivation.

Triggers, the cross-question guards and the reverse guard are in 0065.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0063_questionapproval_append_only"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # GR-112: new runs bind v3. State-only default change; existing rows
        # keep the version they were bound under and are refused if not 3.
        migrations.AlterField(
            model_name="qualityrun",
            name="binding_version",
            field=models.PositiveSmallIntegerField(default=3),
        ),
        migrations.AddField(
            model_name="oracleexecution",
            name="case_id",
            field=models.CharField(blank=True, db_default="", default="",
                                   max_length=64),
        ),
        migrations.AddField(
            model_name="qualityrun",
            name="question_version",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="quality_runs", to="groups.questionversion"),
        ),
        migrations.AddField(
            model_name="questionreview",
            name="question_version",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="technical_reviews",
                to="groups.questionversion"),
        ),
        migrations.AddField(
            model_name="questionapproval",
            name="question_version",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="approvals", to="groups.questionversion"),
        ),
        migrations.AddIndex(
            model_name="qualityrun",
            index=models.Index(fields=["question_version"],
                               name="qualityrun_version_idx"),
        ),
        migrations.AddIndex(
            model_name="questionreview",
            index=models.Index(fields=["question_version"],
                               name="review_version_idx"),
        ),
        migrations.AddIndex(
            model_name="questionapproval",
            index=models.Index(fields=["question_version"],
                               name="approval_version_idx"),
        ),
        migrations.AddConstraint(
            model_name="questionapproval",
            constraint=models.CheckConstraint(
                condition=(models.Q(("question_version__isnull", True))
                           | (models.Q(("review__isnull", False))
                              & models.Q(("quality_run__isnull", False)))),
                name="approval_version_rests_on_evidence"),
        ),
        migrations.CreateModel(
            name="LanguageCertification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("language", models.CharField(max_length=20)),
                ("run_id", models.UUIDField(unique=True)),
                ("schema_version", models.PositiveSmallIntegerField(
                    default=1)),
                ("policy_version", models.CharField(max_length=32)),
                ("graded_spec_digest", models.CharField(max_length=64)),
                ("suite_digest", models.CharField(max_length=64)),
                ("wire_contract", models.CharField(max_length=16)),
                ("starter_digest", models.CharField(max_length=64)),
                ("harness_digest", models.CharField(max_length=64)),
                ("generator_digest", models.CharField(max_length=64)),
                ("grader_digest", models.CharField(max_length=64)),
                ("comparator", models.JSONField(blank=True, default=dict)),
                ("reference_source_hash", models.CharField(
                    blank=True, default="", max_length=64)),
                ("probe_counts", models.JSONField(blank=True, default=dict)),
                ("evidence_digest", models.CharField(max_length=64)),
                ("verdict", models.CharField(
                    choices=[("PASS", "PASS"), ("FAIL", "FAIL")],
                    max_length=4)),
                ("blockers", models.JSONField(blank=True, default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("recorded_by", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="+", to=settings.AUTH_USER_MODEL)),
                ("reference", models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="language_certifications",
                    to="groups.referencesolution")),
                ("runtime_identity", models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="language_certifications",
                    to="groups.runtimeidentity")),
                ("version", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="language_certifications",
                    to="groups.questionversion")),
            ],
            options={
                "indexes": [
                    models.Index(fields=["version", "language", "-created_at"],
                                 name="langcert_version_lang_idx"),
                    models.Index(fields=["graded_spec_digest", "language"],
                                 name="langcert_spec_lang_idx"),
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("language__in", [
                            "python", "javascript", "java", "c", "cpp"])),
                        name="langcert_language_is_certifiable"),
                    models.CheckConstraint(
                        condition=models.Q(("verdict__in", ["PASS", "FAIL"])),
                        name="langcert_verdict_is_known"),
                    models.CheckConstraint(
                        condition=(models.Q(("verdict", "FAIL"))
                                   | models.Q(("runtime_identity__isnull",
                                               False))),
                        name="langcert_pass_requires_runtime"),
                ],
            },
        ),
        migrations.CreateModel(
            name="VersionActivation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("reason", models.TextField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("activated_by", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="+", to=settings.AUTH_USER_MODEL)),
                ("question", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="version_activations",
                    to="groups.question")),
                ("version", models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="activations",
                    to="groups.questionversion")),
            ],
            options={
                "indexes": [
                    models.Index(fields=["question", "-created_at"],
                                 name="activation_question_ts_idx"),
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=~models.Q(("reason__regex", "^\\s*$")),
                        name="activation_reason_not_blank"),
                ],
            },
        ),
    ]
