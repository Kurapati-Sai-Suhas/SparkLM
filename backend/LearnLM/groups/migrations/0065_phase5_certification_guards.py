"""
QP-G90 Phase 5 guards (S2) + GR-115 publication/educational serialization.

RunSQL (each reversible) and one reverse guard:

1. Append-only at the database for `groups_languagecertification` and
   `groups_versionactivation`, reusing 0056's `groups_dcore_append_only()`.
2. OracleExecution append-only trigger v4: `case_id` joins the immutable
   columns (a run cannot be re-attributed to another canonical case).
3. Version <-> question cross-links (0058 pattern, reusing
   `groups_version_of_same_question()`): QualityRun, QuestionReview,
   QuestionApproval and VersionActivation may only name a version of their
   OWN question.
4. LanguageCertification: the runtime identity must be of the certified
   language (0058 `groups_certification_runtime_language()` reused).
5. GR-115 race guard. Publication and promotion take
   `pg_advisory_xact_lock(47033, version_id)` before re-reading educational
   reviews; every EducationalReview INSERT takes the SAME lock in a BEFORE
   INSERT trigger. A REJECT/REVISE therefore either commits before the
   publisher re-reads (and blocks it) or waits until publication commits.
   A row lock (FOR UPDATE / FOR SHARE) on the version would require UPDATE
   privilege on an append-only table, which no publication role may hold
   (GR-113), so an advisory lock is used. It needs no privilege.
6. Operator identity (GR-106) on the new actor columns, reusing 0062's
   `groups_operator_identity_check()` (inert unless enforcement is on).
7. Reverse guard (GR-125 shape, extending 0061 to the Phase 5 tables and
   columns): reversing below this node refuses while any of them holds a
   row, because unapplying 0064 would DROP them.
"""

from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError
from django.db.models import Q

#: Advisory-lock namespace shared by `question_status --to PUBLISHED`,
#: `question_promote` and the EducationalReview insert trigger.
EDUCATIONAL_LOCK_NAMESPACE = 47033

APPEND_ONLY_TABLES = ("groups_languagecertification",
                      "groups_versionactivation")

APPEND_ONLY = "\n".join(
    f"CREATE TRIGGER {table}_append_only_trg BEFORE UPDATE OR DELETE ON "
    f"{table} FOR EACH ROW EXECUTE FUNCTION groups_dcore_append_only();"
    for table in APPEND_ONLY_TABLES)

DROP_APPEND_ONLY = "\n".join(
    f"DROP TRIGGER IF EXISTS {table}_append_only_trg ON {table};"
    for table in APPEND_ONLY_TABLES)

ORACLE_APPEND_ONLY_V4 = """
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
    OR NEW.case_id                     IS DISTINCT FROM OLD.case_id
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

#: The 0057 body (v3), for reversal.
ORACLE_APPEND_ONLY_V3 = "\n".join(
    line for line in ORACLE_APPEND_ONLY_V4.split("\n")
    if "NEW.case_id" not in line)

#: Tables whose version column is `question_version_id` (the 0058 function
#: reads that name); VersionActivation's is `version_id` and has its own.
CROSS_LINK_TABLES = ("groups_qualityrun", "groups_questionreview",
                     "groups_questionapproval")

CROSS_LINKS = "\n".join(
    f"CREATE TRIGGER {table}_version_question_trg BEFORE INSERT ON {table} "
    f"FOR EACH ROW EXECUTE FUNCTION groups_version_of_same_question();"
    for table in CROSS_LINK_TABLES) + """
CREATE OR REPLACE FUNCTION groups_versionactivation_question_link()
RETURNS trigger AS $$
BEGIN
    IF NEW.version_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM groups_questionversion v
         WHERE v.id = NEW.version_id AND v.question_id = NEW.question_id) THEN
        RAISE EXCEPTION 'activation of question % names version % of a '
                        'different question', NEW.question_id, NEW.version_id
              USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER groups_versionactivation_question_link_trg
BEFORE INSERT ON groups_versionactivation
FOR EACH ROW EXECUTE FUNCTION groups_versionactivation_question_link();
CREATE TRIGGER groups_languagecertification_runtime_language_trg
BEFORE INSERT ON groups_languagecertification
FOR EACH ROW EXECUTE FUNCTION groups_certification_runtime_language();
"""

DROP_CROSS_LINKS = "\n".join(
    f"DROP TRIGGER IF EXISTS {table}_version_question_trg ON {table};"
    for table in CROSS_LINK_TABLES) + """
DROP TRIGGER IF EXISTS groups_versionactivation_question_link_trg
    ON groups_versionactivation;
DROP FUNCTION IF EXISTS groups_versionactivation_question_link();
DROP TRIGGER IF EXISTS groups_languagecertification_runtime_language_trg
    ON groups_languagecertification;
"""

EDUCATIONAL_LOCK = f"""
CREATE OR REPLACE FUNCTION groups_educationalreview_version_lock()
RETURNS trigger AS $$
BEGIN
    PERFORM pg_advisory_xact_lock({EDUCATIONAL_LOCK_NAMESPACE},
                                  NEW.version_id::integer);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER groups_educationalreview_version_lock_trg
BEFORE INSERT ON groups_educationalreview
FOR EACH ROW EXECUTE FUNCTION groups_educationalreview_version_lock();
"""

DROP_EDUCATIONAL_LOCK = """
DROP TRIGGER IF EXISTS groups_educationalreview_version_lock_trg
    ON groups_educationalreview;
DROP FUNCTION IF EXISTS groups_educationalreview_version_lock();
"""

IDENTITY_GUARDED = (("groups_languagecertification", "recorded_by_id"),
                    ("groups_versionactivation", "activated_by_id"))

IDENTITY = "\n".join(
    f"CREATE TRIGGER {table}_{column}_insert_identity_trg BEFORE INSERT ON "
    f"{table} FOR EACH ROW EXECUTE FUNCTION "
    f"groups_operator_identity_check('{column}');"
    for table, column in IDENTITY_GUARDED)

DROP_IDENTITY = "\n".join(
    f"DROP TRIGGER IF EXISTS {table}_{column}_insert_identity_trg ON {table};"
    for table, column in IDENTITY_GUARDED)

#: (model, why). Tables created by 0064: reversing 0064 drops them.
GUARDED_TABLES = (
    ("languagecertification",
     "0064: append-only certification headers (digests, verdict, runtime)"),
    ("versionactivation",
     "0064: append-only record of which version was made current, by whom"),
)

#: (model, column, empty value, why). Columns 0064 adds to existing tables.
GUARDED_COLUMNS = (
    ("qualityrun", "question_version", None,
     "0064: the version a quality run measured (GR-115)"),
    ("questionreview", "question_version", None,
     "0064: the version a technical review covered (GR-115)"),
    ("questionapproval", "question_version", None,
     "0064: the exact version an approval vouches for (GR-115)"),
    ("oracleexecution", "case_id", "",
     "0064: the canonical case an Oracle run answered"),
)


def phase5_evidence_counts(apps, alias):
    counts = {}
    for model_name, _why in GUARDED_TABLES:
        model = apps.get_model("groups", model_name)
        counts[model_name] = model._base_manager.using(alias).count()
    for model_name, field, empty, _why in GUARDED_COLUMNS:
        model = apps.get_model("groups", model_name)
        present = (Q(**{f"{field}__isnull": False}) if empty is None
                   else ~Q(**{field: empty}) & Q(**{f"{field}__isnull": False}))
        counts[f"{model_name}.{field}"] = (
            model._base_manager.using(alias).filter(present).count())
    return counts


def refuse_reversal_while_phase5_evidence_exists(apps, schema_editor):
    counts = phase5_evidence_counts(apps, schema_editor.connection.alias)
    held = {label: rows for label, rows in counts.items() if rows}
    if held:
        detail = ", ".join(f"{label}={rows}" for label, rows in held.items())
        raise IrreversibleError(
            f"refusing to reverse 0065_phase5_certification_guards: this "
            f"database holds Phase 5 / GR-115 evidence that unapplying 0064 "
            f"would drop ({detail}). Export it and remove it deliberately "
            f"first; to unapply only this node, use --fake (QP-G90).")


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0064_phase5_certification_schema"),
    ]

    operations = [
        migrations.RunSQL(APPEND_ONLY, DROP_APPEND_ONLY),
        migrations.RunSQL(ORACLE_APPEND_ONLY_V4, ORACLE_APPEND_ONLY_V3),
        migrations.RunSQL(CROSS_LINKS, DROP_CROSS_LINKS),
        migrations.RunSQL(EDUCATIONAL_LOCK, DROP_EDUCATIONAL_LOCK),
        migrations.RunSQL(IDENTITY, DROP_IDENTITY),
        migrations.RunPython(migrations.RunPython.noop,
                             refuse_reversal_while_phase5_evidence_exists),
    ]
