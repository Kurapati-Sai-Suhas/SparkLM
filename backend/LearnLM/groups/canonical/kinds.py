"""
Execution kinds (D-core Phase 2). PURE.

Four kinds, each with an exact meaning — none is "a function, roughly":

    FUNCTION    typed arguments -> the learner's function -> one typed return.
                Graded: the return value.

    IN_PLACE    typed arguments -> the learner's function MUTATES one
                designated argument (a list of scalars). Graded: that
                argument AFTER the call — or, with `prefix_from_return`, its
                first k elements where k is the int32 the function returned
                (the "remove duplicates in place, return the new length"
                shape). The return value is otherwise ignored, and a function
                that returns something when none is declared is not an error.

    OPERATIONS  a constructor call, then an ordered sequence of method calls
                on ONE instance. Graded: the ordered list of results, `null`
                for a method declared void. This is how a design problem
                (MinStack, LRUCache) is a value, not a special case.

    IO_STREAM   the learner owns stdin and stdout. The canonical input is
                TEXT that must parse under a declared grammar; the output is
                text compared under an io comparator. No harness exists.

INTERACTIVE problems are out of scope.

── The harness contract (FUNCTION, IN_PLACE, OPERATIONS) ───────────────────

The harness reads the case from stdin in the wire format (`types`), calls the
learner's code, and writes

    <newline>@@SPARKLM_RESULT@@<newline><wire encoding of the graded value>

to stdout. The grader reads only what follows the LAST marker, so a learner's
debug prints cannot break grading — and a learner who prints the marker
themselves only shadows output the harness writes after it.
"""

import re
from dataclasses import dataclass

from groups.canonical import types as t

FUNCTION = "function"
IN_PLACE = "in_place"
OPERATIONS = "operations"
IO_STREAM = "io_stream"
KINDS = (FUNCTION, IN_PLACE, OPERATIONS, IO_STREAM)

RESULT_MARKER = "@@SPARKLM_RESULT@@"

#: The name of the canonical wire contract (Phase 5, owner default D7): the
#: harness owns `main` and I/O, reads the encoded case and writes
#: RESULT_MARKER then the graded value. Recorded on version manifests and
#: certification headers; NEVER written into
#: `Question.execution_contract_version` (GR-94), which names legacy
#: contracts only.
CANONICAL_WIRE_CONTRACT = "canonical-1"

_IDENTIFIER = re.compile(r"^[a-z][A-Za-z0-9]*$")
_CLASS_NAME = re.compile(r"^[A-Z][A-Za-z0-9]*$")

#: Names that are reserved — or would collide with a C library function the
#: harness calls — in at least one of the five languages. A canonical name
#: must work unchanged in all of them. Harness-internal names are prefixed
#: `sparklm_` in every generated program, so they never collide with these.
RESERVED = frozenset("""
abstract and as assert async auto await bool boolean break byte case catch
char class const continue def default del delete do double elif else enum
eval except export extends extern false final finally float for friend from
function global goto if implements import in inline instanceof int interface
is lambda let long main malloc native new nonlocal not null operator or
package pass print private protected public raise register return self short
signed sizeof static strictfp struct super switch synchronized template this
throw throws transient true try typedef typeof union unsigned using var
virtual void volatile while with yield free
""".split())


class KindError(ValueError):
    """A kind declaration or a case that does not fit its kind."""


def _check_identifier(name, what):
    if not isinstance(name, str) or not _IDENTIFIER.match(name):
        raise KindError(f"{what} {name!r} must be lowerCamelCase ASCII")
    if name.lower() in RESERVED:
        raise KindError(f"{what} {name!r} is reserved in one of the five "
                        f"languages or by the harness")


@dataclass(frozen=True)
class Param:
    name: str
    ctype: t.CType

    def to_json(self):
        return {"name": self.name, "type": self.ctype.dsl()}


@dataclass(frozen=True)
class Signature:
    name: str
    params: tuple
    returns: t.CType = None          # None means void

    def to_json(self):
        return {"name": self.name,
                "params": [p.to_json() for p in self.params],
                "returns": None if self.returns is None
                else self.returns.dsl()}

    def check(self, what="function"):
        _check_identifier(self.name, f"{what} name")
        seen = set()
        for param in self.params:
            _check_identifier(param.name, "parameter")
            if param.name in seen:
                raise KindError(f"duplicate parameter {param.name!r}")
            seen.add(param.name)

    def param(self, name):
        for param in self.params:
            if param.name == name:
                return param
        raise KindError(f"no parameter {name!r}")


def parse_signature(obj, what="function"):
    if not isinstance(obj, dict):
        raise KindError(f"a {what} signature is an object")
    params = tuple(Param(p["name"], t.parse_type(p["type"]))
                   for p in obj.get("params", []))
    returns = obj.get("returns")
    signature = Signature(obj.get("name"), params,
                          None if returns is None else t.parse_type(returns))
    signature.check(what)
    return signature


def _encode_args(params, args):
    if not isinstance(args, list) or len(args) != len(params):
        raise KindError(f"expected {len(params)} arguments")
    parts = []
    for param, value in zip(params, args):
        parts.append(param.ctype.encode(value))
    return " ".join(parts)


def _decode_args(params, args):
    if not isinstance(args, list) or len(args) != len(params):
        raise KindError(f"expected {len(params)} arguments, got "
                        f"{len(args) if isinstance(args, list) else args!r}")
    return [param.ctype.from_json(value)
            for param, value in zip(params, args)]


def extract_result(stdout):
    """
    The payload after the LAST result marker, or None when there is none.

    Only the newline FRAMING the harness writes is removed — never other
    whitespace. A first version called `.strip()`, which cut the trailing
    space off a string result like "a, b " and broke its length prefix in
    all five languages (caught by the parity tests). Carriage returns are
    framing too: a process whose stdout translates newlines (C or Python in
    text mode on Windows) writes "\\r\\n", and a canonical string can contain
    neither character, so removing them at the edges cannot eat a payload.
    """
    if not isinstance(stdout, str) or RESULT_MARKER not in stdout:
        return None
    return stdout.rsplit(RESULT_MARKER, 1)[1].strip("\r\n")


# ═══════════════════════════════════════════════════════════════════════
# The kinds
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class FunctionKind:
    signature: Signature
    kind: str = FUNCTION

    def check(self):
        self.signature.check()
        if self.signature.returns is None:
            raise KindError("a function problem must return a value; a "
                            "void function that mutates its input is "
                            "IN_PLACE")

    @property
    def graded_type(self):
        return self.signature.returns

    def typed_types(self):
        """(position, type) for every type the kind carries."""
        out = [(t.POSITION_PARAM, p.ctype) for p in self.signature.params]
        out.append((t.POSITION_RETURN, self.signature.returns))
        return out

    def case_input(self, obj):
        """Canonical JSON input -> {param: value}."""
        if not isinstance(obj, dict) or set(obj) != {"args"}:
            raise KindError("a function case input is {\"args\": [...]}")
        values = _decode_args(self.signature.params, obj["args"])
        return {p.name: v for p, v in zip(self.signature.params, values)}

    def encode_input(self, named):
        return _encode_args(self.signature.params,
                            [named[p.name] for p in self.signature.params])

    def to_json(self):
        return {"kind": self.kind, "signature": self.signature.to_json()}


@dataclass(frozen=True)
class InPlaceKind:
    signature: Signature
    graded_param: str
    prefix_from_return: bool = False
    kind: str = IN_PLACE

    def check(self):
        self.signature.check()
        param = self.signature.param(self.graded_param)
        ctype = param.ctype
        if not (type(ctype) is t.ListOf and ctype.element.scalar):
            raise KindError("the graded in-place argument must be a list of "
                            "scalars")
        if self.prefix_from_return:
            if not isinstance(self.signature.returns, t.Int32):
                raise KindError("prefix_from_return needs an int32 return")
        elif self.signature.returns is not None:
            raise KindError("an in-place function without prefix_from_return "
                            "must be void")

    @property
    def graded_type(self):
        return self.signature.param(self.graded_param).ctype

    def typed_types(self):
        out = [(t.POSITION_PARAM, p.ctype) for p in self.signature.params]
        if self.signature.returns is not None:
            out.append((t.POSITION_RETURN, self.signature.returns))
        return out

    case_input = FunctionKind.case_input
    encode_input = FunctionKind.encode_input

    def to_json(self):
        return {"kind": self.kind, "signature": self.signature.to_json(),
                "graded_param": self.graded_param,
                "prefix_from_return": self.prefix_from_return}


@dataclass(frozen=True)
class OperationsKind:
    class_name: str
    constructor: tuple
    methods: tuple
    kind: str = OPERATIONS

    def check(self):
        if not isinstance(self.class_name, str) or \
                not _CLASS_NAME.match(self.class_name):
            raise KindError(f"class name {self.class_name!r} must be "
                            f"UpperCamelCase ASCII")
        if self.class_name.lower() in RESERVED:
            raise KindError(f"class name {self.class_name!r} is reserved")
        Signature("init", self.constructor).check("constructor")
        names = set()
        if not self.methods:
            raise KindError("an operations problem needs at least one method")
        for method in self.methods:
            method.check("method")
            if method.name in names:
                raise KindError(f"duplicate method {method.name!r}")
            names.add(method.name)
            for param in method.params:
                if param.ctype.structural:
                    raise KindError("trees and linked lists cannot be "
                                    "method arguments")
            if method.returns is not None and method.returns.structural:
                raise KindError("trees and linked lists cannot be returned "
                                "from a method")

    def method(self, name):
        for method in self.methods:
            if method.name == name:
                return method
        raise KindError(f"no method {name!r}")

    @property
    def graded_type(self):
        return None                      # a per-call list; see results

    def typed_types(self):
        out = [(t.POSITION_PARAM, p.ctype) for p in self.constructor]
        for method in self.methods:
            out.extend((t.POSITION_PARAM, p.ctype) for p in method.params)
            if method.returns is not None:
                out.append((t.POSITION_RETURN, method.returns))
        return out

    def case_input(self, obj):
        if not isinstance(obj, dict) or set(obj) != {"constructor", "calls"}:
            raise KindError("an operations case input is {\"constructor\": "
                            "[...], \"calls\": [...]}")
        constructor = _decode_args(self.constructor, obj["constructor"])
        calls = []
        if not isinstance(obj["calls"], list) or not obj["calls"]:
            raise KindError("an operations case needs at least one call")
        for call in obj["calls"]:
            if not isinstance(call, dict) or set(call) != {"method", "args"}:
                raise KindError("a call is {\"method\": name, \"args\": [...]}")
            method = self.method(call["method"])
            calls.append((method.name,
                          _decode_args(method.params, call["args"])))
        return {"constructor": constructor, "calls": calls}

    def encode_input(self, named):
        parts = []
        if self.constructor:
            parts.append(_encode_args(self.constructor, named["constructor"]))
        parts.append(str(len(named["calls"])))
        for name, args in named["calls"]:
            method = self.method(name)
            parts.append(t.String().encode(name))
            if method.params:
                parts.append(_encode_args(method.params, args))
        return " ".join(parts)

    def result_types(self, named):
        """The type of each call's result, None for a void method."""
        return [self.method(name).returns for name, _args in named["calls"]]

    def expected(self, named, obj):
        """Canonical expected JSON -> list of per-call results."""
        types = self.result_types(named)
        if not isinstance(obj, list) or len(obj) != len(types):
            raise KindError(f"expected one result per call ({len(types)})")
        out = []
        for ctype, value in zip(types, obj):
            if ctype is None:
                if value is not None:
                    raise KindError("a void method's result must be null")
                out.append(None)
            else:
                out.append(ctype.from_json(value))
        return out

    def decode_results(self, named, text):
        """The harness's per-call results from wire text."""
        reader = t.TokenReader(text)
        types = self.result_types(named)
        if reader.count() != len(types):
            raise t.CanonicalTypeError("wrong number of call results")
        out = []
        for ctype in types:
            marker = reader.token()
            if marker == "N":
                if ctype is not None and not isinstance(ctype, t.Nullable):
                    raise t.CanonicalTypeError("null result for a method "
                                               "that returns a value")
                out.append(None)
            elif marker == "V" and ctype is not None:
                inner = ctype.inner if isinstance(ctype, t.Nullable) \
                    else ctype
                out.append(inner.read(reader))
            else:
                raise t.CanonicalTypeError(f"bad result marker {marker!r}")
        if not reader.at_end():
            raise t.CanonicalTypeError("trailing data after the results")
        return out

    def to_json(self):
        return {"kind": self.kind, "class_name": self.class_name,
                "constructor": [p.to_json() for p in self.constructor],
                "methods": [m.to_json() for m in self.methods]}


# ── io_stream ───────────────────────────────────────────────────────────

#: Field types an io grammar may use. `token` is a whitespace-free string.
IO_FIELD_TYPES = ("int32", "int64", "float64", "token")


@dataclass(frozen=True)
class IoField:
    """
    One line of input. `kind` is a scalar (`IO_FIELD_TYPES`) on a line of its
    own, or `list` of one of them on one line, space separated, with its
    length given by an earlier int field (`length_from`).
    """
    name: str
    field_type: str
    is_list: bool = False
    length_from: str = ""

    def to_json(self):
        out = {"name": self.name, "type": self.field_type}
        if self.is_list:
            out.update({"list": True, "length_from": self.length_from})
        return out


_TOKEN_TYPES = {"int32": t.Int32(), "int64": t.Int64(),
                "float64": t.Float64()}


def _io_value(field_type, token):
    if field_type == "token":
        if not token or any(not 0x21 <= ord(ch) <= 0x7E for ch in token):
            raise KindError(f"bad token {token!r}")
        return token
    return _TOKEN_TYPES[field_type].read(t.TokenReader(token))


@dataclass(frozen=True)
class IoStreamKind:
    fields: tuple
    kind: str = IO_STREAM

    def check(self):
        if not self.fields:
            raise KindError("an io_stream grammar needs at least one field")
        seen = {}
        for field_ in self.fields:
            _check_identifier(field_.name, "io field")
            if field_.name in seen:
                raise KindError(f"duplicate io field {field_.name!r}")
            if field_.field_type not in IO_FIELD_TYPES:
                raise KindError(f"io field type {field_.field_type!r} is not "
                                f"one of {IO_FIELD_TYPES}")
            if field_.is_list:
                source = seen.get(field_.length_from)
                if source is None or source.is_list or \
                        source.field_type not in ("int32", "int64"):
                    raise KindError(f"list field {field_.name!r} needs an "
                                    f"earlier integer field for its length")
            seen[field_.name] = field_

    @property
    def graded_type(self):
        return None

    def typed_types(self):
        return []

    def parse_stdin(self, text):
        """{field: value} from canonical input text, or `KindError`."""
        if not isinstance(text, str):
            raise KindError("io_stream input is text")
        lines = text.replace("\r\n", "\n").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        if len(lines) != len(self.fields):
            raise KindError(f"{len(lines)} lines, the grammar declares "
                            f"{len(self.fields)}")
        values = {}
        for field_, line in zip(self.fields, lines):
            tokens = line.split(" ")
            if field_.is_list:
                expected = values[field_.length_from]
                if expected == 0:
                    tokens = [] if line == "" else tokens
                if len(tokens) != expected:
                    raise KindError(f"{field_.name}: {len(tokens)} values, "
                                    f"{field_.length_from} says {expected}")
                values[field_.name] = [_io_value(field_.field_type, tok)
                                       for tok in tokens]
            else:
                if len(tokens) != 1:
                    raise KindError(f"{field_.name}: one value per line")
                values[field_.name] = _io_value(field_.field_type, tokens[0])
        return values

    def case_input(self, obj):
        if not isinstance(obj, dict) or set(obj) != {"stdin"}:
            raise KindError("an io_stream case input is {\"stdin\": text}")
        self.parse_stdin(obj["stdin"])
        return {"stdin": obj["stdin"]}

    def to_json(self):
        return {"kind": self.kind, "fields": [f.to_json() for f in self.fields]}


def parse_kind(obj):
    """A kind from its JSON form, checked, or `KindError`."""
    if not isinstance(obj, dict):
        raise KindError("a kind is an object")
    name = obj.get("kind")
    if name == FUNCTION:
        kind = FunctionKind(parse_signature(obj["signature"]))
    elif name == IN_PLACE:
        kind = InPlaceKind(parse_signature(obj["signature"]),
                           obj["graded_param"],
                           bool(obj.get("prefix_from_return", False)))
    elif name == OPERATIONS:
        kind = OperationsKind(
            obj["class_name"],
            tuple(Param(p["name"], t.parse_type(p["type"]))
                  for p in obj.get("constructor", [])),
            tuple(parse_signature(m, "method") for m in obj["methods"]))
    elif name == IO_STREAM:
        kind = IoStreamKind(tuple(
            IoField(f["name"], f["type"], bool(f.get("list", False)),
                    f.get("length_from", "")) for f in obj["fields"]))
    elif name == "interactive":
        raise KindError("interactive problems are out of scope")
    else:
        raise KindError(f"unknown kind {name!r}")
    kind.check()
    return kind
