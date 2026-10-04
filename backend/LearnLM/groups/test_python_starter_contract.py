"""
The Python reflection-starter contract (M2 P2.38 / Phase 1 M6).

293 of 1,788 servable questions shipped a Python starter that cannot execute.
The generation validator was the reason: it checked that a starter CONTAINED
the word `Solution` and that its parameters CARRIED annotations, but it never
parsed the template and never asked whether the annotation names resolve.

So it accepted both of the largest failure classes:

    nums: List[int]      NameError before the learner's first line — the
                         harness emits no imports, and `List` is not a
                         builtin. 84 questions.

    class Solution: def f(self, x: int) -> int: pass
                         newlines lost somewhere in generation; does not
                         parse at all. 21 questions.

The repair was at the validator, not in 293 rows: it delegated to
`language_readiness`, which is the one definition of "can this execute".

D-core Phase 0 deleted `reseed_questions`, the generator that validator
belonged to (it wrote LLM content and hidden tests with no gate), and its
validator tests with it. What remains here is the part that outlives it: the
annotation repair is semantics-preserving, and readiness is the judge.

`structural_type` is deliberately still allowed through — a signature naming
TreeNode cannot execute either, but that is the M5 gap, and blocking it here
would make every tree question ungeneratable while M5 is undecided.
"""

import ast
import inspect
import re

from groups import language_readiness

GOOD = ("class Solution:\n"
        "    def f(self, nums: list[int]) -> int:\n        pass\n")
CAPITAL_LIST = ("class Solution:\n"
                "    def f(self, nums: List[int]) -> int:\n        pass\n")
STRUCTURAL = ("class Solution:\n"
              "    def f(self, root: TreeNode) -> bool:\n        pass\n")


def test_the_generator_prompt_documents_the_lowercase_convention():
    """
    The prompt and the validator must agree, or generation produces starters
    its own validator then rejects.
    """
    from groups import ai_services

    source = inspect.getsource(ai_services.generate_full_question)

    assert "list[int]" in source
    assert "List[int]" not in source


# ═════════════════════════════════════════════════════════════
# The repair itself is annotation-only and semantics-preserving
# ═════════════════════════════════════════════════════════════

PEP585 = {"List": "list", "Dict": "dict", "Set": "set",
          "Tuple": "tuple", "FrozenSet": "frozenset"}


def lower_generics(source):
    out = source
    for old, new in PEP585.items():
        out = re.sub(r"\b" + old + r"\[", new + "[", out)
    return out


def test_the_repair_changes_only_annotations():
    """
    Structural equality apart from annotations. A repair that renamed a
    parameter or touched a body would be a different action with a different
    review — which is exactly why `remediate_boilerplate` compares syntax
    trees rather than text.
    """
    before = ast.parse(CAPITAL_LIST)
    after = ast.parse(lower_generics(CAPITAL_LIST))

    before_fn = [n for n in ast.walk(before) if isinstance(n, ast.FunctionDef)][0]
    after_fn = [n for n in ast.walk(after) if isinstance(n, ast.FunctionDef)][0]

    assert before_fn.name == after_fn.name
    assert [a.arg for a in before_fn.args.args] == \
           [a.arg for a in after_fn.args.args]
    assert ast.dump(ast.Module(body=before_fn.body, type_ignores=[])) == \
           ast.dump(ast.Module(body=after_fn.body, type_ignores=[]))


def test_the_repair_makes_the_starter_ready():
    assert language_readiness.assess_source(
        lower_generics(CAPITAL_LIST), "python").verdict == \
        language_readiness.READY


def test_the_repair_does_not_touch_an_already_correct_starter():
    assert lower_generics(GOOD) == GOOD


def test_the_repair_does_not_rescue_a_structural_type():
    """
    Lowercasing generics says nothing about TreeNode. The M5 gap must not be
    hidden by a repair aimed at a different cause.
    """
    result = language_readiness.assess_source(
        lower_generics(STRUCTURAL), "python")

    assert result.cause == language_readiness.STRUCTURAL_TYPE
