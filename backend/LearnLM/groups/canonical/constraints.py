"""
Constraints, the executable input validator, and its self-test
(D-core Phase 2). PURE.

A constraint is a declared predicate over a case's inputs. The VALIDATOR is
the conjunction of a spec's constraints, executed against every case: a case
that violates one is not a valid input of the problem and can never become
grading truth.

── Targets ─────────────────────────────────────────────────────────────────

    "nums"         the parameter itself
    "nums[*]"      every element of it
    "grid[*][*]"   every element of every inner list

── Kinds ───────────────────────────────────────────────────────────────────

    range       {min, max}         every number at the target, inclusive
    length      {min, max}         len() of every list or string at target
    sorted      {order}            nondecreasing | increasing |
                                   nonincreasing | decreasing
    distinct    {}                 no two equal elements
    charset     {chars}            every character of every string at target
                                   is in `chars` (a named class or literal)
    tree_size   {min, max}         node count of a tree
    edges       {n}                every [u, v] has 0 <= u, v < the int
                                   parameter named by `n`

── The self-test ───────────────────────────────────────────────────────────

A validator written from the same reading of a statement as the reference
shares its misreading (failure case #12 in the gate). So the validator is
tested FROM ITS DECLARATIONS, not from itself: for every range and length
constraint, probes are generated at each bound (must be ACCEPTED) and one
step beyond (must be REJECTED), by perturbing a valid case. A probe whose
construction would break a different constraint is reported as not
constructible rather than counted either way.
"""

import copy
import math
import re
from dataclasses import dataclass, field

KINDS = ("range", "length", "sorted", "distinct", "charset", "tree_size",
         "edges")

CHARSETS = {
    "lowercase": "abcdefghijklmnopqrstuvwxyz",
    "uppercase": "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "digits": "0123456789",
    "letters": "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "alnum": ("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
              "0123456789"),
}

_TARGET = re.compile(r"^([a-z][A-Za-z0-9]*)((\[\*\])*)$")


class ConstraintError(ValueError):
    """A constraint that is malformed or does not fit its target."""


@dataclass(frozen=True)
class Constraint:
    target: str
    kind: str
    params: dict = field(default_factory=dict)

    @property
    def param_name(self):
        return _TARGET.match(self.target).group(1)

    @property
    def depth(self):
        return self.target.count("[*]")

    def to_json(self):
        return {"target": self.target, "kind": self.kind, **self.params}

    def describe(self):
        bits = ", ".join(f"{k}={v!r}" for k, v in sorted(self.params.items()))
        return f"{self.kind}({self.target}{', ' if bits else ''}{bits})"


def parse_constraint(obj):
    if not isinstance(obj, dict):
        raise ConstraintError("a constraint is an object")
    target, kind = obj.get("target"), obj.get("kind")
    if not isinstance(target, str) or not _TARGET.match(target):
        raise ConstraintError(f"bad target {target!r}")
    if kind not in KINDS:
        raise ConstraintError(f"unknown constraint kind {kind!r}")
    params = {k: v for k, v in obj.items() if k not in ("target", "kind")}
    constraint = Constraint(target, kind, params)
    _check_params(constraint)
    return constraint


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) \
        and math.isfinite(value)


def _check_params(c):
    p = c.params
    if c.kind in ("range", "length", "tree_size"):
        if set(p) != {"min", "max"} or not (_number(p["min"])
                                            and _number(p["max"])):
            raise ConstraintError(f"{c.kind} needs numeric min and max")
        if p["min"] > p["max"]:
            raise ConstraintError(f"{c.describe()}: min > max")
        if c.kind != "range" and not (isinstance(p["min"], int)
                                      and isinstance(p["max"], int)
                                      and p["min"] >= 0):
            raise ConstraintError(f"{c.kind} bounds are non-negative ints")
    elif c.kind == "sorted":
        if p.get("order") not in ("nondecreasing", "increasing",
                                  "nonincreasing", "decreasing") or \
                set(p) != {"order"}:
            raise ConstraintError("sorted needs an order")
    elif c.kind == "distinct":
        if p:
            raise ConstraintError("distinct takes no parameters")
    elif c.kind == "charset":
        chars = p.get("chars")
        if set(p) != {"chars"} or not isinstance(chars, str) or not chars:
            raise ConstraintError("charset needs chars")
    elif c.kind == "edges":
        if set(p) != {"n"} or not isinstance(p["n"], str):
            raise ConstraintError("edges needs the name of the node count")


def _charset(name):
    return CHARSETS.get(name, name)


def _at_target(value, depth):
    """Every value `depth` list levels inside `value`."""
    if depth == 0:
        return [value]
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        out.extend(_at_target(item, depth - 1))
    return out


def _tree_size(levels):
    return sum(1 for v in levels if v is not None)


def check_one(constraint, named):
    """Problems (empty when satisfied) for ONE constraint against inputs."""
    c = constraint
    if c.param_name not in named:
        return [f"{c.describe()}: no parameter {c.param_name!r}"]
    values = [v for v in _at_target(named[c.param_name], c.depth)
              if v is not None]
    p = c.params
    problems = []
    for value in values:
        if c.kind == "range":
            if not _number(value):
                problems.append(f"{c.describe()}: {value!r} is not a number")
            elif not p["min"] <= value <= p["max"]:
                problems.append(f"{c.describe()}: {value!r} out of range")
        elif c.kind == "length":
            if not isinstance(value, (list, str)):
                problems.append(f"{c.describe()}: not a list or string")
            elif not p["min"] <= len(value) <= p["max"]:
                problems.append(f"{c.describe()}: length {len(value)}")
        elif c.kind == "tree_size":
            if not p["min"] <= _tree_size(value) <= p["max"]:
                problems.append(f"{c.describe()}: {_tree_size(value)} nodes")
        elif c.kind == "sorted":
            pairs = list(zip(value, value[1:]))
            ok = {
                "nondecreasing": all(a <= b for a, b in pairs),
                "increasing": all(a < b for a, b in pairs),
                "nonincreasing": all(a >= b for a, b in pairs),
                "decreasing": all(a > b for a, b in pairs),
            }[p["order"]]
            if not ok:
                problems.append(f"{c.describe()}: not {p['order']}")
        elif c.kind == "distinct":
            keys = [repr(v) for v in value]
            if len(keys) != len(set(keys)):
                problems.append(f"{c.describe()}: duplicates")
        elif c.kind == "charset":
            allowed = set(_charset(p["chars"]))
            if not isinstance(value, str) or set(value) - allowed:
                problems.append(f"{c.describe()}: character outside set")
        elif c.kind == "edges":
            n = named.get(p["n"])
            if not isinstance(n, int):
                problems.append(f"{c.describe()}: {p['n']!r} is not an int")
                continue
            for edge in value:
                if not (isinstance(edge, list) and len(edge) == 2
                        and all(isinstance(x, int) and 0 <= x < n
                                for x in edge)):
                    problems.append(f"{c.describe()}: bad edge {edge!r}")
                    break
    return problems


def validate(constraints, named):
    """Every constraint problem for one case's inputs (empty when valid)."""
    out = []
    for constraint in constraints:
        out.extend(check_one(constraint, named))
    return out


def integer_ranges(constraints, param_name, depth):
    """(min, max) declared by range constraints on exactly this target."""
    lows, highs = [], []
    for c in constraints:
        if c.kind == "range" and c.param_name == param_name and \
                c.depth == depth:
            lows.append(c.params["min"])
            highs.append(c.params["max"])
    if not lows:
        return None
    return max(lows), min(highs)


# ═══════════════════════════════════════════════════════════════════════
# The validator self-test
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class Probe:
    constraint: str
    description: str
    must_accept: bool
    outcome: str        # PASS | FAIL | NOT_CONSTRUCTIBLE


def _set_first(value, depth, new):
    """`value` with its first element at `depth` replaced by `new`."""
    if depth == 0:
        return new
    if not isinstance(value, list) or not value:
        raise LookupError("nothing to perturb")
    out = list(value)
    out[0] = _set_first(value[0], depth - 1, new)
    return out


def _step(bound, direction):
    if isinstance(bound, int):
        return bound + direction
    return math.nextafter(bound, math.inf * direction)


def _probes_for(constraint, named):
    c = constraint
    if c.kind == "range":
        for bound, side in ((c.params["min"], -1), (c.params["max"], 1)):
            yield (f"{c.target} at {side == -1 and 'min' or 'max'}",
                   bound, True)
            yield (f"{c.target} one step beyond", _step(bound, side), False)
    elif c.kind == "length":
        source = _at_target(named[c.param_name], c.depth)
        if not source or not isinstance(source[0], (list, str)):
            return
        seed = source[0]
        filler = seed[0] if len(seed) else None
        if filler is None:
            return
        sizes = [(c.params["min"], True), (c.params["max"], True),
                 (c.params["max"] + 1, False)]
        if c.params["min"] > 0:
            sizes.append((c.params["min"] - 1, False))
        for size, accept in sizes:
            if size > 1000:
                continue                 # large probes belong to a stress run
            built = (filler * size) if isinstance(seed, str) else \
                [copy.deepcopy(filler) for _ in range(size)]
            yield (f"{c.target} of length {size}", ("LENGTH", built), accept)


def self_test(constraints, named_inputs):
    """
    Probe the validator from its declarations. Returns [Probe, ...]; any
    probe with outcome FAIL means the validator accepts an input its own
    declarations forbid, or rejects one they allow.
    """
    results = []
    for constraint in constraints:
        others = [c for c in constraints if c is not constraint]
        for description, payload, must_accept in _probes_for(constraint,
                                                             named_inputs):
            probe = copy.deepcopy(named_inputs)
            try:
                if isinstance(payload, tuple) and payload[0] == "LENGTH":
                    probe[constraint.param_name] = _set_first(
                        probe[constraint.param_name], constraint.depth,
                        payload[1]) if constraint.depth else payload[1]
                else:
                    probe[constraint.param_name] = _set_first(
                        probe[constraint.param_name], constraint.depth,
                        payload)
            except LookupError:
                results.append(Probe(constraint.describe(), description,
                                     must_accept, "NOT_CONSTRUCTIBLE"))
                continue
            if validate(others, probe):
                results.append(Probe(constraint.describe(), description,
                                     must_accept, "NOT_CONSTRUCTIBLE"))
                continue
            accepted = not validate([constraint], probe)
            results.append(Probe(constraint.describe(), description,
                                 must_accept,
                                 "PASS" if accepted == must_accept
                                 else "FAIL"))
    return results
