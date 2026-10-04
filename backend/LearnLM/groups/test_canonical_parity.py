"""
Cross-language parity of the generated bindings (D-core Phase 2).

LOCAL EXECUTION IS VALIDATION EVIDENCE FOR THE ADAPTER, NOT TRUST EVIDENCE
FOR PRODUCTION QUESTIONS. Every program here runs on this machine's
toolchains, configured to emulate the production dialects (`javac --release
13`, `gcc -std=gnu11`, `g++ -std=gnu++14`, Python 3.11 syntax, Node 12
syntax); none of it is the grading runtime, and none of it certifies
anything.

What it proves, per language:

  * the golden corpus round-trips through the SAME codec the harness uses:
    canonical -> wire -> language value -> wire -> canonical, exactly;
  * the generated harness, wrapped around a real learner solution, produces
    the canonical expected value for function, in-place (void and prefix),
    operations, tree, linked-list, float, string and nullable problems — the
    same cases, the same decoded results in every language;
  * the generated starter compiles and runs inside its harness;
  * a wrong-typed return grades as a wrong answer (TYPE_ERROR), a learner's
    exception as a runtime error, and debug prints cannot break grading.

Where Windows Application Control refuses to launch a freshly compiled
binary the test SKIPS with that reason — BLOCKED, never a pass.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from groups.canonical import bindings
from groups.canonical import comparators as cmp
from groups.canonical import golden_corpus as gc
from groups.canonical import kinds as k
from groups.canonical import types as t

NODE = shutil.which("node")
JAVAC, JAVA = shutil.which("javac"), shutil.which("java")
GCC, GXX = shutil.which("gcc"), shutil.which("g++")
LANGS = ("python", "javascript", "java", "c", "cpp")
_APPLICATION_CONTROL = 4551

ACCEPTED, WRONG_ANSWER, RUNTIME_ERROR, COMPILE_ERROR = (
    "ACCEPTED", "WRONG_ANSWER", "RUNTIME_ERROR", "COMPILE_ERROR")


# ═════════════════════════════════════════════════════════════
# A local runner (test-scoped; never a grading or trust runner)
# ═════════════════════════════════════════════════════════════

def _toolchain_missing(language):
    if language == "javascript" and not NODE:
        return "no local node"
    if language == "java" and not (JAVAC and JAVA):
        return "no local JDK"
    if language == "c" and not GCC:
        return "no local gcc"
    if language == "cpp" and not GXX:
        return "no local g++"
    return ""


_COMPILED = {}


def _compile(language, source):
    key = (language, hashlib.sha256(source.encode()).hexdigest())
    if key in _COMPILED:
        return _COMPILED[key]
    directory = tempfile.mkdtemp(prefix=f"canon_{language}_")
    if language == "java":
        Path(directory, "Main.java").write_text(source, encoding="utf-8")
        done = subprocess.run([JAVAC, "--release", "13", "-encoding", "UTF-8",
                               "Main.java"], cwd=directory,
                              capture_output=True, timeout=180)
        command = [JAVA, "-cp", directory, "Main"]
    else:
        name = "main.c" if language == "c" else "main.cpp"
        Path(directory, name).write_text(source, encoding="utf-8")
        exe = str(Path(directory, "main.exe" if os.name == "nt" else "main"))
        compiler = [GCC, "-std=gnu11"] if language == "c" else \
            [GXX, "-std=gnu++14"]
        done = subprocess.run(compiler + [name, "-o", exe], cwd=directory,
                              capture_output=True, timeout=180)
        command = [exe]
    result = (None, done.stderr.decode("utf-8", "replace")) \
        if done.returncode else (command, "")
    _COMPILED[key] = result
    return result


def execute(language, source, stdin):
    """(exit code, stdout, stderr), or (None, "", compile error)."""
    missing = _toolchain_missing(language)
    if missing:
        pytest.skip(f"BLOCKED, not a pass: {missing}")
    if language in ("python", "javascript"):
        directory = tempfile.mkdtemp(prefix=f"canon_{language}_")
        name = "main.py" if language == "python" else "main.js"
        Path(directory, name).write_text(source, encoding="utf-8")
        command = [sys.executable, "-X", "utf8", name] \
            if language == "python" else [NODE, name]
        cwd = directory
    else:
        command, error = _compile(language, source)
        if command is None:
            return None, "", error
        cwd = None
    try:
        done = subprocess.run(command, input=stdin.encode("utf-8"), cwd=cwd,
                              capture_output=True, timeout=60)
    except OSError as exc:
        if getattr(exc, "winerror", None) == _APPLICATION_CONTROL:
            pytest.skip(f"BLOCKED, not a pass: this machine's Application "
                        f"Control refused to run the compiled {language} "
                        f"binary; CI's Linux image runs it")
        raise
    return (done.returncode, done.stdout.decode("utf-8", "replace"),
            done.stderr.decode("utf-8", "replace"))


def grade(kind, language, learner_code, case_input, expected,
          comparator=None):
    """Run one case through the generated harness and grade it typed."""
    _starter, harness = bindings.generate(kind, language)
    source = harness.replace("{user_code}", learner_code)
    named = kind.case_input(case_input)
    code, stdout, stderr = execute(language, source,
                                   kind.encode_input(named))
    if code is None:
        return COMPILE_ERROR, stderr
    if code != 0:
        return RUNTIME_ERROR, stderr
    text = k.extract_result(stdout)
    if text is None:
        return WRONG_ANSWER, "no result marker"
    try:
        if isinstance(kind, k.OperationsKind):
            actual = kind.decode_results(named, text)
            wanted = kind.expected(named, expected)
            return (ACCEPTED if actual == wanted else WRONG_ANSWER), actual
        actual = kind.graded_type.decode(text)
    except t.CanonicalTypeError as exc:
        return WRONG_ANSWER, f"undecodable: {exc} ({text[:40]!r})"
    verdict = cmp.compare(comparator or cmp.Comparator(cmp.EXACT),
                          kind.graded_type,
                          kind.graded_type.from_json(expected), actual)
    return (ACCEPTED if verdict.equal else WRONG_ANSWER), actual


# ═════════════════════════════════════════════════════════════
# The golden corpus, through every language
# ═════════════════════════════════════════════════════════════

def _corpus_for(language):
    ctypes, values = [], []
    for name, accepted in gc.ACCEPTED.items():
        ctype = t.parse_type(name)
        if not ctype.support(language).supported:
            continue
        for value in accepted:
            if language == "javascript" and _beyond_js(ctype, value):
                continue
            if ctype not in ctypes:
                ctypes.append(ctype)
            values.append((ctype, value))
    return ctypes, values


def _beyond_js(ctype, value):
    if not any(isinstance(s, t.Int64) for s in t.all_types_in(ctype)):
        return False
    flat = value if isinstance(value, list) else [value]
    return any(isinstance(x, int) and not isinstance(x, bool)
               and abs(x) > t.JS_SAFE_INTEGER for x in flat)


@pytest.mark.parametrize("language", LANGS)
def test_the_golden_corpus_round_trips_exactly(language):
    ctypes, values = _corpus_for(language)
    driver = bindings.roundtrip_driver(ctypes, language)
    stdin = " ".join(f"{ctypes.index(c)} {c.encode(v)}" for c, v in values)
    code, stdout, stderr = execute(language, driver, stdin)
    assert code == 0, stderr[:2000]
    reader = t.TokenReader(stdout)
    for ctype, value in values:
        assert ctypes[reader.count()] == ctype
        got = ctype.read(reader)
        assert ctype.same(value, got), (language, ctype.dsl(), value, got)
    assert reader.at_end()


def test_javascript_refuses_an_integer_beyond_the_safe_range():
    """Fail closed: never round an int64 through a double."""
    ctype = t.Int64()
    driver = bindings.roundtrip_driver([ctype], "javascript")
    code, _stdout, stderr = execute("javascript", driver,
                                    f"0 {t.JS_SAFE_INTEGER + 1}")
    assert code != 0 and "safe range" in stderr


def test_every_unsupported_corpus_type_fails_closed_per_language():
    for language in LANGS:
        for name in gc.ACCEPTED:
            ctype = t.parse_type(name)
            if ctype.support(language).supported:
                continue
            with pytest.raises(bindings.LanguageUnsupported):
                bindings.roundtrip_driver([ctype], language)


# ═════════════════════════════════════════════════════════════
# Problems, and a correct solution in every language
# ═════════════════════════════════════════════════════════════

def fn(name, params, returns):
    return k.parse_kind({"kind": "function", "signature": {
        "name": name,
        "params": [{"name": n, "type": ty} for n, ty in params],
        "returns": returns}})


STATS = fn("stats", [("nums", "list<int32>"), ("flag", "bool")],
           "list<int64>")
MIRROR = fn("mirror", [("root", "tree<int32>")], "tree<int32>")
REVERSE = fn("reverseList", [("head", "linked_list<int32>")],
             "linked_list<int32>")
SCALE = fn("scale", [("values", "list<float64>"), ("factor", "float64")],
           "list<float64>")
JOIN = fn("joinWords", [("words", "list<string>"), ("sep", "string")],
          "string")
GRID = fn("rowSums", [("grid", "list<list<int32>>")], "list<int64>")
FIRST = fn("firstPositive", [("nums", "list<int32>")], "nullable<int32>")
REMOVE = k.parse_kind({"kind": "in_place", "graded_param": "nums",
                       "prefix_from_return": True, "signature": {
                           "name": "removeValue", "params": [
                               {"name": "nums", "type": "list<int32>"},
                               {"name": "val", "type": "int32"}],
                           "returns": "int32"}})
FLIP = k.parse_kind({"kind": "in_place", "graded_param": "nums",
                     "signature": {"name": "flip", "params": [
                         {"name": "nums", "type": "list<int32>"}],
                         "returns": None}})
COUNTER = k.parse_kind({
    "kind": "operations", "class_name": "Counter",
    "constructor": [{"name": "start", "type": "int32"}],
    "methods": [
        {"name": "add", "params": [{"name": "x", "type": "int32"}],
         "returns": None},
        {"name": "total", "params": [], "returns": "int32"}]})

SOLUTIONS = {
    "stats": {
        "python": "class Solution:\n    def stats(self, nums, flag):\n"
                  "        s, c = sum(nums), len(nums)\n"
                  "        return [s, c] if flag else [c, s]\n",
        "javascript": "class Solution {\n  stats(nums, flag) {\n"
                      "    var s = 0;\n"
                      "    for (var i = 0; i < nums.length; i++) s += nums[i];\n"
                      "    return flag ? [s, nums.length] : [nums.length, s];\n"
                      "  }\n}\n",
        "java": "class Solution {\n  public long[] stats(int[] nums, boolean flag) {\n"
                "    long s = 0;\n    for (int x : nums) s += x;\n"
                "    return flag ? new long[]{s, nums.length} : new long[]{nums.length, s};\n"
                "  }\n}\n",
        "c": "long long* stats(int* nums, int numsSize, bool flag, int* returnSize) {\n"
             "    long long *r = malloc(2 * sizeof(long long));\n"
             "    long long s = 0;\n"
             "    for (int i = 0; i < numsSize; i++) s += nums[i];\n"
             "    if (flag) { r[0] = s; r[1] = numsSize; } else { r[0] = numsSize; r[1] = s; }\n"
             "    *returnSize = 2;\n    return r;\n}\n",
        "cpp": "class Solution {\npublic:\n"
               "    vector<long long> stats(vector<int>& nums, bool flag) {\n"
               "        long long s = 0;\n        for (int x : nums) s += x;\n"
               "        long long c = nums.size();\n"
               "        return flag ? vector<long long>{s, c} : vector<long long>{c, s};\n"
               "    }\n};\n",
    },
    "mirror": {
        "python": "class Solution:\n    def mirror(self, root):\n"
                  "        if root is None:\n            return None\n"
                  "        root.left, root.right = self.mirror(root.right), self.mirror(root.left)\n"
                  "        return root\n",
        "javascript": "class Solution {\n  mirror(root) {\n"
                      "    if (root === null) return null;\n"
                      "    var l = this.mirror(root.left);\n"
                      "    root.left = this.mirror(root.right);\n"
                      "    root.right = l;\n    return root;\n  }\n}\n",
        "java": "class Solution {\n  public TreeNode mirror(TreeNode root) {\n"
                "    if (root == null) return null;\n"
                "    TreeNode l = mirror(root.left);\n"
                "    root.left = mirror(root.right);\n"
                "    root.right = l;\n    return root;\n  }\n}\n",
        "c": "struct TreeNode* mirror(struct TreeNode* root) {\n"
             "    if (!root) return NULL;\n"
             "    struct TreeNode* l = mirror(root->left);\n"
             "    root->left = mirror(root->right);\n"
             "    root->right = l;\n    return root;\n}\n",
        "cpp": "class Solution {\npublic:\n    TreeNode* mirror(TreeNode* root) {\n"
               "        if (!root) return nullptr;\n"
               "        TreeNode* l = mirror(root->left);\n"
               "        root->left = mirror(root->right);\n"
               "        root->right = l;\n        return root;\n    }\n};\n",
    },
    "reverseList": {
        "python": "class Solution:\n    def reverseList(self, head):\n"
                  "        prev = None\n        while head:\n"
                  "            head.next, prev, head = prev, head, head.next\n"
                  "        return prev\n",
        "javascript": "class Solution {\n  reverseList(head) {\n"
                      "    var prev = null;\n    while (head !== null) {\n"
                      "      var next = head.next; head.next = prev; prev = head; head = next;\n"
                      "    }\n    return prev;\n  }\n}\n",
        "java": "class Solution {\n  public ListNode reverseList(ListNode head) {\n"
                "    ListNode prev = null;\n    while (head != null) {\n"
                "      ListNode next = head.next; head.next = prev; prev = head; head = next;\n"
                "    }\n    return prev;\n  }\n}\n",
        "c": "struct ListNode* reverseList(struct ListNode* head) {\n"
             "    struct ListNode* prev = NULL;\n    while (head) {\n"
             "        struct ListNode* next = head->next; head->next = prev; prev = head; head = next;\n"
             "    }\n    return prev;\n}\n",
        "cpp": "class Solution {\npublic:\n    ListNode* reverseList(ListNode* head) {\n"
               "        ListNode* prev = nullptr;\n        while (head) {\n"
               "            ListNode* next = head->next; head->next = prev; prev = head; head = next;\n"
               "        }\n        return prev;\n    }\n};\n",
    },
    "scale": {
        "python": "class Solution:\n    def scale(self, values, factor):\n"
                  "        return [v * factor for v in values]\n",
        "javascript": "class Solution {\n  scale(values, factor) {\n"
                      "    return values.map(function (v) { return v * factor; });\n  }\n}\n",
        "java": "class Solution {\n  public double[] scale(double[] values, double factor) {\n"
                "    double[] r = new double[values.length];\n"
                "    for (int i = 0; i < values.length; i++) r[i] = values[i] * factor;\n"
                "    return r;\n  }\n}\n",
        "c": "double* scale(double* values, int valuesSize, double factor, int* returnSize) {\n"
             "    double *r = malloc(sizeof(double) * (valuesSize ? valuesSize : 1));\n"
             "    for (int i = 0; i < valuesSize; i++) r[i] = values[i] * factor;\n"
             "    *returnSize = valuesSize;\n    return r;\n}\n",
        "cpp": "class Solution {\npublic:\n"
               "    vector<double> scale(vector<double>& values, double factor) {\n"
               "        vector<double> r;\n        for (double v : values) r.push_back(v * factor);\n"
               "        return r;\n    }\n};\n",
    },
    "joinWords": {
        "python": "class Solution:\n    def joinWords(self, words, sep):\n"
                  "        return sep.join(words)\n",
        "javascript": "class Solution {\n  joinWords(words, sep) { return words.join(sep); }\n}\n",
        "java": "class Solution {\n  public String joinWords(String[] words, String sep) {\n"
                "    return String.join(sep, words);\n  }\n}\n",
        "c": "char* joinWords(char** words, int wordsSize, char* sep) {\n"
             "    size_t n = 1;\n"
             "    for (int i = 0; i < wordsSize; i++) n += strlen(words[i]) + strlen(sep);\n"
             "    char *r = malloc(n);\n    r[0] = '\\0';\n"
             "    for (int i = 0; i < wordsSize; i++) { if (i) strcat(r, sep); strcat(r, words[i]); }\n"
             "    return r;\n}\n",
        "cpp": "class Solution {\npublic:\n"
               "    string joinWords(vector<string>& words, string sep) {\n"
               "        string r;\n        for (size_t i = 0; i < words.size(); i++) { if (i) r += sep; r += words[i]; }\n"
               "        return r;\n    }\n};\n",
    },
    "rowSums": {
        "python": "class Solution:\n    def rowSums(self, grid):\n"
                  "        return [sum(row) for row in grid]\n",
        "javascript": "class Solution {\n  rowSums(grid) {\n"
                      "    return grid.map(function (row) { return row.reduce(function (a, b) { return a + b; }, 0); });\n"
                      "  }\n}\n",
        "java": "class Solution {\n  public long[] rowSums(int[][] grid) {\n"
                "    long[] r = new long[grid.length];\n"
                "    for (int i = 0; i < grid.length; i++) for (int x : grid[i]) r[i] += x;\n"
                "    return r;\n  }\n}\n",
        "c": "long long* rowSums(int** grid, int gridSize, int* gridColSize, int* returnSize) {\n"
             "    long long *r = malloc(sizeof(long long) * (gridSize ? gridSize : 1));\n"
             "    for (int i = 0; i < gridSize; i++) { r[i] = 0; for (int j = 0; j < gridColSize[i]; j++) r[i] += grid[i][j]; }\n"
             "    *returnSize = gridSize;\n    return r;\n}\n",
        "cpp": "class Solution {\npublic:\n"
               "    vector<long long> rowSums(vector<vector<int>>& grid) {\n"
               "        vector<long long> r;\n"
               "        for (auto& row : grid) { long long s = 0; for (int x : row) s += x; r.push_back(s); }\n"
               "        return r;\n    }\n};\n",
    },
    "firstPositive": {
        "python": "class Solution:\n    def firstPositive(self, nums):\n"
                  "        for x in nums:\n            if x > 0:\n                return x\n"
                  "        return None\n",
        "javascript": "class Solution {\n  firstPositive(nums) {\n"
                      "    for (var i = 0; i < nums.length; i++) if (nums[i] > 0) return nums[i];\n"
                      "    return null;\n  }\n}\n",
        "java": "class Solution {\n  public Integer firstPositive(int[] nums) {\n"
                "    for (int x : nums) if (x > 0) return x;\n    return null;\n  }\n}\n",
    },
    "removeValue": {
        "python": "class Solution:\n    def removeValue(self, nums, val):\n"
                  "        k = 0\n        for x in nums:\n            if x != val:\n"
                  "                nums[k] = x\n                k += 1\n        return k\n",
        "javascript": "class Solution {\n  removeValue(nums, val) {\n"
                      "    var k = 0;\n    for (var i = 0; i < nums.length; i++) if (nums[i] !== val) nums[k++] = nums[i];\n"
                      "    return k;\n  }\n}\n",
        "java": "class Solution {\n  public int removeValue(int[] nums, int val) {\n"
                "    int k = 0;\n    for (int x : nums) if (x != val) nums[k++] = x;\n    return k;\n  }\n}\n",
        "c": "int removeValue(int* nums, int numsSize, int val) {\n"
             "    int k = 0;\n    for (int i = 0; i < numsSize; i++) if (nums[i] != val) nums[k++] = nums[i];\n"
             "    return k;\n}\n",
        "cpp": "class Solution {\npublic:\n    int removeValue(vector<int>& nums, int val) {\n"
               "        int k = 0;\n        for (int x : nums) if (x != val) nums[k++] = x;\n"
               "        return k;\n    }\n};\n",
    },
    "flip": {
        "python": "class Solution:\n    def flip(self, nums):\n        nums.reverse()\n",
        "javascript": "class Solution {\n  flip(nums) { nums.reverse(); }\n}\n",
        "java": "class Solution {\n  public void flip(int[] nums) {\n"
                "    for (int i = 0, j = nums.length - 1; i < j; i++, j--) { int t = nums[i]; nums[i] = nums[j]; nums[j] = t; }\n"
                "  }\n}\n",
        "c": "void flip(int* nums, int numsSize) {\n"
             "    for (int i = 0, j = numsSize - 1; i < j; i++, j--) { int t = nums[i]; nums[i] = nums[j]; nums[j] = t; }\n}\n",
        "cpp": "class Solution {\npublic:\n    void flip(vector<int>& nums) { std::reverse(nums.begin(), nums.end()); }\n};\n",
    },
    "Counter": {
        "python": "class Counter:\n    def __init__(self, start):\n        self.value = start\n"
                  "    def add(self, x):\n        self.value += x\n"
                  "    def total(self):\n        return self.value\n",
        "javascript": "class Counter {\n  constructor(start) { this.value = start; }\n"
                      "  add(x) { this.value += x; }\n  total() { return this.value; }\n}\n",
        "java": "class Counter {\n  private int value;\n  public Counter(int start) { value = start; }\n"
                "  public void add(int x) { value += x; }\n  public int total() { return value; }\n}\n",
        "cpp": "class Counter {\n    int value;\npublic:\n    Counter(int start) : value(start) {}\n"
               "    void add(int x) { value += x; }\n    int total() { return value; }\n};\n",
    },
}

#: (kind, solution key, [(canonical input, canonical expected), ...])
PROBLEMS = {
    "stats": (STATS, "stats", [
        ({"args": [[1, 2, 3], True]}, [6, 3]),
        ({"args": [[], False]}, [0, 0]),
        ({"args": [[2147483647, 2147483647], True]}, [4294967294, 2]),
        ({"args": [[-5], False]}, [1, -5])]),
    "mirror": (MIRROR, "mirror", [
        ({"args": [[1, 2, 3, None, 4]]}, [1, 3, 2, None, None, 4]),
        ({"args": [[]]}, []),
        ({"args": [[7]]}, [7])]),
    "reverseList": (REVERSE, "reverseList", [
        ({"args": [[1, 2, 3]]}, [3, 2, 1]),
        ({"args": [[]]}, [])]),
    "scale": (SCALE, "scale", [
        ({"args": [[0.1, -0.0, 1e23, 3.0], 0.3]},
         [0.1 * 0.3, -0.0 * 0.3, 1e23 * 0.3, 3.0 * 0.3]),
        ({"args": [[], 2.0]}, [])]),
    "joinWords": (JOIN, "joinWords", [
        ({"args": [["a", "b c", ""], ", "]}, "a, b c, "),
        ({"args": [[], "-"]}, ""),
        ({"args": [["x"], " "]}, "x")]),
    "rowSums": (GRID, "rowSums", [
        ({"args": [[[1, 2], [], [2147483647, 1]]]}, [3, 0, 2147483648]),
        ({"args": [[]]}, [])]),
    "firstPositive": (FIRST, "firstPositive", [
        ({"args": [[-1, 0, 5, 7]]}, 5),
        ({"args": [[-1, 0]]}, None)]),
    "removeValue": (REMOVE, "removeValue", [
        ({"args": [[3, 2, 2, 3], 3]}, [2, 2]),
        ({"args": [[1, 1], 1]}, []),
        ({"args": [[], 0]}, [])]),
    "flip": (FLIP, "flip", [
        ({"args": [[1, 2, 3]]}, [3, 2, 1]),
        ({"args": [[]]}, [])]),
    "Counter": (COUNTER, "Counter", [
        ({"constructor": [10], "calls": [
            {"method": "add", "args": [5]}, {"method": "total", "args": []},
            {"method": "add", "args": [-20]},
            {"method": "total", "args": []}]}, [None, 15, None, -5])]),
}

PARITY_CASES = [
    (problem, language)
    for problem, (kind, key, _cases) in sorted(PROBLEMS.items())
    for language in LANGS
    if not bindings.support_problems(kind, language)
    and language in SOLUTIONS[key]
]


@pytest.mark.parametrize("problem,language", PARITY_CASES)
def test_every_language_produces_the_canonical_result(problem, language):
    kind, key, cases = PROBLEMS[problem]
    for case_input, expected in cases:
        outcome, detail = grade(kind, language, SOLUTIONS[key][language],
                                case_input, expected)
        assert outcome == ACCEPTED, (problem, language, case_input, detail)


def test_the_parity_matrix_covers_every_supported_language_per_problem():
    """No silent gap: a language without a solution here must be one the
    binding refuses for that problem."""
    for problem, (kind, key, _cases) in PROBLEMS.items():
        for language in LANGS:
            refused = bool(bindings.support_problems(kind, language))
            assert refused or language in SOLUTIONS[key], (problem, language)
            if refused:
                assert language not in SOLUTIONS[key], (problem, language)


# ═════════════════════════════════════════════════════════════
# Starters are legal; failures grade as what they are
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("problem,language", PARITY_CASES)
def test_the_generated_starter_compiles_and_runs_in_its_harness(problem,
                                                                language):
    kind, _key, cases = PROBLEMS[problem]
    starter, _harness = bindings.generate(kind, language)
    outcome, detail = grade(kind, language, starter, *cases[0])
    assert outcome in (ACCEPTED, WRONG_ANSWER), (problem, language, detail)


WRONG_TYPE = {
    "python": "class Solution:\n    def stats(self, nums, flag):\n"
              "        return 'not a list'\n",
    "javascript": "class Solution {\n  stats(nums, flag) { return undefined; }\n}\n",
    "java": "class Solution {\n  public long[] stats(int[] nums, boolean flag) { return null; }\n}\n",
}


@pytest.mark.parametrize("language", sorted(WRONG_TYPE))
def test_a_wrong_typed_return_is_a_wrong_answer_not_a_crash(language):
    outcome, detail = grade(STATS, language, WRONG_TYPE[language],
                            {"args": [[1], True]}, [1, 1])
    assert outcome == WRONG_ANSWER and "undecodable" in str(detail)


CRASHES = {
    "python": "class Solution:\n    def stats(self, nums, flag):\n"
              "        raise ValueError('boom')\n",
    "javascript": "class Solution {\n  stats(nums, flag) { throw new Error('boom'); }\n}\n",
    "java": "class Solution {\n  public long[] stats(int[] nums, boolean flag) { throw new RuntimeException(\"boom\"); }\n}\n",
    "cpp": "class Solution {\npublic:\n    vector<long long> stats(vector<int>& nums, bool flag) { throw std::runtime_error(\"boom\"); }\n};\n",
    "c": "long long* stats(int* nums, int numsSize, bool flag, int* returnSize) { exit(7); }\n",
}


@pytest.mark.parametrize("language", sorted(CRASHES))
def test_a_learner_exception_is_a_runtime_error(language):
    outcome, _detail = grade(STATS, language, CRASHES[language],
                             {"args": [[1], True]}, [1, 1])
    assert outcome == RUNTIME_ERROR


NOISY = {
    "python": "class Solution:\n    def stats(self, nums, flag):\n"
              "        print('debug @@SPARKLM_RESULT@@ 2 9 9')\n"
              "        return [sum(nums), len(nums)]\n",
    "javascript": "class Solution {\n  stats(nums, flag) {\n"
                  "    console.log('debug @@SPARKLM_RESULT@@ 2 9 9');\n"
                  "    return [nums[0], 1];\n  }\n}\n",
    "java": "class Solution {\n  public long[] stats(int[] nums, boolean flag) {\n"
            "    System.out.println(\"debug @@SPARKLM_RESULT@@ 2 9 9\");\n"
            "    return new long[]{nums[0], 1};\n  }\n}\n",
    "c": "long long* stats(int* nums, int numsSize, bool flag, int* returnSize) {\n"
         "    printf(\"debug @@SPARKLM_RESULT@@ 2 9 9\\n\");\n"
         "    long long *r = malloc(2 * sizeof(long long)); r[0] = nums[0]; r[1] = 1;\n"
         "    *returnSize = 2; return r;\n}\n",
    "cpp": "class Solution {\npublic:\n    vector<long long> stats(vector<int>& nums, bool flag) {\n"
           "        cout << \"debug @@SPARKLM_RESULT@@ 2 9 9\" << endl;\n"
           "        return {nums[0], 1};\n    }\n};\n",
}


@pytest.mark.parametrize("language", sorted(NOISY))
def test_debug_output_cannot_break_or_forge_the_result(language):
    """The learner prints a fake marker first; the harness writes the real
    one last, and only the last one is read."""
    outcome, detail = grade(STATS, language, NOISY[language],
                            {"args": [[4], True]}, [4, 1])
    assert outcome == ACCEPTED, detail


def test_a_signature_mismatch_in_java_is_a_compile_error_not_a_misbinding():
    """The v1 harness bound by reflection and threw at run time for most
    types; the generated harness calls the method directly."""
    mismatched = ("class Solution {\n  public long[] stats(Integer[] nums, "
                  "boolean flag) { return new long[]{0, 0}; }\n}\n")
    outcome, _detail = grade(STATS, "java", mismatched,
                             {"args": [[1], True]}, [1, 1])
    assert outcome == COMPILE_ERROR


def test_an_in_place_prefix_outside_the_array_is_a_wrong_answer():
    bad = ("class Solution:\n    def removeValue(self, nums, val):\n"
           "        return len(nums) + 1\n")
    outcome, _detail = grade(REMOVE, "python", bad,
                             {"args": [[1, 2], 9]}, [1, 2])
    assert outcome == WRONG_ANSWER


def test_a_cyclic_linked_list_return_is_a_wrong_answer_not_a_hang():
    cyclic = ("class Solution:\n    def reverseList(self, head):\n"
              "        if head:\n            head.next = head\n"
              "        return head\n")
    outcome, _detail = grade(REVERSE, "python", cyclic,
                             {"args": [[1, 2]]}, [2, 1])
    assert outcome == WRONG_ANSWER
