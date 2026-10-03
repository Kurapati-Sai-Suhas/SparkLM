"""
The language parity matrix (QP-L1).

Every language the website offers — Python, JavaScript, Java, C and C++ — is
driven through the REAL grading seam (`GradingService._build_executable` +
`prepare_stdin` + `normalize_output`) and the REAL Oracle seam, with a local
runner standing in for Judge0. Two kinds of test live here:

  * the SCENARIO matrix: correct, wrong, runtime error, compile/syntax error,
    empty input, boundary, string, integer, boolean, list, nested structure,
    hidden-test execution, expected-output comparison, reference execution
    and adaptive eligibility, per language, with N/A cases stated;

  * STATIC-vs-REAL agreement: for every refusal `language_contract` makes, a
    real execution shows the harness doing exactly what the refusal says —
    and the mirrors of each harness's binding and printing are pinned to the
    real templates over a corpus, so the static readiness can never silently
    disagree with the runtime.

The local runner is TEST-SCOPED, as in `test_runtime_infrastructure`: it
validates the CONTRACT. Judge0 remains the production and Oracle runner, and
nothing here is trust evidence. C and C++ run where a working toolchain
exists (CI's Linux image); where the local machine blocks compiled binaries
the tests skip with that reason — BLOCKED, never a pass.

No Judge0, no network, no production data: every case below is synthetic.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

import pytest

from common import languages
from groups import language_contract as lc
from groups import oracle_pipeline
from groups import question_readiness as qr
from groups import suite_admission as sa
from groups.conftest import approved_reference
from groups.models import CodingPortal, Question, Topic
from groups.services import (GENERIC_JAVA_WRAPPER, GENERIC_JS_WRAPPER,
                             GENERIC_PYTHON_WRAPPER, GradingService)

NODE = shutil.which("node")
JAVAC, JAVA = shutil.which("javac"), shutil.which("java")
GCC, GXX = shutil.which("gcc"), shutil.which("g++")
LANGS = ("python", "javascript", "java", "c", "cpp")


# ═════════════════════════════════════════════════════════════
# A Judge0-shaped local runner
# ═════════════════════════════════════════════════════════════

ACCEPTED, TIME_LIMIT, COMPILE_ERROR, RUNTIME_ERROR = 3, 5, 6, 11


def _verdict(status_id, stdout="", stderr="", compile_output=""):
    names = {ACCEPTED: "Accepted", TIME_LIMIT: "Time Limit Exceeded",
             COMPILE_ERROR: "Compilation Error",
             RUNTIME_ERROR: "Runtime Error (NZEC)"}
    return {"status": names[status_id], "status_id": status_id,
            "stdout": stdout, "stderr": stderr,
            "compile_output": compile_output, "time": "0.01", "memory": 0}


#: Windows Application Control refusing to launch a freshly compiled binary.
#: It decides per binary, so a probe that ran says nothing about the next one.
_APPLICATION_CONTROL = 4551


def _run(cmd, stdin, cwd):
    try:
        done = subprocess.run(cmd, input=stdin.encode("utf-8"), cwd=cwd,
                              capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        return _verdict(TIME_LIMIT)
    except OSError as exc:
        if getattr(exc, "winerror", None) == _APPLICATION_CONTROL:
            pytest.skip(f"BLOCKED, not a pass: this machine's Application "
                        f"Control refused to run {Path(cmd[0]).name}; CI's "
                        f"Linux image runs it")
        raise
    return _verdict(ACCEPTED if done.returncode == 0 else RUNTIME_ERROR,
                    done.stdout.decode("utf-8", "replace"),
                    done.stderr.decode("utf-8", "replace"))


@lru_cache(maxsize=256)
def _compiled(language, source):
    """(directory, command, compile error) — one compile per source text."""
    directory = tempfile.mkdtemp(prefix=f"parity_{language}_")
    if language == "java":
        Path(directory, "Main.java").write_text(source, encoding="utf-8")
        done = subprocess.run([JAVAC, "-encoding", "UTF-8", "Main.java"],
                              cwd=directory, capture_output=True, timeout=120)
        command = [JAVA, "-Dfile.encoding=UTF-8", "-cp", directory, "Main"]
    elif language in ("c", "cpp"):
        name = "main.c" if language == "c" else "main.cpp"
        Path(directory, name).write_text(source, encoding="utf-8")
        exe = str(Path(directory, "main.exe" if os.name == "nt" else "main"))
        done = subprocess.run([GCC if language == "c" else GXX, name, "-o",
                               exe], cwd=directory, capture_output=True,
                              timeout=120)
        command = [exe]
    else:
        raise ValueError(language)
    if done.returncode != 0:
        return directory, None, done.stderr.decode("utf-8", "replace")
    return directory, tuple(command), ""


def local_runner(source, language, stdin=""):
    """The runner GradingService and OracleService take, executed locally."""
    lang = languages.canonical(language)
    if lang in ("python", "javascript"):
        directory = tempfile.mkdtemp(prefix=f"parity_{lang}_")
        name = "main.py" if lang == "python" else "main.js"
        Path(directory, name).write_text(source, encoding="utf-8")
        cmd = [sys.executable, "-X", "utf8", name] if lang == "python" \
            else [NODE, name]
        return _run(cmd, stdin, directory)
    directory, command, error = _compiled(lang, source)
    if command is None:
        return _verdict(COMPILE_ERROR, compile_output=error)
    return _run(list(command), stdin, directory)


def _toolchain_problem(language):
    """Why `language` cannot run here, or "" when it can."""
    if language == "javascript" and not NODE:
        return "no local node"
    if language == "java" and not (JAVAC and JAVA):
        return "no local JDK"
    if language in ("c", "cpp"):
        if not (GCC if language == "c" else GXX):
            return f"no local {'gcc' if language == 'c' else 'g++'}"
        source = "int main(void){return 0;}\n" if language == "c" else \
            "int main(){return 0;}\n"
        try:
            _directory, command, error = _compiled(language, source)
            if command is None:
                return f"the local compiler fails: {error[:120]}"
            subprocess.run(list(command), capture_output=True, timeout=30,
                           check=True)
        except (OSError, subprocess.SubprocessError) as exc:
            return (f"this machine blocks the compiled {language} binary "
                    f"({exc}); CI's Linux image runs it")
    return ""


_PROBLEMS = {lang: _toolchain_problem(lang) for lang in LANGS}


def needs(language):
    return pytest.mark.skipif(
        bool(_PROBLEMS[language]),
        reason=f"BLOCKED, not a pass: {_PROBLEMS[language]}")


def per_language(test):
    """Parametrize over the five languages, each skipped only for its own reason."""
    return pytest.mark.parametrize(
        "language", [pytest.param(lang, marks=needs(lang)) for lang in LANGS])(test)


# ═════════════════════════════════════════════════════════════
# The parity question: solve(nums: list[int], k: int) -> int
# ═════════════════════════════════════════════════════════════

PY_STARTER = ("class Solution:\n"
              "    def solve(self, nums: list[int], k: int) -> int:\n"
              "        pass\n")
JAVA_STARTER = ("class Solution {\n"
                "    public int solve(int[] nums, int k) {\n"
                "        return 0;\n    }\n}\n")
JS_STARTER = ("class Solution {\n    solve(nums, k) {\n        return 0;\n"
              "    }\n}\n")

#: Synthetic cases a self-contained program can parse as easily as a harness.
SUITE = [
    {"stdin": "[4,6,9]\\n2", "expected_output": "21"},       # list + int
    {"stdin": "[]\\n0", "expected_output": "0"},              # empty list
    {"stdin": "[2147483646]\\n1", "expected_output": "2147483647"},  # boundary
    {"stdin": "[-8,3]\\n-1", "expected_output": "-6"},        # negatives
]

#: (correct, wrong, runtime error, compile/syntax error) per language.
SOLUTIONS = {
    "python": (
        "class Solution:\n    def solve(self, nums: list[int], k: int) -> int:\n"
        "        return sum(nums) + k\n",
        "class Solution:\n    def solve(self, nums: list[int], k: int) -> int:\n"
        "        return sum(nums) - k + 1\n",
        "class Solution:\n    def solve(self, nums: list[int], k: int) -> int:\n"
        "        raise ValueError('boom')\n",
        "class Solution:\n    def solve(self, nums: list[int], k: int) -> int:\n"
        "        return sum(nums +\n",
    ),
    "javascript": (
        "class Solution {\n    solve(nums, k) {\n"
        "        return nums.reduce((a, b) => a + b, 0) + k;\n    }\n}\n",
        "class Solution {\n    solve(nums, k) {\n"
        "        return nums.reduce((a, b) => a + b, 0) - k + 1;\n    }\n}\n",
        "class Solution {\n    solve(nums, k) {\n"
        "        throw new Error('boom');\n    }\n}\n",
        "class Solution {\n    solve(nums, k) {\n        return (;\n    }\n}\n",
    ),
    "java": (
        "class Solution {\n    public int solve(int[] nums, int k) {\n"
        "        int s = k;\n        for (int v : nums) s += v;\n"
        "        return s;\n    }\n}\n",
        "class Solution {\n    public int solve(int[] nums, int k) {\n"
        "        int s = 1 - k;\n        for (int v : nums) s += v;\n"
        "        return s;\n    }\n}\n",
        "class Solution {\n    public int solve(int[] nums, int k) {\n"
        "        throw new IllegalStateException(\"boom\");\n    }\n}\n",
        "class Solution {\n    public int solve(int[] nums, int k) {\n"
        "        return k\n    }\n}\n",
    ),
}

_C_SUM = ("#include <stdio.h>\n#include <stdlib.h>\n#include <ctype.h>\n"
          "int main(void) {\n"
          "    static char buf[1 << 16];\n"
          "    size_t n = fread(buf, 1, sizeof buf - 1, stdin);\n"
          "    buf[n] = 0;\n"
          "    long long total = 0;\n"
          "    char *p = buf;\n"
          "    while (*p) {\n"
          "        if (*p == '-' || isdigit((unsigned char) *p)) {\n"
          "            total += strtoll(p, &p, 10);\n"
          "        } else {\n"
          "            p++;\n"
          "        }\n"
          "    }\n"
          "    printf(\"%lld\\n\", total OFFSET);\n"
          "    return 0;\n}\n")
_CPP_SUM = ("#include <iostream>\n#include <sstream>\n#include <string>\n"
            "#include <cctype>\n#include <iterator>\n"
            "int main() {\n"
            "    std::string all((std::istreambuf_iterator<char>(std::cin)),\n"
            "                    std::istreambuf_iterator<char>());\n"
            "    long long total = 0;\n"
            "    for (std::size_t i = 0; i < all.size();) {\n"
            "        if (all[i] == '-' || std::isdigit((unsigned char) all[i])) {\n"
            "            std::size_t used = 0;\n"
            "            total += std::stoll(all.substr(i), &used);\n"
            "            i += used;\n"
            "        } else {\n"
            "            ++i;\n"
            "        }\n"
            "    }\n"
            "    std::cout << total OFFSET << std::endl;\n"
            "    return 0;\n}\n")
SOLUTIONS["c"] = (
    _C_SUM.replace(" OFFSET", ""),
    _C_SUM.replace(" OFFSET", " + 1"),
    _C_SUM.replace("    return 0;\n}\n", "    return 3;\n}\n").replace(
        " OFFSET", ""),
    _C_SUM.replace(" OFFSET", "").replace("long long total = 0;",
                                          "long long total = 0"),
)
SOLUTIONS["cpp"] = (
    _CPP_SUM.replace(" OFFSET", ""),
    _CPP_SUM.replace(" OFFSET", " + 1"),
    _CPP_SUM.replace("    return 0;\n}\n", "    return 3;\n}\n").replace(
        " OFFSET", ""),
    _CPP_SUM.replace(" OFFSET", "").replace("long long total = 0;",
                                            "long long total = 0"),
)

CORRECT, WRONG, RUNTIME, SYNTAX = range(4)


@pytest.fixture
def topic(db):
    portal = CodingPortal.objects.create(name="Parity Portal")
    return Topic.objects.create(name="ParityTopic", structure_type="flat",
                                portal=portal)


def make(topic, pk, *, python=PY_STARTER, java=JAVA_STARTER, js=JS_STARTER,
         cases=None, **extra):
    starters = {"python": python}
    if java is not None:
        starters["java"] = java
    if js is not None:
        starters["javascript"] = js
    starters.update(extra.pop("more_starters", {}))
    return Question.objects.create(
        pk=pk, title=f"Parity {pk}", content="A synthetic parity problem.",
        topic=topic, base_difficulty=1200.0, boilerplate_code=starters,
        hidden_test_cases=cases if cases is not None else SUITE,
        hidden_wrapper_code={}, **extra)


def grade(question, language, source):
    return GradingService(runner=local_runner).grade(question, language,
                                                     source)


def states(question, context=None):
    report = qr.assess(question, context or qr.BankContext(
        servable_ids=frozenset({question.pk})))
    return {lang: lr.state for lang, lr in
            ((x.language, x) for x in report.language_readiness)}


# ═════════════════════════════════════════════════════════════
# 1-4, 12-13: correct / wrong / runtime / compile, over the hidden suite
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@per_language
def test_a_correct_solution_is_accepted_on_every_case(topic, language):
    question = make(topic, 9701)
    result = grade(question, language, SOLUTIONS[language][CORRECT])
    assert (result.final_status, result.passed, result.total) == (
        "accepted", len(SUITE), len(SUITE)), result.results


@pytest.mark.django_db
@per_language
def test_a_wrong_solution_is_wrong_answer(topic, language):
    question = make(topic, 9702)
    result = grade(question, language, SOLUTIONS[language][WRONG])
    assert result.final_status == "wrong_answer"
    assert result.passed < result.total


@pytest.mark.django_db
@per_language
def test_a_runtime_error_is_classified_not_graded(topic, language):
    question = make(topic, 9703)
    result = grade(question, language, SOLUTIONS[language][RUNTIME])
    assert result.final_status == "runtime_error"
    assert result.passed == 0


@pytest.mark.django_db
@per_language
def test_a_syntax_or_compile_error_never_passes(topic, language):
    """
    Compiled languages report compile_error. Python and JavaScript have no
    separate compile step: the interpreter exits non-zero before the first
    case, which Judge0 (and this runner) report as a runtime error — the N/A
    of "compile error" for an interpreted language, stated rather than forced.
    """
    question = make(topic, 9704)
    result = grade(question, language, SOLUTIONS[language][SYNTAX])
    expected = "compile_error" if language in ("java", "c", "cpp") \
        else "runtime_error"
    assert (result.final_status, result.passed) == (expected, 0)


# ═════════════════════════════════════════════════════════════
# 5-11: empty, boundary, string, integer, boolean, list, nested
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@per_language
def test_empty_boundary_integer_and_list_inputs_execute(topic, language):
    """The suite above holds an empty list, INT_MAX, negatives and a list."""
    question = make(topic, 9705)
    result = grade(question, language, SOLUTIONS[language][CORRECT])
    assert [r["passed"] for r in result.results] == [True] * 4


STR_PY = ("class Solution:\n    def reverse(self, s: str) -> str:\n"
          "        return s[::-1]\n")
STR_JAVA = ("class Solution {\n    public String reverse(String s) {\n"
            "        return new StringBuilder(s).reverse().toString();\n"
            "    }\n}\n")
STR_JS = ("class Solution {\n    reverse(s) {\n"
          "        return s.split('').reverse().join('');\n    }\n}\n")
STR_C = ("#include <stdio.h>\n#include <string.h>\n"
         "int main(void) {\n    char s[4096];\n"
         "    if (!fgets(s, sizeof s, stdin)) s[0] = 0;\n"
         "    size_t n = strcspn(s, \"\\r\\n\");\n"
         "    for (size_t i = n; i > 0; i--) putchar(s[i - 1]);\n"
         "    putchar('\\n');\n    return 0;\n}\n")
STR_CPP = ("#include <iostream>\n#include <string>\n#include <algorithm>\n"
           "int main() {\n    std::string s;\n    std::getline(std::cin, s);\n"
           "    std::reverse(s.begin(), s.end());\n"
           "    std::cout << s << std::endl;\n    return 0;\n}\n")
STR_SOLUTIONS = {"python": STR_PY, "java": STR_JAVA, "javascript": STR_JS,
                 "c": STR_C, "cpp": STR_CPP}


def str_question(topic, pk, stdin_values, answers):
    return make(topic, pk, python=STR_PY.replace("return s[::-1]", "pass"),
                java=STR_JAVA, js=STR_JS,
                cases=[{"stdin": s, "expected_output": a}
                       for s, a in zip(stdin_values, answers)])


@pytest.mark.django_db
@per_language
def test_string_input_as_bare_text_reaches_every_language(topic, language):
    """
    A `str` parameter stored as bare text is the one spelling every v1
    harness passes unchanged — and the static validator admits it everywhere.
    """
    question = str_question(topic, 9706, ["stressed", "level up"],
                            ["desserts", "pu level"])
    for case in question.hidden_test_cases:
        verdict = {c.language: c for c in sa.check_case(question, case)}
        assert not verdict[language].refused, verdict[language].detail
    assert grade(question, language,
                 STR_SOLUTIONS[language]).final_status == "accepted"


BOOL_PY = ("class Solution:\n    def pick(self, flag: bool, x: int) -> int:\n"
           "        return x if flag else -x\n")
BOOL_JAVA = ("class Solution {\n    public int pick(boolean flag, int x) {\n"
             "        return flag ? x : -x;\n    }\n}\n")
BOOL_JS = ("class Solution {\n    pick(flag, x) {\n"
           "        return flag ? x : -x;\n    }\n}\n")
BOOL_C = ("#include <stdio.h>\n#include <string.h>\n"
          "int main(void) {\n    char flag[32]; int x;\n"
          "    if (scanf(\"%31s %d\", flag, &x) != 2) return 1;\n"
          "    printf(\"%d\\n\", strcmp(flag, \"true\") == 0 ? x : -x);\n"
          "    return 0;\n}\n")
BOOL_CPP = ("#include <iostream>\n#include <string>\n"
            "int main() {\n    std::string flag; int x;\n"
            "    std::cin >> flag >> x;\n"
            "    std::cout << (flag == \"true\" ? x : -x) << std::endl;\n"
            "    return 0;\n}\n")


@pytest.mark.django_db
@per_language
def test_boolean_input_binds_in_every_language(topic, language):
    question = make(topic, 9707, python=BOOL_PY, java=BOOL_JAVA, js=BOOL_JS,
                    cases=[{"stdin": "true\\n5", "expected_output": "5"},
                           {"stdin": "false\\n5", "expected_output": "-5"}])
    assert states(question)[language] == qr.REFERENCE_MISSING
    source = {"python": BOOL_PY, "java": BOOL_JAVA, "javascript": BOOL_JS,
              "c": BOOL_C, "cpp": BOOL_CPP}[language]
    assert grade(question, language, source).final_status == "accepted"


NESTED_PY = ("class Solution:\n"
             "    def total(self, grid: list[list[int]]) -> int:\n"
             "        return sum(sum(row) for row in grid)\n")
NESTED_JAVA = ("class Solution {\n    public int total(int[][] grid) {\n"
               "        int s = 0;\n        for (int[] row : grid)\n"
               "            for (int v : row) s += v;\n        return s;\n"
               "    }\n}\n")
NESTED_JS = ("class Solution {\n    total(grid) {\n"
             "        return grid.flat().reduce((a, b) => a + b, 0);\n"
             "    }\n}\n")


@pytest.mark.django_db
def test_nested_structure_static_verdict_matches_execution(topic):
    """
    `int[][]` is a parameter the v1 Java harness cannot bind: it passes the
    line as a String and `Method.invoke` throws. The static verdict says so
    (CONTRACT_INVALID) and a correct Java solution, executed, is a runtime
    error — while Python and JavaScript bind the nested list and pass.
    """
    question = make(topic, 9708, python=NESTED_PY, java=NESTED_JAVA,
                    js=NESTED_JS,
                    cases=[{"stdin": "[[[2,3],[4]]]", "expected_output": "9"}])
    found = states(question)
    assert found["java"] == qr.CONTRACT_INVALID
    assert found["python"] == found["javascript"] == qr.REFERENCE_MISSING
    if not _PROBLEMS["java"]:
        assert grade(question, "java", NESTED_JAVA).final_status == \
            "runtime_error"
    assert grade(question, "python", NESTED_PY).final_status == "accepted"
    if NODE:
        assert grade(question, "javascript", NESTED_JS).final_status == \
            "accepted"


# ═════════════════════════════════════════════════════════════
# STATIC predicts REAL: each refusal, executed
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.skipif(bool(_PROBLEMS["java"]), reason="no local JDK")
def test_a_json_quoted_string_misbinds_in_java_exactly_as_predicted(topic):
    """`"stressed"` reaches Java's String parameter WITH its quotes."""
    question = str_question(topic, 9710, ['"stressed"'], ["desserts"])
    verdict = {c.language: c for c in sa.check_case(
        question, question.hidden_test_cases[0])}
    assert verdict["java"].refused
    assert verdict["java"].cause == lc.INPUT_MISBINDS
    assert not verdict["python"].refused
    result = grade(question, "java", STR_JAVA)
    assert result.final_status == "wrong_answer"
    assert result.results[0]["your_output"] == '"desserts"'
    assert grade(question, "python", STR_PY).final_status == "accepted"


PAIR_PY = ("class Solution:\n"
           "    def ends(self, nums: list[int]) -> list[int]:\n"
           "        return [nums[0], nums[-1]]\n")
PAIR_JAVA_ARRAY = ("class Solution {\n    public int[] ends(int[] nums) {\n"
                   "        return new int[]{nums[0], nums[nums.length - 1]};\n"
                   "    }\n}\n")
PAIR_JAVA_LIST = ("import java.util.*;\nclass Solution {\n"
                  "    public List<Integer> ends(int[] nums) {\n"
                  "        return Arrays.asList(nums[0], nums[nums.length - 1]);\n"
                  "    }\n}\n")
PAIR_JS = ("class Solution {\n    ends(nums) {\n"
           "        return [nums[0], nums[nums.length - 1]];\n    }\n}\n")


@pytest.mark.django_db
@pytest.mark.skipif(bool(_PROBLEMS["java"]), reason="no local JDK")
@pytest.mark.parametrize("java,printed", [(PAIR_JAVA_ARRAY, "4 9"),
                                          (PAIR_JAVA_LIST, "[4, 9]")])
def test_java_prints_a_list_answer_differently_exactly_as_predicted(
        topic, java, printed):
    """
    The stored `[4,9]` is what Python and JavaScript print. Java's v1 harness
    prints an int[] space-joined and a List with ", " — the static verdict
    names the exact text, and execution prints it.
    """
    question = make(topic, 9711, python=PAIR_PY.replace(
        "return [nums[0], nums[-1]]", "pass"), java=java, js=PAIR_JS,
        cases=[{"stdin": "[[4,7,9]]", "expected_output": "[4,9]"}])
    verdict = {c.language: c for c in sa.check_case(
        question, question.hidden_test_cases[0])}
    assert verdict["java"].cause == lc.OUTPUT_UNPRINTABLE
    assert repr(printed) in verdict["java"].detail
    result = grade(question, "java", java)
    assert result.final_status == "wrong_answer"
    assert result.results[0]["your_output"] == printed
    assert grade(question, "python", PAIR_PY).final_status == "accepted"
    if NODE:
        assert grade(question, "javascript", PAIR_JS).final_status == \
            "accepted"


AVG_PY = ("class Solution:\n    def mean(self, nums: list[int]) -> float:\n"
          "        return sum(nums) / len(nums)\n")
AVG_JAVA = ("class Solution {\n    public double mean(int[] nums) {\n"
            "        double s = 0;\n        for (int v : nums) s += v;\n"
            "        return s / nums.length;\n    }\n}\n")
AVG_JS = ("class Solution {\n    mean(nums) {\n"
          "        return nums.reduce((a, b) => a + b, 0) / nums.length;\n"
          "    }\n}\n")


@pytest.mark.django_db
def test_javascript_cannot_print_an_integral_float_exactly_as_predicted(topic):
    """
    Python prints 2.0 and Java prints 2.0; JavaScript has one number type
    and prints 2. Static: JS OUTPUT_UNPRINTABLE, Java valid with the float
    format noted. Real: the same three outcomes.
    """
    question = make(topic, 9712, python=AVG_PY, java=AVG_JAVA, js=AVG_JS,
                    cases=[{"stdin": "[[1,2,3]]", "expected_output": "2.0"},
                           {"stdin": "[[1,2]]", "expected_output": "1.5"}])
    verdict = {c.language: c for c in sa.check_case(
        question, question.hidden_test_cases[0])}
    assert verdict["javascript"].cause == lc.OUTPUT_UNPRINTABLE
    assert not verdict["java"].refused
    assert lc.FLOAT_FORMAT_ASSUMED in verdict["java"].notes
    assert grade(question, "python", AVG_PY).final_status == "accepted"
    if NODE:
        result = grade(question, "javascript", AVG_JS)
        assert result.final_status == "wrong_answer"
        assert [r["passed"] for r in result.results] == [False, True]
    if not _PROBLEMS["java"]:
        assert grade(question, "java", AVG_JAVA).final_status == "accepted"


@pytest.mark.django_db
def test_an_integer_beyond_two_to_the_53_is_refused_where_it_breaks(topic):
    """
    9007199254740993 is exact in Python, rounds in JavaScript, and overflows
    a Java int. Static: JS INPUT_MISBINDS, Java INPUT_THROWS. Real: JS gets
    the wrong number, Java throws, Python passes.
    """
    big = 9007199254740993
    question = make(topic, 9713, cases=[
        {"stdin": f"[{big}]\\n0", "expected_output": str(big)}])
    verdict = {c.language: c for c in sa.check_case(
        question, question.hidden_test_cases[0])}
    assert verdict["javascript"].cause == lc.INPUT_MISBINDS
    assert verdict["java"].cause == lc.INPUT_THROWS
    assert grade(question, "python",
                 SOLUTIONS["python"][CORRECT]).final_status == "accepted"
    if NODE:
        assert grade(question, "javascript",
                     SOLUTIONS["javascript"][CORRECT]).final_status == \
            "wrong_answer"
    if not _PROBLEMS["java"]:
        assert grade(question, "java",
                     SOLUTIONS["java"][CORRECT]).final_status == \
            "runtime_error"


@pytest.mark.django_db
@pytest.mark.skipif(bool(_PROBLEMS["java"]), reason="no local JDK")
def test_public_class_solution_fails_to_compile_exactly_as_predicted(topic):
    java = JAVA_STARTER.replace("class Solution", "public class Solution")
    question = make(topic, 9714, java=java)
    assert states(question)["java"] == qr.CONTRACT_INVALID
    correct = SOLUTIONS["java"][CORRECT].replace("class Solution",
                                                 "public class Solution")
    assert grade(question, "java", correct).final_status == "compile_error"


@pytest.mark.django_db
@pytest.mark.skipif(not NODE, reason="no local node")
def test_a_helper_before_the_graded_method_is_called_exactly_as_predicted(
        topic):
    """The v1 JS harness calls the FIRST prototype method, whatever its name."""
    # Same arity as the graded method, so the refusal can only come from the
    # first-method rule.
    js = ("class Solution {\n    helper(nums, k) { return 0; }\n"
          "    solve(nums, k) { return 0; }\n}\n")
    question = make(topic, 9715, js=js)
    assert states(question)["javascript"] == qr.CONTRACT_INVALID
    correct = ("class Solution {\n    helper(nums, k) { return -1; }\n"
               "    solve(nums, k) {\n"
               "        return nums.reduce((a, b) => a + b, 0) + k;\n"
               "    }\n}\n")
    assert grade(question, "javascript", correct).final_status == \
        "wrong_answer"


@pytest.mark.django_db
@pytest.mark.skipif(not NODE, reason="no local node")
def test_methods_assigned_to_this_are_invisible_exactly_as_predicted(topic):
    js = ("var Solution = function() {\n"
          "    this.solve = function(nums, k) { return 0; };\n};\n")
    question = make(topic, 9716, js=js)
    assert states(question)["javascript"] == qr.CONTRACT_INVALID
    correct = ("var Solution = function() {\n"
               "    this.solve = function(nums, k) {\n"
               "        return nums.reduce((a, b) => a + b, 0) + k;\n"
               "    };\n};\n")
    # The v1 harness falls back to `__sol.solve` when the prototype is empty,
    # so a method literally named `solve` still runs; any other name does not.
    renamed = correct.replace("this.solve", "this.sumPlus")
    assert grade(question, "javascript", renamed).final_status == \
        "runtime_error"


# ═════════════════════════════════════════════════════════════
# 14: reference execution through the Oracle, per language
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@per_language
def test_the_oracle_executes_a_reference_in_each_language(topic, language):
    """
    `oracle_pipeline.run_question` runs THIS language's reference through the
    grader's own seam and reconciles every stored answer. Dry run: nothing is
    recorded and no row changes.
    """
    question = make(topic, 9720)
    approved_reference(question, language=language,
                       source_code=SOLUTIONS[language][CORRECT])
    report = oracle_pipeline.run_question(question, local_runner)
    assert report.eligible, report.blockers
    assert report.language == language
    assert [c.reconciliation for c in report.cases] == [
        oracle_pipeline.RECON_AGREEMENT] * len(SUITE)


@pytest.mark.django_db
def test_two_active_references_in_two_languages_are_refused(topic):
    """
    The trust pipeline holds ONE canonical reference per question: a second
    active language is ambiguity, refused rather than chosen between. Trust
    in two languages at once is therefore not representable today.
    """
    question = make(topic, 9721)
    approved_reference(question, language="python",
                       source_code=SOLUTIONS["python"][CORRECT])
    approved_reference(question, language="java",
                       source_code=SOLUTIONS["java"][CORRECT])
    report = oracle_pipeline.run_question(question, local_runner)
    assert not report.eligible
    assert "no single canonical reference" in report.blockers


# ═════════════════════════════════════════════════════════════
# 15: adaptive eligibility is per language
# ═════════════════════════════════════════════════════════════

def _evidence_context(question, references):
    """
    Every trust fact a promoted question holds, for each language in
    `references` ({language: reference id}): an approved reference, a SUCCESS
    Oracle run agreeing with every case, and a passing approval.
    """
    from groups import provenance

    runs = [qr.OracleRun(language, reference_id,
                         provenance.case_identity(c["stdin"]), "SUCCESS",
                         c["expected_output"])
            for language, reference_id in references.items()
            for c in question.hidden_test_cases]
    return qr.BankContext(
        servable_ids=frozenset({question.pk}),
        references={question.pk: tuple(sorted(references))},
        reference_ids={question.pk: dict(references)},
        oracle_success={question.pk: len(runs)},
        oracle_runs={question.pk: runs},
        approvals={question.pk: [qr.Approval(True, True, language)
                                 for language in references]})


def _trusted_context(question, language):
    """Every trust fact a promoted question holds, in `language` only."""
    return _evidence_context(question, {language: 1})


TWELVE = [{"stdin": f"[{i},{i + 1}]\\n{i}", "expected_output": str(3 * i + 1)}
          for i in range(12)]


@pytest.mark.django_db
@pytest.mark.parametrize("verified", ["python", "java", "javascript"])
def test_trust_in_one_language_is_adaptive_eligibility_in_that_one_only(
        topic, verified):
    question = make(topic, 9730, cases=TWELVE, status="PUBLISHED",
                    trust_state="ORACLE_VERIFIED", verified_language=verified)
    found = states(question, _trusted_context(question, verified))
    assert found[verified] == qr.LANGUAGE_ADAPTIVE_ELIGIBLE
    for other in LANGS:
        if other != verified:
            # Not "anything but eligible": the evidence of one language's
            # reference is never read as another's, so every other language
            # stops at the first stage it has no evidence for.
            assert found[other] == qr.REFERENCE_MISSING, other
            assert not question.adaptive_eligible_for(other)
    assert question.adaptive_eligible_for(verified)


@pytest.mark.django_db
def test_full_evidence_in_one_language_is_not_trust_in_it_when_another_was_verified(
        topic):
    """
    Python holds a reference, agreeing Oracle runs and a passing approval —
    but the promotion verified JAVA. Python is TRUST_PENDING: evidence is not
    verification, and `verified_language` names exactly one language.
    """
    question = make(topic, 9732, cases=TWELVE, status="PUBLISHED",
                    trust_state="ORACLE_VERIFIED", verified_language="java")
    found = states(question, _evidence_context(question,
                                               {"python": 1, "java": 2}))
    assert found["java"] == qr.LANGUAGE_ADAPTIVE_ELIGIBLE
    assert found["python"] == qr.TRUST_PENDING


@pytest.mark.django_db
@pytest.mark.parametrize("damage", ["a case never ran", "a run disagrees",
                                    "the runs are a superseded reference's"])
def test_oracle_evidence_must_cover_and_agree_with_every_case(topic, damage):
    """
    A reference proves the answer key only where its own executions agree
    with every CURRENT case: a missing case, a disagreeing output or another
    reference's runs is REFERENCE_INVALID — and, on a question already
    eligible, a broken trust invariant.
    """
    question = make(topic, 9733, cases=TWELVE, status="PUBLISHED",
                    trust_state="ORACLE_VERIFIED", verified_language="python")
    context = _trusted_context(question, "python")
    runs = context.oracle_runs[question.pk]
    if damage == "a case never ran":
        runs.pop()
    elif damage == "a run disagrees":
        last = runs.pop()
        runs.append(qr.OracleRun(last.language, last.reference_id,
                                 last.case_digest, last.status, "-1"))
    else:
        runs[:] = [qr.OracleRun(r.language, 7, r.case_digest, r.status,
                                r.output) for r in runs]
    report = qr.assess(question, context)
    python = next(x for x in report.language_readiness
                  if x.language == "python")
    assert python.state == qr.REFERENCE_INVALID
    assert qr.TRUST_INVARIANT_BROKEN in {b.code for b in python.blockers}


@pytest.mark.django_db
def test_eligibility_whose_language_no_longer_binds_is_an_invariant_break(
        topic):
    """
    Stored trust that the language's own contract no longer supports is
    reported, never inherited: a Java-verified question whose Java starter
    can no longer compile.
    """
    java = JAVA_STARTER.replace("class Solution", "public class Solution")
    question = make(topic, 9731, java=java, cases=TWELVE, status="PUBLISHED",
                    trust_state="ORACLE_VERIFIED", verified_language="java")
    report = qr.assess(question, _trusted_context(question, "java"))
    java_lr = next(x for x in report.language_readiness if x.language == "java")
    assert java_lr.state == qr.CONTRACT_INVALID
    assert qr.TRUST_INVARIANT_BROKEN in {b.code for b in java_lr.blockers}


# ═════════════════════════════════════════════════════════════
# The canonical per-language report for the parity question
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_parity_question_is_checkable_in_every_language(topic):
    """
    Starter, contract, input and output hold in all five languages, so each
    stops at REFERENCE_MISSING — the next stage is an operator's reference,
    per language. C and C++ have no stored starter: the editor's compilable
    skeleton stands in, which the report says.
    """
    question = make(topic, 9740)
    report = qr.assess(question, qr.BankContext(
        servable_ids=frozenset({question.pk})))
    by_lang = {x.language: x for x in report.language_readiness}
    assert {lang: x.state for lang, x in by_lang.items()} == {
        lang: qr.REFERENCE_MISSING for lang in LANGS}
    assert by_lang["c"].starter == by_lang["cpp"].starter == \
        "platform_skeleton"
    assert by_lang["java"].starter == "stored"


@pytest.mark.django_db
def test_v3_grades_python_only_and_says_so(topic):
    question = make(topic, 9741, execution_contract_version="v3",
                    cases=[{"stdin": "[4,6,9]\\n2", "expected_output": "21"}])
    found = states(question)
    assert found["python"] == qr.REFERENCE_MISSING
    for language in ("javascript", "java", "c", "cpp"):
        assert found[language] == qr.NOT_SUPPORTED


@pytest.mark.django_db
def test_a_missing_reflection_starter_is_named_and_c_is_not_blamed(topic):
    question = make(topic, 9742, java=None, js=None)
    found = states(question)
    assert found["java"] == found["javascript"] == qr.STARTER_MISSING
    assert found["c"] == found["cpp"] == qr.REFERENCE_MISSING


@pytest.mark.django_db
def test_a_cpp_starter_without_main_is_a_contract_defect_not_a_language_gap(
        topic):
    """
    The 1,759 shipped C++ starters are Python-shaped classes with no main().
    That is a broken STARTER — a learner who writes a whole program can still
    pass — so C++ is CONTRACT_INVALID while C (no stored starter, so the
    editor's skeleton) proceeds.
    """
    question = make(topic, 9743, more_starters={
        "cpp": "class Solution {\npublic:\n    int solve(vector<int>& nums,"
               " int k) { return 0; }\n};\n"})
    found = states(question)
    assert found["cpp"] == qr.CONTRACT_INVALID
    assert found["c"] == qr.REFERENCE_MISSING


# ═════════════════════════════════════════════════════════════
# The mirrors, pinned to the real templates
# ═════════════════════════════════════════════════════════════

JS_PROBE = ("class Solution {\n    probe(...args) {\n"
            "        return JSON.stringify({n: args.length, a: args});\n"
            "    }\n}\n")
JS_CORPUS = ["5", "[1,2,3]", "[[1,2,3]]", "[1,2]\n3", "1\n2", "hello",
             "hello\nworld", "  [1]  \n", '{"a": 1, "b": 2}', '"text"',
             "true", "null", "[1]\n\n[2]", "1 2 3", "NaN", '["a","b"]',
             "[1,2]\n[3", "[]", "3.5", "-0", "\u00a0[7]\u00a0",
             "\ufeff[8]", "[1]\n\u00a05", "\u2028[9]", "x\n[1]",
             '{"2": 1, "b": 2, "1": 3}']


@pytest.mark.skipif(not NODE, reason="no local node")
@pytest.mark.parametrize("stdin", JS_CORPUS)
def test_the_javascript_binding_mirror_agrees_with_the_real_harness(stdin):
    real = local_runner(GENERIC_JS_WRAPPER.replace("{user_code}", JS_PROBE),
                        "javascript", stdin)
    assert real["status_id"] == ACCEPTED, real["stderr"]
    seen = json.loads(real["stdout"])
    _mode, arguments = lc.js_v1_binding(stdin)
    assert seen["n"] == len(arguments)
    assert json.loads(lc._js_json(arguments)) == seen["a"]


#: (Java parameter type, line, what a probe method echoes) — None = throws.
JAVA_CORPUS = {
    "int": ["5", " 7 ", "+3", "-0", "2147483647", "2147483648", "1.0", "",
            "\u0663", "0x1"],
    "int[]": ["[1,2,3]", "1 2 3", "[ 1, 2 ]", "[]", "", "[[1,2],[3]]",
              "[1,,2]", "[,1]", '["a"]', "4,5"],
    "boolean": ["true", "TRUE", "True", "1", '"true"', "", "false"],
    "double": ["1", "1.5", "1e3", "NaN", "-Infinity", "1.5f", "abc", ".5",
               "2."],
    "String": ["abc", "  padded  ", '"quoted"', "", "a b"],
}
_JAVA_ECHO = {
    "int": "String.valueOf(a)",
    "int[]": "java.util.Arrays.toString(a)",
    "boolean": "String.valueOf(a)",
    "double": "Double.toString(a)",
    "String": '"<" + a + ">"',
}


def _java_echo_text(java_type, value):
    if java_type == "int[]":
        return "[" + ", ".join(str(v) for v in value) + "]"
    if java_type == "boolean":
        return "true" if value else "false"
    if java_type == "double":
        return lc.java_double_text(value)
    if java_type == "String":
        return "<" + value + ">"
    return str(value)


@pytest.mark.skipif(bool(_PROBLEMS["java"]), reason="no local JDK")
@pytest.mark.parametrize("java_type", sorted(JAVA_CORPUS))
def test_the_java_binding_mirror_agrees_with_the_real_harness(java_type):
    user = (f"class Solution {{\n    public String probe({java_type} a) {{\n"
            f"        return {_JAVA_ECHO[java_type]};\n    }}\n}}\n")
    executable = GENERIC_JAVA_WRAPPER.replace("{user_code}", user)
    method = lc.java_starter(user).public_methods[0]
    for line in JAVA_CORPUS[java_type]:
        real = local_runner(executable, "java", line)
        try:
            (value,) = lc.java_bind(line, method, "v1")
        except lc.JavaThrows:
            assert real["status_id"] == RUNTIME_ERROR, (line, real["stdout"])
            continue
        assert real["status_id"] == ACCEPTED, (line, real["stderr"][-300:])
        assert real["stdout"].strip() == \
            _java_echo_text(java_type, value).strip(), line


@pytest.mark.skipif(bool(_PROBLEMS["java"]), reason="no local JDK")
def test_java_line_splitting_matches_scanner_and_trim():
    user = ("class Solution {\n"
            "    public String probe(int a, int[] b) {\n"
            "        return a + \"|\" + java.util.Arrays.toString(b);\n"
            "    }\n}\n")
    executable = GENERIC_JAVA_WRAPPER.replace("{user_code}", user)
    method = lc.java_starter(user).public_methods[0]
    for stdin in ["3\n[1,2]", "\n3\n[1,2]", "3\r\n[1,2]\r\n", "3",
                  "3\n[1,2]\nextra", "  3  \n [4] ", "3\u2028[5]", "[1,2]\n3"]:
        real = local_runner(executable, "java", stdin)
        try:
            a, b = lc.java_bind(stdin, method, "v1")
        except lc.JavaThrows:
            assert real["status_id"] == RUNTIME_ERROR, (stdin, real["stdout"])
            continue
        assert real["status_id"] == ACCEPTED, (stdin, real["stderr"][-300:])
        shown = "null" if b is None else "[" + ", ".join(map(str, b)) + "]"
        assert real["stdout"].strip() == f"{a}|{shown}", stdin


#: (Java return type, a body building the value from a CSV line, the value).
JAVA_RENDER = [
    ("int[]", "return java.util.Arrays.stream(s.split(\",\"))"
     ".mapToInt(Integer::parseInt).toArray();", [4, 9, 2]),
    ("double[]", "return new double[]{2.0, 0.5};", [2.0, 0.5]),
    ("String[]", "return new String[]{\"ab\", \"c d\"};", ["ab", "c d"]),
    ("Integer[]", "return new Integer[]{1, null};", [1, None]),
    ("java.util.List<Integer>", "return java.util.Arrays.asList(1, 2, 3);",
     [1, 2, 3]),
    ("java.util.List<java.util.List<Integer>>",
     "return java.util.Arrays.asList(java.util.Arrays.asList(1, 2), "
     "java.util.Arrays.asList(3));", [[1, 2], [3]]),
    ("java.util.List<String>", "return java.util.Arrays.asList(\"a\", "
     "\"b c\");", ["a", "b c"]),
    ("boolean", "return true;", True),
    ("double", "return 0.1 + 0.2;", 0.1 + 0.2),
    ("double", "return 1.0e7;", 1.0e7),
    ("double", "return 1.0e-4;", 1.0e-4),
    ("long", "return 9007199254740993L;", 9007199254740993),
    ("String", "return \"  spaced  \";", "  spaced  "),
    ("char", "return 'z';", "z"),
]


@pytest.mark.skipif(bool(_PROBLEMS["java"]), reason="no local JDK")
@pytest.mark.parametrize("java_type,body,value", JAVA_RENDER,
                         ids=[f"{t}:{i}" for i, (t, _b, _v)
                              in enumerate(JAVA_RENDER)])
def test_the_java_rendering_mirror_agrees_with_the_real_harness(
        java_type, body, value):
    user = (f"class Solution {{\n    public {java_type} probe(String s) {{\n"
            f"        {body}\n    }}\n}}\n")
    real = local_runner(GENERIC_JAVA_WRAPPER.replace("{user_code}", user),
                        "java", "4,9,2")
    assert real["status_id"] == ACCEPTED, real["stderr"][-300:]
    jtype = lc.java_type(java_type)
    assert real["stdout"].strip() == lc.java_v1_render(value, jtype).strip()


@pytest.mark.skipif(bool(_PROBLEMS["java"]), reason="no local JDK")
@pytest.mark.parametrize("java_type", ["int[][]", "long[]", "char[]"])
def test_an_unrenderable_java_return_prints_an_identity_hash(java_type):
    """What JAVA_RETURN_UNRENDERABLE claims, observed."""
    element = {"int[][]": "new int[]{1}", "long[]": "1L", "char[]": "'a'"}
    user = (f"class Solution {{\n    public {java_type} probe(String s) {{\n"
            f"        return new {java_type.replace('[]', '', 1)}[]"
            f"{{{element[java_type]}}};\n    }}\n}}\n")
    real = local_runner(GENERIC_JAVA_WRAPPER.replace("{user_code}", user),
                        "java", "x")
    assert real["status_id"] == ACCEPTED, real["stderr"][-300:]
    assert real["stdout"].strip().startswith("[")
    assert "@" in real["stdout"]
    assert lc._java_unrenderable(lc.java_type(java_type), "v1")


JS_RENDER = ["[1,2.0,3.5]", "2.0", "1e21", "1e-7", "0.30000000000000004",
             '{"b":1,"2":2,"1":3}', '["\\u00e9","a b"]', '"\\u0001x"',
             "null", "true", "[[1,[2]],[]]", "123456789012", "-0.0",
             "[1e300, 1e-300]"]


@pytest.mark.skipif(not NODE, reason="no local node")
@pytest.mark.parametrize("text", JS_RENDER)
def test_the_javascript_rendering_mirror_agrees_with_the_real_harness(text):
    """The probe returns JSON.parse of its (string) argument, unchanged."""
    user = ("class Solution {\n    probe(s) { return JSON.parse(s); }\n}\n")
    stdin = json.dumps(text)
    real = local_runner(GENERIC_JS_WRAPPER.replace("{user_code}", user),
                        "javascript", stdin)
    assert real["status_id"] == ACCEPTED, real["stderr"]
    assert real["stdout"].strip() == lc.js_v1_render(json.loads(text))


PY_RENDER = ["[1,2.0,3.5]", "2.0", "1e+16", "1e-05", '{"b":1,"2":2}',
             '["\\u00e9","a b"]', "null", "true", "[[1,[2]],[]]",
             "123456789012345678901234567890"]


@pytest.mark.parametrize("text", PY_RENDER)
def test_the_python_rendering_mirror_agrees_with_the_real_harness(text):
    user = ("import json as _j\nclass Solution:\n"
            "    def probe(self, s: str):\n        return _j.loads(s)\n")
    real = local_runner(GENERIC_PYTHON_WRAPPER.replace("{user_code}", user),
                        "python", json.dumps(text))
    assert real["status_id"] == ACCEPTED, real["stderr"]
    printed = real["stdout"].strip()
    assert printed == lc.python_v1_render(json.loads(text))
    # And the decode is its inverse on what Python PRINTS: the harness strips
    # every space, even inside a string, so "a b" prints as "ab" — the reading
    # is of the printed text, and re-renders to exactly it.
    value = json.loads(text)
    if isinstance(value, (list, dict)):
        kind = "list" if isinstance(value, list) else "dict"
        reading = lc.python_v1_decode(printed, lc.Declared(kind, (lc.ANY,)))
        assert lc.python_v1_render(reading.value) == printed


def test_the_input_repair_java_mirror_agrees_with_the_shared_one():
    """
    M18's `input_repair.java_values` predates `language_contract` and covers
    the three types it repairs. Two mirrors of one harness must not drift:
    over a corpus, they agree on every value and every throw.
    """
    from groups import input_repair

    for java_type in ("int", "int[]", "String"):
        user = (f"class Solution {{\n    public int f({java_type} a) {{\n"
                f"        return 0;\n    }}\n}}\n")
        method = lc.java_starter(user).public_methods[0]
        for line in JAVA_CORPUS[java_type if java_type != "String"
                                else "String"]:
            ours = input_repair.java_values(line, (java_type,))
            try:
                shared = lc.java_bind(line, method, "v1")
            except lc.JavaThrows:
                shared = None
            assert ours == shared, (java_type, line, ours, shared)


def test_the_language_set_is_the_website_registry():
    """
    The matrix covers exactly what a learner can select: the registry the
    frontend's selector is generated from (`languages.generated.json`).
    """
    path = (Path(__file__).resolve().parents[3] / "studysphere-ai-11" /
            "src" / "lib" / "languages.generated.json")
    if not path.exists():
        pytest.skip("frontend checkout not present")
    offered = {entry["backendKey"] for entry in
               json.loads(path.read_text(encoding="utf-8"))["languages"]}
    assert offered == set(LANGS) == {lang.key for lang in languages.REGISTRY}

