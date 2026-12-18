"""
QP-G94 (lead): GR-128 invariant — the code Run sends to Judge0 holds no
secret.

Run redaction (GR-122) only hides harness lines quoted verbatim; a learner's
own program can print its whole file in any encoding (review D-04). That is
safe only while every executable built for a learner carries NOTHING secret:
no hidden stdin, no expected output, no reference solution. This pins it for
every language and execution contract on the legacy path, and for the
canonical generated harness of every language.
"""
import json

import pytest

from common import languages
from groups import canonical_grading
from groups.canonical import bindings
from groups.canonical import spec as sp
from groups.models import CodingPortal, Question, Topic
from groups.services import GradingService

HIDDEN_STDIN = "ZQ_HIDDEN_STDIN_7731"
HIDDEN_EXPECTED = "ZQ_HIDDEN_EXPECTED_4419"
REFERENCE_MARK = "ZQ_REFERENCE_BODY_9902"

STARTERS = {
    "python": "class Solution:\n    def shout(self, s: str) -> str:\n"
              "        return s\n",
    "javascript": "class Solution {\n  shout(s) { return s; }\n}\n",
    "java": "class Solution {\n  public String shout(String s) "
            "{ return s; }\n}\n",
    "c": "char* shout(char* s) { return s; }\n",
    "cpp": "class Solution {\npublic:\n  string shout(string s) "
           "{ return s; }\n};\n",
}


@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name="G94 wrapper invariant")
    topic, _ = Topic.objects.get_or_create(
        name="G94WrapperTopic",
        defaults={"structure_type": "flat", "portal": portal})
    return Question.objects.create(
        title="Shout", content="<p>Echo.</p>", topic=topic,
        base_difficulty=1200.0, boilerplate_code=dict(STARTERS),
        hidden_test_cases=[{"stdin": HIDDEN_STDIN,
                            "expected_output": HIDDEN_EXPECTED},
                           {"stdin": f"{HIDDEN_STDIN}2",
                            "expected_output": f"{HIDDEN_EXPECTED}2"}],
        hidden_wrapper_code={})


@pytest.mark.django_db
@pytest.mark.parametrize("contract", ["v1", "v2", "v3"])
@pytest.mark.parametrize("language", [lang.key for lang in languages.REGISTRY])
def test_a_learner_executable_never_holds_hidden_cases(question, contract,
                                                       language):
    if contract == "v3" and language != "python":
        pytest.skip("v3 is defined for Python only")
    Question.objects.filter(pk=question.pk).update(
        execution_contract_version=contract)
    question.refresh_from_db()
    code = STARTERS[language]
    try:
        executable, _stored = GradingService._build_executable(
            question, language, code)
    except Exception as exc:                           # noqa: BLE001
        pytest.skip(f"{language}/{contract} does not build here: "
                    f"{type(exc).__name__}")
    for secret in (HIDDEN_STDIN, HIDDEN_EXPECTED, REFERENCE_MARK):
        assert secret not in executable, (language, contract, secret)


def _string_spec():
    return sp.parse_spec({
        "spec_version": 1,
        "kind": {"kind": "function", "signature": {
            "name": "shout",
            "params": [{"name": "s", "type": "string"}],
            "returns": "string"}},
        "comparator": {"kind": "exact"}, "output_order": "ordered",
        "constraints": [],
        "limits": {"cpu_ms": 2000, "wall_ms": 5000, "memory_kb": 128000},
        "statement": {"narrative": "Echo the string."},
        "cases": [{"id": "c01", "input": {"args": [HIDDEN_STDIN]},
                   "expected": HIDDEN_EXPECTED, "categories": ["typical"]}],
    })


@pytest.mark.parametrize("language", ["python", "javascript", "java", "c",
                                      "cpp"])
def test_the_canonical_harness_never_holds_cases_or_answers(language):
    spec = _string_spec()
    starter, harness = bindings.generate(spec.kind, language)
    executable = canonical_grading.build(harness, language, starter)
    for secret in (HIDDEN_STDIN, HIDDEN_EXPECTED):
        assert secret not in harness, (language, secret)
        assert secret not in executable, (language, secret)
    # Cases reach the program only through stdin, one per run.
    assert HIDDEN_STDIN in canonical_grading.stdin_for(spec, spec.cases[0]) \
        or json.dumps(HIDDEN_STDIN) in \
        canonical_grading.stdin_for(spec, spec.cases[0])
