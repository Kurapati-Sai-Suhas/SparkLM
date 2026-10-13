"""
The canonicalisation census (D-core Phase 4).

READ-ONLY by construction and by guard: it classifies, it never converts. A
decision the stored evidence does not make must surface as an ambiguity —
never be taken — and every class must be reachable from real shapes.
"""

import hashlib
import io
import json
import pathlib
import uuid

import pytest
from django.core.management import CommandError, call_command
from django.db import transaction
from django.test.utils import CaptureQueriesContext
from django.db import connection

from groups import canonical_census as cc
from groups import language_contract as lc
from groups import question_versions as qv
from groups.management.commands import canonical_census as command
from groups.models import (Artifact, CodingPortal, Question, QuestionVersion,
                           QuestionVersionArtifact, Topic)

MIN = 12            # hidden_tests.MIN_HIDDEN_TESTS — no below-floor noise


def shape(text):
    return cc.python_shape(lc.declared(text))


# ═════════════════════════════════════════════════════════════
# Shapes: what each language's declaration says, and does not say
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("annotation,expected", [
    ("int", "int(width unstated)"),
    ("float", "float64"),
    ("bool", "bool"),
    ("str", "string"),
    ("list[int]", "list<int(width unstated)>"),
    ("List[List[str]]", "list<list<string>>"),
    ("Optional[int]", "nullable<int(width unstated)>"),
    ("int | None", "nullable<int(width unstated)>"),
    ("Optional[TreeNode]", "tree<int32>"),
    ("ListNode", "linked_list<int32>"),
    ("tuple[int, int]", "fixed_list<int(width unstated),2>"),
    ("tuple[int, ...]", "list<int(width unstated)>"),
    ("set[str]", "set<string>"),
    ("", "undeclared"),
])
def test_python_annotations_map_to_shapes(annotation, expected):
    assert cc.shape_text(shape(annotation)) == expected


@pytest.mark.parametrize("annotation", [
    "dict[str, int]", "Node", "NestedInteger", "tuple[int, str]",
    "Interval"])
def test_types_outside_the_model_are_named_not_guessed(annotation):
    assert shape(annotation).tag == "unsupported"


@pytest.mark.parametrize("text,expected", [
    ("int", "int32"), ("long long", "int64"), ("long", "int64"),
    ("const vector<int>&", "list<int32>"),
    ("vector<vector<long long>>", "list<list<int64>>"),
    ("std::string", "string"), ("TreeNode*", "tree<int32>"),
    ("ListNode *", "linked_list<int32>"), ("char", "char"),
    ("unsigned int", "int(width unstated)"), ("double", "float64"),
    ("Widget", "unknown"),
])
def test_cpp_types_carry_width_only_where_they_state_it(text, expected):
    assert cc.shape_text(cc.cpp_shape(text)) == expected


@pytest.mark.parametrize("text,expected", [
    ("int", "int32"), ("Integer", "int32"), ("long", "int64"),
    ("int[][]", "list<list<int32>>"), ("List<Long>", "list<int64>"),
    ("String", "string"), ("short", "int(width unstated)"),
])
def test_java_types_carry_width_only_where_they_state_it(text, expected):
    assert cc.shape_text(cc.java_shape(lc.java_type(text))) == expected


def test_the_cpp_reader_finds_the_public_method_only():
    source = """
    // a comment with a brace {
    class Solution {
        int helper(int x) { return x; }      // private by default
    public:
        Solution() {}
        vector<int> twoSum(vector<int>& nums, int target) {
            if (nums.empty()) { return {}; }
            return {0, 1};
        }
    private:
        long long other(long long y) { return y; }
    };"""
    methods = cc.cpp_methods(source)
    assert [m.name for m in methods] == ["twoSum"]
    assert methods[0].return_text == "vector<int>"
    assert methods[0].parameters == (("vector<int>&", "nums"),
                                     ("int", "target"))


def test_a_struct_is_public_by_default():
    methods = cc.cpp_methods("struct Solution { bool ok(string s) {return 1;} };")
    assert [(m.name, m.return_text) for m in methods] == [("ok", "bool")]


# ═════════════════════════════════════════════════════════════
# Resolution: width needs a declaration, and agreement
# ═════════════════════════════════════════════════════════════

def test_agreeing_starters_resolve_the_width():
    res = cc.resolve(shape("list[int]"),
                     cc.java_shape(lc.java_type("int[]")),
                     cc.cpp_shape("vector<int>&"), "nums")
    assert res.dsl == "list<int32>" and not res.ambiguities


def test_disagreeing_starters_leave_the_width_open():
    res = cc.resolve(shape("int"), cc.java_shape(lc.java_type("int")),
                     cc.cpp_shape("long long"), "n")
    assert res.dsl is None and res.probe == "bigint"
    assert [f.code for f in res.ambiguities] == ["WIDTH_DISAGREES"]


def test_no_declaration_leaves_the_width_open():
    res = cc.resolve(shape("int"), None, None, "n")
    assert res.dsl is None
    assert [f.code for f in res.ambiguities] == ["WIDTH_UNDECLARED"]


@pytest.mark.parametrize("annotation", ["list[list[list[str]]]",
                                        "Optional[list[str]]"])
def test_shapes_the_closed_set_refuses_are_unsupported(annotation):
    res = cc.resolve(shape(annotation), None, None, "x")
    assert [f.code for f in res.unsupported] == ["TYPE_OUTSIDE_MODEL"]


def test_a_list_of_tuples_is_a_mapping_decision_not_a_model_gap():
    res = cc.resolve(shape("list[tuple[int, int]]"), None, None, "edges")
    assert res.dsl is None and res.probe == "list<list<bigint>>"
    assert [f.code for f in res.ambiguities] == ["WIDTH_UNDECLARED",
                                                 "TUPLE_LIST_MAPPING"]
    assert not res.unsupported


@pytest.mark.parametrize("name,expected", [
    ("nums", "nums"), ("num_rows", "numRows"), ("twoSum", "twoSum"),
    ("A", "a"), ("IP", "ip"), ("Matrix", "matrix")])
def test_names_normalise_mechanically(name, expected):
    assert cc.canonical_name(name) == (expected, None)


@pytest.mark.parametrize("name", ["new", "char", "Bad_Name", "_x"])
def test_names_no_language_can_use_need_a_decision(name):
    candidate, reason = cc.canonical_name(name)
    assert candidate is None and reason


# ═════════════════════════════════════════════════════════════
# Whole questions
# ═════════════════════════════════════════════════════════════

def make_question(*, python, java=None, cpp=None, javascript=None,
                  cases=None, content="Add two numbers.", pk=None,
                  wrappers=None, version="v1", trust="UNVERIFIED"):
    portal = CodingPortal.objects.create(name=f"CC {uuid.uuid4().hex[:6]}")
    topic, _ = Topic.objects.get_or_create(
        name="CensusTopic", defaults={"structure_type": "flat",
                                      "portal": portal})
    starters = {"python": python}
    for key, value in (("java", java), ("cpp", cpp),
                       ("javascript", javascript)):
        if value is not None:
            starters[key] = value
    fields = dict(title="Census", content=content, topic=topic,
                  base_difficulty=1200.0, boilerplate_code=starters,
                  hidden_test_cases=cases or [],
                  hidden_wrapper_code=wrappers or {},
                  execution_contract_version=version, trust_state=trust)
    if pk is not None:
        fields["pk"] = pk
    return Question.objects.create(**fields)


def cases(pairs):
    return [{"stdin": stdin, "expected_output": expected}
            for stdin, expected in pairs]


ADD_PY = ("class Solution:\n    def addTwo(self, a: int, b: int) -> int:\n"
          "        pass\n")
ADD_JAVA = ("class Solution {\n    public int addTwo(int a, int b) {\n"
            "        return 0;\n    }\n}\n")
ADD_CPP = ("class Solution {\npublic:\n    int addTwo(int a, int b) {\n"
           "        return 0;\n    }\n};\n")
ADD_CASES = cases((f"{i}\n{i + 1}", str(2 * i + 1)) for i in range(MIN))


def assess(question, legacy=None):
    return cc.assess(question, cc.CensusContext(), legacy)


@pytest.mark.django_db
def test_a_fully_declared_question_is_safely_convertible():
    report = assess(make_question(python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP,
                                  cases=ADD_CASES))

    assert report.canonicalization_status == cc.SAFELY_CONVERTIBLE
    assert report.candidate_kind == cc.FUNCTION
    assert [p["canonical"] for p in report.signature["params"]] == \
        ["int32", "int32"]
    assert report.signature["returns"]["canonical"] == "int32"
    assert report.cases["convertible"] == MIN and not report.ambiguous_fields
    assert report.repair_class == cc.MECHANICAL_CONVERSION
    # Supported everywhere, and VERIFIED nowhere: nothing has executed.
    assert {report.languages[k]["status"] for k in
            ("python", "javascript", "java")} == {cc.NOT_TESTED}
    # C and C++ wait on the whole-program -> function contract decision.
    for language in ("c", "cpp"):
        assert report.languages[language]["status"] == cc.PARTIAL
        assert any("contract change" in r
                   for r in report.languages[language]["reasons"])


@pytest.mark.django_db
def test_the_census_never_guesses_a_width():
    report = assess(make_question(python=ADD_PY, cases=ADD_CASES))

    assert report.canonicalization_status == cc.HUMAN_REVIEW_REQUIRED
    assert report.repair_class == cc.TYPE_CONFIRMATION
    assert {f.code for f in report.ambiguous_fields} == {"WIDTH_UNDECLARED"}
    # The values fit every candidate: the case waits on the decision only.
    assert report.cases["ambiguous"] == MIN and report.cases["refused"] == 0
    assert report.cases["int_ranges"]["a"] == [0, MIN - 1]
    assert {s["status"] for s in report.languages.values()} == {cc.PARTIAL}


@pytest.mark.django_db
def test_a_type_outside_the_model_is_unsupported_in_every_language():
    python = ("class Solution:\n    def count(self, m: dict[str, int]) -> "
              "int:\n        pass\n")
    report = assess(make_question(python=python, cases=cases(
        [('{"m": {"a": 1}}', "1")] * MIN)))

    assert report.canonicalization_status == cc.UNSUPPORTED
    assert report.repair_class == cc.MODEL_EXTENSION
    assert {s["status"] for s in report.languages.values()} == \
        {cc.LANGUAGE_UNSUPPORTED}


@pytest.mark.django_db
def test_a_void_method_is_an_in_place_candidate_needing_its_target():
    python = ("class Solution:\n    def rotate(self, nums: list[int], "
              "k: int) -> None:\n        pass\n")
    report = assess(make_question(python=python, cases=cases(
        [("[1,2,3]\n1", "[3,1,2]")] * MIN)))

    assert report.candidate_kind == cc.IN_PLACE
    finding = next(f for f in report.ambiguous_fields
                   if f.code == "KIND_IN_PLACE_TARGET")
    assert finding.candidates == ("nums",)
    assert report.repair_classes[0] == cc.KIND_DECISION


@pytest.mark.django_db
def test_a_design_class_is_an_operations_candidate():
    python = ("class MinStack:\n    def __init__(self):\n        pass\n"
              "    def push(self, x: int) -> None:\n        pass\n"
              "    def top(self) -> int:\n        pass\n")
    report = assess(make_question(python=python, cases=cases(
        [("x", "y")] * MIN)))

    assert report.candidate_kind == cc.OPERATIONS
    assert {f.code for f in report.ambiguous_fields} == {"KIND_OPERATIONS"}
    assert report.languages["c"]["status"] == cc.LANGUAGE_UNSUPPORTED


@pytest.mark.django_db
@pytest.mark.parametrize("bound", [
    "1 <= n <= 10^14",                       # q564's shape
    "1 <= n <= 10<sup>18</sup>",             # q400's shape
    "0 <= x <= 2^32",
])
def test_a_statement_bound_beyond_the_agreed_width_is_not_safe(bound):
    # The Java and C++ starters agree on `int`; the statement says otherwise.
    report = assess(make_question(python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP,
                                  cases=ADD_CASES,
                                  content=f"Add. Constraints: {bound}"))
    assert report.canonicalization_status == cc.HUMAN_REVIEW_REQUIRED
    assert "STATEMENT_BOUND_EXCEEDS_WIDTH" in {
        f.code for f in report.ambiguous_fields}
    assert report.repair_class == cc.TYPE_CONFIRMATION


@pytest.mark.django_db
@pytest.mark.parametrize("bound", [
    "-2^31 <= a, b <= 2^31 - 1",             # exactly int32
    "answer modulo 10^9 + 7",
])
def test_a_bound_inside_the_width_stays_safe(bound):
    report = assess(make_question(python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP,
                                  cases=ADD_CASES,
                                  content=f"Add. Constraints: {bound}"))
    assert report.canonicalization_status == cc.SAFELY_CONVERTIBLE


@pytest.mark.django_db
def test_a_renamed_parameter_the_statement_still_names_needs_review():
    python = ("class Solution:\n    def addTwo(self, A: int, B: int) -> "
              "int:\n        pass\n")
    java = ("class Solution {\n    public int addTwo(int A, int B) "
            "{ return 0; }\n}\n")
    cpp = ("class Solution {\npublic:\n    int addTwo(int A, int B) "
           "{ return 0; }\n};\n")
    named = assess(make_question(python=python, java=java, cpp=cpp,
                                 cases=ADD_CASES,
                                 content="Return A plus B."))
    assert named.canonicalization_status == cc.HUMAN_REVIEW_REQUIRED
    assert {f.field for f in named.ambiguous_fields
            if f.code == "RENAMED_NAME_IN_STATEMENT"} == {"A", "B"}

    unnamed = assess(make_question(python=python, java=java, cpp=cpp,
                                   cases=ADD_CASES,
                                   content="Return the sum of two numbers."))
    assert unnamed.canonicalization_status == cc.SAFELY_CONVERTIBLE


@pytest.mark.django_db
def test_a_stdin_program_is_an_io_stream_candidate():
    python = ("import sys\n\ndef main():\n    data = sys.stdin.read()\n"
              "    print(data)\n\nmain()\n")
    report = assess(make_question(python=python, cases=cases(
        [("x", "x")] * MIN)))

    assert report.candidate_kind == cc.IO_STREAM
    assert {f.code for f in report.ambiguous_fields} == {"KIND_IO_STREAM"}
    assert report.cases["ambiguous"] == MIN


@pytest.mark.django_db
def test_a_v3_question_is_read_through_its_own_invocation():
    report = assess(make_question(python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP,
                                  cases=ADD_CASES, version="v3"))

    assert report.current_contract["version"] == "v3"
    assert report.canonicalization_status == cc.SAFELY_CONVERTIBLE
    assert report.cases["convertible"] == MIN


@pytest.mark.django_db
@pytest.mark.parametrize("content", [
    "Return the indices. You can return the answer in any order.",
    "If there are multiple valid answers, return any of them.",
    "The order does not matter.",
])
def test_a_statement_allowing_several_answers_needs_a_comparator(content):
    report = assess(make_question(python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP,
                                  cases=ADD_CASES, content=content))

    assert report.repair_class == cc.COMPARATOR_DECISION
    assert report.source_evidence["statement_phrase"]


@pytest.mark.django_db
def test_a_float_answer_leaves_the_tolerance_undecided():
    python = ("class Solution:\n    def half(self, a: float) -> float:\n"
              "        pass\n")
    report = assess(make_question(python=python, cases=cases(
        [(f"{i}.5", repr((i + 0.5) / 2)) for i in range(MIN)])))

    assert {f.code for f in report.ambiguous_fields} == {"FLOAT_TOLERANCE"}
    assert report.cases["convertible"] == MIN


@pytest.mark.django_db
def test_an_answer_read_by_inference_never_converts():
    python = ("class Solution:\n    def addTwo(self, a: int, b: int):\n"
              "        pass\n")
    report = assess(make_question(python=python, java=ADD_JAVA, cpp=ADD_CPP,
                                  cases=ADD_CASES))

    assert report.cases["convertible"] == 0
    assert report.cases["ambiguous"] == MIN
    assert "TYPE_UNDECLARED" in {f.code for f in report.ambiguous_fields}


@pytest.mark.django_db
def test_an_answer_python_cannot_print_is_a_case_repair():
    python = ("class Solution:\n    def odd(self, n: int) -> bool:\n"
              "        pass\n")
    java = "class Solution {\n    public boolean odd(int n) { return true; }\n}\n"
    report = assess(make_question(python=python, java=java, cases=cases(
        [(str(i), "True") for i in range(MIN)])))

    assert report.repair_class == cc.CASE_REPAIR
    assert report.cases["refused"] == MIN
    assert report.answer_form_issues


@pytest.mark.django_db
def test_a_value_beyond_the_declared_width_is_a_contract_disagreement():
    big = cases([("3000000000\n1", "3000000001")]
                + [(f"{i}\n1", str(i + 1)) for i in range(MIN - 1)])
    report = assess(make_question(python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP,
                                  cases=big))

    assert {f.code for f in report.ambiguous_fields} == {
        "VALUE_EXCEEDS_DECLARED_WIDTH"}
    assert report.repair_class == cc.CONTRACT_DISAGREEMENT
    assert report.cases["refused"] == 1


@pytest.mark.django_db
def test_text_outside_printable_ascii_is_outside_the_model():
    python = ("class Solution:\n    def size(self, s: str) -> int:\n"
              "        pass\n")
    java = "class Solution {\n    public int size(String s) { return 0; }\n}\n"
    report = assess(make_question(python=python, java=java, cases=cases(
        [('"héllo"', "5")] + [(f'"w{i}"', "2") for i in range(MIN - 1)])))

    assert report.canonicalization_status == cc.UNSUPPORTED
    assert {f.code for f in report.unsupported_fields} == {
        "VALUE_OUTSIDE_MODEL"}


@pytest.mark.django_db
def test_a_single_tree_parameter_reads_as_one_level_order_value():
    # Regression: v1's own rule splats a top-level JSON list into arguments,
    # which made every single-tree case look like an arity error.
    python = ("class Solution:\n    def isValidBST(self, root: "
              "Optional[TreeNode]) -> bool:\n        pass\n")
    report = assess(make_question(python=python, cases=cases(
        [("[2,1,3]", "true"), ("[5,1,4,null,null,3,6]", "false"),
         ("[1,null,2,null,null]", "true")] * 4)))

    assert report.cases["refused"] == 0
    assert report.cases["ambiguous"] == MIN        # never executed under v1
    assert "STRUCTURAL_ENCODING" in {f.code for f in report.ambiguous_fields}
    assert report.signature["params"][0]["canonical"] == "tree<int32>"


@pytest.mark.django_db
def test_contradictory_duplicates_are_a_case_repair():
    report = assess(make_question(
        python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP,
        cases=ADD_CASES + cases([("0\n1", "2")])))

    assert "CONTRADICTORY_CASES" in {f.code for f in report.ambiguous_fields}
    assert any(i.startswith("DUPLICATE_INPUTS") for i in
               report.hidden_test_issues)


@pytest.mark.django_db
def test_a_reserved_parameter_name_needs_a_decision():
    python = ("class Solution:\n    def bump(self, new: int) -> int:\n"
              "        pass\n")
    report = assess(make_question(python=python, cases=cases(
        [(str(i), str(i + 1)) for i in range(MIN)])))

    assert "NAME_RESERVED" in {f.code for f in report.ambiguous_fields}


@pytest.mark.django_db
def test_an_own_python_wrapper_is_not_decoded():
    report = assess(make_question(
        python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP, cases=ADD_CASES,
        wrappers={"python": "WRAP\n{user_code}\n"}))

    assert "OWN_WRAPPER" in {f.code for f in report.ambiguous_fields}
    assert report.cases["ambiguous"] == MIN and report.cases["refused"] == 0


@pytest.mark.django_db
def test_int64_is_only_conditionally_supported_in_javascript():
    python = ("class Solution:\n    def addTwo(self, a: int, b: int) -> "
              "int:\n        pass\n")
    java = ("class Solution {\n    public long addTwo(long a, long b) "
            "{ return 0; }\n}\n")
    cpp = ("class Solution {\npublic:\n    long long addTwo(long long a, "
           "long long b) { return 0; }\n};\n")
    report = assess(make_question(python=python, java=java, cpp=cpp,
                                  cases=ADD_CASES))

    assert report.canonicalization_status == cc.SAFELY_CONVERTIBLE
    assert report.languages["javascript"]["status"] == cc.PARTIAL
    assert {report.languages[k]["status"] for k in
            ("python", "java")} == {cc.NOT_TESTED}
    assert {report.languages[k]["status"] for k in
            ("c", "cpp")} == {cc.PARTIAL}


@pytest.mark.django_db
def test_a_nullable_scalar_is_unsupported_in_c_and_cpp_only():
    python = ("class Solution:\n    def orZero(self, x: Optional[int]) -> "
              "int:\n        pass\n")
    java = ("class Solution {\n    public int orZero(Integer x) "
            "{ return 0; }\n}\n")
    cpp_text = ("class Solution {\npublic:\n    int orZero(int x) "
                "{ return 0; }\n};\n")
    report = assess(make_question(python=python, java=java, cpp=cpp_text,
                                  cases=cases([("null", "0")] + [
                                      (str(i), str(i)) for i in
                                      range(MIN - 1)])))

    assert report.canonicalization_status == cc.SAFELY_CONVERTIBLE
    assert report.languages["c"]["status"] == cc.LANGUAGE_UNSUPPORTED
    assert report.languages["cpp"]["status"] == cc.LANGUAGE_UNSUPPORTED
    assert report.languages["python"]["status"] == cc.NOT_TESTED


# ═════════════════════════════════════════════════════════════
# Quarantine and canonical-already
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_placeholder_is_quarantined():
    report = assess(make_question(
        python=ADD_PY, cases=ADD_CASES,
        content=f"{Question.PLACEHOLDER_MARKER} later"))
    assert report.canonicalization_status == cc.QUARANTINE
    assert report.quarantine_reason.startswith("NOT_AUTHORED")
    assert report.repair_class == cc.WITHHOLD


@pytest.mark.django_db
def test_a_content_quarantine_entry_is_quarantined():
    report = assess(make_question(python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP,
                                  cases=ADD_CASES, pk=98))
    assert report.canonicalization_status == cc.QUARANTINE
    assert report.quarantine_reason.startswith("CONTENT_QUARANTINE")


@pytest.mark.django_db
def test_a_suite_of_only_malformed_cases_is_quarantined():
    report = assess(make_question(python=ADD_PY, cases=[
        {"stdin": 1, "expected_output": 2}] * MIN))
    assert report.quarantine_reason == "MALFORMED_SUITE"


@pytest.mark.django_db
def test_a_broken_trust_invariant_is_quarantined():
    report = assess(make_question(python=ADD_PY, cases=ADD_CASES),
                    legacy={"blockers": [{"code": "TRUST_INVARIANT_BROKEN"}]})
    assert report.quarantine_reason == "TRUST_INVARIANT_BROKEN"


def problem_spec():
    return {
        "spec_version": 1,
        "kind": {"kind": "function", "signature": {
            "name": "addTwo",
            "params": [{"name": "a", "type": "int32"},
                       {"name": "b", "type": "int32"}],
            "returns": "int32"}},
        "comparator": {"kind": "exact"},
        "output_order": "ordered",
        "constraints": [],
        "limits": {"cpu_ms": 2000, "wall_ms": 5000, "memory_kb": 128000},
        "statement": {"narrative": "Add two numbers."},
        "cases": [{"id": "h1", "input": {"args": [1, 2]}, "expected": 3}],
    }


def record_spec(question, spec):
    # A canonical version is a NEW version whose manifest declares its spec
    # (audit F6: a link must be in the manifest, so a spec cannot be bolted
    # onto an existing legacy snapshot).
    v1, _ = qv.snapshot_legacy(question, label="test")
    content = json.dumps(spec, sort_keys=True)
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    Artifact.objects.get_or_create(digest=digest, defaults=dict(
        kind=Artifact.KIND_PROBLEM_SPEC, media_type="application/json",
        content=content, size_bytes=len(content.encode("utf-8"))))
    manifest = {"schema": 1, "origin": QuestionVersion.ORIGIN_PIPELINE,
                "artifacts": [{"role": "problem_spec", "language": "",
                               "digest": digest}]}
    v2 = QuestionVersion.objects.create(
        question=question, number=2, parent=v1,
        digest=qv.manifest_digest(manifest), manifest=manifest,
        origin=QuestionVersion.ORIGIN_PIPELINE)
    QuestionVersionArtifact.objects.create(version=v2, role="problem_spec",
                                           artifact_id=digest)


@pytest.mark.django_db
def test_a_valid_recorded_spec_is_canonical_already():
    question = make_question(python=ADD_PY, cases=ADD_CASES)
    record_spec(question, problem_spec())

    context = cc.CensusContext.load()
    report = cc.assess(question, context)

    assert context.version_tables
    assert report.canonicalization_status == cc.CANONICAL_ALREADY
    assert report.repair_class == cc.NO_REPAIR


@pytest.mark.django_db
def test_an_invalid_recorded_spec_is_not_believed():
    question = make_question(python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP,
                             cases=ADD_CASES)
    broken = problem_spec()
    broken["limits"] = {}
    record_spec(question, broken)

    report = cc.assess(question, cc.CensusContext.load())

    assert report.canonicalization_status == cc.SAFELY_CONVERTIBLE
    assert any(i.startswith("RECORDED_SPEC_INVALID")
               for i in report.contract_issues)


@pytest.mark.django_db
def test_absent_version_tables_are_never_queried(monkeypatch):
    # Production has no Phase 0-3 tables: the census asks whether they
    # exist and then must not touch them at all.
    monkeypatch.setattr(cc, "_version_tables_present", lambda using: False)
    with CaptureQueriesContext(connection) as queries:
        context = cc.CensusContext.load()
    assert not context.version_tables and context.canonical_specs == {}
    assert not any("questionversion" in q["sql"].lower()
                   or "groups_artifact" in q["sql"].lower()
                   for q in queries.captured_queries)


# ═════════════════════════════════════════════════════════════
# Aggregates are counts only
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_aggregates_count_every_question_once_and_quote_nothing():
    secret = "987654321"
    questions = [
        make_question(python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP,
                      cases=ADD_CASES + cases([(f"{secret}\n1", "x")])),
        make_question(python=ADD_PY, cases=ADD_CASES),
    ]
    reports = [assess(q) for q in questions]
    summary = cc.aggregate(reports)

    assert sum(summary["canonicalization_status"].values()) == 2
    for language in cc._LANGUAGES:
        assert sum(summary["languages"][language].values()) == 2
    assert secret not in json.dumps(summary)


# ═════════════════════════════════════════════════════════════
# The command
# ═════════════════════════════════════════════════════════════

def run(*extra):
    out = io.StringIO()
    call_command("canonical_census", "--allow-non-production",
                 "--allow-write-role", *extra, stdout=out)
    return out.getvalue()


def snapshot():
    return {q.pk: (q.title, q.status, q.trust_state, q.hidden_test_cases,
                   q.execution_contract_version, q.boilerplate_code)
            for q in Question.objects.all()}


@pytest.mark.django_db
def test_the_command_writes_nothing(tmp_path):
    make_question(python=ADD_PY, java=ADD_JAVA, cpp=ADD_CPP, cases=ADD_CASES)
    make_question(python=ADD_PY, cases=ADD_CASES)
    before = snapshot()

    summary_path = tmp_path / "summary.json"
    out_path = tmp_path / "census.json"
    run("--summary-out", str(summary_path), "--out", str(out_path))

    assert snapshot() == before
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["questions"] == Question.objects.count()
    assert summary["database"]["is_production"] is False
    detail = json.loads(out_path.read_text(encoding="utf-8"))
    assert {r["question_id"] for r in detail["reports"]} == set(before)
    for report in detail["reports"]:
        for language in cc._LANGUAGES:
            assert report[f"{language}_status"]["status"] in \
                cc.LANGUAGE_STATUSES


@pytest.mark.django_db
def test_the_statement_guard_refuses_a_write(monkeypatch):
    make_question(python=ADD_PY, cases=ADD_CASES)
    original = cc.assess

    def assess_that_writes(question, context, legacy=None):
        Question.objects.filter(pk=question.pk).update(title="changed")
        return original(question, context, legacy)

    monkeypatch.setattr(cc, "assess", assess_that_writes)
    before = snapshot()
    with pytest.raises(command.ReadOnlyViolation):
        with transaction.atomic():
            run("--no-legacy")
    assert snapshot() == before


@pytest.mark.django_db
def test_per_question_output_is_refused_inside_the_repository():
    target = pathlib.Path(f"census-{uuid.uuid4().hex}.json")
    try:
        with pytest.raises(CommandError,
                           match="refused inside the repository"):
            run("--out", str(target))
        assert not target.exists()
    finally:
        target.unlink(missing_ok=True)      # never leave grading data behind


@pytest.mark.django_db
def test_the_command_refuses_a_local_database_without_the_gate_flag():
    with pytest.raises(CommandError, match="CONNECTION GATE FAILED"):
        call_command("canonical_census", stdout=io.StringIO())


@pytest.mark.django_db(transaction=True)
def test_a_standalone_run_reads_one_consistent_snapshot(tmp_path):
    make_question(python=ADD_PY, cases=ADD_CASES)
    out = tmp_path / "summary.json"
    call_command("canonical_census", "--allow-non-production",
                 "--allow-write-role", "--no-legacy", "--summary-out",
                 str(out), stdout=io.StringIO())
    summary = json.loads(out.read_text(encoding="utf-8"))
    assert summary["snapshot"] == "REPEATABLE READ, READ ONLY"
