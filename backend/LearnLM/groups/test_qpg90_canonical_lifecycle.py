"""
QP-G90 Phase 5 (S1-S6, S9): one canonical question through the real
commands, certified per language on a LABELLED LOCAL STAND-IN runtime.

Local execution is adapter evidence (provider `local-standin`, assurance
UNKNOWN): certification may be CERTIFIED, eligibility is always NOT_ELIGIBLE,
and nothing here is Judge0 certification. Local toolchains (2026-12-10):
Python 3.12.10, Node 24.15, JDK 21 (--release 13), GCC/G++ 16.1 MinGW
(-std=gnu11 / gnu++14); Judge0's recorded profile is Python 3.11.2,
Node 12.14, OpenJDK 13, GCC 9.2 (Linux). Each language is its own test so
one language's blocker never hides another's result.
"""

import inspect
import json
import shutil
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from groups import authoring_evidence, canonical_grading, certification
from groups import trust_derivation as td
from groups.canonical import bindings
from groups.canonical import spec as sp
from groups.models import (
    CertificationEvidence, CodingPortal, EducationalReview,
    LanguageCertification, OracleExecution, Question, QuestionVersion,
    ReferenceSolution, RuntimeIdentity, Topic,
)

CASES = [  # (nums, target, expected) — expected 0 appears, but not only 0
    ([1, 2, 1], 1, 2), ([], 5, 0), ([7], 7, 1), ([3, 3, 3, 3], 3, 4),
    ([1, 2, 3], 4, 0), ([-1, -1, 2], -1, 2), ([2147483647], 2147483647, 1),
    ([-2147483648, 0], 0, 1), ([5, 4, 5, 4, 5], 5, 3), ([9, 8, 7], 8, 1),
    ([0, 0], 0, 2), ([10, 20, 30, 10], 10, 2),
]


def spec_json(cases=CASES, narrative="Count how many entries equal target."):
    return {
        "spec_version": 1,
        "kind": {"kind": "function", "signature": {
            "name": "countMatches",
            "params": [{"name": "nums", "type": "list<int32>"},
                       {"name": "target", "type": "int32"}],
            "returns": "int32"}},
        "comparator": {"kind": "exact"}, "output_order": "ordered",
        "constraints": [],
        "limits": {"cpu_ms": 2000, "wall_ms": 5000, "memory_kb": 128000},
        "statement": {"narrative": narrative},
        "cases": [{"id": f"c{i:02d}", "input": {"args": [nums, target]},
                   "expected": expected, "categories": ["typical"]}
                  for i, (nums, target, expected) in enumerate(cases, 1)],
    }


REFERENCES = {
    "python": ("class Solution:\n"
               "    def countMatches(self, nums, target):\n"
               "        return sum(1 for x in nums if x == target)\n"),
    "javascript": ("class Solution {\n"
                   "    countMatches(nums, target) {\n"
                   "        let c = 0;\n"
                   "        for (const x of nums) { if (x === target) c++; }\n"
                   "        return c;\n"
                   "    }\n"
                   "}\n"),
    "java": ("import java.util.stream.IntStream;\n"
             "class Solution {\n"
             "    public int countMatches(int[] nums, int target) {\n"
             "        return (int) IntStream.of(nums)"
             ".filter(x -> x == target).count();\n"
             "    }\n"
             "}\n"),
    "c": ("int countMatches(int* nums, int numsSize, int target) {\n"
          "    int c = 0;\n"
          "    for (int i = 0; i < numsSize; i++) if (nums[i] == target) c++;\n"
          "    return c;\n"
          "}\n"),
    "cpp": ("class Solution {\n"
            "public:\n"
            "    int countMatches(vector<int>& nums, int target) {\n"
            "        int c = 0;\n"
            "        for (int x : nums) if (x == target) c++;\n"
            "        return c;\n"
            "    }\n"
            "};\n"),
}

TOOLS = {"python": [], "javascript": ["node"], "java": ["javac", "java"],
         "c": ["gcc"], "cpp": ["g++"]}


def toolchain_blocker(language):
    missing = [tool for tool in TOOLS[language] if shutil.which(tool) is None]
    return f"local toolchain missing: {missing}" if missing else ""


@pytest.fixture
def people(django_user_model):
    make = django_user_model.objects.create_user
    return {name: make(username=f"p5-{name}", email=f"p5-{name}@example.test",
                        password="pw", is_staff=True)
            for name in ("author", "reviewer", "educator", "approver")}


@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name="P5 Portal")
    topic, _ = Topic.objects.get_or_create(
        name="P5Topic", defaults={"structure_type": "flat", "portal": portal})
    return Question.objects.create(
        title="Count matches", content="<p>Count matches.</p>", topic=topic,
        base_difficulty=1200.0, boilerplate_code={}, hidden_test_cases=[],
        hidden_wrapper_code={}, status=Question.STATUS_DRAFT)


def record(question, people, tmp_path, spec=None, name="spec"):
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(spec or spec_json()), encoding="utf-8")
    out = StringIO()
    call_command("version_record_canonical", "--question", str(question.pk),
                 "--spec", str(path), "--operator",
                 people["author"].username, "--apply", stdout=out)
    return (QuestionVersion.objects.filter(question=question)
            .order_by("-number").first())


def add_reference(question, people, language):
    reference = ReferenceSolution.objects.create(
        question=question, language=language,
        source_code=REFERENCES[language],
        origin=ReferenceSolution.ORIGIN_HUMAN)
    for action, extra in (("submit", []), ("approve", ["--confirm"]),
                          ("activate", [])):
        call_command("reference_review", action, str(reference.pk),
                     "--operator", people["reviewer"].username, *extra,
                     stdout=StringIO())
    reference.refresh_from_db()
    return reference


def certify(version, people, language, *extra):
    out = StringIO()
    call_command("certify_language", "--version", str(version.pk),
                 "--language", language, "--operator",
                 people["author"].username, "--runner", "local", "--record",
                 *extra, stdout=out)
    return out.getvalue()


def standin(language):
    return RuntimeIdentity.objects.get(
        provider=certification.STANDIN_PROVIDER, language_key=language)


def derived(version, language):
    return td.derive(version, language, runtime_identity=standin(language))


# ═════════════════════════════════════════════════════════════
# S1 — digests (pure)
# ═════════════════════════════════════════════════════════════

def _patched_getsource(monkeypatch, module_name):
    original = inspect.getsource

    def fake(obj):
        text = original(obj)
        if getattr(obj, "__name__", "") == module_name:
            text += "\n# edited\n"
        return text

    monkeypatch.setattr(inspect, "getsource", fake)


def test_a_language_module_edit_stales_only_that_language(monkeypatch):
    before = {L: bindings.generator_digest(L)
              for L in bindings.CERTIFIABLE_LANGUAGES}
    _patched_getsource(monkeypatch, "groups.canonical.bindings.java")
    after = {L: bindings.generator_digest(L)
             for L in bindings.CERTIFIABLE_LANGUAGES}
    assert [L for L in before if before[L] != after[L]] == ["java"]


def test_a_shared_module_edit_stales_every_language(monkeypatch):
    before = {L: bindings.generator_digest(L)
              for L in bindings.CERTIFIABLE_LANGUAGES}
    _patched_getsource(monkeypatch, "groups.canonical.types")
    assert all(bindings.generator_digest(L) != before[L] for L in before)


def test_the_grader_digest_covers_the_comparators(monkeypatch):
    before = canonical_grading.grader_digest()
    _patched_getsource(monkeypatch, "groups.canonical.comparators")
    assert canonical_grading.grader_digest() != before


def test_graded_digest_ignores_the_statement_and_suite_digest_is_ordered():
    a = sp.parse_spec(spec_json())
    b = sp.parse_spec(spec_json(narrative="Reworded."))
    c = sp.parse_spec(spec_json(cases=list(reversed(CASES))))
    assert a.graded_digest() == b.graded_digest()
    assert a.suite_digest() == b.suite_digest()
    assert a.suite_digest() != c.suite_digest()


# ═════════════════════════════════════════════════════════════
# S3 — version_record_canonical
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_record_canonical_writes_a_pipeline_version(question, people,
                                                   tmp_path):
    version = record(question, people, tmp_path)
    assert version.origin == QuestionVersion.ORIGIN_PIPELINE
    roles = {(a["role"], a["language"]) for a in version.manifest["artifacts"]}
    assert ("problem_spec", "") in roles
    for language in bindings.CERTIFIABLE_LANGUAGES:
        assert ("starter", language) in roles
        assert ("harness", language) in roles
    assert version.manifest["wire_contract"] == "canonical-1"
    assert set(version.manifest["generator_digests"]) == set(
        bindings.CERTIFIABLE_LANGUAGES)
    # Idempotent on the manifest digest.
    assert record(question, people, tmp_path).pk == version.pk
    # Never written into the legacy contract column (GR-94).
    question.refresh_from_db()
    assert question.execution_contract_version != "canonical-1"


@pytest.mark.django_db
def test_record_canonical_refuses_an_invalid_spec(question, people,
                                                  tmp_path):
    bad = spec_json()
    bad["cases"][0]["expected"] = "not an int"
    with pytest.raises(CommandError, match="invalid"):
        record(question, people, tmp_path, spec=bad)


@pytest.mark.django_db
def test_record_canonical_refuses_a_question_with_a_legacy_suite(
        question, people, tmp_path):
    Question.objects.filter(pk=question.pk).update(hidden_test_cases=[
        {"stdin": "1\n", "expected_output": "1"}])
    with pytest.raises(CommandError, match="canonicalize_question"):
        record(question, people, tmp_path)


# ═════════════════════════════════════════════════════════════
# S5/S6/S9 — certification, per language
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("language", ["python", "java", "javascript", "c",
                                      "cpp"])
@pytest.mark.django_db
def test_certified_on_the_labelled_standin(question, people, tmp_path,
                                           language):
    blocker = toolchain_blocker(language)
    if blocker:
        pytest.fail(f"{language} NOT certified: {blocker}")
    version = record(question, people, tmp_path)
    add_reference(question, people, language)
    output = certify(version, people, language)
    header = LanguageCertification.objects.get(version=version,
                                               language=language)
    assert header.verdict == "PASS", (header.blockers, output)
    identity = header.runtime_identity
    assert identity.provider == certification.STANDIN_PROVIDER
    assert identity.assurance == RuntimeIdentity.ASSURANCE_UNKNOWN
    assert "LOCAL STAND-IN" in output
    probes = set(CertificationEvidence.objects.filter(
        version=version, language=language).values_list("probe", flat=True))
    assert probes == {"ROUND_TRIP", "STARTER_COMPILE", "NEGATIVE_PROBE",
                      "LANGUAGE_REFERENCE"}
    dims = derived(version, language)
    assert dims["language_certification"].state == td.CERTIFIED
    assert dims["language_certification"].since is not None
    assert dims["execution_assurance"].state == "UNKNOWN"
    assert dims["adaptive_eligibility"].state == td.NOT_ELIGIBLE


@pytest.mark.django_db
def test_certification_requires_a_reference_in_that_language(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    certify(version, people, "python")
    header = LanguageCertification.objects.get(version=version)
    assert header.verdict == "FAIL"
    assert any("REFERENCE_PARITY" in b for b in header.blockers)
    assert derived(version, "python")["language_certification"].state \
        != td.CERTIFIED


@pytest.mark.parametrize("language", ["java", "c", "cpp"])
@pytest.mark.django_db
def test_a_vacuous_suite_fails_the_negative_probe(question, people,
                                                  tmp_path, language):
    if toolchain_blocker(language):
        pytest.fail(toolchain_blocker(language))
    vacuous = [(nums, 99, 0) for nums, _t, _e in CASES]
    version = record(question, people, tmp_path, spec=spec_json(vacuous))
    add_reference(question, people, language)
    certify(version, people, language)
    header = LanguageCertification.objects.get(version=version)
    assert header.verdict == "FAIL"
    assert CertificationEvidence.objects.filter(
        version=version, probe="NEGATIVE_PROBE", outcome="FAIL").exists()
    assert any("vacuous" in b for b in header.blockers)
    assert derived(version, language)["language_certification"].state \
        == td.FAILED


@pytest.mark.django_db
def test_the_local_runner_is_refused_on_a_non_test_database(
        question, people, tmp_path, monkeypatch):
    version = record(question, people, tmp_path)
    monkeypatch.setattr(certification, "_database_name",
                        lambda alias: "learnlm")
    with pytest.raises(CommandError, match="only on a test database"):
        certify(version, people, "python")
    assert not LanguageCertification.objects.exists()
    assert not CertificationEvidence.objects.exists()


@pytest.mark.django_db
def test_the_judge0_runner_is_refused_until_capacity_exists(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    with pytest.raises(CommandError, match="S12"):
        call_command("certify_language", "--version", str(version.pk),
                     "--language", "python", "--operator",
                     people["author"].username, "--runner", "judge0",
                     "--record", stdout=StringIO())


# ═════════════════════════════════════════════════════════════
# Staleness and reuse
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_generator_change_stales_only_that_language(question, people,
                                                      tmp_path, monkeypatch):
    version = record(question, people, tmp_path)
    for language in ("python", "java"):
        add_reference(question, people, language)
        certify(version, people, language)
    assert derived(version, "java")["language_certification"].state \
        == td.CERTIFIED
    _patched_getsource(monkeypatch, "groups.canonical.bindings.java")
    assert derived(version, "java")["language_certification"].state \
        == td.NOT_CERTIFIED
    assert derived(version, "python")["language_certification"].state \
        == td.CERTIFIED


@pytest.mark.django_db
def test_a_cpp_only_binding_change_recertifies_only_cpp(
        question, people, tmp_path, monkeypatch):
    v1 = record(question, people, tmp_path)
    for language in ("python", "java", "cpp"):
        add_reference(question, people, language)
        certify(v1, people, language)

    from groups.canonical.bindings import cpp
    original = cpp.harness
    monkeypatch.setattr(cpp, "harness",
                        lambda kind: original(kind) + "\n// binding v2\n")
    v2 = record(question, people, tmp_path)
    assert v2.pk != v1.pk
    assert v2.change_classes == ["LANGUAGE_BINDING"]
    assert v2.change_detail.get("languages") == ["cpp"]

    # Content-addressed reuse: Python and Java carry over; C++ does not.
    assert derived(v2, "python")["language_certification"].state \
        == td.CERTIFIED
    assert derived(v2, "java")["language_certification"].state \
        == td.CERTIFIED
    assert derived(v2, "cpp")["language_certification"].state \
        == td.NOT_CERTIFIED
    certify(v2, people, "cpp")
    assert derived(v2, "cpp")["language_certification"].state \
        == td.CERTIFIED
    assert LanguageCertification.objects.filter(version=v2).count() == 1

    # GR-115 / D1: the new version needs its own approval. Nothing binds it,
    # and the latest canonical version is now v2.
    assert authoring_evidence.current_canonical_version(
        question).pk == v2.pk


# ═════════════════════════════════════════════════════════════
# Oracle (T6) and the educational stage (GR-115, D4)
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_oracle_is_refused_before_the_reference_language_is_certified(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    add_reference(question, people, "python")
    with pytest.raises(certification.CertificationRefused,
                       match="not CERTIFIED"):
        certification.oracle_execute_canonical(
            version, runner=certification.LocalRunner(),
            runtime_identity=certification.standin_identity("python"),
            operator=people["author"])
    assert not OracleExecution.objects.exists()

    certify(version, people, "python")
    rows = certification.oracle_execute_canonical(
        version, runner=certification.LocalRunner(),
        runtime_identity=standin("python"), operator=people["author"])
    # QP-G91: two agreeing runs per case (determinism, as the legacy Oracle).
    assert len(rows) == certification.ORACLE_REQUIRED_RUNS * len(CASES)
    recorded = OracleExecution.objects.filter(question_version=version)
    assert sorted(recorded.values_list("case_id", flat=True)) == sorted(
        f"c{i:02d}" for i in range(1, len(CASES) + 1)
        for _ in range(certification.ORACLE_REQUIRED_RUNS))
    assert set(recorded.values_list("source_class", flat=True)) == {"H"}
    assert set(recorded.values_list("runtime_identity_id", flat=True)) == {
        standin("python").pk}


@pytest.mark.django_db
def test_an_educational_objection_blocks_a_canonical_version(
        question, people, tmp_path):
    version = record(question, people, tmp_path)
    rubric = {key: True for key in EducationalReview.RUBRIC_KEYS}
    # D4: no ACCEPT yet.
    assert authoring_evidence.educational_problems(
        version.pk, using="default", require_accept=True)
    call_command("educational_review_record", "--version", str(version.pk),
                 "--operator", people["educator"].username, "--decision",
                 "accept", "--rubric", json.dumps(rubric), "--confirm",
                 stdout=StringIO())
    assert authoring_evidence.educational_problems(
        version.pk, using="default", require_accept=True) == []
    call_command("educational_review_record", "--version", str(version.pk),
                 "--operator", people["approver"].username, "--decision",
                 "reject", "--rubric", json.dumps(rubric), "--notes",
                 "the narrative never says what to return", "--confirm",
                 stdout=StringIO())
    problems = authoring_evidence.educational_problems(
        version.pk, using="default", require_accept=True)
    assert any("decided REJECT" in p for p in problems)


@pytest.mark.django_db
def test_educational_review_record_refuses_a_bare_reject(question, people,
                                                         tmp_path):
    version = record(question, people, tmp_path)
    rubric = {key: True for key in EducationalReview.RUBRIC_KEYS}
    with pytest.raises(CommandError, match="--notes"):
        call_command("educational_review_record", "--version",
                     str(version.pk), "--operator",
                     people["educator"].username, "--decision", "reject",
                     "--rubric", json.dumps(rubric), "--confirm",
                     stdout=StringIO())
    assert not EducationalReview.objects.exists()
