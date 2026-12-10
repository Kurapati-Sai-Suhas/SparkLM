"""
EducationalReview CHECKs (QP-G89, Agent D).

D-core's `EducationalReview` had no database check on its decision and no
rule that a REVISE or REJECT carries a reason — the two protections QP-G87/
QP-G88 gave `QuestionReview` (`review_decision_is_known`,
`review_rejection_has_findings`, F-14). Its append-only trigger already
exists (`groups_educationalreview_append_only_trg`, 0057), so none is added.

The table is empty on every database (no code writes it before D-core Phase
5), so these constraints validate no existing row and change no data.
Reversible: reversing drops the two constraints and nothing else.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0059_merge_qpg88_dcore"),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="educationalreview",
            constraint=models.CheckConstraint(
                condition=models.Q(("decision__in", ["ACCEPT", "REVISE",
                                                     "REJECT"])),
                name="educational_review_decision_is_known"),
        ),
        migrations.AddConstraint(
            model_name="educationalreview",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("decision__in", ["REVISE", "REJECT"]),
                    ("notes__regex", "^\\s*$"),
                    _negated=True),
                name="educational_review_revise_or_reject_has_notes"),
        ),
    ]
