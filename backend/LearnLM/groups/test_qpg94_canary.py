"""
QP-G94 task 5: the non-production canonical CANARY, verified end to end,
and the complete Judge0 budget measured by MOCKED dry runs.

The canary is the QP-G90 `countMatches` question: 12 cases with non-default
answers (expected 0 appears but is not the only answer), the int32 extremes
2147483647 and -2147483648, and the empty list; one approved reference per
language (`quality/canary/qpg94_countmatches_references.json`) and a
reviewed 5-mutant quality-gate file
(`quality/canary/qpg94_countmatches_mutants_python.json`).

Each language is certified on the labelled LOCAL STAND-IN (adapter evidence,
never eligible) AND on the mocked Judge0 (`FakeJudge0`: the Judge0 wire
format, submissions executed by the local toolchains). The canonical Oracle
and the quality gate then run on the mocked Judge0, and every request is
counted: those counts are the budget table in docs/JUDGE0_RUNNER.md. No
network (`requests` is a tripwire); nothing here is Judge0 evidence.
"""

import json
import pathlib
from io import StringIO

import pytest
from django.conf import settings
from django.core.management import call_command

from groups import certification
from groups import judge0_certification as j0
from groups import judge0_ledger as jl
from groups import question_versions
from groups import trust_derivation as td
from groups.models import LanguageCertification, OracleExecution, QualityRun
from groups import test_qpg90_canonical_lifecycle as _p5
from groups import test_qpg91_judge0_certify as _c
from groups.test_qpg90_canonical_lifecycle import (
    CASES, REFERENCES, add_reference, record, spec_json, toolchain_blocker,
)

people = _c.people
question = _c.question
judge0_env = _c.judge0_env
local = _c.local
fake = _c.fake
no_network = _c.no_network

CANARY = pathlib.Path(settings.BASE_DIR) / "quality" / "canary"
FIVE = ("python", "javascript", "java", "c", "cpp")

#: The budget table (docs/JUDGE0_RUNNER.md), pinned to the code.
CERT_PER_LANGUAGE = 36            # 12 ROUND_TRIP + 12 stub + 12 reference
ORACLE = 24                       # 12 cases x 2 runs, reference language
GATE_WORST = 5 * (12 + 1)         # mutants x (cases + 1 timeout confirm)
METADATA_PER_RUN = 3              # /about, /config_info, /languages/{id}
RESERVE = {"certify": 4, "oracle": 4, "gate": 5}
MAX_SUBMISSIONS = {"certify": CERT_PER_LANGUAGE + RESERVE["certify"],
                   "oracle": ORACLE + RESERVE["oracle"],
                   "gate": GATE_WORST + RESERVE["gate"]}
PRICE = 0.0017


@pytest.fixture(autouse=True)
def default_limits(monkeypatch):
    for name in ("JUDGE0_CPU_TIME_LIMIT", "JUDGE0_MEMORY_LIMIT"):
        monkeypatch.delenv(name, raising=False)


def _load(name):
    return json.loads((CANARY / name).read_text(encoding="utf-8"))


def canary_mutants(tmp_path, question):
    data = _load("qpg94_countmatches_mutants_python.json")
    data["question"] = question.pk
    path = tmp_path / "canary-mutants.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# ═════════════════════════════════════════════════════════════
# The canary fixtures are exactly the reviewed lifecycle question
# ═════════════════════════════════════════════════════════════

def test_the_canary_spec_is_the_lifecycle_spec():
    assert _load("qpg94_countmatches_spec.json") == spec_json()
    assert _load("qpg94_countmatches_references.json")["references"] == \
        REFERENCES


def test_the_canary_has_non_default_answers_extremes_and_an_empty_list():
    expected = [e for _n, _t, e in CASES]
    assert len(CASES) == 12
    assert 0 in expected and len(set(expected)) >= 4
    values = {x for nums, target, _e in CASES for x in nums + [target]}
    assert {2147483647, -2147483648} <= values
    assert any(nums == [] for nums, _t, _e in CASES)


def test_the_mutant_file_is_reviewed_and_names_no_question():
    data = _load("qpg94_countmatches_mutants_python.json")
    assert data["question"] == 0          # the operator sets the canary id
    tiers = [m["tier"] for m in data["mutants"]]
    assert len(tiers) == 5 and 1 in tiers and 2 in tiers
    assert {m["language"] for m in data["mutants"]} == {"python"}
    assert all(m["description"] for m in data["mutants"])


# ═════════════════════════════════════════════════════════════
# Five languages: stand-in and mocked Judge0, reference parity
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("language", FIVE)
@pytest.mark.django_db
def test_the_canary_certifies_on_the_standin_and_the_mocked_judge0(
        question, people, tmp_path, fake, language):
    blocker = toolchain_blocker(language)
    if blocker:
        pytest.fail(f"{language} NOT exercised: {blocker}")
    version = record(question, people, tmp_path)
    add_reference(question, people, language)

    _p5.certify(version, people, language)                  # stand-in
    standin = LanguageCertification.objects.get(
        version=version, language=language,
        runtime_identity__provider=certification.STANDIN_PROVIDER)
    assert standin.verdict == "PASS", standin.blockers

    plan = j0.planned_submissions(version, language,
                                  question_versions.spec_for(version)[0])
    assert plan["submissions"] == CERT_PER_LANGUAGE
    metadata = fake.count("GET", "metadata")
    _c.certify_judge0(version, people, "--max-submissions",
                      str(MAX_SUBMISSIONS["certify"]), "--record",
                      language=language)
    header = LanguageCertification.objects.filter(
        version=version, language=language).exclude(
        runtime_identity__provider=certification.STANDIN_PROVIDER).get()
    assert header.verdict == "PASS", header.blockers
    assert header.reference_id is not None           # reference parity
    assert set(header.probe_counts) >= {"LANGUAGE_REFERENCE:PASS"}
    assert fake.posts == CERT_PER_LANGUAGE
    assert fake.count("GET", "metadata") - metadata == METADATA_PER_RUN
    assert CERT_PER_LANGUAGE <= fake.polls <= \
        CERT_PER_LANGUAGE * j0.POLL_MAX_ATTEMPTS
    run = jl.Judge0LedgerRun.objects.get(purpose="CERTIFY")
    assert jl.Ledger(run).possibly_billed() == CERT_PER_LANGUAGE
    assert td.derive(version, language)[
        "language_certification"].state == td.CERTIFIED


# ═════════════════════════════════════════════════════════════
# Oracle and quality gate on the mocked Judge0: the measured budget
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_canary_oracle_and_gate_measure_the_budget(question, people,
                                                       tmp_path, fake):
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    _c.certify_judge0(version, people, "--max-submissions",
                      str(MAX_SUBMISSIONS["certify"]), "--record")
    assert fake.posts == CERT_PER_LANGUAGE

    posts, metadata = fake.posts, fake.count("GET", "metadata")
    call_command("oracle_execute", "--version", str(version.pk), "--runner",
                 "judge0", "--execute", "--operator",
                 people["author"].username, "--max-submissions",
                 str(MAX_SUBMISSIONS["oracle"]), stdout=StringIO())
    assert fake.posts - posts == ORACLE
    assert fake.count("GET", "metadata") - metadata == METADATA_PER_RUN
    assert OracleExecution.objects.filter(
        question_version=version, status="SUCCESS").count() == ORACLE

    posts, metadata = fake.posts, fake.count("GET", "metadata")
    call_command("quality_gate", "--version", str(version.pk), "--spec",
                 str(canary_mutants(tmp_path, question)), "--operator",
                 people["author"].username, "--runner", "judge0", "--record",
                 "--confirm", "--max-submissions",
                 str(MAX_SUBMISSIONS["gate"]), stdout=StringIO())
    gate_posts = fake.posts - posts
    run = QualityRun.objects.get(question_version=version)
    assert run.verdict == "PASS", run.blockers
    assert {r["outcome"] for r in run.mutant_results} == {"KILLED"}
    # Each mutant stops at its first kill: c01 x3, c06, c07.
    assert gate_posts == 1 + 6 + 7 + 1 + 1
    assert gate_posts <= GATE_WORST
    assert fake.count("GET", "metadata") - metadata == METADATA_PER_RUN
    ledger = jl.Judge0LedgerRun.objects.get(purpose="QUALITY_GATE")
    assert jl.Ledger(ledger).possibly_billed() == gate_posts


def test_the_budget_table_is_the_one_documented():
    total_plan = 5 * CERT_PER_LANGUAGE + ORACLE + GATE_WORST
    worst = 5 * MAX_SUBMISSIONS["certify"] + MAX_SUBMISSIONS["oracle"] + \
        MAX_SUBMISSIONS["gate"]
    assert (total_plan, worst) == (269, 298)
    doc = (pathlib.Path(settings.BASE_DIR).parents[1] / "docs" /
           "JUDGE0_RUNNER.md").read_text(encoding="utf-8")
    for needle in ("--max-submissions 40", "--max-submissions 28",
                   "--max-submissions 70", "269", "298",
                   f"${total_plan * PRICE:.2f}", f"${worst * PRICE:.2f}"):
        assert needle in doc, needle
