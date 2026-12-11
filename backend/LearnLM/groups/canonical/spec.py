"""
ProblemSpec — the canonical source of truth of a question (D-core Phase 2).

PURE. A spec is data with a digest; nothing here reads or writes a question.

    spec_version   int
    kind           function | in_place | operations | io_stream
    comparator     typed (exact | float | unordered | checker) or io
    output_order   ordered | any — must agree with the comparator
    constraints    the executable input validator
    limits         cpu_ms, wall_ms, memory_kb — ALWAYS explicit; a provider
                   default is never the problem's limit
    statement      narrative, io_description, examples (sample case ids)
    cases          id, input (canonical JSON), expected (canonical JSON, or
                   null when a checker grades), categories, visibility

`validate()` returns EVERY problem it finds rather than stopping at the
first, because a spec is reviewed by a person who needs the whole list.
`language_support()` decides, per language, whether the semantic path exists
— and resolves conditional support (JavaScript int64) against the declared
ranges, so a language is never marked supported on a type name alone.
"""

import hashlib
import json
from dataclasses import dataclass

from groups.canonical import comparators as cmp
from groups.canonical import constraints as cons
from groups.canonical import kinds as k
from groups.canonical import types as t

SPEC_VERSION = 1

ORDERED = "ordered"
ANY_ORDER = "any"

VISIBILITY_SAMPLE = "sample"
VISIBILITY_HIDDEN = "hidden"

#: Bounds on explicit limits. Below the floor a correct program cannot start;
#: above the ceiling the provider refuses the submission (`/config_info`:
#: max_cpu_time_limit 20 s, max_wall_time_limit 30 s, max_memory_limit
#: 2048000 KB on the observed deployment).
LIMIT_BOUNDS = {"cpu_ms": (100, 20000), "wall_ms": (200, 30000),
                "memory_kb": (16000, 2048000)}


class SpecError(ValueError):
    """A spec that cannot even be parsed."""


@dataclass(frozen=True)
class Case:
    id: str
    input: dict
    expected: object
    categories: tuple = ()
    visibility: str = VISIBILITY_HIDDEN

    def to_json(self):
        return {"id": self.id, "input": self.input,
                "expected": self.expected,
                "categories": list(self.categories),
                "visibility": self.visibility}


@dataclass(frozen=True)
class ProblemSpec:
    kind: object
    comparator: cmp.Comparator
    output_order: str
    constraints: tuple
    limits: dict
    statement: dict
    cases: tuple
    spec_version: int = SPEC_VERSION

    # ── serialisation ─────────────────────────────────────────────────

    def to_json(self):
        return {
            "spec_version": self.spec_version,
            "kind": self.kind.to_json(),
            "comparator": self.comparator.to_json(),
            "output_order": self.output_order,
            "constraints": [c.to_json() for c in self.constraints],
            "limits": dict(self.limits),
            "statement": dict(self.statement),
            "cases": [c.to_json() for c in self.cases],
        }

    def canonical_json(self):
        return json.dumps(self.to_json(), sort_keys=True,
                          separators=(",", ":"), ensure_ascii=True)

    def digest(self):
        return hashlib.sha256(self.canonical_json().encode()).hexdigest()

    def graded_digest(self):
        """
        The digest of everything GRADING depends on — kind, comparator,
        output order, constraints, limits and cases — and NOT the statement
        (Phase 5, S1). An editorial change keeps certifications; any graded
        change excludes them.
        """
        graded = self.to_json()
        graded.pop("statement", None)
        return hashlib.sha256(json.dumps(
            graded, sort_keys=True, separators=(",", ":"),
            ensure_ascii=True).encode()).hexdigest()

    def suite_digest(self):
        """The cases IN SPEC ORDER (GR-112: order is content)."""
        return hashlib.sha256(json.dumps(
            [case.to_json() for case in self.cases], sort_keys=True,
            separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()

    # ── validation ────────────────────────────────────────────────────

    def decoded_case(self, case):
        """(named inputs, expected value) — raises on a malformed case."""
        named = self.kind.case_input(case.input)
        if self.comparator.kind == cmp.CHECKER:
            if case.expected is not None:
                raise SpecError(f"case {case.id}: a checker-graded case "
                                f"stores no expected value")
            return named, None
        if isinstance(self.kind, k.OperationsKind):
            return named, self.kind.expected(named, case.expected)
        if isinstance(self.kind, k.IoStreamKind):
            if not isinstance(case.expected, str):
                raise SpecError(f"case {case.id}: io_stream expects text")
            return named, case.expected
        return named, self.kind.graded_type.from_json(case.expected)

    def validate(self):
        """Every problem with this spec, as strings. Empty means valid."""
        problems = []
        graded = self.kind.graded_type

        if self.comparator.is_io != isinstance(self.kind, k.IoStreamKind):
            problems.append("io_stream needs an io comparator, and only "
                            "io_stream may use one")
        elif graded is not None:
            problems.extend(cmp.compatibility_problems(self.comparator,
                                                       graded))
        elif self.comparator.kind == cmp.UNORDERED:
            problems.append("operations results are always ordered")

        unordered = self.comparator.kind in (cmp.UNORDERED, cmp.CHECKER)
        if self.output_order not in (ORDERED, ANY_ORDER):
            problems.append(f"output_order must be {ORDERED} or {ANY_ORDER}")
        elif (self.output_order == ANY_ORDER) != unordered:
            problems.append(
                f"output_order {self.output_order!r} disagrees with the "
                f"{self.comparator.kind} comparator: a statement that "
                f"allows any order needs an unordered comparator, and only "
                f"then")

        for name, (low, high) in LIMIT_BOUNDS.items():
            value = self.limits.get(name)
            if not isinstance(value, int) or isinstance(value, bool) or \
                    not low <= value <= high:
                problems.append(f"limits.{name} must be an int in "
                                f"[{low}, {high}]")
        if set(self.limits) - set(LIMIT_BOUNDS):
            problems.append("unknown limit fields")

        if not isinstance(self.statement.get("narrative"), str) or \
                not self.statement.get("narrative", "").strip():
            problems.append("statement.narrative is required")

        ids = [c.id for c in self.cases]
        if len(ids) != len(set(ids)):
            problems.append("case ids must be unique")
        if not any(c.visibility == VISIBILITY_HIDDEN for c in self.cases):
            problems.append("at least one hidden case is required")
        samples = {c.id for c in self.cases
                   if c.visibility == VISIBILITY_SAMPLE}
        for example in self.statement.get("examples", []):
            if example not in samples:
                problems.append(f"statement example {example!r} is not a "
                                f"sample case")

        for case in self.cases:
            if case.visibility not in (VISIBILITY_SAMPLE, VISIBILITY_HIDDEN):
                problems.append(f"case {case.id}: bad visibility")
            try:
                named, _expected = self.decoded_case(case)
            except (k.KindError, t.CanonicalTypeError, SpecError,
                    KeyError) as exc:
                problems.append(f"case {case.id}: {exc}")
                continue
            if isinstance(self.kind, k.IoStreamKind):
                named = self.kind.parse_stdin(named["stdin"])
            if isinstance(self.kind, k.OperationsKind):
                continue          # constraints address named parameters
            for problem in cons.validate(self.constraints, named):
                problems.append(f"case {case.id}: {problem}")
        return problems

    # ── languages ─────────────────────────────────────────────────────

    def language_support(self):
        """
        {language: (supported, [reasons])} for the five languages.

        A type that is conditionally supported (JavaScript int64) is
        supported only when EVERY int64 the spec carries is constrained to
        +-(2^53 - 1).
        """
        out = {}
        for language in t.LANGUAGES:
            reasons = []
            if isinstance(self.kind, k.OperationsKind) and language == "c":
                reasons.append("C has no classes; operations problems are "
                               "unsupported in C")
            for position, ctype in self.kind.typed_types():
                support = ctype.support(language, position)
                if not support.supported:
                    reasons.append(f"{ctype.dsl()}: {support.reason}")
                elif "js_safe_integer" in support.conditions and \
                        not self._js_safe(ctype):
                    reasons.append(f"{ctype.dsl()}: {support.reason}, and "
                                   f"the constraints do not bound it there")
            out[language] = (not reasons, reasons)
        return out

    def _js_safe(self, ctype):
        """Every int64 target constrained within the JS safe range."""
        if isinstance(self.kind, k.OperationsKind):
            return False                 # no per-call targets to constrain
        params = getattr(self.kind, "signature", None)
        if params is None:
            return False
        for param in params.params:
            for depth, sub in _int64_depths(param.ctype):
                bounds = cons.integer_ranges(self.constraints, param.name,
                                             depth)
                if bounds is None or bounds[0] < -t.JS_SAFE_INTEGER or \
                        bounds[1] > t.JS_SAFE_INTEGER:
                    return False
        returns = params.returns
        if returns is not None and any(
                isinstance(s, t.Int64) for s in t.all_types_in(returns)):
            # A return value has no input constraint; its range is the
            # problem's promise, recorded as `return_range` in limits-free
            # metadata. Until a spec declares one, it is not proven safe.
            return False
        return True


def _int64_depths(ctype, depth=0):
    if isinstance(ctype, t.Int64):
        yield depth, ctype
    elif isinstance(ctype, t.Nullable):
        yield from _int64_depths(ctype.inner, depth)
    elif isinstance(ctype, t.ListOf) and not isinstance(ctype, t.LinkedList):
        yield from _int64_depths(ctype.element, depth + 1)


def parse_spec(obj):
    """A `ProblemSpec` from canonical JSON. Raises `SpecError` when the
    structure itself is unreadable; `validate()` reports everything else."""
    if not isinstance(obj, dict):
        raise SpecError("a spec is an object")
    if obj.get("spec_version") != SPEC_VERSION:
        raise SpecError(f"spec_version must be {SPEC_VERSION}")
    try:
        kind = k.parse_kind(obj["kind"])
        comparator = cmp.parse_comparator(obj["comparator"])
        constraints = tuple(cons.parse_constraint(c)
                            for c in obj.get("constraints", []))
        cases = tuple(
            Case(c["id"], c["input"], c.get("expected"),
                 tuple(c.get("categories", [])),
                 c.get("visibility", VISIBILITY_HIDDEN))
            for c in obj.get("cases", []))
    except (KeyError, TypeError, k.KindError, t.CanonicalTypeError,
            cmp.ComparatorError, cons.ConstraintError) as exc:
        raise SpecError(str(exc)) from exc
    return ProblemSpec(
        kind=kind, comparator=comparator,
        output_order=obj.get("output_order", ORDERED),
        constraints=constraints, limits=dict(obj.get("limits", {})),
        statement=dict(obj.get("statement", {})), cases=cases)
