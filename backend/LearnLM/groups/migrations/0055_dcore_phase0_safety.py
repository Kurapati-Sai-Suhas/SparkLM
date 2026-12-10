"""
D-core Phase 0 — safety hardening.

ADDITIVE, and it changes no existing row:

  * every foreign key to Question becomes PROTECT, and Question.topic too
    (state only — Django enforces on_delete in Python, so no SQL);
  * Question.status gains RETIRED and CodeSubmission.status gains
    memory_limit (choices are state only);
  * two new tables: ExecutionFailure (provider faults, observable without
    becoming learner results) and SubmissionIdempotencyKey;
  * a trigger that refuses DELETE on groups_question, so raw SQL cannot do
    what the ORM, the queryset and the admin now all refuse.

No question content, status, trust or learner state is read or written.
"""

import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


#: Questions are retired, never deleted. The model's `delete()` and the
#: queryset's `delete()` both refuse, the admin has no Delete, and every
#: foreign key to a question is PROTECT — but raw SQL bypasses all four, so
#: the database refuses the row deletion itself. ERRCODE 23503
#: (foreign_key_violation) so it surfaces as Django's IntegrityError, the
#: same class a PROTECT violation at the database would raise.
#:
#: Row-level, deliberately: TRUNCATE (which needs table ownership, and which
#: test-database flushing uses) is not a row deletion and is not covered.
NO_DELETE_TRIGGER = """
CREATE OR REPLACE FUNCTION groups_question_no_delete()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'groups_question rows are never deleted; retire question % '
                    'instead (D-core Phase 0)', OLD.id
          USING ERRCODE = '23503';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER groups_question_no_delete_trg
BEFORE DELETE ON groups_question
FOR EACH ROW EXECUTE FUNCTION groups_question_no_delete();
"""

DROP_NO_DELETE_TRIGGER = """
DROP TRIGGER IF EXISTS groups_question_no_delete_trg ON groups_question;
DROP FUNCTION IF EXISTS groups_question_no_delete();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('groups', '0054_contract_migration_action_class'),
    ]

    operations = [
        migrations.AlterField(
            model_name='agenticcoachlog',
            name='question',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='coach_logs_on_question', to='groups.question'),
        ),
        migrations.AlterField(
            model_name='codesubmission',
            name='question',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='submissions', to='groups.question'),
        ),
        migrations.AlterField(
            model_name='codesubmission',
            name='status',
            field=models.CharField(choices=[('accepted', 'Accepted'), ('wrong_answer', 'Wrong Answer'), ('time_limit', 'Time Limit Exceeded'), ('runtime_error', 'Runtime Error'), ('compile_error', 'Compile Error'), ('memory_limit', 'Memory Limit Exceeded')], max_length=20),
        ),
        migrations.AlterField(
            model_name='glickosnapshot',
            name='question',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='glicko_snapshots', to='groups.question'),
        ),
        migrations.AlterField(
            model_name='question',
            name='status',
            field=models.CharField(choices=[('DRAFT', 'Draft'), ('PENDING_REVIEW', 'Pending review'), ('PUBLISHED', 'Published'), ('BLOCKED', 'Blocked'), ('RETIRED', 'Retired')], default='DRAFT', max_length=20),
        ),
        migrations.AlterField(
            model_name='question',
            name='topic',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='groups.topic'),
        ),
        migrations.AlterField(
            model_name='questionskill',
            name='question',
            field=models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='shadow_skill', to='groups.question'),
        ),
        migrations.AlterField(
            model_name='referencesolution',
            name='question',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='reference_solutions', to='groups.question'),
        ),
        migrations.CreateModel(
            name='ExecutionFailure',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('context', models.CharField(choices=[('SUBMIT', 'Submit'), ('RUN', 'Run'), ('AGENT', 'Agent grade')], max_length=12)),
                ('question_id', models.IntegerField(blank=True, null=True)),
                ('language', models.CharField(blank=True, default='', max_length=20)),
                ('outcome', models.CharField(max_length=32)),
                ('provider_status_id', models.IntegerField(blank=True, null=True)),
                ('category', models.CharField(blank=True, default='', max_length=32)),
                ('retryable', models.BooleanField()),
                ('case_index', models.IntegerField(blank=True, null=True)),
                ('detail', models.CharField(blank=True, default='', max_length=300)),
                ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='execution_failures', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'indexes': [models.Index(fields=['outcome', 'created_at'], name='exec_failure_outcome_ts_idx')],
            },
        ),
        migrations.CreateModel(
            name='SubmissionIdempotencyKey',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('key', models.CharField(max_length=64)),
                ('request_digest', models.CharField(max_length=64)),
                ('state', models.CharField(choices=[('IN_PROGRESS', 'In progress'), ('COMPLETED', 'Completed'), ('FAILED', 'Failed')], default='IN_PROGRESS', max_length=12)),
                ('claim_token', models.UUIDField(default=uuid.uuid4)),
                ('submission_id', models.BigIntegerField(blank=True, null=True)),
                ('submission_submitted_at', models.DateTimeField(blank=True, null=True)),
                ('response', models.JSONField(blank=True, null=True)),
                ('attempts', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='submission_idempotency_keys', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('user', 'key'), name='submission_idempotency_user_key'), models.CheckConstraint(condition=models.Q(models.Q(('state', 'COMPLETED'), _negated=True), ('submission_id__isnull', False), _connector='OR'), name='submission_idempotency_completed_has_submission')],
            },
        ),
        migrations.RunSQL(NO_DELETE_TRIGGER, DROP_NO_DELETE_TRIGGER),
    ]
