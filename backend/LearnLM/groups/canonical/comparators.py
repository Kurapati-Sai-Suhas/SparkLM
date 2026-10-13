"""
Typed comparison (D-core Phase 2). PURE.

A function, in-place or operations problem is graded by comparing TYPED
values — the decoded output against the canonical expected value — never by
comparing rendered text. Text comparison is what let a Java `[1, 2]` fail
against a stored `[1,2]`, a JavaScript `2` fail against `2.0`, and what makes
a JDK upgrade (JDK-4511638 changed `Double.toString` in JDK 19) a silent
regrade. Only an `io_stream` problem, whose contract IS text, compares text —
and only under its declared I/O comparator.

── The comparators ─────────────────────────────────────────────────────────

    exact                 structural equality under the type. -0.0 equals
                          0.0 (IEEE equality); everything else must match.
    float(abs, rel)       exact, except every float64 leaf is compared with
                          `math.isclose(rel_tol=rel, abs_tol=abs)`.
    unordered(depth)      a MULTISET comparison of the list (depth 1) or of
                          the list and each inner list (depth 2): order is
                          ignored, multiplicity is not. There is deliberately
                          no `set` comparator — ignoring duplicates accepts an
                          answer with a missing or extra element.
    checker(name)         an APPROVED library checker (`CHECKERS`) for
                          problems with many valid answers. Only code in this
                          module's registry, each with self-tests; an
                          arbitrary per-question checker program is not part
                          of this phase.

    tokens / lines / tokens_float(abs, rel)
                          the io_stream comparators, over text.

`unordered` cannot be combined with a float tolerance: matching a multiset of
floats under tolerance is a bipartite-matching problem, and a greedy
approximation would accept wrong answers. A spec that needs it is invalid.
"""

import math
from dataclasses import dataclass, field

from groups.canonical import types as t

EXACT = "exact"
FLOAT = "float"
UNORDERED = "unordered"
CHECKER = "checker"
TYPED_KINDS = (EXACT, FLOAT, UNORDERED, CHECKER)

IO_TOKENS = "tokens"
IO_LINES = "lines"
IO_TOKENS_FLOAT = "tokens_float"
IO_KINDS = (IO_TOKENS, IO_LINES, IO_TOKENS_FLOAT)


class ComparatorError(ValueError):
    """A comparator spec that is malformed or incompatible with its type."""


@dataclass(frozen=True)
class Verdict:
    equal: bool
    reason: str = ""


MATCH = Verdict(True)


# ═══════════════════════════════════════════════════════════════════════
# Comparator specs
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class Comparator:
    kind: str
    abs_tol: float = 0.0
    rel_tol: float = 0.0
    depth: int = 1
    checker: str = ""
    params: dict = field(default_factory=dict)

    def to_json(self):
        out = {"kind": self.kind}
        if self.kind in (FLOAT, IO_TOKENS_FLOAT):
            out.update({"abs": self.abs_tol, "rel": self.rel_tol})
        if self.kind == UNORDERED:
            out["depth"] = self.depth
        if self.kind == CHECKER:
            out.update({"name": self.checker, "params": dict(self.params)})
        return out

    @property
    def is_io(self):
        return self.kind in IO_KINDS


#: The fields each comparator kind may carry. Anything else is refused: a
#: silently dropped field ("exact" with an "abs") would make two different
#: declarations share one spec digest (audit C-1).
_FIELDS = {EXACT: {"kind"}, IO_TOKENS: {"kind"}, IO_LINES: {"kind"},
           FLOAT: {"kind", "abs", "rel"}, IO_TOKENS_FLOAT: {"kind", "abs", "rel"},
           UNORDERED: {"kind", "depth"}, CHECKER: {"kind", "name", "params"}}


def parse_comparator(obj):
    """A `Comparator` from its JSON form, or `ComparatorError`."""
    if not isinstance(obj, dict) or "kind" not in obj:
        raise ComparatorError("a comparator is an object with a 'kind'")
    kind = obj["kind"]
    if kind in _FIELDS and set(obj) - _FIELDS[kind]:
        raise ComparatorError(f"{kind} does not take "
                              f"{sorted(set(obj) - _FIELDS[kind])}")
    if kind in (EXACT, IO_TOKENS, IO_LINES):
        return Comparator(kind)
    if kind in (FLOAT, IO_TOKENS_FLOAT):
        abs_tol, rel_tol = obj.get("abs", 0.0), obj.get("rel", 0.0)
        for name, value in (("abs", abs_tol), ("rel", rel_tol)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or not math.isfinite(value) or value < 0:
                raise ComparatorError(f"{kind}.{name} must be a finite "
                                      f"non-negative number")
        if abs_tol == 0 and rel_tol == 0:
            raise ComparatorError(f"{kind} with zero tolerance is 'exact'")
        if abs_tol > 1e-3 or rel_tol > 1e-3:
            raise ComparatorError(f"{kind} tolerance above 1e-3 would accept "
                                  f"visibly wrong answers")
        return Comparator(kind, abs_tol=float(abs_tol), rel_tol=float(rel_tol))
    if kind == UNORDERED:
        depth = obj.get("depth", 1)
        # `True in (1, 2)` holds in Python; a bool is not a depth.
        if isinstance(depth, bool) or depth not in (1, 2):
            raise ComparatorError("unordered depth must be 1 or 2")
        return Comparator(kind, depth=depth)
    if kind == CHECKER:
        name = obj.get("name", "")
        if name not in CHECKERS:
            raise ComparatorError(f"checker {name!r} is not an approved "
                                  f"library checker")
        params = obj.get("params", {})
        if not isinstance(params, dict):
            raise ComparatorError("checker params must be an object")
        return Comparator(kind, checker=name, params=dict(params))
    raise ComparatorError(f"unknown comparator {kind!r}")


def _contains_float(ctype):
    return any(isinstance(sub, t.Float64) for sub in t.all_types_in(ctype))


def compatibility_problems(comparator, ctype):
    """Why `comparator` cannot grade values of `ctype` (empty when fine)."""
    if comparator.is_io:
        return ["an io comparator cannot grade a typed value"]
    if comparator.kind == FLOAT and not _contains_float(ctype):
        return ["a float tolerance on a type with no float64 in it is "
                "meaningless"]
    if comparator.kind == UNORDERED:
        if not isinstance(ctype, t.ListOf) or isinstance(ctype, t.LinkedList):
            return ["unordered needs a list return type"]
        if comparator.depth == 2 and not isinstance(ctype.element, t.ListOf):
            return ["unordered depth 2 needs a list of lists"]
        if _contains_float(ctype):
            return ["unordered cannot be combined with floats: multiset "
                    "matching under tolerance is not decidable greedily"]
    if comparator.kind == CHECKER:
        checker = CHECKERS[comparator.checker]
        if not checker.accepts(ctype):
            return [f"checker {checker.name} does not grade {ctype.dsl()}"]
    return []


# ═══════════════════════════════════════════════════════════════════════
# Typed comparison
# ═══════════════════════════════════════════════════════════════════════

def _equal(ctype, a, b, comparator):
    if isinstance(ctype, t.Float64):
        if comparator.kind == FLOAT:
            return math.isclose(a, b, rel_tol=comparator.rel_tol,
                                abs_tol=comparator.abs_tol)
        return a == b
    if isinstance(ctype, t.Nullable):
        if a is None or b is None:
            return a is None and b is None
        return _equal(ctype.inner, a, b, comparator)
    if isinstance(ctype, t.Tree):
        return a == b
    if isinstance(ctype, t.ListOf):
        if len(a) != len(b):
            return False
        return all(_equal(ctype.element, x, y, comparator)
                   for x, y in zip(a, b))
    if isinstance(ctype, t.Bool):
        return a is b
    return a == b and type(a) is type(b)


def _multiset_key(ctype, value, unordered_depth):
    """
    A hashable canonical key; lists within `unordered_depth` levels are
    sorted, so order stops mattering there and only multiplicity remains.
    Floats never reach here (`compatibility_problems` refuses them).
    """
    if isinstance(ctype, t.ListOf) and not isinstance(ctype, t.LinkedList):
        keys = [_multiset_key(ctype.element, v, unordered_depth - 1)
                for v in value]
        if unordered_depth > 0:
            keys.sort(key=repr)
        return ("L", tuple(keys))
    if isinstance(ctype, t.Nullable):
        return ("N",) if value is None else \
            ("V", _multiset_key(ctype.inner, value, 0))
    if isinstance(value, list):                    # tree, linked list
        return ("S", tuple(value))
    return ("v", type(value).__name__, value)


def compare(comparator, ctype, expected, actual, inputs=None):
    """
    A `Verdict` for `actual` against `expected` under `comparator`.

    Both values must already be valid values of `ctype` — decode first. A
    value that does not type-check is never equal to anything.
    """
    if ctype.problems(actual):
        return Verdict(False, "the output is not a valid "
                              f"{ctype.dsl()}: {ctype.problems(actual)[0]}")
    if comparator.kind == CHECKER:
        return CHECKERS[comparator.checker].check(
            comparator.params, inputs or {}, actual)
    if comparator.kind == UNORDERED:
        if _multiset_key(ctype, expected, comparator.depth) == \
                _multiset_key(ctype, actual, comparator.depth):
            return MATCH
        return Verdict(False, "the multisets differ")
    if _equal(ctype, expected, actual, comparator):
        return MATCH
    return Verdict(False, "the values differ")


# ═══════════════════════════════════════════════════════════════════════
# io_stream comparison (text, by declared contract only)
# ═══════════════════════════════════════════════════════════════════════

def _lines(text):
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def compare_io(comparator, expected_text, actual_text):
    if not comparator.is_io:
        raise ComparatorError("compare_io needs an io comparator")
    if comparator.kind == IO_LINES:
        return MATCH if _lines(expected_text) == _lines(actual_text) else \
            Verdict(False, "the lines differ")
    expected, actual = expected_text.split(), actual_text.split()
    if len(expected) != len(actual):
        return Verdict(False, f"{len(actual)} tokens, expected "
                              f"{len(expected)}")
    for want, got in zip(expected, actual):
        if want == got:
            continue
        if comparator.kind == IO_TOKENS_FLOAT:
            try:
                a, b = float(want), float(got)
            except ValueError:
                return Verdict(False, "a token differs")
            if math.isfinite(a) and math.isfinite(b) and math.isclose(
                    a, b, rel_tol=comparator.rel_tol,
                    abs_tol=comparator.abs_tol):
                continue
        return Verdict(False, "a token differs")
    return MATCH


# ═══════════════════════════════════════════════════════════════════════
# Approved library checkers
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class LibraryChecker:
    """
    A checker for problems with more than one valid answer.

    `check(params, inputs, output) -> Verdict` must be PURE and total: it
    receives the case's decoded inputs by parameter name and the decoded
    output, and never executes anything. `self_test` holds cases that MUST be
    accepted and cases that MUST be rejected; `test_canonical_comparators`
    runs them, so a checker that accepts a wrong answer fails CI.
    """

    name: str
    description: str
    accepts: callable
    check: callable
    self_test: tuple = ()


def _topological_order(params, inputs, output):
    n = inputs.get(params.get("n", "n"))
    edges = inputs.get(params.get("edges", "edges"))
    if isinstance(n, bool) or not isinstance(n, int) or \
            not isinstance(edges, list):
        return Verdict(False, "the checker's inputs are missing")
    if sorted(output) != list(range(n)):
        return Verdict(False, "not a permutation of 0..n-1")
    position = {node: i for i, node in enumerate(output)}
    for edge in edges:
        if not (isinstance(edge, list) and len(edge) == 2):
            return Verdict(False, "an edge is not a pair")
        u, v = edge[0], edge[1]
        # Total over ANY input (audit C-2): a non-integer endpoint is an
        # unknown node, never a crash.
        if any(isinstance(x, bool) or not isinstance(x, int)
               for x in (u, v)) or u not in position or v not in position:
            return Verdict(False, f"edge {u}->{v} names an unknown node")
        if position[u] > position[v]:
            return Verdict(False, f"edge {u}->{v} is violated")
    return MATCH


CHECKERS = {
    "topological_order": LibraryChecker(
        name="topological_order",
        description="any topological order of the DAG given by params "
                    "'n' (node count) and 'edges' (list of [u, v], u before "
                    "v)",
        accepts=lambda ctype: (isinstance(ctype, t.ListOf)
                               and not isinstance(ctype, t.LinkedList)
                               and isinstance(ctype.element, t.Int32)),
        check=_topological_order,
        self_test=(
            # (inputs, output, must_accept)
            ({"n": 3, "edges": [[0, 1], [1, 2]]}, [0, 1, 2], True),
            ({"n": 3, "edges": [[0, 2]]}, [1, 0, 2], True),
            ({"n": 3, "edges": [[0, 2]]}, [0, 2, 1], True),
            ({"n": 3, "edges": [[0, 1], [1, 2]]}, [1, 0, 2], False),
            ({"n": 3, "edges": [[0, 1]]}, [0, 1], False),
            ({"n": 3, "edges": [[0, 1]]}, [0, 1, 1], False),
            ({"n": 2, "edges": []}, [0, 1, 2], False),
            ({"n": 2, "edges": [[[0], [1]]]}, [0, 1], False),
            ({"n": True, "edges": []}, [0], False),
        ),
    ),
}
