"""
Per-language execution profiles (D-core Phase 2). PURE data.

What each language's binding is generated FOR — the production runtime as
the provider reported it (2026-10-04 metadata snapshot,
`docs/runtime_identity/`), the dialect that follows from it, and the LOCAL
commands the tests use to validate generated code against that dialect. Local
validation is evidence about the ADAPTER only; it is never trust evidence for
a production question (that needs the grading runtime itself).
"""

from dataclasses import dataclass

from common import languages


@dataclass(frozen=True)
class Profile:
    language: str
    judge0_id: int
    runtime: str
    dialect: str
    source_file: str
    #: Exactly what the provider runs (from `/languages/{id}`).
    compile_cmd: str
    run_cmd: str
    #: SparkLM sends none; stated so it is a decision, not an accident.
    compiler_options: str
    #: How the tests emulate the target with a newer local toolchain.
    local_check: str
    notes: str


PROFILES = {
    "python": Profile(
        "python", languages.judge0_id("python"),
        languages.expected_runtime("python") or "", "Python 3.11",
        "script.py", "",
        "source /usr/local/bin/conda_init && conda activate python3.11.2 && "
        "python3 script.py", "",
        "ast.parse(feature_version=(3, 11)); run with the local interpreter",
        "PEP 585 builtins in annotations; standard library only."),
    "javascript": Profile(
        "javascript", languages.judge0_id("javascript"),
        languages.expected_runtime("javascript") or "",
        "ES2019 (Node.js 12.14)", "script.js", "",
        "/usr/local/node-12.14.0/bin/node script.js", "",
        "lint for post-Node-12 syntax; run with the local node",
        "No optional chaining, nullish coalescing, replaceAll or .at(); "
        "sloppy mode; integers exact only within +-(2^53 - 1)."),
    "java": Profile(
        "java", languages.judge0_id("java"),
        languages.expected_runtime("java") or "", "Java 13",
        "Main.java", "/usr/local/openjdk13/bin/javac %s Main.java",
        "/usr/local/openjdk13/bin/java Main", "",
        "javac --release 13", "Learner code arrives with imports stripped; "
        "the harness supplies java.util/io/math imports."),
    "c": Profile(
        "c", languages.judge0_id("c"), languages.expected_runtime("c") or "",
        "gnu11 (GCC 9.2 default)", "main.c",
        "/usr/local/gcc-9.2.0/bin/gcc %s main.c", "./a.out", "",
        "gcc -std=gnu11", "Scoped contract: see bindings/c.py."),
    "cpp": Profile(
        "cpp", languages.judge0_id("cpp"),
        languages.expected_runtime("cpp") or "", "gnu++14 (GCC 9.2 default)",
        "main.cpp", "/usr/local/gcc-9.2.0/bin/g++ %s main.cpp",
        "LD_LIBRARY_PATH=/usr/local/gcc-9.2.0/lib64 ./a.out", "",
        "g++ -std=gnu++14", "No std::optional (C++17), so no nullable."),
}

#: Syntax a newer local Node accepts that Node 12.14 rejects or lacks.
NODE12_FORBIDDEN = ("?.", "??", ".replaceAll(", ".at(", "#private",
                    "static {", "??=", "||=", "&&=")
