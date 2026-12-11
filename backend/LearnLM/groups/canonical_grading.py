"""
The one canonical grading seam (QP-G90 Phase 5, S4).

Certification, the canonical Oracle and (later, S10) learner grading build
and judge a canonical program HERE, so the code that certifies a binding is
the code that grades through it.

    build(harness, language, user_code)   -> the executable source
    stdin_for(spec, case)                 -> the encoded case
    judge(spec, case, verdict)            -> CaseResult

A runner is `runner(source, language, stdin) -> Judge0-shaped dict`, the
same shape as `coding_views._run_on_judge0`, so the real provider and a
local stand-in plug in alike. A verdict the provider did not attribute
(PROVIDER_UNAVAILABLE, INVALID_PROVIDER_RESPONSE, ...) yields NO graded
outcome: it is reported as PROVIDER, never as a wrong answer.

The harness comes from the VERSION's artifact, never regenerated here;
regeneration is only a drift check (`binding_drift`).
"""

import hashlib
import importlib
import inspect
import re
from dataclasses import dataclass

from groups import execution_status
from groups.canonical import comparators as cmp
from groups.canonical import kinds as k

ACCEPTED = execution_status.ACCEPTED
WRONG_ANSWER = execution_status.WRONG_ANSWER
COMPILE_ERROR = execution_status.COMPILE_ERROR
RUNTIME_ERROR = execution_status.RUNTIME_ERROR
PROVIDER = "PROVIDER"

#: Learner `import` lines are stripped for Java, exactly as the legacy
#: grader does (services.py `_build_executable`): the harness already
#: imports java.util, java.util.function, java.util.stream, java.io and
#: java.math, and an import after the harness's classes does not compile.
_JAVA_IMPORT = re.compile(r"^\s*import\s+.*?;", flags=re.MULTILINE)

#: Every piece of code that decides a canonical verdict. A change to any of
#: them stales every language's certification (Phase 5, S1).
_GRADER_SOURCES = (
    ("module", "groups.canonical.comparators"),
    ("function", "groups.canonical.kinds", "extract_result"),
    ("module", "groups.canonical_grading"),
    ("function", "groups.execution_status", "classify_judge0"),
)


def grader_digest():
    hasher = hashlib.sha256()
    for entry in _GRADER_SOURCES:
        module = importlib.import_module(entry[1])
        target = module if entry[0] == "module" else getattr(module, entry[2])
        name = ".".join(entry[1:])
        hasher.update(name.encode() + b"\0"
                      + inspect.getsource(target).encode("utf-8") + b"\0")
    return hasher.hexdigest()


def build(harness, language, user_code):
    code = user_code or ""
    if language == "java":
        code = _JAVA_IMPORT.sub("", code)
    return harness.replace("{user_code}", code)


def stdin_for(spec, case):
    named, _expected = spec.decoded_case(case)
    return spec.kind.encode_input(named) + "\n"


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    outcome: str
    detail: str = ""
    payload: object = None

    @property
    def attributable(self):
        return self.outcome != PROVIDER


def judge(spec, case, verdict):
    """The graded outcome of one canonical case from one runner verdict."""
    run = execution_status.classify_judge0(verdict)
    if not run.attributable:
        return CaseResult(case.id, PROVIDER, f"{run.outcome}: {run.detail}")
    if run.outcome != ACCEPTED:
        return CaseResult(case.id, run.outcome, run.detail)
    payload = k.extract_result(str(verdict.get("stdout") or ""))
    if payload is None:
        return CaseResult(case.id, WRONG_ANSWER, "no result marker")
    if not hasattr(spec.kind, "graded_type") or isinstance(
            spec.kind, (k.OperationsKind, k.IoStreamKind)):
        return CaseResult(case.id, WRONG_ANSWER,
                          f"canonical_grading does not grade "
                          f"{spec.kind.kind} problems yet", payload)
    graded = spec.kind.graded_type
    named, expected = spec.decoded_case(case)
    try:
        actual = graded.decode(payload)
    except Exception as exc:                                 # noqa: BLE001
        return CaseResult(case.id, WRONG_ANSWER,
                          f"TYPE_ERROR: {exc}"[:200], payload)
    result = cmp.compare(spec.comparator, graded, expected, actual,
                         inputs=named)
    return CaseResult(case.id, ACCEPTED if result.equal else WRONG_ANSWER,
                      result.reason, payload)


def run_case(spec, case, harness, language, user_code, runner):
    source = build(harness, language, user_code)
    return judge(spec, case, runner(source, language, stdin_for(spec, case)))
