"""
Evidence guards at the database layer (QP-G88, independent review of QP-G87).

ADDITIVE in effect. No table, column or row is created or removed; no
existing row is rewritten. Every operation either refuses a future write the
code already refuses, or bumps a default.

    F-06  QualityRun and QuestionReview are append-only in the DATABASE, not
          just in `save()`: `QuerySet.update()`, `bulk_update` and raw SQL
          rewrote a review's decision and a run's numbers (review probe P04).
    F-05  an approval's evidence must be consistent with itself: the review
          it names is of the same question, by the account recorded as
          reviewer, an ACCEPT of exactly the approved digest, citing the same
          quality run — so a self-reviewed approval is no longer storable
          (probe P03). A review's run must measure the review's question.
    F-14  a REJECT's findings may not be whitespace only (probe P06).
    F-07  the quality-run binding is version 2 (raw stdin bound as well).

What it does NOT cover, stated so nobody assumes it does:

* TRUNCATE. Row triggers do not fire on it. It needs table ownership or the
  TRUNCATE privilege, which no application role holds; that is a privilege
  boundary, recorded in the register.
* Later UPDATEs of a QuestionApproval. Its append-only rule (only the
  promotion stamp may be added) is still enforced by `save()` alone, as it
  has been since 0042. The F-05 trigger checks the evidence when the
  approval is CREATED. Recorded in the register as an open item.

REVERSING this migration (F-11) is refused while any QualityRun or
QuestionReview row exists. Removing these guards loses no data by itself,
but every reversal past this point continues into 0055, which DROPS both
tables: recorded runs and reviews would be gone for good and every bound
approval orphaned. On a database with no evidence, reversal works as before.
To discard evidence deliberately, export it first and remove it as the
table owner — an explicit act, never a side effect of `migrate`.
"""

from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def refuse_reversal_while_evidence_exists(apps, schema_editor):
    """The reverse of the last operation, so it runs FIRST on reversal."""
    alias = schema_editor.connection.alias
    runs = apps.get_model("groups", "QualityRun").objects.using(alias).count()
    reviews = apps.get_model("groups", "QuestionReview").objects.using(
        alias).count()
    if runs or reviews:
        raise IrreversibleError(
            f"refusing to reverse 0056_qpg88_evidence_guards: this database "
            f"holds {runs} quality run(s) and {reviews} review(s). Reversing "
            f"past 0055 drops them unrecoverably and orphans every bound "
            f"approval (QP-G88, review finding F-11). Export the evidence and "
            f"remove it deliberately first.")

#: ERRCODE 23514 (check_violation), as in 0041: the refusal surfaces as
#: Django's IntegrityError, exactly like the CHECK constraints beside it.
APPEND_ONLY = """
CREATE OR REPLACE FUNCTION groups_evidence_append_only()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only: it records a past event. Record a '
                    'new row instead of editing this one (attempted % on '
                    'row %)', TG_TABLE_NAME, TG_OP, OLD.id
          USING ERRCODE = '23514';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER groups_qualityrun_append_only_trg
BEFORE UPDATE OR DELETE ON groups_qualityrun
FOR EACH ROW EXECUTE FUNCTION groups_evidence_append_only();

CREATE TRIGGER groups_questionreview_append_only_trg
BEFORE UPDATE OR DELETE ON groups_questionreview
FOR EACH ROW EXECUTE FUNCTION groups_evidence_append_only();
"""

DROP_APPEND_ONLY = """
DROP TRIGGER IF EXISTS groups_questionreview_append_only_trg
    ON groups_questionreview;
DROP TRIGGER IF EXISTS groups_qualityrun_append_only_trg
    ON groups_qualityrun;
DROP FUNCTION IF EXISTS groups_evidence_append_only();
"""

#: A review cites a quality run of ITS OWN question. A CHECK cannot span two
#: tables, so — as for OracleExecution's ownership in 0041 — a trigger.
REVIEW_OWNERSHIP = """
CREATE OR REPLACE FUNCTION groups_questionreview_run_owner()
RETURNS trigger AS $$
DECLARE
    run_question integer;
BEGIN
    SELECT question_id INTO run_question
      FROM groups_qualityrun WHERE id = NEW.quality_run_id;
    IF run_question IS DISTINCT FROM NEW.question_id THEN
        RAISE EXCEPTION 'review of question % cites quality run %, which '
                        'measured question %', NEW.question_id,
                        NEW.quality_run_id, run_question
              USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER groups_questionreview_run_owner_trg
BEFORE INSERT ON groups_questionreview
FOR EACH ROW EXECUTE FUNCTION groups_questionreview_run_owner();
"""

DROP_REVIEW_OWNERSHIP = """
DROP TRIGGER IF EXISTS groups_questionreview_run_owner_trg
    ON groups_questionreview;
DROP FUNCTION IF EXISTS groups_questionreview_run_owner();
"""

#: The approval's evidence, checked when the approval is created. A
#: pre-QP-G87 approval names no review and no run, and is left to the code,
#: which refuses it at promotion and publication (fail closed).
APPROVAL_EVIDENCE = """
CREATE OR REPLACE FUNCTION groups_questionapproval_evidence()
RETURNS trigger AS $$
DECLARE
    review_row groups_questionreview%ROWTYPE;
    run_question integer;
BEGIN
    IF NEW.quality_run_id IS NOT NULL THEN
        SELECT question_id INTO run_question
          FROM groups_qualityrun WHERE id = NEW.quality_run_id;
        IF run_question IS DISTINCT FROM NEW.question_id THEN
            RAISE EXCEPTION 'approval of question % cites quality run %, '
                            'which measured question %', NEW.question_id,
                            NEW.quality_run_id, run_question
                  USING ERRCODE = '23514';
        END IF;
    END IF;

    IF NEW.review_id IS NOT NULL THEN
        SELECT * INTO review_row
          FROM groups_questionreview WHERE id = NEW.review_id;
        IF review_row.question_id IS DISTINCT FROM NEW.question_id THEN
            RAISE EXCEPTION 'approval of question % names review %, which is '
                            'of question %', NEW.question_id, NEW.review_id,
                            review_row.question_id
                  USING ERRCODE = '23514';
        END IF;
        IF review_row.reviewer_id IS DISTINCT FROM NEW.reviewed_by_id THEN
            RAISE EXCEPTION 'approval records user % as reviewer, but review '
                            '% was recorded by user %', NEW.reviewed_by_id,
                            NEW.review_id, review_row.reviewer_id
                  USING ERRCODE = '23514';
        END IF;
        IF review_row.decision IS DISTINCT FROM 'ACCEPT' THEN
            RAISE EXCEPTION 'approval names review %, which is a %',
                            NEW.review_id, review_row.decision
                  USING ERRCODE = '23514';
        END IF;
        IF review_row.artifact_digest IS DISTINCT FROM NEW.artifact_digest THEN
            RAISE EXCEPTION 'approval of artifact % names review %, which '
                            'reviewed artifact %', NEW.artifact_digest,
                            NEW.review_id, review_row.artifact_digest
                  USING ERRCODE = '23514';
        END IF;
        IF review_row.quality_run_id IS DISTINCT FROM NEW.quality_run_id THEN
            RAISE EXCEPTION 'approval cites quality run %, but review % '
                            'reviewed quality run %', NEW.quality_run_id,
                            NEW.review_id, review_row.quality_run_id
                  USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER groups_questionapproval_evidence_trg
BEFORE INSERT ON groups_questionapproval
FOR EACH ROW EXECUTE FUNCTION groups_questionapproval_evidence();
"""

DROP_APPROVAL_EVIDENCE = """
DROP TRIGGER IF EXISTS groups_questionapproval_evidence_trg
    ON groups_questionapproval;
DROP FUNCTION IF EXISTS groups_questionapproval_evidence();
"""


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0055_quality_run_question_review"),
    ]

    operations = [
        migrations.AlterField(
            model_name="qualityrun",
            name="binding_version",
            field=models.PositiveSmallIntegerField(default=2),
        ),
        migrations.RemoveConstraint(
            model_name="questionreview",
            name="review_rejection_has_findings",
        ),
        migrations.AddConstraint(
            model_name="questionreview",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("decision", "REJECT"), ("findings__regex", "^\\s*$"),
                    _negated=True),
                name="review_rejection_has_findings"),
        ),
        migrations.RunSQL(APPEND_ONLY, DROP_APPEND_ONLY),
        migrations.RunSQL(REVIEW_OWNERSHIP, DROP_REVIEW_OWNERSHIP),
        migrations.RunSQL(APPROVAL_EVIDENCE, DROP_APPROVAL_EVIDENCE),
        # LAST, so its reverse runs first and refuses before anything is
        # dropped (F-11).
        migrations.RunPython(migrations.RunPython.noop,
                             refuse_reversal_while_evidence_exists),
    ]
