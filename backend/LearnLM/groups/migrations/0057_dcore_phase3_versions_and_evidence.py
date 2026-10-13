"""
D-core Phase 3 — versions, artifacts and the evidence structures.

ADDITIVE. No existing row is read or written, and no version, artifact or
evidence row is created:

  * Artifact (content-addressed: a CHECK makes the digest the SHA-256 of the
    content), QuestionVersion, QuestionVersionArtifact;
  * CertificationEvidence, AdequacyReport, EducationalReview — structures
    only, populated from Phase 5;
  * nullable question_version on CodeSubmission (historical rows stay NULL:
    no fabricated lineage) and on OracleExecution, plus source_class (blank
    for legacy runs, which recorded none);
  * every new table is append-only at the database, and the OracleExecution
    trigger now covers the two new columns.
"""

import django.db.models.deletion
import django.db.models.expressions
import groups.models
from django.conf import settings
from django.db import migrations, models


#: The append-only function from 0056, attached to every Phase 3 table.
APPEND_ONLY_TABLES = (
    "groups_artifact", "groups_questionversion",
    "groups_questionversionartifact", "groups_certificationevidence",
    "groups_adequacyreport", "groups_educationalreview",
)

APPEND_ONLY = "\n".join(
    f"CREATE TRIGGER {table}_append_only_trg BEFORE UPDATE OR DELETE ON "
    f"{table} FOR EACH ROW EXECUTE FUNCTION groups_dcore_append_only();"
    for table in APPEND_ONLY_TABLES)

DROP_APPEND_ONLY = "\n".join(
    f"DROP TRIGGER IF EXISTS {table}_append_only_trg ON {table};"
    for table in APPEND_ONLY_TABLES)

#: OracleExecution's append-only trigger, now naming question_version_id and
#: source_class as well — an evidence row cannot be re-attributed to another
#: version or another independence class after the fact.
ORACLE_APPEND_ONLY_V3 = """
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
    OR NEW.question_version_id         IS DISTINCT FROM OLD.question_version_id
    OR NEW.source_class                IS DISTINCT FROM OLD.source_class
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

#: The 0056 body, for reversal.
ORACLE_APPEND_ONLY_V2 = "\n".join(
    line for line in ORACLE_APPEND_ONLY_V3.split("\n")
    if "question_version_id" not in line and "source_class" not in line)


class Migration(migrations.Migration):

    dependencies = [
        ('groups', '0056_dcore_phase1_execution_provenance'),
    ]

    operations = [
        migrations.AddField(
            model_name='oracleexecution',
            name='source_class',
            field=models.CharField(blank=True, choices=[('H', 'Human-authored reference'), ('B', 'Exhaustive brute force'), ('P', 'Validated property'), ('M', 'Metamorphic relation'), ('C', 'Library checker'), ('L', 'LLM-authored')], db_default='', default='', max_length=1),
        ),
        migrations.CreateModel(
            name='Artifact',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('digest', models.CharField(max_length=64, unique=True)),
                ('kind', models.CharField(choices=[('PROBLEM_SPEC', 'PROBLEM_SPEC'), ('STARTER', 'STARTER'), ('HARNESS', 'HARNESS'), ('REFERENCE', 'REFERENCE'), ('EDUCATIONAL_METADATA', 'EDUCATIONAL_METADATA'), ('LEGACY_CONTENT', 'LEGACY_CONTENT'), ('LEGACY_CASES', 'LEGACY_CASES'), ('LEGACY_BOILERPLATE', 'LEGACY_BOILERPLATE'), ('LEGACY_WRAPPER', 'LEGACY_WRAPPER'), ('LEGACY_CONTRACT', 'LEGACY_CONTRACT')], max_length=32)),
                ('media_type', models.CharField(max_length=40)),
                ('content', models.TextField()),
                ('size_bytes', models.IntegerField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'constraints': [models.CheckConstraint(condition=models.Q(('digest', groups.models.Sha256Hex(models.F('content')))), name='artifact_digest_is_content_sha256')],
            },
        ),
        migrations.CreateModel(
            name='QuestionVersion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('number', models.PositiveIntegerField()),
                ('digest', models.CharField(max_length=64)),
                ('manifest', models.JSONField()),
                ('origin', models.CharField(choices=[('LEGACY_SNAPSHOT', 'Legacy snapshot'), ('PIPELINE', 'Pipeline')], max_length=20)),
                ('change_classes', models.JSONField(blank=True, default=list)),
                ('change_detail', models.JSONField(blank=True, default=dict)),
                ('created_by_label', models.CharField(blank=True, default='', max_length=64)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('parent', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='children', to='groups.questionversion')),
                ('question', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='versions', to='groups.question')),
            ],
        ),
        migrations.CreateModel(
            name='EducationalReview',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('decision', models.CharField(choices=[('ACCEPT', 'ACCEPT'), ('REVISE', 'REVISE'), ('REJECT', 'REJECT')], max_length=8)),
                ('rubric', models.JSONField()),
                ('notes', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('reviewer', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('version', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='educational_reviews', to='groups.questionversion')),
            ],
        ),
        migrations.CreateModel(
            name='CertificationEvidence',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('language', models.CharField(max_length=20)),
                ('probe', models.CharField(choices=[('ROUND_TRIP', 'ROUND_TRIP'), ('NEGATIVE_PROBE', 'NEGATIVE_PROBE'), ('STARTER_COMPILE', 'STARTER_COMPILE'), ('LANGUAGE_REFERENCE', 'LANGUAGE_REFERENCE')], max_length=24)),
                ('case_id', models.CharField(blank=True, default='', max_length=64)),
                ('outcome', models.CharField(choices=[('PASS', 'PASS'), ('FAIL', 'FAIL'), ('BLOCKED', 'BLOCKED')], max_length=8)),
                ('harness_digest', models.CharField(max_length=64)),
                ('generator_digest', models.CharField(max_length=64)),
                ('detail', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('runtime_identity', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='certification_evidence', to='groups.runtimeidentity')),
                ('version', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='certification_evidence', to='groups.questionversion')),
            ],
        ),
        migrations.CreateModel(
            name='AdequacyReport',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('policy_version', models.CharField(max_length=32)),
                ('risk_tier', models.PositiveSmallIntegerField()),
                ('comparator', models.JSONField()),
                ('mutants_total', models.PositiveIntegerField()),
                ('mutants_killed', models.PositiveIntegerField()),
                ('mutants_survived', models.PositiveIntegerField()),
                ('mutants_equivalent', models.PositiveIntegerField()),
                ('mutants_unmeasured', models.PositiveIntegerField()),
                ('categories_covered', models.JSONField(blank=True, default=list)),
                ('constraint_edges', models.JSONField(blank=True, default=dict)),
                ('validator_self_test', models.JSONField(blank=True, default=dict)),
                ('verdict', models.CharField(choices=[('PASS', 'Pass'), ('FAIL', 'Fail')], max_length=4)),
                ('detail', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('runtime_identity', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='adequacy_reports', to='groups.runtimeidentity')),
                ('version', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='adequacy_reports', to='groups.questionversion')),
            ],
        ),
        migrations.AddField(
            model_name='codesubmission',
            name='question_version',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='submissions', to='groups.questionversion'),
        ),
        migrations.AddField(
            model_name='oracleexecution',
            name='question_version',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='oracle_executions', to='groups.questionversion'),
        ),
        migrations.CreateModel(
            name='QuestionVersionArtifact',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('role', models.CharField(max_length=32)),
                ('language', models.CharField(blank=True, default='', max_length=20)),
                ('artifact', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='groups.artifact', to_field='digest')),
                ('version', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='artifact_links', to='groups.questionversion')),
            ],
        ),
        migrations.AddIndex(
            model_name='questionversion',
            index=models.Index(fields=['question', '-number'], name='question_version_latest_idx'),
        ),
        migrations.AddConstraint(
            model_name='questionversion',
            constraint=models.UniqueConstraint(fields=('question', 'number'), name='question_version_number_unique'),
        ),
        migrations.AddConstraint(
            model_name='questionversion',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('number', 1), ('parent__isnull', True)), models.Q(('number__gt', 1), ('parent__isnull', False)), _connector='OR'), name='question_version_parent_iff_not_first'),
        ),
        migrations.AddIndex(
            model_name='certificationevidence',
            index=models.Index(fields=['version', 'language'], name='certification_version_lang_idx'),
        ),
        migrations.AddConstraint(
            model_name='adequacyreport',
            constraint=models.CheckConstraint(condition=models.Q(('risk_tier__in', [1, 2, 3])), name='adequacy_risk_tier_1_to_3'),
        ),
        migrations.AddConstraint(
            model_name='adequacyreport',
            constraint=models.CheckConstraint(condition=models.Q(('mutants_total', django.db.models.expressions.CombinedExpression(django.db.models.expressions.CombinedExpression(django.db.models.expressions.CombinedExpression(models.F('mutants_killed'), '+', models.F('mutants_survived')), '+', models.F('mutants_equivalent')), '+', models.F('mutants_unmeasured')))), name='adequacy_mutant_counts_add_up'),
        ),
        migrations.AddConstraint(
            model_name='questionversionartifact',
            constraint=models.UniqueConstraint(fields=('version', 'role', 'language'), name='version_artifact_role_unique'),
        ),
        migrations.RunSQL(APPEND_ONLY, DROP_APPEND_ONLY),
        migrations.RunSQL(ORACLE_APPEND_ONLY_V3, ORACLE_APPEND_ONLY_V2),
    ]
