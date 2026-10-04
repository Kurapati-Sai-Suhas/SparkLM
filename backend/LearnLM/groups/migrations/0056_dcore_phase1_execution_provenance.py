"""
D-core Phase 1 — execution provenance.

ADDITIVE. No existing row is read or written:

  * RuntimeIdentity (content-addressed, append-only) and RuntimeObservation
    (append-only);
  * nullable provenance columns on CodeSubmission. Historical submissions
    keep NULL, which means "graded before provenance existed" — nothing is
    back-filled, because a value nobody recorded at the time would be a
    fabricated lineage;
  * a nullable runtime_identity on OracleExecution and ExecutionFailure. The
    238 production Oracle rows keep NULL: they recorded a runtime NAME only,
    and inventing an identity for them would be inventing evidence;
  * the OracleExecution append-only trigger is re-created to cover the new
    column, so an identity, once recorded, is as immutable as the output.
"""

import django.db.models.deletion
from django.db import migrations, models


#: OracleExecution's append-only trigger (0041), re-created with the new
#: `runtime_identity_id` column in its list. A column the trigger does not
#: name could be rewritten after the fact — the exact hole 0041 closed.
ORACLE_APPEND_ONLY_V2 = """
CREATE OR REPLACE FUNCTION groups_oracleexecution_append_only()
RETURNS trigger AS $$
BEGIN
    IF NEW.question_id                 IS DISTINCT FROM OLD.question_id
    OR NEW.reference_id                IS DISTINCT FROM OLD.reference_id
    OR NEW.reference_source_hash       IS DISTINCT FROM OLD.reference_source_hash
    OR NEW.language                    IS DISTINCT FROM OLD.language
    OR NEW.case_digest                 IS DISTINCT FROM OLD.case_digest
    OR NEW.input_digest                IS DISTINCT FROM OLD.input_digest
    OR NEW.produced_output             IS DISTINCT FROM OLD.produced_output
    OR NEW.output_digest               IS DISTINCT FROM OLD.output_digest
    OR NEW.execution_contract_version  IS DISTINCT FROM OLD.execution_contract_version
    OR NEW.status                      IS DISTINCT FROM OLD.status
    OR NEW.executed_at                 IS DISTINCT FROM OLD.executed_at
    OR NEW.executor                    IS DISTINCT FROM OLD.executor
    OR NEW.runtime_identity_id         IS DISTINCT FROM OLD.runtime_identity_id
    OR NEW.provenance_schema_version   IS DISTINCT FROM OLD.provenance_schema_version
    OR NEW.created_at                  IS DISTINCT FROM OLD.created_at
    THEN
        RAISE EXCEPTION 'OracleExecution is append-only: only is_authoritative '
                        'may change (attempted on row %)', OLD.id
              USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

#: The 0041 body, for reversal.
ORACLE_APPEND_ONLY_V1 = "\n".join(
    line for line in ORACLE_APPEND_ONLY_V2.split("\n")
    if "runtime_identity_id" not in line)

#: Identities and observations are facts: no UPDATE, no DELETE, ever.
APPEND_ONLY = """
CREATE OR REPLACE FUNCTION groups_dcore_append_only()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only (attempted % on row %)',
          TG_TABLE_NAME, TG_OP, OLD.id
          USING ERRCODE = '23514';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER groups_runtimeidentity_append_only_trg
BEFORE UPDATE OR DELETE ON groups_runtimeidentity
FOR EACH ROW EXECUTE FUNCTION groups_dcore_append_only();

CREATE TRIGGER groups_runtimeobservation_append_only_trg
BEFORE UPDATE OR DELETE ON groups_runtimeobservation
FOR EACH ROW EXECUTE FUNCTION groups_dcore_append_only();
"""

DROP_APPEND_ONLY = """
DROP TRIGGER IF EXISTS groups_runtimeobservation_append_only_trg
    ON groups_runtimeobservation;
DROP TRIGGER IF EXISTS groups_runtimeidentity_append_only_trg
    ON groups_runtimeidentity;
DROP FUNCTION IF EXISTS groups_dcore_append_only();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('groups', '0055_dcore_phase0_safety'),
    ]

    operations = [
        migrations.AddField(
            model_name='codesubmission',
            name='case_results',
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='codesubmission',
            name='execution_assurance',
            field=models.CharField(blank=True, max_length=12, null=True),
        ),
        migrations.AddField(
            model_name='codesubmission',
            name='execution_attributable',
            field=models.BooleanField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='codesubmission',
            name='harness_digest',
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.AddField(
            model_name='codesubmission',
            name='harness_generator_digest',
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.AddField(
            model_name='codesubmission',
            name='limits',
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='codesubmission',
            name='provenance_version',
            field=models.SmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='codesubmission',
            name='question_content_digest',
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.CreateModel(
            name='RuntimeIdentity',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('identity_digest', models.CharField(max_length=64, unique=True)),
                ('schema_version', models.PositiveSmallIntegerField()),
                ('provider', models.CharField(max_length=32)),
                ('provider_host', models.CharField(max_length=255)),
                ('provider_version', models.CharField(blank=True, default='', max_length=32)),
                ('language_key', models.CharField(max_length=20)),
                ('language_id', models.IntegerField()),
                ('runtime_name', models.CharField(blank=True, default='', max_length=100)),
                ('expected_runtime', models.CharField(blank=True, default='', max_length=100)),
                ('policy_match', models.BooleanField()),
                ('compile_cmd', models.TextField(blank=True, default='')),
                ('run_cmd', models.TextField(blank=True, default='')),
                ('compiler_options', models.TextField(blank=True, default='')),
                ('limits', models.JSONField(default=dict)),
                ('config_digest', models.CharField(blank=True, default='', max_length=64)),
                ('image_digest', models.CharField(blank=True, default='', max_length=100)),
                ('assurance', models.CharField(choices=[('PINNED', 'Pinned'), ('MONITORED', 'Monitored'), ('UNKNOWN', 'Unknown')], max_length=12)),
                ('first_observed_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'indexes': [models.Index(fields=['provider', 'provider_host', 'language_id'], name='runtime_identity_lookup_idx')],
                'constraints': [models.CheckConstraint(condition=models.Q(('provider', 'judge0-rapidapi'), ('assurance', 'PINNED'), _negated=True), name='runtime_identity_rapidapi_never_pinned'), models.CheckConstraint(condition=models.Q(models.Q(('assurance', 'PINNED'), _negated=True), models.Q(('image_digest', ''), _negated=True), _connector='OR'), name='runtime_identity_pinned_requires_image'), models.CheckConstraint(condition=models.Q(models.Q(('assurance', 'MONITORED'), _negated=True), ('policy_match', True), _connector='OR'), name='runtime_identity_monitored_requires_policy_match')],
            },
        ),
        migrations.AddField(
            model_name='codesubmission',
            name='runtime_identity',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='submissions', to='groups.runtimeidentity'),
        ),
        migrations.AddField(
            model_name='executionfailure',
            name='runtime_identity',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='failures', to='groups.runtimeidentity'),
        ),
        migrations.AddField(
            model_name='oracleexecution',
            name='runtime_identity',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='oracle_executions', to='groups.runtimeidentity'),
        ),
        migrations.CreateModel(
            name='RuntimeObservation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('observed_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('source', models.CharField(choices=[('METADATA_PROBE', 'Provider metadata probe')], max_length=20)),
                ('detail', models.JSONField(blank=True, default=dict)),
                ('identity', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='observations', to='groups.runtimeidentity')),
            ],
        ),
        migrations.RunSQL(ORACLE_APPEND_ONLY_V2, ORACLE_APPEND_ONLY_V1),
        migrations.RunSQL(APPEND_ONLY, DROP_APPEND_ONLY),
    ]
