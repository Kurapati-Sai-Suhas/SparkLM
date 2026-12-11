"""
QP-L1i: integrating five-language readiness must not move serving or trust.

QP-L1 (`ecbfee5`) decides Java and JavaScript starters that the release
candidate reported UNKNOWN, adds per-language pipeline states, and reads
C/C++ suites. None of that may change WHICH question is served or WHICH
submission may teach the learner model. This module is the gate.

── How the gate works ──────────────────────────────────────────────────────

A fixed fixture bank — every Python readiness cause, every structural cause,
JavaScript / Java / C / C++ starter and contract failures, malformed
contracts, unbindable parameters, cross-language mismatches and trust edge
cases — is observed through the serving and trust seams only:

    coding_views._servable_questions() / _servable_question()
    coding_views._candidate_questions() / _select_question()
    deliverability.undeliverable_ids() / blocker()
    language_readiness.assess(question, "python")   (+ an unregistered key)
    Question.adaptive_eligible_for(language)        all five + aliases
    Question.is_adaptive_eligible / trust_summary() / status / trust

The observation was recorded ONCE, on the parent release-candidate commit
(`2759499`), into `qpl1_serving_baseline.json`, and committed before the
cherry-pick. After the cherry-pick these tests must pass UNCHANGED. A
failure here means serving or trust moved: stop and investigate, never
regenerate the baseline to make it pass.

Regenerating is deliberately awkward: it needs SPARKLM_QPL1_WRITE_BASELINE=1
and the baseline records the commit it was taken on, which the gate checks.

The baseline also carries an INFORMATIONAL record of the non-Python
readiness verdicts and the advisory `languages` payload field. Those are
expected to change (that is QP-L1's purpose) and are not part of the gate;
the QP-L1 behaviour tests read them to prove the change is only UNKNOWN
becoming decided.

Readiness is not certification: nothing here, and nothing QP-L1 reports,
says a question is correct in any language. All values are synthetic.
"""

import hashlib
import json
import os
import pathlib
import subprocess
from dataclasses import replace

import pytest

from common import languages
from groups import coding_views, deliverability, language_readiness
from groups import execution_contract, provenance
from groups import question_readiness as qr
from groups.models import CodingPortal, Question, Topic, UserCodingProfile

BASELINE = pathlib.Path(__file__).with_name("qpl1_serving_baseline.json")
WRITE_FLAG = "SPARKLM_QPL1_WRITE_BASELINE"
#: The commit the baseline must have been taken on: the release candidate
#: QP-L1 is integrated into. A baseline from anywhere else proves nothing.
BASELINE_COMMIT_PREFIX = "2759499"
SCHEMA = 1

LANGS = tuple(lang.key for lang in languages.REGISTRY)
#: Every spelling a submission might carry, including ones that must never
#: match (an unregistered key, blank, None).
TRUST_PROBES = LANGS + ("js", "c++", "JavaScript", "PYTHON", "rust", "")
#: Targets for `_select_question`, whose ordering (distance, cooldown,
#: attempts, recency, trust band, id) is the candidate ordering. Every 15
#: Elo across the bank's difficulties (1000 + 10 per fixture), plus far
#: targets on both sides, so every fixture is somebody's nearest candidate.
SELECT_ELOS = (400.0, 2400.0) + tuple(float(e) for e in range(985, 1700, 15))
TOPIC = "QPL1EquivalenceTopic"

# ═════════════════════════════════════════════════════════════
# Starters
# ═════════════════════════════════════════════════════════════

PY_ECHO = ("class Solution:\n"
           "    def echo(self, n: int) -> int:\n"
           "        pass\n")
PY_SCORE = ("class Solution:\n"
            "    def score(self, nums: list[int], k: int) -> int:\n"
            "        pass\n")
PY_TREE = ("class Solution:\n"
           "    def isSameTree(self, p: TreeNode | None, "
           "q: TreeNode | None) -> bool:\n"
           "        pass\n")
PY_LIST_NODE = ("class Solution:\n"
                "    def reverseList(self, head: ListNode | None) "
                "-> ListNode | None:\n"
                "        pass\n")
PY_GRID = ("class Solution:\n"
           "    def group(self, nums: list[int], k: int) -> list[list[int]]:\n"
           "        pass\n")

JAVA_ECHO = ("class Solution {\n"
             "    public int echo(int n) {\n"
             "        return n;\n"
             "    }\n"
             "}\n")
JAVA_SCORE = ("class Solution {\n"
              "    public int score(int[] nums, int k) {\n"
              "        return 0;\n"
              "    }\n"
              "}\n")
JS_ECHO = ("class Solution {\n"
           "  echo(n) {\n"
           "    return n;\n"
           "  }\n"
           "}\n")
JS_SCORE = ("class Solution {\n"
            "  score(nums, k) {\n"
            "    return 0;\n"
            "  }\n"
            "}\n")
C_MAIN = ("#include <stdio.h>\n"
          "int main(void) {\n"
          "    return 0;\n"
          "}\n")
CPP_MAIN = ("#include <iostream>\n"
            "int main() {\n"
            "    return 0;\n"
            "}\n")

ALL5_SCORE = {"python": PY_SCORE, "java": JAVA_SCORE, "javascript": JS_SCORE,
              "c": C_MAIN, "cpp": CPP_MAIN}
ALL5_ECHO = {"python": PY_ECHO, "java": JAVA_ECHO, "javascript": JS_ECHO,
             "c": C_MAIN, "cpp": CPP_MAIN}


# ═════════════════════════════════════════════════════════════
# Case sets (12 cases = the quality floor, where it matters)
# ═════════════════════════════════════════════════════════════

def _echo_cases(values=None):
    values = values if values is not None else range(1, 13)
    return [{"stdin": str(v), "expected_output": str(v)} for v in values]


def _score_cases():
    return [{"stdin": f"[{i},{i + 1},{i + 2}]\n{i}",
             "expected_output": str(i)} for i in range(1, 13)]


def _tree_cases():
    return [{"stdin": f"[{i},{i + 1}]\n[{i},{i + 1}]",
             "expected_output": "True"} for i in range(1, 13)]


def _list_node_cases():
    return [{"stdin": f"[{i},{i + 1}]", "expected_output": f"[{i + 1},{i}]"}
            for i in range(1, 13)]


def _grid_cases():
    return [{"stdin": f"[{i},{i + 1}]\n1",
             "expected_output": f"[[{i}],[{i + 1}]]"} for i in range(1, 13)]


CASE_SETS = {
    "echo": lambda: _echo_cases(),
    "score": _score_cases,
    "tree": _tree_cases,
    "list_node": _list_node_cases,
    "grid": _grid_cases,
    "empty": lambda: [],
    # A single program cannot read two stdin layouts (C/C++ input shape).
    "mixed_shape": lambda: (_echo_cases(range(1, 7))
                            + [{"stdin": f"{i}\n{i}", "expected_output": str(i)}
                               for i in range(7, 13)]),
    # true/false mixed with True/False: one program prints one form.
    "mixed_bool_form": lambda: [
        {"stdin": str(i), "expected_output": ("true" if i % 2 else "True")}
        for i in range(1, 13)],
    # Python's printed form of a bool; the JS and Java harnesses print
    # true/false, so the stored answer is not in their output form.
    "python_bool_form": lambda: [
        {"stdin": str(i), "expected_output": ("True" if i % 2 else "False")}
        for i in range(1, 13)],
    # A case whose stdin is not text: a malformed execution contract.
    "non_text": lambda: (_echo_cases(range(1, 12))
                         + [{"stdin": 12, "expected_output": "12"}]),
    # Beyond 2**53: JavaScript cannot bind it exactly.
    "js_unsafe_integer": lambda: (_echo_cases(range(1, 12))
                                  + [{"stdin": "9007199254740993",
                                      "expected_output": "9007199254740993"}]),
    # Beyond int32: Integer.parseInt throws in the Java harness.
    "java_int_overflow": lambda: (_echo_cases(range(1, 12))
                                  + [{"stdin": "3000000000",
                                      "expected_output": "3000000000"}]),
}


# ═════════════════════════════════════════════════════════════
# The fixture bank
# ═════════════════════════════════════════════════════════════

def _fx(title, starters, cases="echo", **kw):
    spec = {"title": title, "starters": starters, "cases": cases,
            "version": "v1", "status": "DRAFT", "trust": "UNVERIFIED",
            "verified_language": None, "content": "real", "wrapper": {},
            "pk": None}
    spec.update(kw)
    return spec


FIXTURES = [
    # ── Python readiness causes and every structural cause ──────────────
    _fx("py_ready_v1", {"python": PY_ECHO}),
    _fx("py_no_starter", {"java": JAVA_ECHO, "javascript": JS_ECHO}),
    _fx("py_blank_starter", {"python": "   \n"}),
    _fx("py_no_solution_class", {"python": "def echo(n: int) -> int:\n"
                                           "    pass\n"}),
    _fx("py_no_solution_class_names_treenode",
        {"python": "def depth(root: TreeNode) -> int:\n    pass\n"},
        cases="tree"),
    _fx("py_unparseable_plain", {"python": "class Solution:\n"
                                           "    def echo(self, n: int) -> int\n"
                                           "        pass\n"}),
    _fx("py_unparseable_names_treenode",
        {"python": "class Solution:\n"
                   "    def isSameTree(self, p: TreeNode -> bool\n"},
        cases="tree"),
    _fx("py_unparseable_structure_named_elsewhere",
        {"python": "class Solution:\n    def depth(self, root -> int\n",
         "java": "class Solution {\n    public int depth(TreeNode root) "
                 "{\n        return 0;\n    }\n}\n"},
        cases="tree"),
    _fx("py_undefined_annotation", {"python": "class Solution:\n"
                                              "    def echo(self, n: Widget) "
                                              "-> int:\n        pass\n"}),
    _fx("py_structural_type_tree_v1", {"python": PY_TREE}, cases="tree"),
    _fx("py_structural_type_list_node_v1", {"python": PY_LIST_NODE},
        cases="list_node"),
    _fx("py_structural_tree_v2_ready", {"python": PY_TREE}, cases="tree",
        version="v2"),
    _fx("py_structural_unsupported_node",
        {"python": "class Solution:\n"
                   "    def cloneGraph(self, node: Node | None) "
                   "-> Node | None:\n        pass\n"}, cases="tree"),
    _fx("py_structural_undeclared_root_param",
        {"python": "class Solution:\n    def maxDepth(self, root) -> int:\n"
                   "        pass\n"}, cases="tree"),
    _fx("py_structural_undeclared_head_param_v2",
        {"python": "class Solution:\n    def middle(self, head) -> int:\n"
                   "        pass\n"}, cases="list_node", version="v2"),
    _fx("py_unannotated_plain_param",
        {"python": "class Solution:\n    def echo(self, n) -> int:\n"
                   "        pass\n"}),
    _fx("py_in_place_return",
        {"python": "class Solution:\n"
                   "    def rotate(self, nums: list[int]) -> None:\n"
                   "        pass\n"}),
    _fx("py_own_wrapper", {"python": PY_ECHO},
        wrapper={"python": "print(input())\n"}),
    _fx("py_v3_contract_all_five", dict(ALL5_ECHO), version="v3"),
    _fx("py_unknown_contract_plain", {"python": PY_ECHO}, version="v9"),
    _fx("py_unknown_contract_tree", {"python": PY_TREE}, cases="tree",
        version="v9"),
    _fx("content_placeholder", {"python": PY_ECHO},
        content="placeholder"),
    _fx("content_no_hidden_cases", {"python": PY_ECHO}, cases="empty"),
    _fx("content_quarantined_q98", dict(ALL5_ECHO), pk=98),

    # ── JavaScript ───────────────────────────────────────────────────────
    _fx("js_ready", dict(ALL5_SCORE), cases="score"),
    _fx("js_static_only_method", {"python": PY_SCORE, "javascript":
        "class Solution {\n  static score(nums, k) {\n    return 0;\n  }\n}\n"},
        cases="score"),
    _fx("js_unclosed_class", {"python": PY_SCORE, "javascript":
        "class Solution {\n  score(nums, k) {\n    return 0;\n"},
        cases="score"),
    _fx("js_solution_not_a_constructor", {"python": PY_SCORE, "javascript":
        "const Solution = {\n  score(nums, k) {\n    return 0;\n  }\n};\n"},
        cases="score"),
    _fx("js_arity_disagrees", {"python": PY_SCORE, "javascript":
        "class Solution {\n  score(nums) {\n    return 0;\n  }\n}\n"},
        cases="score"),
    _fx("js_first_method_is_not_graded", {"python": PY_SCORE, "javascript":
        "class Solution {\n  helper(x) {\n    return x;\n  }\n"
        "  score(nums, k) {\n    return 0;\n  }\n}\n"}, cases="score"),
    _fx("js_no_solution_name", {"python": PY_SCORE, "javascript":
        "function score(nums, k) {\n  return 0;\n}\n"}, cases="score"),
    _fx("js_unsafe_integer_case", {"python": PY_ECHO, "javascript": JS_ECHO},
        cases="js_unsafe_integer"),
    _fx("js_stored_under_alias", {"python": PY_ECHO, "js": JS_ECHO}),
    _fx("js_structure_declared_only_in_python",
        {"python": PY_TREE, "javascript":
         "class Solution {\n  isSameTree(p, q) {\n    return true;\n  }\n}\n"},
        cases="tree"),

    # ── Java ─────────────────────────────────────────────────────────────
    _fx("java_ready", dict(ALL5_SCORE), cases="score"),
    _fx("java_public_solution_class", {"python": PY_SCORE, "java":
        "public class Solution {\n    public int score(int[] nums, int k) "
        "{\n        return 0;\n    }\n}\n"}, cases="score"),
    _fx("java_abstract_solution", {"python": PY_SCORE, "java":
        "abstract class Solution {\n    public int score(int[] nums, int k) "
        "{\n        return 0;\n    }\n}\n"}, cases="score"),
    _fx("java_two_public_methods", {"python": PY_SCORE, "java":
        "class Solution {\n    public int score(int[] nums, int k) "
        "{ return 0; }\n    public int other(int x) { return x; }\n}\n"},
        cases="score"),
    _fx("java_literal_backslash_n", {"python": PY_SCORE, "java":
        "class Solution {\\n    public int score(int[] nums, int k) {\\n"
        "        // Write your code here\\n        return 0;\\n    }\\n}"},
        cases="score"),
    _fx("java_unbindable_long_v1", {"python": PY_SCORE, "java":
        "class Solution {\n    public long score(long[] nums, long k) "
        "{\n        return 0L;\n    }\n}\n"}, cases="score"),
    _fx("java_generic_method", {"python": PY_ECHO, "java":
        "class Solution {\n    public <T> T echo(T n) {\n        return n;\n"
        "    }\n}\n"}),
    _fx("java_unresolved_parameter_type", {"python": PY_SCORE, "java":
        "class Solution {\n    public int score(Widget nums, int k) "
        "{\n        return 0;\n    }\n}\n"}, cases="score"),
    _fx("java_parameter_type_disagrees", {"python": PY_SCORE, "java":
        "class Solution {\n    public int score(String nums, int k) "
        "{\n        return 0;\n    }\n}\n"}, cases="score"),
    _fx("java_arity_disagrees", {"python": PY_SCORE, "java":
        "class Solution {\n    public int score(int[] nums) "
        "{\n        return 0;\n    }\n}\n"}, cases="score"),
    _fx("java_return_unrenderable_v1", {"python": PY_GRID, "java":
        "class Solution {\n    public int[][] group(int[] nums, int k) "
        "{\n        return new int[0][0];\n    }\n}\n"}, cases="grid"),
    _fx("java_int_overflow_case", {"python": PY_ECHO, "java": JAVA_ECHO},
        cases="java_int_overflow"),
    _fx("java_treenode_v1", {"python": PY_TREE, "java":
        "class Solution {\n    public boolean isSameTree(TreeNode p, "
        "TreeNode q) {\n        return true;\n    }\n}\n"}, cases="tree"),

    # ── C and C++ (whole-program contract; see GR-90) ────────────────────
    _fx("c_no_main", {"python": PY_ECHO, "c":
        "int echo(int n) {\n    return n;\n}\n"}),
    _fx("cpp_no_main", {"python": PY_ECHO, "cpp":
        "class Solution {\npublic:\n    int echo(int n) { return n; }\n};\n"}),
    _fx("cpp_and_c_with_main", dict(ALL5_ECHO)),
    _fx("c_inconsistent_stdin_shape", {"python": PY_ECHO, "c": C_MAIN,
                                       "cpp": CPP_MAIN}, cases="mixed_shape"),
    _fx("cpp_inconsistent_answer_form",
        {"python": "class Solution:\n    def odd(self, n: int) -> bool:\n"
                   "        pass\n", "c": C_MAIN, "cpp": CPP_MAIN},
        cases="mixed_bool_form"),
    _fx("non_text_case_all_five", dict(ALL5_ECHO), cases="non_text"),
    _fx("python_bool_answer_form_all_five", {
        "python": "class Solution:\n    def odd(self, n: int) -> bool:\n"
                  "        pass\n",
        "java": "class Solution {\n    public boolean odd(int n) {\n"
                "        return true;\n    }\n}\n",
        "javascript": "class Solution {\n  odd(n) {\n    return true;\n"
                      "  }\n}\n",
        "c": C_MAIN, "cpp": CPP_MAIN}, cases="python_bool_form"),
    _fx("cpp_function_signature_disagrees_gr90", {"python": PY_SCORE, "cpp":
        "#include <vector>\nint score(int a) {\n    return a;\n}\n"
        "int main() {\n    return 0;\n}\n", "c":
        "int score(int a) {\n    return a;\n}\n"
        "int main(void) {\n    return 0;\n}\n"}, cases="score"),
    _fx("c_cpp_starterless", {"python": PY_ECHO}),

    # ── Trust and publication ────────────────────────────────────────────
    _fx("trust_python_verified_published", dict(ALL5_SCORE), cases="score",
        status="PUBLISHED", trust="ORACLE_VERIFIED",
        verified_language="python"),
    _fx("trust_js_alias_verified_published", dict(ALL5_ECHO),
        status="PUBLISHED", trust="ORACLE_VERIFIED", verified_language="js"),
    _fx("trust_java_verified_broken_java_starter", {"python": PY_SCORE,
        "java": "public class Solution {\n    public int score(int[] nums, "
                "int k) {\n        return 0;\n    }\n}\n",
        "javascript": JS_SCORE}, cases="score", status="PUBLISHED",
        trust="ORACLE_VERIFIED", verified_language="java"),
    _fx("trust_cpp_verified_published", dict(ALL5_ECHO), status="PUBLISHED",
        trust="ORACLE_VERIFIED", verified_language="cpp"),
    _fx("trust_c_verified_but_undeliverable", {"python": PY_TREE,
                                               "c": C_MAIN}, cases="tree",
        status="PUBLISHED", trust="ORACLE_VERIFIED", verified_language="c"),
    _fx("trust_verified_but_blocked", dict(ALL5_ECHO), status="BLOCKED",
        trust="ORACLE_VERIFIED", verified_language="python"),
    _fx("trust_verified_pending_review", dict(ALL5_ECHO),
        status="PENDING_REVIEW", trust="ORACLE_VERIFIED",
        verified_language="python"),
    _fx("trust_published_unverified", dict(ALL5_ECHO), status="PUBLISHED"),
    _fx("trust_verified_in_unregistered_language", dict(ALL5_ECHO),
        status="PUBLISHED", trust="ORACLE_VERIFIED", verified_language="rust"),
    _fx("trust_verified_language_upper_case", dict(ALL5_ECHO),
        status="PUBLISHED", trust="ORACLE_VERIFIED",
        verified_language="PYTHON"),
]

FIRST_PK = 970001


def fixture_digest():
    """Identity of the bank: a baseline is only valid for the bank it saw."""
    blob = json.dumps(
        [dict(spec, materialised_cases=CASE_SETS[spec["cases"]]())
         for spec in FIXTURES], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _content(spec):
    if spec["content"] == "placeholder":
        return f"{Question.PLACEHOLDER_MARKER} placeholder statement."
    return f"A real statement for {spec['title']}."


def build_bank():
    """Create every fixture row. Returns {title: Question}."""
    portal = CodingPortal.objects.create(name="QPL1 Equivalence Portal")
    topic, _ = Topic.objects.get_or_create(
        name=TOPIC, defaults={"structure_type": "flat", "portal": portal})
    bank = {}
    for index, spec in enumerate(FIXTURES):
        pk = spec["pk"] or FIRST_PK + index
        bank[spec["title"]] = Question.objects.create(
            id=pk, title=spec["title"], content=_content(spec), topic=topic,
            base_difficulty=1000.0 + 10.0 * index,
            boilerplate_code=dict(spec["starters"]),
            hidden_test_cases=CASE_SETS[spec["cases"]](),
            hidden_wrapper_code=dict(spec["wrapper"]),
            execution_contract_version=spec["version"],
            status=spec["status"], trust_state=spec["trust"],
            verified_language=spec["verified_language"])
    return topic, bank


# ═════════════════════════════════════════════════════════════
# Observation
# ═════════════════════════════════════════════════════════════

def _readiness(call):
    try:
        result = call()
    except Exception as exc:  # recorded, never swallowed: it is the answer
        return {"raises": type(exc).__name__}
    return {"verdict": result.verdict, "cause": result.cause,
            "reason": result.reason}


def _payload_languages(question):
    try:
        return {"ready": language_readiness.ready_languages(question),
                "blocked": language_readiness.blocked_languages(question)}
    except Exception as exc:
        return {"raises": type(exc).__name__}


def observe(topic, bank, learner):
    """
    Everything the gate compares, keyed by fixture title, plus the
    informational non-Python record. Reads only.
    """
    ids = {q.pk: title for title, q in bank.items()}
    servable = set(coding_views._servable_questions()
                   .filter(pk__in=ids).values_list("pk", flat=True))
    undeliverable = set(deliverability.undeliverable_ids(
        Question.objects.filter(pk__in=ids)))
    # A SET: `_candidate_questions` is deliberately unordered; the order is
    # `_select_question`'s, observed below.
    candidates = sorted(ids[pk] for pk in coding_views._candidate_questions(
        learner, topic.name).values_list("pk", flat=True) if pk in ids)
    selected = {}
    for elo in SELECT_ELOS:
        chosen = coding_views._select_question(learner, topic.name, elo)
        selected[str(int(elo))] = ids.get(getattr(chosen, "pk", None))

    gated, informational = {}, {}
    for title, question in bank.items():
        question.refresh_from_db()
        blocker = deliverability.blocker(question)
        python_source = language_readiness.boilerplate_for(question, "python")
        gated[title] = {
            "servable": question.pk in servable,
            "servable_single": coding_views._servable_question(
                question.pk) is not None,
            "undeliverable": question.pk in undeliverable,
            "deliverability_cause": getattr(blocker, "cause", None),
            "deliverability_reason": getattr(blocker, "reason", None),
            "python_readiness": _readiness(
                lambda q=question: language_readiness.assess(q, "python")),
            "python_source_readiness": _readiness(
                lambda s=python_source, q=question:
                language_readiness.assess_source(
                    s or "", "python", deliverability._declared_version(q))),
            "unregistered_language_readiness": _readiness(
                lambda q=question: language_readiness.assess(q, "rust")),
            "adaptive_eligible_for": {
                probe: question.adaptive_eligible_for(probe)
                for probe in TRUST_PROBES},
            "adaptive_eligible_for_none": question.adaptive_eligible_for(None),
            "is_adaptive_eligible": question.is_adaptive_eligible,
            "trust_summary": question.trust_summary(),
            "status": question.status,
            "trust_state": question.trust_state,
            "verified_language": question.verified_language,
        }
        informational[title] = {
            "language_readiness": {
                lang: _readiness(lambda q=question, k=lang:
                                 language_readiness.assess(q, k))
                for lang in LANGS},
            "payload_languages": _payload_languages(question),
        }
    return {"fixtures": gated, "candidates": candidates,
            "selected_by_elo": selected, "informational": informational}


def _head():
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(BASELINE.parent),
            capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def load_baseline():
    if not BASELINE.exists():
        pytest.fail(f"{BASELINE.name} is missing: the gate has nothing to "
                    f"compare against. It is generated once, on the release "
                    f"candidate, with {WRITE_FLAG}=1.")
    return json.loads(BASELINE.read_text(encoding="utf-8"))


@pytest.fixture
def learner(db, django_user_model):
    user = django_user_model.objects.create_user(
        username="qpl1-equivalence-learner", password="pw",
        email="qpl1@example.com")
    UserCodingProfile.objects.create(user=user, elo_rating=1200)
    return user


@pytest.fixture
def observed(db, learner):
    topic, bank = build_bank()
    return observe(topic, bank, learner)


# ═════════════════════════════════════════════════════════════
# Baseline generation (RC parent only)
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.skipif(os.environ.get(WRITE_FLAG) != "1",
                    reason=f"baseline generation needs {WRITE_FLAG}=1")
def test_write_the_baseline(observed):
    head = _head()
    assert head.startswith(BASELINE_COMMIT_PREFIX), (
        f"the baseline must be taken on the release candidate "
        f"{BASELINE_COMMIT_PREFIX}, not {head}")
    document = {"schema": SCHEMA, "generated_at": head,
                "fixture_digest": fixture_digest(),
                "fixture_count": len(FIXTURES), **observed}
    BASELINE.write_bytes((json.dumps(document, indent=1, sort_keys=True)
                          + "\n").encode("utf-8"))


# ═════════════════════════════════════════════════════════════
# The gate: serving and trust are unchanged
# ═════════════════════════════════════════════════════════════

def test_the_baseline_was_taken_on_the_release_candidate():
    baseline = load_baseline()
    assert baseline["schema"] == SCHEMA
    assert baseline["generated_at"].startswith(BASELINE_COMMIT_PREFIX)


def test_the_fixture_bank_is_the_one_the_baseline_saw():
    """Editing a fixture after the baseline would void every comparison."""
    baseline = load_baseline()
    assert baseline["fixture_digest"] == fixture_digest()
    assert baseline["fixture_count"] == len(FIXTURES)
    assert set(baseline["fixtures"]) == {f["title"] for f in FIXTURES}


#: Serving changes the OWNER DECIDED after the baseline was taken. The
#: baseline stays as recorded on the release candidate; each entry here is
#: exact — the baseline must still hold the old value and the observation
#: the new one — and every entry must actually occur, so this is a named
#: list of decisions, not an exemption.
#:   QP-G90 GR-124 (owner decision 2026-12-10): BLOCKED is never served.
WITHHELD_SINCE_BASELINE = ("trust_verified_but_blocked",)
DECIDED_CHANGES = {
    "trust_verified_but_blocked.servable": (True, False),
    "trust_verified_but_blocked.servable_single": (True, False),
    # a dict field: only the named keys change, everything else is equal
    "trust_verified_but_blocked.trust_summary": ({"servable": True},
                                                 {"servable": False}),
}


def _field(observed, baseline, *names):
    mismatches = {}
    for title, expected in baseline["fixtures"].items():
        got = observed["fixtures"][title]
        for name in names:
            if got[name] != expected[name]:
                mismatches[f"{title}.{name}"] = {"baseline": expected[name],
                                                 "now": got[name]}
    return _without_decided(mismatches, names)


def _without_decided(mismatches, names):
    """Drop exactly the decided changes; insist each one is present."""
    left = dict(mismatches)
    for key, (old, new) in DECIDED_CHANGES.items():
        if key.rsplit(".", 1)[1] not in names:
            continue
        diff = left.pop(key, None)
        assert diff is not None, f"decided change {key} no longer occurs"
        if isinstance(old, dict):
            assert all(diff["baseline"].get(k) == v for k, v in old.items())
            assert diff["now"] == {**diff["baseline"], **new}, key
        else:
            assert (diff["baseline"], diff["now"]) == (old, new), key
    return left


@pytest.mark.django_db
def test_servable_ids_are_unchanged(observed):
    baseline = load_baseline()
    assert _field(observed, baseline, "servable", "servable_single") == {}


@pytest.mark.django_db
def test_candidate_order_and_selection_are_unchanged(observed):
    baseline = load_baseline()
    assert all(title in baseline["candidates"]
               for title in WITHHELD_SINCE_BASELINE)
    assert observed["candidates"] == [
        title for title in baseline["candidates"]
        if title not in WITHHELD_SINCE_BASELINE]
    assert observed["selected_by_elo"] == baseline["selected_by_elo"]


@pytest.mark.django_db
def test_undeliverable_ids_and_their_causes_are_unchanged(observed):
    baseline = load_baseline()
    assert _field(observed, baseline, "undeliverable", "deliverability_cause",
                  "deliverability_reason") == {}


@pytest.mark.django_db
def test_python_readiness_classifications_are_unchanged(observed):
    baseline = load_baseline()
    assert _field(observed, baseline, "python_readiness",
                  "python_source_readiness",
                  "unregistered_language_readiness") == {}


@pytest.mark.django_db
def test_trust_eligibility_is_unchanged_in_every_language(observed):
    baseline = load_baseline()
    assert _field(observed, baseline, "adaptive_eligible_for",
                  "adaptive_eligible_for_none", "is_adaptive_eligible") == {}


@pytest.mark.django_db
def test_trust_and_publication_semantics_are_unchanged(observed):
    baseline = load_baseline()
    assert _field(observed, baseline, "trust_summary", "status",
                  "trust_state", "verified_language") == {}


# ═════════════════════════════════════════════════════════════
# The bank is what it claims to be
# ═════════════════════════════════════════════════════════════

#: Python readiness causes a QUESTION can reach ("" is READY). NO_HARNESS
#: cannot: a v2 Python wrapper exists. NO_ENTRY_POINT cannot: it is
#: self-contained only.
REACHABLE_PYTHON_CAUSES = {
    "", language_readiness.NO_STARTER, language_readiness.NO_SOLUTION_CLASS,
    language_readiness.UNPARSEABLE, language_readiness.UNDEFINED_ANNOTATION,
    language_readiness.STRUCTURAL_TYPE,
    language_readiness.STRUCTURAL_UNSUPPORTED}


def test_the_bank_reaches_every_python_readiness_cause():
    baseline = load_baseline()
    causes = {row["python_readiness"].get("cause")
              for row in baseline["fixtures"].values()
              if "raises" not in row["python_readiness"]}
    raised = {row["python_readiness"]["raises"]
              for row in baseline["fixtures"].values()
              if "raises" in row["python_readiness"]}
    assert REACHABLE_PYTHON_CAUSES <= causes
    assert raised == {"UnknownExecutionContract"}


def test_the_bank_reaches_every_structural_cause():
    baseline = load_baseline()
    causes = {row["deliverability_cause"]
              for row in baseline["fixtures"].values()}
    assert {language_readiness.STRUCTURAL_TYPE,
            language_readiness.STRUCTURAL_UNSUPPORTED,
            deliverability.STRUCTURAL_UNDECLARED} <= causes


def test_the_bank_has_trusted_and_untrusted_rows_in_every_language():
    baseline = load_baseline()
    for lang in LANGS:
        flags = {row["adaptive_eligible_for"][lang]
                 for row in baseline["fixtures"].values()}
        assert flags == {True, False}, lang


def test_the_bank_has_servable_and_unservable_rows():
    baseline = load_baseline()
    flags = {row["servable"] for row in baseline["fixtures"].values()}
    assert flags == {True, False}


# ═════════════════════════════════════════════════════════════
# QP-L1 behaviour on the same bank (added after the cherry-pick)
#
# Four different things, kept apart on purpose:
#   deliverability  can the platform grade it at all (serving, above);
#   readiness       does a language's starter and suite fit its harness;
#   trust           Question.adaptive_eligible_for(language);
#   certification   none of the above, and nothing here claims it.
# ═════════════════════════════════════════════════════════════

#: The rows declaring a contract version no harness knows. Every readiness
#: engine raises on them — the release candidate's too — so the census
#: counts them as assessment ERRORS rather than naming a state (GR-94).
UNKNOWN_CONTRACT_FIXTURES = ("py_unknown_contract_plain",
                             "py_unknown_contract_tree")
NON_PYTHON = tuple(lang for lang in LANGS if lang != "python")


@pytest.fixture
def bank(db):
    _topic, rows = build_bank()
    return rows


def plain_context(bank):
    return qr.BankContext.load(question_ids=[q.pk for q in bank.values()])


def full_evidence_context(bank):
    """
    The real context plus, for EVERY language of every fixture: an APPROVED
    reference, a SUCCESS Oracle execution of it on every case whose output
    equals the stored answer, and a passing quality approval.

    Synthetic and deliberately generous. With every evidence rung satisfied
    in every language, the trust predicate is the only gate left, so a
    language reaching TRUST_VERIFIED or ADAPTIVE_ELIGIBLE without being the
    verified language could only be cross-language inheritance.
    """
    reference_ids, references, runs, approvals, successes = {}, {}, {}, {}, {}
    next_id = 880001
    for question in bank.values():
        cases = question.hidden_test_cases
        if not isinstance(cases, list):
            continue
        for lang in LANGS:
            reference_ids.setdefault(question.pk, {})[lang] = next_id
            references.setdefault(question.pk, []).append(lang)
            for case in cases:
                if not isinstance(case, dict):
                    continue
                runs.setdefault(question.pk, []).append(qr.OracleRun(
                    lang, next_id,
                    provenance.case_identity(str(case.get("stdin", ""))),
                    "SUCCESS", str(case.get("expected_output", ""))))
                successes[question.pk] = successes.get(question.pk, 0) + 1
            approvals.setdefault(question.pk, []).append(qr.Approval(
                quality_passed=True, promoted=True, language=lang))
            next_id += 1
    return replace(plain_context(bank), reference_ids=reference_ids,
                   references={k: tuple(sorted(v))
                               for k, v in references.items()},
                   oracle_runs=runs, approvals=approvals,
                   oracle_success=successes)


def states(question, context):
    """{language: LanguageReadiness} from the QP-L1 report."""
    report = qr.assess(question, context)
    return {row.language: row for row in report.language_readiness}


def codes(row):
    return [blocker.code for blocker in row.blockers]


# ── 0 UNKNOWN, and only UNKNOWN was decided ─────────────────────────────

def test_no_language_state_is_unknown():
    assert "UNKNOWN" not in qr.LANGUAGE_STATES
    assert language_readiness.UNKNOWN not in qr.LANGUAGE_STATES


@pytest.mark.django_db
def test_every_fixture_gets_a_decided_verdict_and_a_named_state(bank):
    context = plain_context(bank)
    for title, question in bank.items():
        if title in UNKNOWN_CONTRACT_FIXTURES:
            continue
        for lang in LANGS:
            verdict = language_readiness.assess(question, lang).verdict
            assert verdict in (language_readiness.READY,
                               language_readiness.NOT_READY), (title, lang)
        for lang, row in states(question, context).items():
            assert row.verdict != language_readiness.UNKNOWN, (title, lang)
            assert row.state in qr.LANGUAGE_STATES, (title, lang)
            if row.state != qr.LANGUAGE_ADAPTIVE_ELIGIBLE:
                assert row.blockers and row.blockers[0].code, (title, lang)


@pytest.mark.django_db
def test_qpl1_only_decides_what_the_release_candidate_left_unknown(bank):
    """
    Against the informational record taken on 2759499: Python, C and C++
    are untouched; a Java or JavaScript verdict the candidate had DECIDED is
    unchanged, cause and all; only UNKNOWN moved, and nothing is UNKNOWN now.
    """
    baseline = load_baseline()["informational"]
    moved = 0
    for title, question in bank.items():
        for lang in LANGS:
            before = baseline[title]["language_readiness"][lang]
            now = _readiness(lambda q=question, k=lang:
                             language_readiness.assess(q, k))
            if lang not in ("java", "javascript") or "raises" in before:
                assert now == before, (title, lang)
            elif before["verdict"] != language_readiness.UNKNOWN:
                assert (now["verdict"], now["cause"]) == (
                    before["verdict"], before["cause"]), (title, lang)
            else:
                assert now["verdict"] != language_readiness.UNKNOWN
                moved += 1
    # 28 Java + 24 JavaScript cells were UNKNOWN on the candidate.
    assert moved == 52


@pytest.mark.django_db
def test_the_advisory_languages_field_only_loses_what_qpl1_proved_broken(
        bank):
    """
    `languages.ready` in the question payload is advisory (P2.35: reported,
    never enforced; the SPA does not read it). It may lose a Java or
    JavaScript entry QP-L1 now proves NOT_READY — never anything else.
    """
    baseline = load_baseline()["informational"]
    for title, question in bank.items():
        before = baseline[title]["payload_languages"]
        now = _payload_languages(question)
        if "raises" in before:
            assert now == before, title
            continue
        lost = set(before["ready"]) - set(now["ready"])
        assert set(now["ready"]) <= set(before["ready"]), title
        assert lost <= {"java", "javascript"}, title
        for lang in lost:
            assert lang in now["blocked"], (title, lang)
        for lang in ("python", "c", "cpp"):
            assert now["blocked"].get(lang) == before["blocked"].get(lang)


# ── The five-language negative matrix ───────────────────────────────────

#: (fixture, language, state, first blocker code, dimension). Read from the
#: report with the bank's real (empty) evidence context.
NEGATIVE_MATRIX = [
    # JavaScript
    ("py_v3_contract_all_five", "javascript", "NOT_SUPPORTED",
     "CONTRACT_PYTHON_ONLY", "malformed contract"),
    ("non_text_case_all_five", "javascript", "INPUT_BINDING_INVALID",
     "NON_TEXT_CASE", "malformed contract"),
    ("js_static_only_method", "javascript", "CONTRACT_INVALID",
     "JS_NO_PROTOTYPE_METHOD", "starter shape"),
    ("js_unclosed_class", "javascript", "CONTRACT_INVALID",
     "JS_UNPARSEABLE", "starter shape"),
    ("js_solution_not_a_constructor", "javascript", "CONTRACT_INVALID",
     "JS_NO_SOLUTION_CONSTRUCTOR", "starter shape"),
    ("js_no_solution_name", "javascript", "CONTRACT_INVALID",
     "NO_SOLUTION_CLASS", "starter shape"),
    ("js_arity_disagrees", "javascript", "CONTRACT_INVALID",
     "SIGNATURE_DISAGREES", "signature mismatch"),
    ("js_first_method_is_not_graded", "javascript", "CONTRACT_INVALID",
     "SIGNATURE_DISAGREES", "signature mismatch"),
    ("js_unsafe_integer_case", "javascript", "INPUT_BINDING_INVALID",
     "INPUT_MISBINDS", "unbindable input"),
    ("python_bool_answer_form_all_five", "javascript", "OUTPUT_INVALID",
     "INTENT_UNESTABLISHED", "output contract"),
    ("js_structure_declared_only_in_python", "javascript",
     "CONTRACT_INVALID", "STRUCTURAL_UNDELIVERABLE", "structural"),
    # Java
    ("py_v3_contract_all_five", "java", "NOT_SUPPORTED",
     "CONTRACT_PYTHON_ONLY", "malformed contract"),
    ("non_text_case_all_five", "java", "INPUT_BINDING_INVALID",
     "NON_TEXT_CASE", "malformed contract"),
    ("java_literal_backslash_n", "java", "CONTRACT_INVALID",
     "JAVA_UNPARSEABLE", "malformed contract"),
    ("java_public_solution_class", "java", "CONTRACT_INVALID",
     "JAVA_PUBLIC_SOLUTION_CLASS", "starter shape"),
    ("java_abstract_solution", "java", "CONTRACT_INVALID",
     "JAVA_NOT_INSTANTIABLE", "starter shape"),
    ("java_two_public_methods", "java", "CONTRACT_INVALID",
     "JAVA_AMBIGUOUS_PUBLIC_METHODS", "starter shape"),
    ("java_unresolved_parameter_type", "java", "CONTRACT_INVALID",
     "JAVA_TYPE_UNRESOLVED", "starter shape"),
    ("java_arity_disagrees", "java", "CONTRACT_INVALID",
     "SIGNATURE_DISAGREES", "signature mismatch"),
    ("java_parameter_type_disagrees", "java", "CONTRACT_INVALID",
     "SIGNATURE_DISAGREES", "signature mismatch"),
    ("java_unbindable_long_v1", "java", "CONTRACT_INVALID",
     "JAVA_PARAMETER_UNBINDABLE", "unbindable parameter"),
    ("java_generic_method", "java", "CONTRACT_INVALID",
     "JAVA_PARAMETER_UNBINDABLE", "unbindable parameter"),
    ("java_int_overflow_case", "java", "INPUT_BINDING_INVALID",
     "INPUT_THROWS", "unbindable input"),
    ("java_return_unrenderable_v1", "java", "CONTRACT_INVALID",
     "JAVA_RETURN_UNRENDERABLE", "output contract"),
    ("python_bool_answer_form_all_five", "java", "OUTPUT_INVALID",
     "INTENT_UNESTABLISHED", "output contract"),
    ("java_treenode_v1", "java", "CONTRACT_INVALID",
     "STRUCTURAL_UNDELIVERABLE", "structural"),
    # C and C++ — the whole-program contract QP-L1 models (GR-90)
    ("py_v3_contract_all_five", "c", "NOT_SUPPORTED",
     "CONTRACT_PYTHON_ONLY", "malformed contract"),
    ("py_v3_contract_all_five", "cpp", "NOT_SUPPORTED",
     "CONTRACT_PYTHON_ONLY", "malformed contract"),
    ("non_text_case_all_five", "c", "INPUT_BINDING_INVALID",
     "NON_TEXT_CASE", "malformed contract"),
    ("non_text_case_all_five", "cpp", "INPUT_BINDING_INVALID",
     "NON_TEXT_CASE", "malformed contract"),
    ("c_no_main", "c", "CONTRACT_INVALID", "NO_ENTRY_POINT",
     "starter shape"),
    ("cpp_no_main", "cpp", "CONTRACT_INVALID", "NO_ENTRY_POINT",
     "starter shape"),
    ("c_inconsistent_stdin_shape", "c", "INPUT_BINDING_INVALID",
     "INCONSISTENT_STDIN_SHAPE", "unbindable input"),
    ("c_inconsistent_stdin_shape", "cpp", "INPUT_BINDING_INVALID",
     "INCONSISTENT_STDIN_SHAPE", "unbindable input"),
    ("cpp_inconsistent_answer_form", "c", "OUTPUT_INVALID",
     "INCONSISTENT_ANSWER_FORM", "output contract"),
    ("cpp_inconsistent_answer_form", "cpp", "OUTPUT_INVALID",
     "INCONSISTENT_ANSWER_FORM", "output contract"),
    ("py_structural_type_tree_v1", "c", "CONTRACT_INVALID",
     "STRUCTURAL_UNDELIVERABLE", "structural"),
    ("py_structural_type_tree_v1", "cpp", "CONTRACT_INVALID",
     "STRUCTURAL_UNDELIVERABLE", "structural"),
]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "title,lang,state,code,dimension", NEGATIVE_MATRIX,
    ids=[f"{lang}-{title}" for title, lang, *_rest in NEGATIVE_MATRIX])
def test_a_defined_failure_returns_its_named_state(bank, title, lang, state,
                                                   code, dimension):
    row = states(bank[title], plain_context(bank))[lang]
    assert (row.state, codes(row)[0]) == (state, code), dimension
    assert not bank[title].adaptive_eligible_for(lang)


def test_the_matrix_covers_every_dimension_in_every_non_python_language():
    required = {"malformed contract", "starter shape", "unbindable input",
                "output contract"}
    for lang in NON_PYTHON:
        dimensions = {d for _t, k, _s, _c, d in NEGATIVE_MATRIX if k == lang}
        assert required <= dimensions, lang
    for lang in ("java", "javascript"):
        assert "signature mismatch" in {d for _t, k, _s, _c, d
                                        in NEGATIVE_MATRIX if k == lang}


@pytest.mark.django_db
@pytest.mark.xfail(strict=True, reason=(
    "GR-90: QP-L1 classifies C/C++ under the previous whole-program "
    "contract, which has no function signature to compare. Under the "
    "approved function-binding contract this is a named failure; QP-L1 "
    "reports REFERENCE_MISSING. Not fixed here (D-core reconciliation)."))
@pytest.mark.parametrize("lang", ["c", "cpp"])
def test_a_c_or_cpp_signature_disagreement_is_named(bank, lang):
    row = states(bank["cpp_function_signature_disagrees_gr90"],
                 plain_context(bank))[lang]
    assert row.state == "CONTRACT_INVALID"


@pytest.mark.django_db
@pytest.mark.xfail(strict=True,
                   raises=execution_contract.UnknownExecutionContract,
                   reason=("GR-94: a row declaring an unknown contract "
                           "version is an assessment ERROR in every "
                           "readiness engine (pre-existing on the release "
                           "candidate), not a named state"))
@pytest.mark.parametrize("title", UNKNOWN_CONTRACT_FIXTURES)
def test_an_unknown_contract_version_gets_a_named_state(bank, title):
    for row in states(bank[title], plain_context(bank)).values():
        assert row.state in qr.LANGUAGE_STATES


# ── Trust is per language: no inheritance ──────────────────────────────

@pytest.mark.django_db
def test_a_python_verified_question_is_never_adaptive_eligible_elsewhere(
        bank):
    """
    Every evidence rung satisfied in every language; trusted in Python.
    Python reaches ADAPTIVE_ELIGIBLE; every other language stops at
    TRUST_PENDING, whatever its own evidence says.
    """
    question = bank["trust_python_verified_published"]
    rows = states(question, full_evidence_context(bank))
    assert rows["python"].state == qr.LANGUAGE_ADAPTIVE_ELIGIBLE
    assert rows["python"].blockers == ()
    for lang in NON_PYTHON:
        assert rows[lang].state == qr.TRUST_PENDING, lang
        assert codes(rows[lang]) == [qr.NOT_ORACLE_VERIFIED], lang
        assert "verified in python" in rows[lang].blockers[0].detail
        assert not question.adaptive_eligible_for(lang)


@pytest.mark.django_db
def test_trust_follows_the_verified_language_in_both_directions(bank):
    context = full_evidence_context(bank)
    expected = {
        "trust_js_alias_verified_published": "javascript",
        "trust_cpp_verified_published": "cpp",
        "trust_verified_language_upper_case": "python",
    }
    for title, trusted in expected.items():
        rows = states(bank[title], context)
        assert rows[trusted].state == qr.LANGUAGE_ADAPTIVE_ELIGIBLE, title
        for lang in LANGS:
            if lang != trusted:
                assert rows[lang].state == qr.TRUST_PENDING, (title, lang)


@pytest.mark.django_db
def test_c_and_cpp_do_not_share_trust(bank):
    rows = states(bank["trust_cpp_verified_published"],
                  full_evidence_context(bank))
    assert rows["cpp"].state == qr.LANGUAGE_ADAPTIVE_ELIGIBLE
    assert rows["c"].state == qr.TRUST_PENDING


@pytest.mark.django_db
def test_verified_but_unpublished_is_trust_verified_in_its_language_only(
        bank):
    context = full_evidence_context(bank)
    for title in ("trust_verified_but_blocked",
                  "trust_verified_pending_review"):
        rows = states(bank[title], context)
        assert (rows["python"].state, codes(rows["python"])) == (
            qr.TRUST_VERIFIED, [qr.NOT_PUBLISHED]), title
        for lang in NON_PYTHON:
            assert rows[lang].state == qr.TRUST_PENDING, (title, lang)


@pytest.mark.django_db
def test_no_language_inherits_trust_anywhere_in_the_bank(bank):
    """
    Bank-wide, under full evidence: TRUST_VERIFIED and ADAPTIVE_ELIGIBLE
    occur only in the question's own verified language, ADAPTIVE_ELIGIBLE
    only where the model's predicate holds — and exactly these cells.
    """
    context = full_evidence_context(bank)
    eligible = set()
    for title, question in bank.items():
        if title in UNKNOWN_CONTRACT_FIXTURES:
            continue
        verified = languages.canonical(question.verified_language)
        for lang, row in states(question, context).items():
            if row.state in (qr.TRUST_VERIFIED, qr.LANGUAGE_ADAPTIVE_ELIGIBLE):
                assert lang == verified, (title, lang)
                assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
            if row.state == qr.LANGUAGE_ADAPTIVE_ELIGIBLE:
                assert question.adaptive_eligible_for(lang), (title, lang)
                eligible.add((title, lang))
            if verified == "python" and lang != "python":
                assert row.state != qr.LANGUAGE_ADAPTIVE_ELIGIBLE
    assert eligible == {
        ("trust_python_verified_published", "python"),
        ("trust_js_alias_verified_published", "javascript"),
        ("trust_cpp_verified_published", "cpp"),
        ("trust_verified_language_upper_case", "python"),
    }


# ── Readiness is reported, not enforced, and is not certification ───────

@pytest.mark.django_db
def test_a_trusted_language_whose_starter_is_broken_is_flagged_not_hidden(
        bank):
    """
    The model says eligible; readiness says the starter cannot compile.
    QP-L1 reports the disagreement (TRUST_INVARIANT_BROKEN) and changes
    neither trust nor serving: readiness is not enforced (GR-91).
    """
    context = full_evidence_context(bank)
    java = bank["trust_java_verified_broken_java_starter"]
    row = states(java, context)["java"]
    assert row.state == "CONTRACT_INVALID"
    assert codes(row) == ["JAVA_PUBLIC_SOLUTION_CLASS",
                          qr.TRUST_INVARIANT_BROKEN]
    assert java.adaptive_eligible_for("java")
    assert java.pk in set(coding_views._servable_questions()
                          .values_list("pk", flat=True))

    c_row = states(bank["trust_c_verified_but_undeliverable"], context)["c"]
    assert codes(c_row) == [qr.STRUCTURAL_UNDELIVERABLE,
                            qr.TRUST_INVARIANT_BROKEN]
    assert bank["trust_c_verified_but_undeliverable"].adaptive_eligible_for(
        "c")


@pytest.mark.django_db
def test_zero_unknown_is_not_certification(bank):
    """
    With the bank's real evidence — none — every cell is decided and named,
    yet NO cell is ADAPTIVE_ELIGIBLE, and every cell the trust predicate
    calls eligible is flagged TRUST_INVARIANT_BROKEN. A complete
    classification certifies nothing.
    """
    context = plain_context(bank)
    for title, question in bank.items():
        if title in UNKNOWN_CONTRACT_FIXTURES:
            continue
        for lang, row in states(question, context).items():
            assert row.state != qr.LANGUAGE_ADAPTIVE_ELIGIBLE, (title, lang)
            if question.adaptive_eligible_for(lang):
                assert qr.TRUST_INVARIANT_BROKEN in codes(row), (title, lang)


@pytest.mark.django_db
def test_per_language_readiness_is_reported_not_enforced_in_serving(bank):
    """GR-91 is a decision for the owner, not something QP-L1i makes."""
    servable = set(coding_views._servable_questions()
                   .values_list("pk", flat=True))
    for title in ("java_public_solution_class", "js_static_only_method",
                  "c_no_main", "cpp_no_main", "java_unbindable_long_v1"):
        question = bank[title]
        assert not all(language_readiness.assess(question, lang).ready
                       for lang in LANGS), title
        assert question.pk in servable, title
