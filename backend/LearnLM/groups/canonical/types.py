"""
The closed canonical type system (D-core Phase 2). PURE.

── The set, and why it is this small ───────────────────────────────────────

    bool  int32  int64  bigint  float64  string
    list<T>              ordered, ragged; at most two levels of list
    fixed_list<T,n>      exactly n scalars — a multi-value return
    nullable<T>          a scalar that may be absent
    tree<int32>          binary tree, LeetCode level order with nulls
    linked_list<int32>   singly linked, acyclic

Every type has: semantics, a validator, canonical JSON (storage), the wire
encoding (what a harness reads and writes), a decoder, a strict equality for
round-trip proofs, and a per-language support decision. A type without all of
them does not exist here. Maps, sets, chars, heterogeneous tuples, N-ary trees,
cyclic lists and trees inside lists are deliberately absent: the bank census
(Phase 4) decides whether they are needed, and until then a question that
needs one is UNSUPPORTED rather than squeezed into a weak mapping.

── Semantics worth stating ─────────────────────────────────────────────────

  * int32 / int64 are signed two's-complement ranges. A value outside the
    declared width is invalid, not wrapped.
  * float64 is an IEEE-754 double. NaN and the infinities are invalid: no
    problem in this platform needs them and every language prints them
    differently.
  * string is PRINTABLE ASCII (0x20-0x7E). Unicode is excluded until a type
    with declared code-point semantics exists, because Java and JavaScript
    count UTF-16 units where Python counts code points.
  * tree<int32>'s canonical value is its level-order list with nulls and NO
    trailing nulls; the empty tree is []. linked_list<int32>'s is the list of
    its values; the empty list is [].

── The wire format ─────────────────────────────────────────────────────────

Whitespace-separated tokens, chosen so C (`scanf`) and Java 13 (no JSON in
the standard library) can parse it without a JSON implementation, and so
JavaScript never parses an int64 through a double:

    bool         0 | 1
    int*         a decimal integer, no leading zeros, no '+'
    float64      a decimal or exponent literal (the encoder writes Python's
                 shortest round-trip repr)
    string       <byte length> SPACE <exactly that many bytes>
    list<T>      <n> then n encodings of T
    fixed_list   <n> then n encodings (n must equal the declared length)
    nullable<T>  N | V <encoding of T>
    tree<int32>  <n> then n tokens, each N or an int32
    linked_list  <n> then n int32
"""

import math
import re
from dataclasses import dataclass

LANGUAGES = ("python", "javascript", "java", "c", "cpp")

INT32_MIN, INT32_MAX = -(2 ** 31), 2 ** 31 - 1
INT64_MIN, INT64_MAX = -(2 ** 63), 2 ** 63 - 1
JS_SAFE_INTEGER = 2 ** 53 - 1
MAX_LIST_DEPTH = 2
MAX_FIXED_LENGTH = 8

#: Where a type appears. Some mappings depend on it: C can RECEIVE a nested
#: list as `T**` plus sizes but has no agreed way to RETURN one.
POSITION_PARAM = "param"
POSITION_RETURN = "return"

_INT_TOKEN = re.compile(r"^(0|-?[1-9][0-9]*)$")
_FLOAT_TOKEN = re.compile(
    r"^-?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][-+]?[0-9]+)?$")
_COUNT_TOKEN = re.compile(r"^(0|[1-9][0-9]*)$")


class CanonicalTypeError(ValueError):
    """A type expression, value or encoding that does not belong here."""


# ═══════════════════════════════════════════════════════════════════════
# The wire reader
# ═══════════════════════════════════════════════════════════════════════

class TokenReader:
    """Reads the wire format from a string, by position."""

    def __init__(self, text):
        self.text = text
        self.pos = 0

    def _skip_space(self):
        while self.pos < len(self.text) and self.text[self.pos] in " \t\r\n":
            self.pos += 1

    def token(self):
        self._skip_space()
        start = self.pos
        while self.pos < len(self.text) and \
                self.text[self.pos] not in " \t\r\n":
            self.pos += 1
        if start == self.pos:
            raise CanonicalTypeError("unexpected end of input")
        return self.text[start:self.pos]

    def count(self):
        raw = self.token()
        if not _COUNT_TOKEN.match(raw):
            raise CanonicalTypeError(f"bad count {raw!r}")
        return int(raw)

    def raw_bytes(self, length):
        if self.pos >= len(self.text) or self.text[self.pos] != " ":
            raise CanonicalTypeError("a string length must be followed by "
                                     "exactly one space")
        start = self.pos + 1
        end = start + length
        if end > len(self.text):
            raise CanonicalTypeError("string shorter than its length")
        self.pos = end
        return self.text[start:end]

    def at_end(self):
        self._skip_space()
        return self.pos >= len(self.text)


# ═══════════════════════════════════════════════════════════════════════
# Support decisions
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class Support:
    """Whether a language can carry a type, and on what condition."""

    supported: bool
    reason: str = ""
    #: Conditions the problem's constraints must satisfy for the support to
    #: hold — today only "js_safe_integer": every int64 value within
    #: +-(2^53 - 1), which the spec resolves against its declared ranges.
    conditions: tuple = ()


SUPPORTED = Support(True)


def unsupported(reason):
    return Support(False, reason)


# ═══════════════════════════════════════════════════════════════════════
# Types
# ═══════════════════════════════════════════════════════════════════════

class CType:
    """Base of every canonical type. Instances are immutable and hashable."""

    scalar = False
    structural = False

    def dsl(self):
        raise NotImplementedError

    def __repr__(self):
        return f"<{self.dsl()}>"

    def __eq__(self, other):
        return isinstance(other, CType) and self.dsl() == other.dsl()

    def __hash__(self):
        return hash(self.dsl())

    # — values —
    def problems(self, value, path="value"):
        """Every reason `value` is not a valid value of this type."""
        raise NotImplementedError

    def validate(self, value):
        found = self.problems(value)
        if found:
            raise CanonicalTypeError("; ".join(found))
        return value

    def to_json(self, value):
        return value

    def from_json(self, obj):
        value = self._from_json(obj)
        self.validate(value)
        return value

    def _from_json(self, obj):
        return obj

    def encode(self, value):
        self.validate(value)
        return " ".join(self._encode(value))

    def decode(self, text):
        reader = TokenReader(text)
        value = self.read(reader)
        if not reader.at_end():
            raise CanonicalTypeError("trailing data after the value")
        self.validate(value)
        return value

    def same(self, a, b):
        """Strict equality: what a round trip must preserve exactly."""
        return a == b and type(a) is type(b)

    def support(self, language, position=POSITION_PARAM):
        raise NotImplementedError


class _Scalar(CType):
    scalar = True
    name = ""

    def dsl(self):
        return self.name


class Bool(_Scalar):
    name = "bool"

    def problems(self, value, path="value"):
        return [] if isinstance(value, bool) else [f"{path} is not a bool"]

    def _encode(self, value):
        return ["1" if value else "0"]

    def read(self, reader):
        token = reader.token()
        if token not in ("0", "1"):
            raise CanonicalTypeError(f"bad bool {token!r}")
        return token == "1"

    def support(self, language, position=POSITION_PARAM):
        return SUPPORTED


class _Integer(_Scalar):
    low = high = None

    def problems(self, value, path="value"):
        if isinstance(value, bool) or not isinstance(value, int):
            return [f"{path} is not an integer"]
        if self.low is not None and not (self.low <= value <= self.high):
            return [f"{path} {value} is outside {self.name}"]
        return []

    def _encode(self, value):
        return [str(value)]

    def read(self, reader):
        token = reader.token()
        if not _INT_TOKEN.match(token):
            raise CanonicalTypeError(f"bad integer {token!r}")
        return int(token)


class Int32(_Integer):
    name = "int32"
    low, high = INT32_MIN, INT32_MAX

    def support(self, language, position=POSITION_PARAM):
        return SUPPORTED


class Int64(_Integer):
    name = "int64"
    low, high = INT64_MIN, INT64_MAX

    def support(self, language, position=POSITION_PARAM):
        if language == "javascript":
            return Support(True, "JavaScript numbers are exact only within "
                                 "+-(2^53 - 1)", ("js_safe_integer",))
        return SUPPORTED


class BigInt(_Integer):
    name = "bigint"

    def support(self, language, position=POSITION_PARAM):
        if language in ("python", "java"):
            return SUPPORTED
        if language == "javascript":
            return unsupported("BigInt mapping deferred: no golden corpus "
                               "has proven it yet")
        return unsupported(f"{language} has no arbitrary-precision integer "
                           f"in its standard library")


class Float64(_Scalar):
    name = "float64"

    def problems(self, value, path="value"):
        if not isinstance(value, float):
            return [f"{path} is not a float"]
        if not math.isfinite(value):
            return [f"{path} is not finite"]
        return []

    def _from_json(self, obj):
        # JSON does not distinguish 2 from 2.0; the TYPE does, so an integer
        # stored for a float64 is that float, unambiguously.
        if isinstance(obj, int) and not isinstance(obj, bool):
            return float(obj)
        return obj

    def _encode(self, value):
        return [repr(value)]

    def read(self, reader):
        token = reader.token()
        if not _FLOAT_TOKEN.match(token):
            raise CanonicalTypeError(f"bad float {token!r}")
        value = float(token)
        if not math.isfinite(value):
            raise CanonicalTypeError(f"float {token!r} is not finite")
        return value

    def same(self, a, b):
        return (isinstance(a, float) and isinstance(b, float) and a == b
                and math.copysign(1.0, a) == math.copysign(1.0, b))

    def support(self, language, position=POSITION_PARAM):
        return SUPPORTED


class String(_Scalar):
    name = "string"

    def problems(self, value, path="value"):
        if not isinstance(value, str):
            return [f"{path} is not a string"]
        bad = sorted({ch for ch in value if not 0x20 <= ord(ch) <= 0x7E})
        if bad:
            return [f"{path} contains characters outside printable ASCII: "
                    f"{[hex(ord(ch)) for ch in bad][:5]}"]
        return []

    def _encode(self, value):
        return [f"{len(value)} {value}"]

    def read(self, reader):
        return reader.raw_bytes(reader.count())

    def support(self, language, position=POSITION_PARAM):
        return SUPPORTED


class ListOf(CType):
    def __init__(self, element):
        self.element = element

    def dsl(self):
        return f"list<{self.element.dsl()}>"

    def depth(self):
        inner = self.element
        return 1 + (inner.depth() if isinstance(inner, ListOf) else 0)

    def problems(self, value, path="value"):
        if not isinstance(value, list):
            return [f"{path} is not a list"]
        found = []
        for i, item in enumerate(value):
            found.extend(self.element.problems(item, f"{path}[{i}]"))
        return found

    def to_json(self, value):
        return [self.element.to_json(v) for v in value]

    def _from_json(self, obj):
        if not isinstance(obj, list):
            raise CanonicalTypeError("expected a JSON array")
        return [self.element._from_json(v) for v in obj]

    def _encode(self, value):
        out = [str(len(value))]
        for item in value:
            out.extend(self.element._encode(item))
        return out

    def read(self, reader):
        return [self.element.read(reader) for _ in range(reader.count())]

    def same(self, a, b):
        return (isinstance(a, list) and isinstance(b, list)
                and len(a) == len(b)
                and all(self.element.same(x, y) for x, y in zip(a, b)))

    def support(self, language, position=POSITION_PARAM):
        inner = self.element.support(language, position)
        if not inner.supported:
            return inner
        if language == "c":
            if isinstance(self.element, Nullable):
                return unsupported("C has no null for a scalar list element")
            if isinstance(self.element, ListOf):
                if position == POSITION_RETURN:
                    return unsupported("returning a nested list from C needs "
                                       "a column-size out-parameter protocol "
                                       "that is deferred")
                if isinstance(self.element.element, String):
                    return unsupported("char*** is deferred in C")
        return inner


class FixedList(ListOf):
    def __init__(self, element, length):
        super().__init__(element)
        self.length = length

    def dsl(self):
        return f"fixed_list<{self.element.dsl()},{self.length}>"

    def problems(self, value, path="value"):
        found = super().problems(value, path)
        if not found and len(value) != self.length:
            found.append(f"{path} has {len(value)} elements, not "
                         f"{self.length}")
        return found

    def read(self, reader):
        value = super().read(reader)
        if len(value) != self.length:
            raise CanonicalTypeError(f"fixed_list of {len(value)} elements, "
                                     f"declared {self.length}")
        return value


class Nullable(CType):
    def __init__(self, inner):
        self.inner = inner

    def dsl(self):
        return f"nullable<{self.inner.dsl()}>"

    def problems(self, value, path="value"):
        return [] if value is None else self.inner.problems(value, path)

    def to_json(self, value):
        return None if value is None else self.inner.to_json(value)

    def _from_json(self, obj):
        return None if obj is None else self.inner._from_json(obj)

    def _encode(self, value):
        return ["N"] if value is None else ["V"] + self.inner._encode(value)

    def read(self, reader):
        token = reader.token()
        if token == "N":
            return None
        if token != "V":
            raise CanonicalTypeError(f"bad nullable marker {token!r}")
        return self.inner.read(reader)

    def same(self, a, b):
        if a is None or b is None:
            return a is None and b is None
        return self.inner.same(a, b)

    def support(self, language, position=POSITION_PARAM):
        inner = self.inner.support(language, position)
        if not inner.supported:
            return inner
        if language == "c":
            return unsupported("C has no null for a scalar")
        if language == "cpp":
            return unsupported("std::optional needs C++17; the C++ profile "
                               "is GCC 9.2's default gnu++14 with no "
                               "compiler options sent")
        return inner


class Tree(CType):
    structural = True

    def __init__(self, element):
        self.element = element

    def dsl(self):
        return f"tree<{self.element.dsl()}>"

    def problems(self, value, path="value"):
        if not isinstance(value, list):
            return [f"{path} is not a level-order list"]
        found = []
        for i, item in enumerate(value):
            if item is not None:
                found.extend(self.element.problems(item, f"{path}[{i}]"))
        if found:
            return found
        if value and value[0] is None:
            return [f"{path} has a null root but is not the empty tree []"]
        if value and value[-1] is None:
            return [f"{path} ends in null; the canonical form drops "
                    f"trailing nulls"]
        # Every non-null node consumes two child slots in order; the list
        # must not have more entries than there are slots to fill.
        slots, index = 1, 0
        for item in value:
            if slots == 0:
                return [f"{path} has values after the tree is complete"]
            slots -= 1
            index += 1
            if item is not None:
                slots += 2
        return []

    def _encode(self, value):
        out = [str(len(value))]
        for item in value:
            out.append("N" if item is None else str(item))
        return out

    def read(self, reader):
        out = []
        for _ in range(reader.count()):
            token = reader.token()
            if token == "N":
                out.append(None)
            elif _INT_TOKEN.match(token):
                out.append(int(token))
            else:
                raise CanonicalTypeError(f"bad tree token {token!r}")
        return out

    def same(self, a, b):
        return (isinstance(a, list) and isinstance(b, list)
                and len(a) == len(b)
                and all((x is None and y is None) or
                        (x is not None and y is not None and
                         self.element.same(x, y)) for x, y in zip(a, b)))

    def support(self, language, position=POSITION_PARAM):
        return SUPPORTED


class LinkedList(ListOf):
    structural = True

    def dsl(self):
        return f"linked_list<{self.element.dsl()}>"

    def support(self, language, position=POSITION_PARAM):
        return SUPPORTED


SCALARS = {cls.name: cls for cls in (Bool, Int32, Int64, BigInt, Float64,
                                     String)}


# ═══════════════════════════════════════════════════════════════════════
# The DSL
# ═══════════════════════════════════════════════════════════════════════

def _split_args(text):
    depth, start, parts = 0, 0, []
    for i, ch in enumerate(text):
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:i].strip())
            start = i + 1
    parts.append(text[start:].strip())
    return parts


def _parse(text):
    text = text.strip()
    if text in SCALARS:
        return SCALARS[text]()
    match = re.match(r"^([a-z_]+)<(.*)>$", text)
    if not match:
        raise CanonicalTypeError(f"not a canonical type: {text!r}")
    head, body = match.group(1), match.group(2)
    args = _split_args(body)
    if head == "list" and len(args) == 1:
        return ListOf(_parse(args[0]))
    if head == "fixed_list" and len(args) == 2:
        if not re.match(r"^[1-9][0-9]*$", args[1]):
            raise CanonicalTypeError(f"bad fixed_list length {args[1]!r}")
        return FixedList(_parse(args[0]), int(args[1]))
    if head == "nullable" and len(args) == 1:
        return Nullable(_parse(args[0]))
    if head == "tree" and len(args) == 1:
        return Tree(_parse(args[0]))
    if head == "linked_list" and len(args) == 1:
        return LinkedList(_parse(args[0]))
    raise CanonicalTypeError(f"not a canonical type: {text!r}")


def _check_shape(ctype, top=True):
    """The structural rules that keep the set closed."""
    if isinstance(ctype, (Tree, LinkedList)):
        if not top:
            raise CanonicalTypeError(
                f"{ctype.dsl()} may only appear at the top level")
        if not isinstance(ctype.element, Int32):
            raise CanonicalTypeError(f"{ctype.dsl()}: only int32 elements")
        return
    if isinstance(ctype, FixedList):
        if not ctype.element.scalar:
            raise CanonicalTypeError(f"{ctype.dsl()}: elements must be "
                                     f"scalars")
        if not 1 <= ctype.length <= MAX_FIXED_LENGTH:
            raise CanonicalTypeError(f"{ctype.dsl()}: length must be 1.."
                                     f"{MAX_FIXED_LENGTH}")
        return
    if isinstance(ctype, ListOf):
        if ctype.depth() > MAX_LIST_DEPTH:
            raise CanonicalTypeError(f"{ctype.dsl()}: at most "
                                     f"{MAX_LIST_DEPTH} levels of list")
        element = ctype.element
        if isinstance(element, FixedList):
            raise CanonicalTypeError(f"{ctype.dsl()}: a list of fixed_list "
                                     f"is not in the set")
        if isinstance(element, Nullable) and not element.inner.scalar:
            raise CanonicalTypeError(f"{ctype.dsl()}: only nullable scalars")
        _check_shape(element, top=False)
        return
    if isinstance(ctype, Nullable):
        if not ctype.inner.scalar:
            raise CanonicalTypeError(f"{ctype.dsl()}: only a scalar may be "
                                     f"nullable")
        return


def parse_type(text):
    """The canonical type named by `text`, or `CanonicalTypeError`."""
    if not isinstance(text, str):
        raise CanonicalTypeError(f"a type is written as text, got "
                                 f"{type(text).__name__}")
    ctype = _parse(text)
    _check_shape(ctype)
    return ctype


def all_types_in(ctype):
    """`ctype` and every type nested in it."""
    yield ctype
    for attr in ("element", "inner"):
        child = getattr(ctype, attr, None)
        if isinstance(child, CType):
            yield from all_types_in(child)
