"""
Reverse guard on D-core evidence (QP-G90, GR-125).

`0059_merge_qpg88_dcore` refuses a reversal while QP-G87/QP-G88 evidence
(QualityRun, QuestionReview) exists. D-core's own reverses carry no data
guard, so on a database with no quality run or review, `migrate groups 0059`
or any lower target dropped every D-core table and column below without a
word (QP-G89, Agent E M5).

FORWARD: nothing. No row, table, column, trigger or constraint changes.

REVERSE: refused (IrreversibleError) while ANY row of D-core evidence
exists. Every backward plan that reaches a D-core migration unapplies this
node first — it is the leaf, and 0059 and 0060 sit between it and the
D-core chain — so the census below runs before anything is dropped, in the
same position as 0059's guard. The refusal is conservative: it also refuses
`migrate groups 0060` and `migrate groups 0059`, which by themselves drop no
D-core data, because a RunPython reverse cannot see the target of the plan.
Unapplying only this node while evidence exists therefore needs `--fake`: a
deliberate act, never a side effect of `migrate`. No production reversal is
authorized.

WHAT IS EVIDENCE — derived from the operations of 0055_dcore_phase0_safety,
0056_dcore_phase1_execution_provenance, 0057_dcore_phase3_versions_and_
evidence, 0058_dcore_audit_integrity_guards and 0060_educational_review_
checks (a test re-derives it and fails if a table or column is missing):

  * every table those migrations CREATE — reversing the creating migration
    DROPs the table, so every row is lost (`GUARDED_TABLES`);
  * every column they ADD to a table that existed before D-core — reversing
    DROPs the column, so a row loses that value (`GUARDED_COLUMNS`). A row
    whose D-core columns are all empty (NULL, or '' for `source_class`) is a
    legacy row: the reversal drops nothing recorded on it, so legacy
    submissions and Oracle rows do NOT block.

Deliberately NOT guarded, because a reversal destroys no data there:

  * 0055's AlterFields (PROTECT foreign keys; RETIRED and memory_limit
    choices) are state-only: no SQL, the rows and their values stay. A
    RETIRED question stays RETIRED after a reversal — only the code that
    understands it is gone;
  * the RunSQL triggers and functions of 0055–0058 and the CHECKs of 0060
    are protections, not data; reversing removes the protection and keeps
    the rows (recorded as a risk in the QP-G90 report, not a data loss).
"""

from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError
from django.db.models import Q

#: (model, why its rows are evidence). Each table is created by a D-core
#: migration; reversing that migration drops the table.
GUARDED_TABLES = (
    ("executionfailure",
     "0055: provider faults observed while grading (Submit, Run, agent "
     "grade), kept out of learner results; the only record that an "
     "execution failed rather than the learner"),
    ("submissionidempotencykey",
     "0055: the claim and stored response of each submit request; it is "
     "what makes a retried submit return the original result instead of "
     "grading twice"),
    ("runtimeidentity",
     "0056: content-addressed, append-only identity of the runtime that "
     "produced a submission or Oracle output; referenced by submissions, "
     "failures, Oracle rows and certification evidence"),
    ("runtimeobservation",
     "0056: append-only observations of a runtime identity (the metadata "
     "probe); the history behind each identity's assurance"),
    ("artifact",
     "0057: content-addressed, append-only artifacts (statement, starter, "
     "harness, reference, legacy snapshots) that question versions are "
     "made of"),
    ("questionversion",
     "0057: append-only question versions with manifest and lineage; what "
     "submissions, Oracle rows and every review or certification name"),
    ("questionversionartifact",
     "0057: append-only links binding a version to exactly its manifest's "
     "artifacts (audit F6); without them a version cannot be rebuilt"),
    ("certificationevidence",
     "0057: append-only per-language certification probes (round trip, "
     "negative probe, starter compile, reference) for a version"),
    ("adequacyreport",
     "0057: append-only mutation-adequacy verdicts for a version"),
    ("educationalreview",
     "0057 (+0060 CHECKs): append-only human educational judgements "
     "(ACCEPT/REVISE/REJECT) on a version; cannot be re-derived"),
)

#: (model, column, its empty value, why). Each column is added by a D-core
#: migration to a table that existed before D-core; reversing drops it.
GUARDED_COLUMNS = (
    ("codesubmission", "case_results", None,
     "0056: per-case outcomes of a graded submission (provenance v1)"),
    ("codesubmission", "execution_assurance", None,
     "0056: assurance of the runtime that graded the submission"),
    ("codesubmission", "execution_attributable", None,
     "0056: whether the result is attributable to a known runtime"),
    ("codesubmission", "harness_digest", None,
     "0056: digest of the harness that graded the submission"),
    ("codesubmission", "harness_generator_digest", None,
     "0056: digest of the generator that produced that harness"),
    ("codesubmission", "limits", None,
     "0056: the execution limits in force when it was graded"),
    ("codesubmission", "provenance_version", None,
     "0056: provenance schema version; NULL marks a legacy row"),
    ("codesubmission", "question_content_digest", None,
     "0056: digest of the graded question content at grading time"),
    ("codesubmission", "runtime_identity", None,
     "0056: the runtime identity that produced the result"),
    ("codesubmission", "question_version", None,
     "0057: the exact question version the submission was graded on"),
    ("oracleexecution", "runtime_identity", None,
     "0056: runtime identity of an Oracle execution; append-only, so it "
     "could never be recorded again for that row"),
    ("oracleexecution", "question_version", None,
     "0057: the question version an Oracle execution is evidence for"),
    ("oracleexecution", "source_class", "",
     "0057: independence class of the Oracle source (H/B/P/M/C/L); blank "
     "for legacy rows, which recorded none"),
)


def _column_present(field, empty):
    """Q for 'this row holds a D-core value in `field`'."""
    if empty is None:
        return Q(**{f"{field}__isnull": False})
    return ~Q(**{field: empty}) & Q(**{f"{field}__isnull": False})


def dcore_evidence_counts(apps, alias):
    """{label: rows} for every guarded table and column, read on `alias`."""
    counts = {}
    for model_name, _why in GUARDED_TABLES:
        model = apps.get_model("groups", model_name)
        counts[model_name] = model._base_manager.using(alias).count()
    for model_name, field, empty, _why in GUARDED_COLUMNS:
        model = apps.get_model("groups", model_name)
        counts[f"{model_name}.{field}"] = (
            model._base_manager.using(alias)
            .filter(_column_present(field, empty)).count())
    return counts


def refuse_reversal_while_dcore_evidence_exists(apps, schema_editor):
    """The reverse of this node: refuses before any D-core reverse runs."""
    counts = dcore_evidence_counts(apps, schema_editor.connection.alias)
    held = {label: rows for label, rows in counts.items() if rows}
    if held:
        detail = ", ".join(f"{label}={rows}" for label, rows in held.items())
        raise IrreversibleError(
            f"refusing to reverse 0061_dcore_reverse_guard: this database "
            f"holds D-core evidence that unapplying the D-core migrations "
            f"would drop ({detail}). Export it and remove it deliberately "
            f"first; to unapply only this node, use --fake (QP-G90, GR-125).")


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0060_educational_review_checks"),
    ]

    operations = [
        migrations.RunPython(migrations.RunPython.noop,
                             refuse_reversal_while_dcore_evidence_exists),
    ]
