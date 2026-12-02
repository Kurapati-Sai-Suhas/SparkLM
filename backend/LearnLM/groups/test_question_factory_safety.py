"""
Question Factory safety (M2 P2.7b) — the generation validators.

reseed_questions was a PROPOSAL mechanism, not a grading-truth publisher. The
four defects the P2.7b audit proved were silent: nothing errored, nothing
logged, the question simply became worse:

  * `{"python": starter}` replaced the whole boilerplate dict, so a
    plain-string response deleted java/cpp/js/c;
  * the floor was two cases;
  * C and C++ starters were `class Solution` templates, but both languages are
    self-contained and run with no wrapper, so they have no entry point and
    cannot link;
  * python starters carried no parameter annotations, so the v2 grader falls
    back to a heuristic that cannot tell a one-element list from a scalar.

── QP-G86b (2026-12-02): the write path is retired ─────────────────────────

The command no longer writes anything, so the tests that exercised its save
(`_save_question`) are gone with it. Each guarantee they held is now held
more strongly — for every column, in every language, at once — by
`test_qpg86b_legacy_reseed_retired`, whose invocations issue no database
query at all and whose module contains no write call:

  boilerplate merge, no language ever disappears, plain-string response,
  custom wrapper untouched, idempotent boilerplate    -> the row is unchanged
  existing suite never overwritten, count never
  decreases, empty suite never armed, three runs
  never arm                                            -> the row is unchanged
  contract never changed, only intended fields        -> the row is unchanged

What remains here are the PURE validators the module still carries (the
floor, the C/C++ entry point, reflection classes, Python annotations) and the
provenance tag. They write nothing and no production code calls them; they
pin contracts the documentation still cites.
"""

import pytest

from groups.management.commands.reseed_questions import (
    Command, MIN_TEST_CASES, SOURCE_LLM_UNVERIFIED, tag_unverified,
)

PY_OK = "class Solution:\n    def solve(self, x: int) -> int:\n        pass"
JAVA_OK = "class Solution { public int solve(int x) { return 0; } }"
JS_OK = "class Solution { solve(x) {} }"
C_OK = "#include <stdio.h>\nint main(void) { return 0; }"
CPP_OK = "#include <bits/stdc++.h>\nint main() { return 0; }"


@pytest.fixture
def cmd():
    return Command()


def payload(starter, n_cases=12):
    return {
        "content": "<p>A statement long enough to satisfy the length check.</p>",
        "starter_code": starter,
        "hidden_test_cases": [
            {"stdin": str(i), "expected_output": str(i)} for i in range(n_cases)
        ],
    }


# ─────────────────────────────────────────────────────────────
# The hidden-test floor
# ─────────────────────────────────────────────────────────────

def test_the_floor_is_twelve():
    assert MIN_TEST_CASES == 12


@pytest.mark.parametrize("count,accepted", [
    (0, False), (1, False), (11, False), (12, True), (13, True), (20, True),
])
def test_the_floor_is_enforced_at_the_boundary(cmd, count, accepted):
    error = cmd._validate_ai_payload(payload({"python": PY_OK}, n_cases=count))

    assert (error is None) is accepted, error


# ─────────────────────────────────────────────────────────────
# The provenance tag
# ─────────────────────────────────────────────────────────────

def test_generated_cases_are_tagged_unverified():
    """
    Every case the generator proposed was tagged as LLM-produced with NOTHING
    executed against it. (Before QP-G86b this test also drove the save; the
    save no longer exists.)
    """
    tagged = tag_unverified(payload(PY_OK)["hidden_test_cases"])

    assert all(c["source"] == SOURCE_LLM_UNVERIFIED for c in tagged)


def test_tagging_does_not_alter_the_values_it_tags():
    original = [{"stdin": "a", "expected_output": "b"}]

    tagged = tag_unverified(original)

    assert tagged[0]["stdin"] == "a"
    assert tagged[0]["expected_output"] == "b"
    assert original[0] == {"stdin": "a", "expected_output": "b"}  # not mutated


# ─────────────────────────────────────────────────────────────
# C/C++ execution model
# ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("language", ["c", "cpp"])
def test_a_self_contained_template_without_main_is_rejected(cmd, language):
    """
    The proven defect: the generator emitted `class Solution` for C++ and a
    bare function for C. Both run raw with no wrapper, so neither has an entry
    point and neither can link.
    """
    starter = {"python": PY_OK,
               language: "class Solution { public: int solve(int x){return 0;} };"}

    error = cmd._validate_ai_payload(payload(starter))

    assert error is not None
    assert "main()" in error and language in error


@pytest.mark.parametrize("language,template", [("c", C_OK), ("cpp", CPP_OK)])
def test_a_self_contained_template_with_main_is_accepted(cmd, language, template):
    """Positive control — the rule must not reject every C/C++ template."""
    assert cmd._validate_ai_payload(
        payload({"python": PY_OK, language: template})
    ) is None


@pytest.mark.parametrize("language", ["java", "javascript"])
def test_a_reflection_template_without_a_solution_class_is_rejected(cmd, language):
    starter = {"python": PY_OK, language: "int solve(int x){ return 0; }"}

    error = cmd._validate_ai_payload(payload(starter))

    assert error is not None and "Solution" in error


# ─────────────────────────────────────────────────────────────
# Python annotations
# ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("signature,accepted", [
    ("def solve(self, nums: list[int], target: int) -> list[int]:", True),
    ("def solve(self, words: list[str]) -> str:", True),
    ("def solve(self, x: int) -> int:", True),
    ("def solve(self, x: float) -> float:", True),
    ("def solve(self, s: str) -> bool:", True),
    ("def solve(self) -> int:", True),                 # no parameters to annotate
    ("def solve(self, nums, target):", False),         # the defect
    ("def solve(self, nums: list[int], target):", False),  # partially annotated
])
def test_python_parameters_must_be_annotated(cmd, signature, accepted):
    """
    The v2 grader types arguments from the signature. Without annotations it
    falls back to a heuristic where a single-token line is a scalar — wrong
    for a valid one-element array. The type belongs in the template, not in a
    guess made at grading time, and NOT in an inference from the parameter's
    name.
    """
    starter = {"python": f"class Solution:\n    {signature}\n        pass"}

    error = cmd._validate_ai_payload(payload(starter))

    assert (error is None) is accepted, error


def test_annotation_checking_does_not_guess_from_parameter_names(cmd):
    """
    A parameter called `nums` with no annotation is still unannotated. Name-
    based inference is the fragile heuristic this check exists to remove.
    """
    starter = {"python": "class Solution:\n    def solve(self, nums):\n        pass"}

    assert cmd._validate_ai_payload(payload(starter)) is not None
