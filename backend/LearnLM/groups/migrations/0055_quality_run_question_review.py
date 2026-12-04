# QP-G87 (GR-102, GR-104): recorded quality-gate runs, recorded reviews, and
# the approval's links to both.
#
# Hand-written, not generated: `manage.py` resolves its default alias to the
# production database in this repository, so `makemigrations` (which checks
# migration history against every configured connection) is not run here.
# Drift between this file and `models.py` is detected instead by
# `test_reseed_ledger.test_the_models_and_the_migrations_have_not_drifted`,
# which runs `makemigrations --check --dry-run` against the local test
# database.
#
# Additive only: two new tables, two NULLABLE columns, and constraints that
# pre-existing rows satisfy by construction (every existing approval has
# `review_id IS NULL`). No data migration, no backfill.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('groups', '0054_contract_migration_action_class'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='QualityRun',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('reference_source_hash', models.CharField(max_length=64)),
                ('reference_language', models.CharField(max_length=20)),
                ('execution_contract_version', models.CharField(max_length=16)),
                ('binding_version', models.PositiveSmallIntegerField(default=1)),
                ('binding_digest', models.CharField(max_length=64)),
                ('statement_digest', models.CharField(max_length=64)),
                ('suite_digest', models.CharField(max_length=64)),
                ('case_count', models.PositiveIntegerField()),
                ('case_identities', models.JSONField(blank=True, default=list)),
                ('question_state_digest', models.CharField(max_length=64)),
                ('spec_digest', models.CharField(max_length=64)),
                ('policy_version', models.CharField(max_length=32)),
                ('mutant_results', models.JSONField(default=list)),
                ('tier1_kill_rate', models.FloatField(blank=True, null=True)),
                ('tier2_kill_rate', models.FloatField(blank=True, null=True)),
                ('blockers', models.JSONField(blank=True, default=list)),
                ('verdict', models.CharField(choices=[('PASS', 'PASS'), ('FAIL', 'FAIL')], max_length=8)),
                ('recorded_at', models.DateTimeField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('question', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='quality_runs', to='groups.question')),
                ('recorded_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='quality_runs_recorded', to=settings.AUTH_USER_MODEL)),
                ('reference', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='quality_runs', to='groups.referencesolution')),
            ],
            options={
                'indexes': [models.Index(fields=['question', '-recorded_at'], name='qualityrun_question_ts_idx'), models.Index(fields=['binding_digest'], name='qualityrun_binding_idx')],
                'constraints': [models.CheckConstraint(condition=models.Q(('verdict__in', ['PASS', 'FAIL'])), name='qualityrun_verdict_is_known')],
            },
        ),
        migrations.CreateModel(
            name='QuestionReview',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('artifact_digest', models.CharField(max_length=64)),
                ('artifact_schema_version', models.PositiveSmallIntegerField(default=1)),
                ('reference_source_hash', models.CharField(max_length=64)),
                ('statement_digest', models.CharField(max_length=64)),
                ('starter_digest', models.CharField(max_length=64)),
                ('execution_contract_version', models.CharField(max_length=16)),
                ('suite_digest', models.CharField(max_length=64)),
                ('oracle_evidence_digest', models.CharField(max_length=64)),
                ('decision', models.CharField(choices=[('ACCEPT', 'ACCEPT'), ('REJECT', 'REJECT')], max_length=8)),
                ('findings', models.TextField(blank=True, default='')),
                ('reviewed_at', models.DateTimeField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('quality_run', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='reviews', to='groups.qualityrun')),
                ('question', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='recorded_reviews', to='groups.question')),
                ('reference', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='question_reviews', to='groups.referencesolution')),
                ('reviewer', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='question_reviews_recorded', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'indexes': [models.Index(fields=['question', '-reviewed_at'], name='review_question_ts_idx')],
                'constraints': [models.CheckConstraint(condition=models.Q(('decision__in', ['ACCEPT', 'REJECT'])), name='review_decision_is_known'), models.CheckConstraint(condition=models.Q(('decision', 'REJECT'), ('findings', ''), _negated=True), name='review_rejection_has_findings')],
            },
        ),
        migrations.AddField(
            model_name='questionapproval',
            name='quality_run',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='approvals', to='groups.qualityrun'),
        ),
        migrations.AddField(
            model_name='questionapproval',
            name='review',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='approvals', to='groups.questionreview'),
        ),
        migrations.AddConstraint(
            model_name='questionapproval',
            constraint=models.CheckConstraint(condition=models.Q(('review__isnull', True), models.Q(('reviewed_by__isnull', False), models.Q(('reviewed_by', models.F('approved_by')), _negated=True)), _connector='OR'), name='approval_review_is_independent'),
        ),
    ]
