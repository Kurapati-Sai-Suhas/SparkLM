"""
QP-G96 review P-01 (written by the independent reviewer, adopted by the
lead): hidden-material isolation on the canonical served path for EVERY
language. After the full chain, NextProblem and a graded Submit response
contain no harness line and no non-starter reference line. The QP-G91
`leaked` helper covered Python only. MOCKED / TESTED LOCALLY.
"""
import json

import pytest

import groups.coding_views as coding_views
from groups import certification, question_versions
from groups import test_qpg96_pipeline_lifecycle as lc
from groups.test_qpg90_canonical_lifecycle import REFERENCES

people = lc.people
question = lc.question
fake = lc.fake
judge0_env = lc.judge0_env
local = lc.local
no_network = lc.no_network
learner = lc.learner
client = lc.client


def harness_marks(version, language):
    harness = question_versions.version_artifact(version, "harness",
                                                 language) or ""
    return [line.strip() for line in harness.splitlines()
            if len(line.strip()) > 25 and "{user_code}" not in line
            and "user_code" not in line]


@pytest.mark.parametrize("language", lc.FIVE)
@pytest.mark.django_db
def test_no_harness_or_reference_in_any_served_response(
        question, people, tmp_path, fake, monkeypatch, client, learner,
        language):
    version, _run = lc.full_chain(question, people, tmp_path, language)
    marks = harness_marks(version, language)
    assert marks, f"{language}: no harness artifact to check"
    ref_lines = [l.strip() for l in REFERENCES[language].splitlines()
                 if len(l.strip()) > 20]
    monkeypatch.setenv(lc.FLAG, "on")
    bodies = [lc._serving.next_problem(client, question).data]
    monkeypatch.setattr(coding_views, "_run_on_judge0",
                        certification.LocalRunner())
    bodies.append(lc._serving.submit(client, question, language=language,
                                     code=lc.WRONG[language]).data)
    text = json.dumps(bodies, default=str)
    assert [m for m in marks if m in text] == [], language
    starter = question_versions.version_artifact(version, "starter",
                                                 language) or ""
    secret_ref = [m for m in ref_lines if m not in starter]
    assert secret_ref, language
    assert [m for m in secret_ref if m in text] == [], language
