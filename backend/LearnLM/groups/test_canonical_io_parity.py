"""
Execution parity of the `io_stream` kind across the five languages.

LOCAL EXECUTION IS VALIDATION EVIDENCE FOR THE ADAPTER, NOT TRUST EVIDENCE
FOR PRODUCTION QUESTIONS. Every program runs on this machine's toolchains,
with the dialects the profiles name (`javac --release 13`, `gcc -std=gnu11`,
`g++ -std=gnu++14`, Python and Node syntax kept to 3.11 / 12). None of it is
the grading runtime and none of it certifies anything.

For `io_stream` the generated harness is `{user_code}`: the learner owns the
whole program — `main`, stdin parsing and stdout — and the grade is the
declared io comparator over stdout. Until this file the five generated
starters and harnesses were only generated, never executed (pre-PR audit
P2). Here, per language, a real program is wrapped by the generated harness
and run as a disposable local process, with a timeout, in a temporary
directory:

  * the generated starter runs on empty input and on a valid input;
  * a correct program is ACCEPTED on single-record, empty and multi-record
    input, including int64 values beyond JavaScript's exact range;
  * float output is graded with the tolerance comparator, never as text;
  * a wrong program is WRONG_ANSWER, an exit code is RUNTIME_ERROR, a build
    failure is COMPILE_ERROR, an endless loop is TIME_LIMIT, and noise on
    stderr changes nothing;
  * malformed input is refused by the grammar BEFORE anything runs, and a
    program fed it anyway fails visibly rather than answering.

Where Windows Application Control refuses to launch a freshly compiled binary
the test SKIPS with that reason — BLOCKED, never a pass.
"""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from groups.canonical import bindings
from groups.canonical import comparators as cmp
from groups.canonical import kinds as k
from groups.canonical import types as t

NODE = shutil.which("node")
JAVAC, JAVA = shutil.which("javac"), shutil.which("java")
GCC, GXX = shutil.which("gcc"), shutil.which("g++")
LANGS = ("python", "javascript", "java", "c", "cpp")
_APPLICATION_CONTROL = 4551

ACCEPTED, WRONG_ANSWER, RUNTIME_ERROR, COMPILE_ERROR, TIME_LIMIT = (
    "ACCEPTED", "WRONG_ANSWER", "RUNTIME_ERROR", "COMPILE_ERROR",
    "TIME_LIMIT")

#: Generous for a correct program on these inputs; short enough that the
#: endless-loop case is quick. Local only — never a production limit.
RUN_SECONDS = 20
LOOP_SECONDS = 3

TOKENS = cmp.parse_comparator({"kind": "tokens"})
LINES = cmp.parse_comparator({"kind": "lines"})
TOKENS_FLOAT = cmp.parse_comparator({"kind": "tokens_float", "abs": 1e-6})

SUM = k.parse_kind({"kind": "io_stream", "fields": [
    {"name": "n", "type": "int32"},
    {"name": "values", "type": "int64", "list": True, "length_from": "n"}]})
COUNTS = k.parse_kind({"kind": "io_stream", "fields": [
    {"name": "n", "type": "int32"},
    {"name": "values", "type": "int32", "list": True, "length_from": "n"},
    {"name": "m", "type": "int32"},
    {"name": "queries", "type": "int32", "list": True, "length_from": "m"}]})
MEAN = k.parse_kind({"kind": "io_stream", "fields": [
    {"name": "n", "type": "int32"},
    {"name": "values", "type": "float64", "list": True,
     "length_from": "n"}]})


# ═════════════════════════════════════════════════════════════
# A local runner (test-scoped; never a grading or trust runner)
# ═════════════════════════════════════════════════════════════

def _missing(language):
    return {"javascript": "" if NODE else "no local node",
            "java": "" if JAVAC and JAVA else "no local JDK",
            "c": "" if GCC else "no local gcc",
            "cpp": "" if GXX else "no local g++"}.get(language, "")


@pytest.fixture(scope="module")
def workdir(tmp_path_factory):
    """One disposable directory per module; pytest removes it."""
    return tmp_path_factory.mktemp("io_parity")


_BUILT = {}


def _build(language, source, root):
    """(command, "") or (None, compiler output) — cached per source."""
    digest = hashlib.sha256(source.encode()).hexdigest()[:16]
    if (language, digest) in _BUILT:
        return _BUILT[(language, digest)]
    directory = Path(root, f"{language}_{digest}")
    directory.mkdir(exist_ok=True)
    if language == "python":
        Path(directory, "main.py").write_text(source, encoding="utf-8")
        result = ([sys.executable, "-X", "utf8",
                   str(Path(directory, "main.py"))], "")
    elif language == "javascript":
        Path(directory, "main.js").write_text(source, encoding="utf-8")
        result = ([NODE, str(Path(directory, "main.js"))], "")
    elif language == "java":
        Path(directory, "Main.java").write_text(source, encoding="utf-8")
        done = subprocess.run([JAVAC, "--release", "13", "-encoding", "UTF-8",
                               "Main.java"], cwd=directory,
                              capture_output=True, timeout=180)
        result = (None, done.stderr.decode("utf-8", "replace")) \
            if done.returncode else ([JAVA, "-cp", str(directory), "Main"],
                                     "")
    else:
        name = "main.c" if language == "c" else "main.cpp"
        Path(directory, name).write_text(source, encoding="utf-8")
        exe = str(Path(directory, "main.exe" if os.name == "nt" else "main"))
        compiler = [GCC, "-std=gnu11"] if language == "c" else \
            [GXX, "-std=gnu++14"]
        done = subprocess.run(compiler + [name, "-o", exe], cwd=directory,
                              capture_output=True, timeout=180)
        result = (None, done.stderr.decode("utf-8", "replace")) \
            if done.returncode else ([exe], "")
    _BUILT[(language, digest)] = result
    return result


def run(language, source, stdin, root, seconds=RUN_SECONDS):
    """(outcome, stdout) for one disposable local process."""
    missing = _missing(language)
    if missing:
        pytest.skip(f"BLOCKED, not a pass: {missing}")
    command, error = _build(language, source, root)
    if command is None:
        return COMPILE_ERROR, error
    try:
        done = subprocess.run(command, input=stdin.encode("utf-8"),
                              capture_output=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        return TIME_LIMIT, ""
    except OSError as exc:
        if getattr(exc, "winerror", None) == _APPLICATION_CONTROL:
            pytest.skip(f"BLOCKED, not a pass: this machine's Application "
                        f"Control refused to run the compiled {language} "
                        f"binary")
        raise
    stdout = done.stdout.decode("utf-8", "replace")
    if done.returncode != 0:
        return RUNTIME_ERROR, stdout
    return None, stdout


def grade(kind, comparator, language, program, stdin, expected, root,
          seconds=RUN_SECONDS):
    """
    The grammar is checked FIRST — a case it refuses never runs — then the
    program runs inside the generated harness and stdout is compared by the
    declared io comparator.
    """
    kind.case_input({"stdin": stdin})
    _starter, harness = bindings.generate(kind, language)
    assert harness == "{user_code}"           # the learner owns the program
    outcome, stdout = run(language, harness.replace("{user_code}", program),
                          stdin, root, seconds)
    if outcome is not None:
        return outcome
    return ACCEPTED if cmp.compare_io(comparator, expected, stdout).equal \
        else WRONG_ANSWER


# ═════════════════════════════════════════════════════════════
# Learner programs. Each respects its production dialect: no Python 3.12
# syntax, no post-Node-12 syntax, nothing beyond Java 13, gnu11 / gnu++14.
# ═════════════════════════════════════════════════════════════

SUM_PROGRAMS = {
    "python": (
        "import sys\n\n\n"
        "def main():\n"
        "    data = sys.stdin.read().split()\n"
        "    n = int(data[0])\n"
        "    print(sum(int(x) for x in data[1:1 + n]))\n\n\n"
        "main()\n"),
    # BigInt: the values are int64 and JavaScript numbers are exact only to
    # 2^53. Node 12 has BigInt (no `0n` literal needed).
    "javascript": (
        "const data = require('fs').readFileSync(0, 'utf8')"
        ".split(/\\s+/).filter(Boolean);\n"
        "const n = parseInt(data[0], 10);\n"
        "if (isNaN(n)) { process.exit(1); }\n"
        "let total = BigInt(0);\n"
        "for (let i = 1; i <= n; i++) { total += BigInt(data[i]); }\n"
        "console.log(total.toString());\n"),
    "java": (
        "import java.util.*;\nimport java.io.*;\n\n"
        "public class Main {\n"
        "    public static void main(String[] args) throws IOException {\n"
        "        BufferedReader in = new BufferedReader("
        "new InputStreamReader(System.in));\n"
        "        StringBuilder all = new StringBuilder();\n"
        "        String line;\n"
        "        while ((line = in.readLine()) != null) "
        "{ all.append(line).append(' '); }\n"
        "        StringTokenizer st = new StringTokenizer(all.toString());\n"
        "        int n = Integer.parseInt(st.nextToken());\n"
        "        long total = 0;\n"
        "        for (int i = 0; i < n; i++) "
        "{ total += Long.parseLong(st.nextToken()); }\n"
        "        System.out.println(total);\n"
        "    }\n}\n"),
    "c": (
        "#include <stdio.h>\n#include <stdlib.h>\n\n"
        "int main(void) {\n"
        "    int n;\n"
        "    long long total = 0;\n"
        "    if (scanf(\"%d\", &n) != 1) { return 1; }\n"
        "    for (int i = 0; i < n; i++) {\n"
        "        long long v;\n"
        "        if (scanf(\"%lld\", &v) != 1) { return 1; }\n"
        "        total += v;\n"
        "    }\n"
        "    printf(\"%lld\\n\", total);\n"
        "    return 0;\n}\n"),
    "cpp": (
        "#include <bits/stdc++.h>\nusing namespace std;\n\n"
        "int main() {\n"
        "    int n;\n"
        "    if (!(cin >> n)) return 1;\n"
        "    long long total = 0;\n"
        "    for (int i = 0; i < n; i++) "
        "{ long long v; if (!(cin >> v)) return 1; total += v; }\n"
        "    cout << total << \"\\n\";\n"
        "    return 0;\n}\n"),
}

COUNT_PROGRAMS = {
    "python": (
        "import sys\n\n\n"
        "def main():\n"
        "    data = [int(x) for x in sys.stdin.read().split()]\n"
        "    n = data[0]\n"
        "    values = data[1:1 + n]\n"
        "    m = data[1 + n]\n"
        "    for q in data[2 + n:2 + n + m]:\n"
        "        print(sum(1 for v in values if v <= q))\n\n\n"
        "main()\n"),
    "javascript": (
        "const d = require('fs').readFileSync(0, 'utf8')"
        ".split(/\\s+/).filter(Boolean).map(Number);\n"
        "const n = d[0];\n"
        "const values = d.slice(1, 1 + n);\n"
        "const m = d[1 + n];\n"
        "const out = [];\n"
        "for (let i = 0; i < m; i++) {\n"
        "    const q = d[2 + n + i];\n"
        "    out.push(values.filter(function (v) { return v <= q; })"
        ".length);\n"
        "}\n"
        "if (out.length) { console.log(out.join('\\n')); }\n"),
    "java": (
        "import java.util.*;\nimport java.io.*;\n\n"
        "public class Main {\n"
        "    public static void main(String[] args) throws IOException {\n"
        "        BufferedReader in = new BufferedReader("
        "new InputStreamReader(System.in));\n"
        "        StringBuilder all = new StringBuilder();\n"
        "        String line;\n"
        "        while ((line = in.readLine()) != null) "
        "{ all.append(line).append(' '); }\n"
        "        StringTokenizer st = new StringTokenizer(all.toString());\n"
        "        int n = Integer.parseInt(st.nextToken());\n"
        "        int[] values = new int[n];\n"
        "        for (int i = 0; i < n; i++) "
        "{ values[i] = Integer.parseInt(st.nextToken()); }\n"
        "        int m = Integer.parseInt(st.nextToken());\n"
        "        StringBuilder out = new StringBuilder();\n"
        "        for (int i = 0; i < m; i++) {\n"
        "            int q = Integer.parseInt(st.nextToken());\n"
        "            int c = 0;\n"
        "            for (int v : values) { if (v <= q) c++; }\n"
        "            out.append(c).append('\\n');\n"
        "        }\n"
        "        System.out.print(out);\n"
        "    }\n}\n"),
    "c": (
        "#include <stdio.h>\n\n"
        "int main(void) {\n"
        "    int n, m;\n"
        "    static int values[100000];\n"
        "    if (scanf(\"%d\", &n) != 1) return 1;\n"
        "    for (int i = 0; i < n; i++) "
        "if (scanf(\"%d\", &values[i]) != 1) return 1;\n"
        "    if (scanf(\"%d\", &m) != 1) return 1;\n"
        "    for (int i = 0; i < m; i++) {\n"
        "        int q, c = 0;\n"
        "        if (scanf(\"%d\", &q) != 1) return 1;\n"
        "        for (int j = 0; j < n; j++) if (values[j] <= q) c++;\n"
        "        printf(\"%d\\n\", c);\n"
        "    }\n"
        "    return 0;\n}\n"),
    "cpp": (
        "#include <bits/stdc++.h>\nusing namespace std;\n\n"
        "int main() {\n"
        "    int n, m;\n"
        "    if (!(cin >> n)) return 1;\n"
        "    vector<int> values(n);\n"
        "    for (int &v : values) if (!(cin >> v)) return 1;\n"
        "    if (!(cin >> m)) return 1;\n"
        "    for (int i = 0; i < m; i++) {\n"
        "        int q; if (!(cin >> q)) return 1;\n"
        "        cout << count_if(values.begin(), values.end(), "
        "[q](int v) { return v <= q; }) << \"\\n\";\n"
        "    }\n"
        "    return 0;\n}\n"),
}

#: Each language prints a double its own way: 2.5, 2.5, 2.5, 2.500000,
#: 2.500000. The tolerance comparator must accept all of them.
MEAN_PROGRAMS = {
    "python": (
        "import sys\n\n\n"
        "def main():\n"
        "    data = sys.stdin.read().split()\n"
        "    n = int(data[0])\n"
        "    print(sum(float(x) for x in data[1:1 + n]) / n)\n\n\n"
        "main()\n"),
    "javascript": (
        "const d = require('fs').readFileSync(0, 'utf8')"
        ".split(/\\s+/).filter(Boolean);\n"
        "const n = parseInt(d[0], 10);\n"
        "let s = 0;\n"
        "for (let i = 1; i <= n; i++) { s += parseFloat(d[i]); }\n"
        "console.log(String(s / n));\n"),
    "java": (
        "import java.util.*;\nimport java.io.*;\n\n"
        "public class Main {\n"
        "    public static void main(String[] args) throws IOException {\n"
        "        BufferedReader in = new BufferedReader("
        "new InputStreamReader(System.in));\n"
        "        int n = Integer.parseInt(in.readLine().trim());\n"
        "        StringTokenizer st = new StringTokenizer(in.readLine());\n"
        "        double s = 0;\n"
        "        for (int i = 0; i < n; i++) "
        "{ s += Double.parseDouble(st.nextToken()); }\n"
        "        System.out.println(s / n);\n"
        "    }\n}\n"),
    "c": (
        "#include <stdio.h>\n\n"
        "int main(void) {\n"
        "    int n; double s = 0, v;\n"
        "    if (scanf(\"%d\", &n) != 1) return 1;\n"
        "    for (int i = 0; i < n; i++) { if (scanf(\"%lf\", &v) != 1) "
        "return 1; s += v; }\n"
        "    printf(\"%.6f\\n\", s / n);\n"
        "    return 0;\n}\n"),
    "cpp": (
        "#include <bits/stdc++.h>\nusing namespace std;\n\n"
        "int main() {\n"
        "    int n; double s = 0, v;\n"
        "    if (!(cin >> n)) return 1;\n"
        "    for (int i = 0; i < n; i++) { if (!(cin >> v)) return 1; "
        "s += v; }\n"
        "    cout << fixed << setprecision(6) << s / n << \"\\n\";\n"
        "    return 0;\n}\n"),
}

EXIT_PROGRAMS = {
    "python": "import sys\n\nsys.exit(3)\n",
    "javascript": "process.exit(3);\n",
    "java": ("public class Main {\n    public static void main(String[] a) "
             "{\n        System.exit(3);\n    }\n}\n"),
    "c": "int main(void) {\n    return 3;\n}\n",
    "cpp": "int main() {\n    return 3;\n}\n",
}

LOOP_PROGRAMS = {
    "python": "while True:\n    pass\n",
    "javascript": "for (;;) {}\n",
    "java": ("public class Main {\n    public static void main(String[] a) "
             "{\n        while (true) { }\n    }\n}\n"),
    "c": "int main(void) {\n    for (;;) { }\n}\n",
    "cpp": "int main() {\n    for (;;) { }\n}\n",
}

#: Correct answer on stdout, debug on stderr.
NOISY_PROGRAMS = {
    "python": ("import sys\n\nsys.stderr.write('debug 999\\n')\n"
               "data = sys.stdin.read().split()\n"
               "print(sum(int(x) for x in data[1:1 + int(data[0])]))\n"),
    "javascript": ("console.error('debug 999');\n"
                   + SUM_PROGRAMS["javascript"]),
    "java": SUM_PROGRAMS["java"].replace(
        "        System.out.println(total);",
        "        System.err.println(\"debug 999\");\n"
        "        System.out.println(total);"),
    "c": SUM_PROGRAMS["c"].replace(
        "    printf(\"%lld\\n\", total);",
        "    fprintf(stderr, \"debug 999\\n\");\n"
        "    printf(\"%lld\\n\", total);"),
    "cpp": SUM_PROGRAMS["cpp"].replace(
        "    cout << total",
        "    cerr << \"debug 999\" << endl;\n    cout << total"),
}

BROKEN_BUILD = {
    "java": "public class Main { public static void main(String[] a) { int x = } }\n",
    "c": "int main(void) { return 0 }\n",
    "cpp": "int main() { return 0 }\n",
}


# ═════════════════════════════════════════════════════════════
# The generated starter
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("language", LANGS)
@pytest.mark.parametrize("stdin", ["", "3\n1 2 3\n"])
def test_the_generated_starter_runs_inside_its_harness(language, stdin,
                                                       workdir):
    starter, harness = bindings.generate(SUM, language)
    outcome, stdout = run(language, harness.replace("{user_code}", starter),
                          stdin, workdir)
    # A skeleton: builds, reads, exits cleanly, answers nothing.
    assert outcome is None, f"{language}: {outcome}"
    assert stdout.strip() == ""


# ═════════════════════════════════════════════════════════════
# Correct programs, every comparator
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("language", LANGS)
@pytest.mark.parametrize("stdin,expected", [
    ("3\n1 2 3\n", "6"),
    ("0\n\n", "0"),                                     # empty record
    ("1\n-5\n", "-5"),
    # Beyond 2^53: a JavaScript Number would print 9000000000000000000.
    ("2\n9000000000000000000 -1\n", "8999999999999999999"),
])
def test_a_correct_program_is_accepted(language, stdin, expected, workdir):
    assert grade(SUM, TOKENS, language, SUM_PROGRAMS[language], stdin,
                 expected, workdir) == ACCEPTED


@pytest.mark.parametrize("language", LANGS)
@pytest.mark.parametrize("stdin,expected", [
    ("4\n5 1 3 3\n3\n0 3 9\n", "0\n3\n4"),             # three records out
    ("2\n7 7\n0\n\n", ""),                              # no records out
    ("0\n\n2\n-1 1\n", "0\n0"),                         # empty data in
])
def test_multiple_records_are_graded_line_by_line(
        language, stdin, expected, workdir):
    assert grade(COUNTS, LINES, language, COUNT_PROGRAMS[language], stdin,
                 expected, workdir) == ACCEPTED


@pytest.mark.parametrize("language", LANGS)
def test_float_output_is_graded_with_a_tolerance_never_as_text(
        language, workdir):
    stdin, expected = "2\n1.5 3.5\n", "2.5"
    assert grade(MEAN, TOKENS_FLOAT, language, MEAN_PROGRAMS[language],
                 stdin, expected, workdir) == ACCEPTED
    # The same output compared as plain tokens is language-dependent —
    # C and C++ print 2.500000 — which is why float io needs tokens_float.
    as_text = grade(MEAN, TOKENS, language, MEAN_PROGRAMS[language], stdin,
                    expected, workdir)
    assert as_text == (WRONG_ANSWER if language in ("c", "cpp")
                       else ACCEPTED)


@pytest.mark.parametrize("language", LANGS)
def test_noise_on_stderr_changes_nothing(language, workdir):
    assert grade(SUM, TOKENS, language, NOISY_PROGRAMS[language],
                 "2\n4 5\n", "9", workdir) == ACCEPTED


# ═════════════════════════════════════════════════════════════
# Wrong answers and process failures
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("language", LANGS)
def test_a_wrong_answer_is_wrong(language, workdir):
    assert grade(SUM, TOKENS, language, SUM_PROGRAMS[language], "2\n4 5\n",
                 "10", workdir) == WRONG_ANSWER
    # An extra output token is not the answer either.
    assert grade(COUNTS, LINES, language, COUNT_PROGRAMS[language],
                 "1\n1\n2\n0 1\n", "0", workdir) == WRONG_ANSWER


def test_a_number_naive_javascript_program_loses_int64_precision(workdir):
    naive = SUM_PROGRAMS["javascript"].replace(
        "BigInt(0)", "0").replace("BigInt(data[i])", "Number(data[i])")
    assert grade(SUM, TOKENS, "javascript", naive,
                 "2\n9000000000000000000 -1\n", "8999999999999999999",
                 workdir) == WRONG_ANSWER


@pytest.mark.parametrize("language", LANGS)
def test_a_nonzero_exit_is_a_runtime_error(language, workdir):
    assert grade(SUM, TOKENS, language, EXIT_PROGRAMS[language], "1\n1\n",
                 "1", workdir) == RUNTIME_ERROR


@pytest.mark.parametrize("language", sorted(BROKEN_BUILD))
def test_a_program_that_does_not_build_is_a_compile_error(language, workdir):
    assert grade(SUM, TOKENS, language, BROKEN_BUILD[language], "1\n1\n",
                 "1", workdir) == COMPILE_ERROR


@pytest.mark.parametrize("language", LANGS)
def test_an_endless_program_is_stopped_as_a_time_limit(language, workdir):
    assert grade(SUM, TOKENS, language, LOOP_PROGRAMS[language], "1\n1\n",
                 "1", workdir, seconds=LOOP_SECONDS) == TIME_LIMIT


# ═════════════════════════════════════════════════════════════
# Malformed input
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("stdin", [
    "x\n1\n",            # not an integer
    "3\n1 2\n",          # fewer values than declared
    "1\n1\nextra\n",     # a line the grammar does not declare
    "",                  # no input at all
])
def test_malformed_input_is_refused_before_anything_runs(stdin):
    with pytest.raises((k.KindError, t.CanonicalTypeError)):
        SUM.case_input({"stdin": stdin})


@pytest.mark.parametrize("language", LANGS)
def test_a_program_fed_malformed_input_anyway_fails_visibly(
        language, workdir):
    """What the grammar exists to prevent: the program fails, it does not
    answer. (Run directly — `grade` would refuse this input first.)"""
    _starter, harness = bindings.generate(SUM, language)
    outcome, _stdout = run(language, harness.replace(
        "{user_code}", SUM_PROGRAMS[language]), "x\n1\n", workdir)
    assert outcome == RUNTIME_ERROR
