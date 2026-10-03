"""
Per-language execution contracts, read statically (QP-L1).

READ-ONLY and PURE: nothing here writes, imports Django models or executes
code. Every rule mirrors the harness it describes — `GENERIC_*_WRAPPER` in
`services` (v1) and `V2_*_WRAPPER` in `execution_contract` (v2) — and
`test_language_parity` executes those real templates under local Python, Node
and Java to prove each mirror agrees with them.

── Why this exists ─────────────────────────────────────────────────────────

`language_readiness` decided Python and reported Java and JavaScript as
UNKNOWN ("execution not statically decidable"), and `suite_admission` bound a
Java case by counting its lines because it did not read Java's parameter
types. Both answers were decidable. The v1 Java harness coerces a parameter by
its DECLARED Java type — five types, and every other type reaches
`Method.invoke` as a String and throws — and every harness renders a return
value by fixed rules that a stored answer either matches or cannot.

So for each language this module answers three questions about a question,
from the starter the platform hands the learner and the stored suite:

    contract   can the harness instantiate `Solution`, find exactly the
               method the question grades, and bind and render its declared
               types at all?
    input      does each stored stdin reach that method as the value the case
               means?
    output     can that language print each stored answer for that value?

── The contract language ───────────────────────────────────────────────────

The Python starter is the declared contract of record for every language: it
is the only one of the five that carries types, and `v2_parameter_kinds` and
the v3 envelope already read it. "The value a case means" is therefore the
value Python's harness binds when Python admits the case, and "the value an
answer means" is the value whose Python rendering is the stored answer. Every
other language is judged by whether it receives and prints THAT value. When
the contract language cannot establish a value, a language is judged on form
alone and the verdict says so.

── C and C++ ───────────────────────────────────────────────────────────────

Self-contained under every contract: the learner writes a whole program that
reads the raw stdin and prints the answer, and nothing binds or renders. What
can be checked is that the program the platform hands out can link (a stored
starter must define `main`; an absent one is replaced by the editor's
compilable skeleton), and that the suite has ONE input format and ONE answer
format, because a program has one parser and one printer.

── What this does NOT claim ────────────────────────────────────────────────

A starter that compiles and computes nonsense, or an answer key that is wrong,
is invisible here; that is what the Oracle is for. Floating-point answers are
compared under JDK 19+ / CPython shortest-repr formatting; Judge0's Java 13
can print a longer digit string for some values (JDK-4511638), recorded as
`FLOAT_FORMAT_ASSUMED` on every verdict that depends on it.
"""

import ast
import json
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal

# ═══════════════════════════════════════════════════════════════════════
# Outcomes and causes
# ═══════════════════════════════════════════════════════════════════════

VALID = "VALID"
INVALID = "INVALID"

#: Starter-level causes (contract stage).
JAVA_PUBLIC_SOLUTION_CLASS = "JAVA_PUBLIC_SOLUTION_CLASS"
JAVA_NO_SOLUTION_CLASS = "JAVA_NO_SOLUTION_CLASS"
JAVA_NO_PUBLIC_METHOD = "JAVA_NO_PUBLIC_METHOD"
JAVA_AMBIGUOUS_PUBLIC_METHODS = "JAVA_AMBIGUOUS_PUBLIC_METHODS"
JAVA_NOT_INSTANTIABLE = "JAVA_NOT_INSTANTIABLE"
JAVA_UNPARSEABLE = "JAVA_UNPARSEABLE"
JAVA_PARAMETER_UNBINDABLE = "JAVA_PARAMETER_UNBINDABLE"
JAVA_RETURN_UNRENDERABLE = "JAVA_RETURN_UNRENDERABLE"
JAVA_TYPE_UNRESOLVED = "JAVA_TYPE_UNRESOLVED"
JS_NO_SOLUTION_CONSTRUCTOR = "JS_NO_SOLUTION_CONSTRUCTOR"
JS_NO_PROTOTYPE_METHOD = "JS_NO_PROTOTYPE_METHOD"
JS_UNPARSEABLE = "JS_UNPARSEABLE"
SIGNATURE_DISAGREES = "SIGNATURE_DISAGREES"
STARTER_NOT_SELF_CONTAINED = "STARTER_NOT_SELF_CONTAINED"

#: Case-level causes.
NON_TEXT_CASE = "NON_TEXT_CASE"
INPUT_THROWS = "INPUT_THROWS"
INPUT_MISBINDS = "INPUT_MISBINDS"
INPUT_ARITY = "INPUT_ARITY"
INTENT_UNESTABLISHED = "INTENT_UNESTABLISHED"
OUTPUT_UNPRINTABLE = "OUTPUT_UNPRINTABLE"
OUTPUT_NOT_IN_FORM = "OUTPUT_NOT_IN_FORM"
INCONSISTENT_STDIN_SHAPE = "INCONSISTENT_STDIN_SHAPE"
INCONSISTENT_ANSWER_FORM = "INCONSISTENT_ANSWER_FORM"

#: Annotations on a VALID verdict that a reader must know about.
FLOAT_FORMAT_ASSUMED = "FLOAT_FORMAT_ASSUMED"
RETURN_TYPE_INFERRED = "RETURN_TYPE_INFERRED"


@dataclass(frozen=True)
class Verdict:
    outcome: str
    cause: str = ""
    detail: str = ""
    notes: tuple = ()

    @property
    def valid(self):
        return self.outcome == VALID


def _ok(detail="", notes=()):
    return Verdict(VALID, "", detail, tuple(sorted(set(notes))))


def _bad(cause, detail):
    return Verdict(INVALID, cause, detail)


# ═══════════════════════════════════════════════════════════════════════
# Source masking — comments and literals out, positions kept
# ═══════════════════════════════════════════════════════════════════════

def mask(source, *, template_literals=False):
    """
    `source` with every comment and every string/char literal's CONTENT
    replaced by spaces. Delimiters and newlines survive, so offsets map back
    to the original and a brace inside "}" or // { can never be counted.
    """
    out = list(source)
    i, n = 0, len(source)
    while i < n:
        c = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            j = source.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
            continue
        if c == "/" and nxt == "*":
            j = source.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if source[k] != "\n":
                    out[k] = " "
            i = j
            continue
        if c in "\"'" or (template_literals and c == "`"):
            j = i + 1
            while j < n and source[j] != c:
                if source[j] == "\\":
                    j += 1
                elif source[j] == "\n" and c != "`":
                    break
                j += 1
            for k in range(i + 1, min(j, n)):
                if source[k] != "\n":
                    out[k] = " "
            i = j + 1
            continue
        i += 1
    return "".join(out)


def _block_end(text, open_index):
    """Index just past the brace that closes the one at `open_index`."""
    depth = 0
    for index in range(open_index, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index + 1
    return -1


def _depth_at(text, index):
    return text.count("{", 0, index) - text.count("}", 0, index)


def _split_top(text, separator=",", opens="<([{", closes=">)]}"):
    """`text` split on `separator` outside every bracket pair."""
    parts, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char in opens:
            depth += 1
        elif char in closes:
            depth -= 1
        elif char == separator and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return [part.strip() for part in parts]


# ═══════════════════════════════════════════════════════════════════════
# Declared (Python) types — the contract of record
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class Declared:
    """
    A Python annotation, reduced to what a harness can tell apart.

    kind: int float bool str none list dict set tuple optional any structural
    `args` holds element types; `any` is an undeclared or unmodelled type.
    """
    kind: str
    args: tuple = ()
    text: str = ""

    def __str__(self):
        return self.text or self.kind


ANY = Declared("any")

_SCALAR_NAMES = {"int": "int", "float": "float", "bool": "bool", "str": "str"}
_GENERIC_NAMES = {"list": "list", "List": "list", "Sequence": "list",
                  "dict": "dict", "Dict": "dict", "Mapping": "dict",
                  "set": "set", "Set": "set", "frozenset": "set",
                  "FrozenSet": "set", "tuple": "tuple", "Tuple": "tuple"}
_STRUCTURAL_NAMES = frozenset({"TreeNode", "ListNode", "Node",
                               "ImmutableListNode", "NestedInteger"})


def declared(annotation_text):
    """The `Declared` for an annotation's source text ("" = undeclared)."""
    text = (annotation_text or "").strip()
    if not text:
        return ANY
    try:
        node = ast.parse(text, mode="eval").body
    except SyntaxError:
        return Declared("any", (), text)
    return _declared_node(node, text)


def _declared_node(node, text=""):
    text = text or ast.unparse(node)
    if isinstance(node, ast.Constant):
        if node.value is None:
            return Declared("none", (), text)
        if isinstance(node.value, str):
            return _declared_node(ast.parse(node.value, mode="eval").body)
        return Declared("any", (), text)
    if isinstance(node, ast.Name):
        if node.id in _SCALAR_NAMES:
            return Declared(_SCALAR_NAMES[node.id], (), text)
        if node.id in ("None",):
            return Declared("none", (), text)
        if node.id in _GENERIC_NAMES:
            return Declared(_GENERIC_NAMES[node.id], (ANY,), text)
        if node.id in _STRUCTURAL_NAMES:
            return Declared("structural", (), text)
        return Declared("any", (), text)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        left, right = _declared_node(node.left), _declared_node(node.right)
        if right.kind == "none":
            return Declared("optional", (left,), text)
        if left.kind == "none":
            return Declared("optional", (right,), text)
        return Declared("any", (), text)
    if isinstance(node, ast.Subscript):
        base = node.value.id if isinstance(node.value, ast.Name) else (
            node.value.attr if isinstance(node.value, ast.Attribute) else "")
        inner = node.slice
        items = inner.elts if isinstance(inner, ast.Tuple) else [inner]
        args = tuple(_declared_node(item) for item in items)
        if base == "Optional" and len(args) == 1:
            return Declared("optional", args, text)
        if base == "Union":
            kinds = [a for a in args if a.kind != "none"]
            if len(kinds) == 1 and len(args) == 2:
                return Declared("optional", (kinds[0],), text)
            return Declared("any", (), text)
        if base in _GENERIC_NAMES:
            return Declared(_GENERIC_NAMES[base], args, text)
        return Declared("any", (), text)
    return Declared("any", (), text)


def fits_input(value, decl):
    """
    Whether a value the harness binds satisfies the declared parameter type.

    An int satisfies `float` (Python accepts it where a float is declared);
    a bool never satisfies `int`. A JSON list reaching a `tuple[...]` or
    `set[...]` parameter is accepted: iteration, indexing and membership —
    what such starters do — behave the same.
    """
    kind = decl.kind
    if kind == "any":
        return True
    if kind == "structural":
        return False
    if kind == "none":
        return value is None
    if kind == "optional":
        return value is None or fits_input(value, decl.args[0])
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "float":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "str":
        return isinstance(value, str)
    if kind in ("list", "set"):
        element = decl.args[0] if decl.args else ANY
        return isinstance(value, list) and all(fits_input(v, element)
                                               for v in value)
    if kind == "tuple":
        if not isinstance(value, list):
            return False
        args = decl.args
        if len(args) == 2 and isinstance(args[1], Declared) and args[1].text == "...":
            return all(fits_input(v, args[0]) for v in value)
        if args and len(args) != len(value):
            return False
        return all(fits_input(v, a) for v, a in zip(value, args))
    if kind == "dict":
        if not isinstance(value, dict):
            return False
        key, val = (decl.args + (ANY, ANY))[:2]
        # JSON object keys are always text; an int-keyed dict cannot be
        # spelled in JSON, so it never binds as declared.
        if key.kind not in ("str", "any"):
            return False
        return all(fits_input(v, val) for v in value.values())
    return True


# ═══════════════════════════════════════════════════════════════════════
# Number formatting, per runtime
# ═══════════════════════════════════════════════════════════════════════

def _shortest_digits(value):
    """(digits, n) with value = 0.d1d2… × 10**n, shortest round-trip digits."""
    dec = Decimal(repr(abs(value)))
    sign, digits, exponent = dec.as_tuple()
    digits = "".join(map(str, digits)).lstrip("0") or "0"
    stripped = digits.rstrip("0")
    exponent += len(digits) - len(stripped)
    digits = stripped or "0"
    return digits, exponent + len(digits)


def js_number_text(value):
    """ECMAScript Number::toString for a finite or special double."""
    if isinstance(value, bool):
        raise TypeError("bool is not a number")
    x = float(value)
    if math.isnan(x):
        return "NaN"
    if x == 0:
        return "0"
    if x < 0:
        return "-" + js_number_text(-x)
    if math.isinf(x):
        return "Infinity"
    s, n = _shortest_digits(x)
    k = len(s)
    if k <= n <= 21:
        return s + "0" * (n - k)
    if 0 < n <= 21:
        return s[:n] + "." + s[n:]
    if -6 < n <= 0:
        return "0." + "0" * (-n) + s
    e = n - 1
    sign = "+" if e >= 0 else "-"
    mantissa = s if k == 1 else s[0] + "." + s[1:]
    return f"{mantissa}e{sign}{abs(e)}"


def java_double_text(value):
    """
    `Double.toString` for a double, under shortest-repr digits (JDK 19+).

    Plain decimal with at least one fractional digit for 1e-3 <= |x| < 1e7,
    computerized scientific notation otherwise.
    """
    x = float(value)
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "-0.0" if math.copysign(1, x) < 0 else "0.0"
    if x < 0:
        return "-" + java_double_text(-x)
    s, n = _shortest_digits(x)
    if 1e-3 <= x < 1e7:
        if n <= 0:
            return "0." + "0" * (-n) + s
        whole = s[:n] + "0" * max(0, n - len(s))
        frac = s[n:] or "0"
        return whole + "." + frac
    e = n - 1
    mantissa = s[0] + "." + (s[1:] or "0")
    return f"{mantissa}E{e}"


_PY_INT = re.compile(r"-?\d+")


def python_value_text(value):
    """`str(value)` for a scalar, as the Python harness prints it."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


# ═══════════════════════════════════════════════════════════════════════
# Python v1 — the contract language's renderer and its inverse
# ═══════════════════════════════════════════════════════════════════════

def python_v1_render(value):
    """Exactly `GENERIC_PYTHON_WRAPPER`'s print, for a plain value."""
    if isinstance(value, (list, dict)):
        return json.dumps(value).replace(" ", "")
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


@dataclass(frozen=True)
class Reading:
    """The value a stored answer means, and how sure the reading is."""
    value: object
    declared: Declared
    inferred: bool = False


class Unreadable(Exception):
    """The stored answer is no rendering of any value of the declared type."""


def python_v1_decode(text, decl):
    """
    The value whose Python v1 rendering is `text`, for return type `decl`.

    Strict round trip: the reading must re-render to exactly `text`, so a
    stored `[1, 2]` (which Python can never print — it strips every space)
    is not read as the list `[1, 2]`.
    """
    if decl.kind == "any":
        return _infer(text)
    value = _decode_as(text, decl)
    if python_v1_render(value) != text and not (
            decl.kind == "tuple" and str(value) == text):
        raise Unreadable(
            f"{text[:40]!r} is not what Python prints for a {decl}")
    return Reading(value, decl)


def _decode_as(text, decl):
    kind = decl.kind
    if kind == "optional":
        if text == "None":
            return None
        return _decode_as(text, decl.args[0])
    if kind == "none":
        if text == "None":
            return None
        raise Unreadable(f"a method declared -> None prints 'None', not "
                         f"{text[:40]!r}")
    if kind == "bool":
        if text in ("true", "false"):
            return text == "true"
        raise Unreadable(f"a bool prints true/false, not {text[:40]!r}")
    if kind == "int":
        if _PY_INT.fullmatch(text):
            return int(text)
        raise Unreadable(f"an int prints as digits, not {text[:40]!r}")
    if kind == "float":
        try:
            value = float(text)
        except ValueError:
            raise Unreadable(f"{text[:40]!r} is not a float") from None
        if repr(value) != text:
            raise Unreadable(f"a float prints as {repr(value)!r}, not "
                             f"{text[:40]!r}")
        return value
    if kind == "str":
        return text
    if kind == "tuple":
        try:
            value = ast.literal_eval(text)
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            raise Unreadable(f"a tuple prints as its repr, not "
                             f"{text[:40]!r}") from None
        if not isinstance(value, tuple):
            raise Unreadable(f"a tuple prints as its repr, not {text[:40]!r}")
        return value
    if kind == "set":
        raise Unreadable("a set prints in hash order, which no stored answer "
                         "can fix")
    if kind in ("list", "dict"):
        try:
            value = json.loads(text)
        except ValueError:
            raise Unreadable(f"a {kind} prints as compact JSON, not "
                             f"{text[:40]!r}") from None
        if not _fits_output(value, decl):
            raise Unreadable(f"{text[:40]!r} is not a {decl}")
        return value
    if kind == "structural":
        raise Unreadable("v1 renders no structure")
    return _infer(text).value


def _fits_output(value, decl):
    kind = decl.kind
    if kind in ("any",):
        return True
    if kind == "optional":
        return value is None or _fits_output(value, decl.args[0])
    if kind == "float":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind in ("list", "set"):
        element = decl.args[0] if decl.args else ANY
        return isinstance(value, list) and all(_fits_output(v, element)
                                               for v in value)
    if kind == "tuple":
        return isinstance(value, list)
    if kind == "dict":
        val = (decl.args + (ANY, ANY))[1]
        return isinstance(value, dict) and all(_fits_output(v, val)
                                               for v in value.values())
    return fits_input(value, decl)


def _infer(text):
    """The most specific reading of an UNDECLARED return's stored answer."""
    if text in ("true", "false"):
        return Reading(text == "true", Declared("bool"), True)
    if text == "None":
        return Reading(None, Declared("none"), True)
    if _PY_INT.fullmatch(text):
        return Reading(int(text), Declared("int"), True)
    try:
        number = float(text)
    except ValueError:
        number = None
    if number is not None and repr(number) == text:
        return Reading(number, Declared("float"), True)
    if text[:1] in "[{":
        try:
            value = json.loads(text)
        except ValueError:
            value = None
        if value is not None and python_v1_render(value) == text:
            return Reading(value, Declared("list" if isinstance(value, list)
                                           else "dict", (ANY,)), True)
    return Reading(text, Declared("str"), True)


# ═══════════════════════════════════════════════════════════════════════
# JavaScript v1 renderer
# ═══════════════════════════════════════════════════════════════════════

#: Largest integer a double holds exactly.
JS_SAFE_INTEGER = 2 ** 53 - 1

_JS_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f",
               "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _js_json_string(text):
    out = ['"']
    for char in text:
        if char in _JS_ESCAPES:
            out.append(_JS_ESCAPES[char])
        elif ord(char) < 0x20 or 0xD800 <= ord(char) <= 0xDFFF:
            out.append("\\u%04x" % ord(char))
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def _js_index_key(key):
    """Whether JS orders this object key first, numerically (array index)."""
    return (key.isdigit() and str(int(key)) == key
            and int(key) < 2 ** 32 - 1)


class JsUnrepresentable(Exception):
    """A value a JavaScript number or object cannot hold exactly."""


def _js_json(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        if abs(value) > JS_SAFE_INTEGER:
            raise JsUnrepresentable(f"{value} exceeds 2**53")
        return js_number_text(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return "null"
        return js_number_text(value)
    if isinstance(value, str):
        return _js_json_string(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_js_json(v) for v in value) + "]"
    if isinstance(value, dict):
        keys = list(value)
        ordered = (sorted((k for k in keys if _js_index_key(k)), key=int)
                   + [k for k in keys if not _js_index_key(k)])
        return "{" + ",".join(_js_json_string(k) + ":" + _js_json(value[k])
                              for k in ordered) + "}"
    raise JsUnrepresentable(f"{type(value).__name__} has no JS value")


def js_v1_render(value):
    """`GENERIC_JS_WRAPPER`'s print of the JavaScript value `value` means."""
    if isinstance(value, (list, tuple, dict)):
        return _js_json(value).replace(" ", "")
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if isinstance(value, int) and abs(value) > JS_SAFE_INTEGER:
            raise JsUnrepresentable(f"{value} exceeds 2**53")
        return js_number_text(value)
    return str(value)


# ═══════════════════════════════════════════════════════════════════════
# v2 renderers (one line, space-separated tokens) — all three languages
# ═══════════════════════════════════════════════════════════════════════

def python_v2_render(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return " ".join(python_v2_render(v) for v in value)
    if value is None:
        return ""
    return str(value)


def js_v2_render(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return " ".join(js_v2_render(v) for v in value)
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return js_number_text(value)
    return str(value)


# ═══════════════════════════════════════════════════════════════════════
# Java — starter, types, binding and rendering
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class JavaType:
    name: str
    args: tuple = ()
    dims: int = 0

    def __str__(self):
        inner = "<" + ", ".join(map(str, self.args)) + ">" if self.args else ""
        return self.name + inner + "[]" * self.dims

    @property
    def element(self):
        return JavaType(self.name, self.args, self.dims - 1)


VOID = JavaType("void")


def java_type(text):
    """A parsed Java type, or None when `text` is not one."""
    text = re.sub(r"@\w+(?:\([^)]*\))?", "", text or "")
    text = re.sub(r"\s+", "", text)
    if text.endswith("..."):
        return None
    parsed, rest = _java_type_prefix(text)
    if parsed is None or rest:
        return None
    return parsed


def _java_type_prefix(text):
    if text.startswith("?"):
        text = text[1:]
        for bound in ("extends", "super"):
            if text.startswith(bound):
                return _java_type_prefix(text[len(bound):])
        return JavaType("Object"), text
    match = re.match(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*", text)
    if not match:
        return None, text
    name = match.group(0).split(".")[-1]
    rest = text[match.end():]
    args = ()
    if rest.startswith("<"):
        depth, end = 0, None
        for index, char in enumerate(rest):
            if char == "<":
                depth += 1
            elif char == ">":
                depth -= 1
                if depth == 0:
                    end = index
                    break
        if end is None:
            return None, text
        parsed_args = []
        for part in _split_top(rest[1:end]):
            arg, leftover = _java_type_prefix(part)
            if arg is None or leftover:
                return None, text
            parsed_args.append(arg)
        args = tuple(parsed_args)
        rest = rest[end + 1:]
    dims = 0
    while rest.startswith("[]"):
        dims += 1
        rest = rest[2:]
    return JavaType(name, args, dims), rest


@dataclass(frozen=True)
class JavaParameter:
    type: object        # JavaType or None when unparseable
    text: str
    name: str
    varargs: bool = False


@dataclass(frozen=True)
class JavaMethod:
    name: str
    modifiers: frozenset
    return_type: object  # JavaType or None
    return_text: str
    parameters: tuple
    generic: bool = False

    @property
    def public(self):
        return "public" in self.modifiers


@dataclass(frozen=True)
class JavaStarter:
    problem: str = ""
    cause: str = ""
    public_class: bool = False
    abstract: bool = False
    constructors: tuple = ()     # ((arity, private), ...)
    methods: tuple = ()
    defined_types: frozenset = frozenset()

    @property
    def public_methods(self):
        return tuple(m for m in self.methods if m.public)


_JAVA_MODIFIERS = ("public", "private", "protected", "static", "final",
                   "synchronized", "abstract", "native", "strictfp",
                   "default", "transient", "volatile")
_JAVA_HEADER = re.compile(
    r"^(?P<mods>(?:(?:%s)\s+)*)(?P<tparams><[^()]*?>\s*)?(?P<rest>.*)$"
    % "|".join(_JAVA_MODIFIERS), re.S)


def java_starter(source):
    """
    The `Solution` class of a Java starter, as the v1/v2 harness sees it.

    A hand parser over masked source, not a Java parser: it reads only the
    member declarations at the class body's top level, which is all the
    harness reflects over. Anything it cannot read refuses with
    `JAVA_UNPARSEABLE` rather than being guessed at.
    """
    masked = mask(source or "")
    defined = frozenset(re.findall(
        r"\b(?:class|interface|enum|record)\s+([A-Za-z_$][\w$]*)", masked))
    found = None
    for match in re.finditer(r"\bclass\s+Solution\b", masked):
        if _depth_at(masked, match.start()) == 0:
            found = match
            break
    if found is None:
        return JavaStarter(
            problem="the starter declares no top-level `class Solution`, and "
                    "the harness does `new Solution()`",
            cause=JAVA_NO_SOLUTION_CLASS, defined_types=defined)
    prefix = masked[max(0, masked.rfind("\n", 0, found.start())):found.start()]
    prefix_mods = set(re.findall(r"\b(public|abstract|final|static)\b", prefix))
    open_brace = masked.find("{", found.end())
    if open_brace < 0:
        return JavaStarter(problem="`class Solution` has no body",
                           cause=JAVA_UNPARSEABLE, defined_types=defined)
    close = _block_end(masked, open_brace)
    if close < 0:
        return JavaStarter(problem="`class Solution` is not closed",
                           cause=JAVA_UNPARSEABLE, defined_types=defined)
    body = masked[open_brace + 1:close - 1]

    constructors, methods = [], []
    header, index = [], 0
    while index < len(body):
        char = body[index]
        if char == "{":
            text = "".join(header).strip()
            end = _block_end(body, index)
            if end < 0:
                return JavaStarter(problem="unbalanced braces in Solution",
                                   cause=JAVA_UNPARSEABLE,
                                   defined_types=defined)
            if "=" in text.split("(")[0] or text.endswith("="):
                header.append(" ")
                index = end
                continue
            member = _java_member(text)
            if member is None:
                return JavaStarter(
                    problem=f"cannot read the member {text[:60]!r}",
                    cause=JAVA_UNPARSEABLE, defined_types=defined)
            if isinstance(member, tuple):
                constructors.append(member)
            elif member is not False:
                methods.append(member)
            header, index = [], end
            continue
        if char == ";":
            header, index = [], index + 1
            continue
        header.append(char)
        index += 1
    return JavaStarter(public_class="public" in prefix_mods,
                       abstract="abstract" in prefix_mods,
                       constructors=tuple(constructors),
                       methods=tuple(methods), defined_types=defined)


def _java_member(text):
    """A JavaMethod, a constructor (arity, private), False to skip, None."""
    text = re.sub(r"@\w+(?:\([^)]*\))?", " ", text).strip()
    if not text:
        return False
    if re.match(r"^(?:(?:%s)\s+)*(?:class|interface|enum|record)\b"
                % "|".join(_JAVA_MODIFIERS), text):
        return False                                   # nested type
    if text == "static" or not text:
        return False                                   # initializer block
    match = _JAVA_HEADER.match(text)
    mods = frozenset(match.group("mods").split())
    rest = match.group("rest").strip()
    generic = bool(match.group("tparams"))
    rest = re.sub(r"\s*throws\s+[\w$.,\s<>]+$", "", rest)
    open_paren = rest.find("(")
    if open_paren < 0 or not rest.endswith(")"):
        return None
    before = rest[:open_paren].strip()
    params_text = rest[open_paren + 1:-1]
    parameters = []
    for raw in _split_top(params_text) if params_text.strip() else []:
        raw = re.sub(r"\bfinal\s+", "", raw).strip()
        varargs = "..." in raw
        piece = re.match(r"^(?P<type>.+?)\s*(?:\.\.\.)?\s*\b(?P<name>[\w$]+)"
                         r"\s*(?P<dims>(?:\[\s*\]\s*)*)$", raw, re.S)
        if piece is None:
            return None
        type_text = piece.group("type").strip() + "[]" * piece.group(
            "dims").count("[")
        parameters.append(JavaParameter(
            None if varargs else java_type(type_text),
            type_text + ("..." if varargs else ""), piece.group("name"),
            varargs))
    if re.fullmatch(r"Solution", before):
        return (len(parameters), "private" in mods)
    head = re.match(r"^(?P<type>.+?)\s+(?P<name>[\w$]+)$", before, re.S)
    if head is None:
        return None
    return_text = head.group("type").strip()
    return_type = VOID if return_text == "void" else java_type(return_text)
    return JavaMethod(head.group("name"), mods, return_type, return_text,
                      tuple(parameters), generic)


#: Types `GENERIC_JAVA_WRAPPER` (v1) coerces from a line, by binder.
_JAVA_V1_BINDERS = {("int", 0): "int", ("Integer", 0): "int",
                    ("int", 1): "int[]", ("double", 0): "double",
                    ("Double", 0): "double", ("boolean", 0): "boolean",
                    ("Boolean", 0): "boolean", ("String", 0): "string",
                    ("Object", 0): "string", ("CharSequence", 0): "string"}

#: Types `V2_JAVA_WRAPPER` coerces (structural kinds are bound first).
_JAVA_V2_BINDERS = {("int", 0): "int", ("Integer", 0): "int",
                    ("long", 0): "long", ("Long", 0): "long",
                    ("int", 1): "int[] v2", ("double", 0): "double",
                    ("Double", 0): "double", ("boolean", 0): "boolean",
                    ("Boolean", 0): "boolean", ("String", 1): "String[] v2",
                    ("String", 0): "string", ("Object", 0): "string",
                    ("CharSequence", 0): "string"}

_JAVA_STRUCTURAL = frozenset({"TreeNode", "ListNode"})


def java_binder(jtype, version):
    """The coercion the harness applies to a parameter, or None (throws)."""
    if jtype is None or jtype.args:
        return None
    table = _JAVA_V2_BINDERS if version == "v2" else _JAVA_V1_BINDERS
    if version == "v2" and jtype.dims == 0 and jtype.name in _JAVA_STRUCTURAL:
        return "structural"
    return table.get((jtype.name, jtype.dims))


#: Simple names the harness's imports (plus java.lang) resolve.
_JAVA_LANG = frozenset({
    "Object", "String", "Integer", "Long", "Double", "Float", "Short", "Byte",
    "Boolean", "Character", "Number", "Math", "StringBuilder", "StringBuffer",
    "CharSequence", "Comparable", "Iterable", "Runnable", "Void", "System",
    "Exception", "RuntimeException", "Thread", "Class",
    "int", "long", "double", "float", "short", "byte", "boolean", "char",
    "void"})
_JAVA_UTIL = frozenset({
    "List", "ArrayList", "LinkedList", "Map", "HashMap", "TreeMap",
    "LinkedHashMap", "Set", "HashSet", "TreeSet", "LinkedHashSet", "Queue",
    "Deque", "ArrayDeque", "PriorityQueue", "Stack", "Vector", "Collection",
    "Collections", "Arrays", "Iterator", "Comparator", "Optional", "Random",
    "Scanner", "BitSet", "SortedMap", "SortedSet", "NavigableMap",
    "NavigableSet", "AbstractMap", "StringJoiner", "Objects"})
_JAVA_V2_EXTRA = frozenset({"BigInteger", "BigDecimal", "Function",
                            "BiFunction", "Supplier", "Consumer", "Predicate",
                            "Stream", "IntStream", "Collectors"})


def _unresolved(jtype, version, defined):
    known = _JAVA_LANG | _JAVA_UTIL | defined
    if version == "v2":
        # v2 also imports java.math/stream/function, and its structural
        # prelude defines the node classes a learner does not declare.
        known |= _JAVA_V2_EXTRA | _JAVA_STRUCTURAL
    names = []

    def walk(t):
        if t.name not in known:
            names.append(t.name)
        for arg in t.args:
            walk(arg)
    walk(jtype)
    return names


def java_contract(starter, version):
    """
    The harness-level verdict on a parsed Java starter: can `new Solution()`
    compile, does reflection find exactly one method, and can every declared
    parameter be bound and the return value printed under `version`?
    """
    if starter.cause:
        return _bad(starter.cause, starter.problem)
    if starter.public_class:
        return _bad(JAVA_PUBLIC_SOLUTION_CLASS,
                    "`public class Solution` cannot compile inside the "
                    "harness's Main.java, which already declares the file's "
                    "public class")
    if starter.abstract:
        return _bad(JAVA_NOT_INSTANTIABLE,
                    "`Solution` is abstract; `new Solution()` cannot compile")
    if starter.constructors and not any(
            arity == 0 and not private for arity, private in starter.constructors):
        return _bad(JAVA_NOT_INSTANTIABLE,
                    "`Solution` declares no accessible no-argument "
                    "constructor; `new Solution()` cannot compile")
    public = starter.public_methods
    if not public:
        return _bad(JAVA_NO_PUBLIC_METHOD,
                    "`Solution` declares no public method; the harness finds "
                    "none to call")
    if len(public) > 1:
        return _bad(JAVA_AMBIGUOUS_PUBLIC_METHODS,
                    f"`Solution` declares {len(public)} public methods "
                    f"({', '.join(m.name for m in public)}); reflection "
                    f"returns them in no specified order"
                    + (" and v2 refuses more than one" if version == "v2"
                       else ""))
    method = public[0]
    if method.generic:
        return _bad(JAVA_PARAMETER_UNBINDABLE,
                    f"{method.name} is a generic method; the harness binds "
                    f"concrete types only")
    for parameter in method.parameters:
        if parameter.varargs:
            return _bad(JAVA_PARAMETER_UNBINDABLE,
                        f"{method.name} takes varargs ({parameter.text}); the "
                        f"harness passes its argument array as one Object[]")
        if parameter.type is None:
            return _bad(JAVA_UNPARSEABLE,
                        f"cannot read the parameter type {parameter.text!r}")
        missing = _unresolved(parameter.type, version, starter.defined_types)
        if missing:
            return _bad(JAVA_TYPE_UNRESOLVED,
                        f"{parameter.text} names {', '.join(missing)}, which "
                        f"the harness's imports do not resolve")
        if java_binder(parameter.type, version) is None:
            return _bad(JAVA_PARAMETER_UNBINDABLE,
                        f"parameter {parameter.name} is {parameter.text}; the "
                        f"{version} Java harness coerces only "
                        + ("int, int[], double, boolean and String"
                           if version != "v2" else
                           "int, long, int[], double, boolean, String, "
                           "String[] and the built structures")
                        + ", and passes anything else as a String, so "
                          "Method.invoke throws on every case")
    if method.return_type is None:
        return _bad(JAVA_UNPARSEABLE,
                    f"cannot read the return type {method.return_text!r}")
    missing = _unresolved(method.return_type, version, starter.defined_types)
    if missing:
        return _bad(JAVA_TYPE_UNRESOLVED,
                    f"the return type {method.return_text} names "
                    f"{', '.join(missing)}, which the harness's imports do "
                    f"not resolve")
    problem = _java_unrenderable(method.return_type, version)
    if problem:
        return _bad(JAVA_RETURN_UNRENDERABLE,
                    f"{method.name} returns {method.return_text}: {problem}")
    return _ok(f"{method.name}({', '.join(p.text for p in method.parameters)})"
               f" -> {method.return_text}")


_JAVA_PRIMITIVES = frozenset({"int", "long", "double", "float", "short",
                              "byte", "boolean", "char"})


def _java_unrenderable(jtype, version):
    """Why every value of `jtype` prints as an identity hash, or ""."""
    if version == "v2":
        if jtype.dims and jtype.name in ("char", "float", "short", "byte"):
            return (f"{jtype} has no v2 rendering branch, so it prints as an "
                    f"identity hash like [C@1b6d3586")
        return ""
    if jtype.dims == 1 and jtype.name in _JAVA_PRIMITIVES - {"int", "double"}:
        return (f"v1 prints only int[] and double[] element by element; a "
                f"{jtype} prints as an identity hash like [J@1b6d3586")
    if jtype.dims >= 2 or (jtype.dims == 1 and jtype.name not in _JAVA_PRIMITIVES
                           and _holds_array(jtype)):
        return ("v1 prints each element of an Object[] with String.valueOf, "
                "and an array element prints as an identity hash like "
                "[I@1b6d3586")
    for arg in jtype.args:
        if arg.dims:
            return (f"{arg} elements print as identity hashes inside "
                    f"{jtype.name}.toString()")
    return ""


def _holds_array(jtype):
    return any(arg.dims for arg in jtype.args)


# ── Java line binding ───────────────────────────────────────────────────

def _java_trim(text):
    """`String.trim()`: every char <= U+0020 off both ends."""
    return text.strip("".join(chr(code) for code in range(0x21)))


def java_v1_lines(prepared):
    """
    The `inputs` array of `GENERIC_JAVA_WRAPPER`: Scanner's lines re-joined
    with "\\n", trimmed, split on "\\n" with trailing empties dropped.
    """
    lines = re.split(r"\r\n|[\n\r\u2028\u2029\u0085]", prepared)
    if lines and lines[-1] == "" and len(lines) > 1:
        lines.pop()
    if prepared == "":
        lines = []
    joined = "".join(line + "\n" for line in lines)
    return _java_split(_java_trim(joined))


def java_v2_lines(prepared):
    """The `inputs` array of `V2_JAVA_WRAPPER` (only the final \\n removed)."""
    lines = re.split(r"\r\n|[\n\r\u2028\u2029\u0085]", prepared)
    if lines and lines[-1] == "" and len(lines) > 1:
        lines.pop()
    if prepared == "":
        lines = []
    joined = "".join(line + "\n" for line in lines)
    if joined.endswith("\n"):
        joined = joined[:-1]
    return _java_split(joined)


def _java_split(text):
    """`String.split("\\n")`: trailing empty strings removed."""
    parts = text.split("\n")
    while len(parts) > 1 and parts[-1] == "":
        parts.pop()
    return parts


#: `Integer.parseInt` reads each char with `Character.digit(c, 10)`, which
#: accepts every Unicode decimal digit — exactly Python's `\d` and `int()`.
_JAVA_INT = re.compile(r"[+-]?\d+")
_JAVA_DOUBLE = re.compile(
    r"[+-]?(?:NaN|Infinity|(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
    r"[fFdD]?")
_INT32 = (-2 ** 31, 2 ** 31 - 1)
_INT64 = (-2 ** 63, 2 ** 63 - 1)


class JavaThrows(Exception):
    """The harness would throw before or while invoking the method."""


def _java_parse_int(text, bounds=_INT32):
    if not _JAVA_INT.fullmatch(text):
        raise JavaThrows(f"Integer.parseInt({text[:30]!r}) throws "
                         f"NumberFormatException")
    value = int(text)
    if not bounds[0] <= value <= bounds[1]:
        raise JavaThrows(f"{text[:30]} is out of range")
    return value


def _java_parse_double(text):
    if not _JAVA_DOUBLE.fullmatch(text):
        raise JavaThrows(f"Double.parseDouble({text[:30]!r}) throws")
    core = text.rstrip("fFdD")
    return float(core.replace("Infinity", "inf"))


def java_coerce(binder, raw):
    """What one harness binder makes of one line, or JavaThrows."""
    val = _java_trim(raw)
    if binder == "int":
        return _java_parse_int(val)
    if binder == "long":
        return _java_parse_int(val, _INT64)
    if binder == "double":
        return _java_parse_double(val)
    if binder == "boolean":
        return val.lower() == "true"
    if binder == "string":
        return val
    if binder == "int[]":
        clean = _java_trim(val.replace("[", "").replace("]", ""))
        if not clean:
            return []
        parts = _java_split_regex(clean, r"[, ]+")
        return [_java_parse_int(_java_trim(part)) for part in parts]
    if binder == "int[] v2":
        if not val:
            return []
        return [_java_parse_int(part) for part in re.split(r"\s+", val)]
    if binder == "String[] v2":
        return [] if not val else re.split(r"\s+", val)
    raise JavaThrows(f"no binder {binder!r}")


def _java_split_regex(text, pattern):
    parts = re.split(pattern, text)
    while len(parts) > 1 and parts[-1] == "":
        parts.pop()
    return parts


def java_bind(prepared, method, version):
    """
    The argument values the Java harness passes for `prepared` stdin.

    Raises `JavaThrows` when the harness would throw before the method runs:
    a parse failure, or a missing line reaching a primitive (null cannot be
    unboxed). A missing line for a reference type binds null, silently.
    """
    lines = (java_v2_lines if version == "v2" else java_v1_lines)(prepared)
    values = []
    for index, parameter in enumerate(method.parameters):
        binder = java_binder(parameter.type, version)
        if index >= len(lines):
            if version == "v2":
                values.append(java_coerce(binder, ""))
                continue
            if parameter.type.name in _JAVA_PRIMITIVES and not parameter.type.dims:
                raise JavaThrows(
                    f"no line for parameter {index + 1}; null cannot be "
                    f"passed to a {parameter.text}")
            values.append(None)
            continue
        values.append(java_coerce(binder, lines[index]))
    return values


# ── Java rendering ──────────────────────────────────────────────────────

class JavaUnprintable(Exception):
    """No value of the declared Java type prints as the intended answer."""


_JAVA_INTEGRAL = {"int": _INT32, "Integer": _INT32, "long": _INT64,
                  "Long": _INT64, "short": (-2 ** 15, 2 ** 15 - 1),
                  "Short": (-2 ** 15, 2 ** 15 - 1), "byte": (-128, 127),
                  "Byte": (-128, 127)}
_JAVA_LISTS = frozenset({"List", "ArrayList", "LinkedList", "Collection",
                         "Iterable", "Deque", "ArrayDeque", "Queue", "Stack",
                         "Vector", "AbstractList"})
_JAVA_SETS = frozenset({"Set", "HashSet", "LinkedHashSet", "TreeSet",
                        "SortedSet", "NavigableSet"})
_JAVA_MAPS = frozenset({"Map", "HashMap", "TreeMap", "LinkedHashMap",
                        "SortedMap", "NavigableMap"})


def _java_scalar_text(value, jtype):
    """String.valueOf for a value held as `jtype` (a non-array type)."""
    name = jtype.name
    if value is None:
        if name in _JAVA_PRIMITIVES:
            raise JavaUnprintable(f"a {name} cannot be null")
        return "null"
    if name in _JAVA_INTEGRAL:
        if isinstance(value, bool) or not isinstance(value, int):
            raise JavaUnprintable(f"{value!r} is not a {name}")
        low, high = _JAVA_INTEGRAL[name]
        if not low <= value <= high:
            raise JavaUnprintable(f"{value} overflows {name}")
        return str(value)
    if name in ("boolean", "Boolean"):
        if not isinstance(value, bool):
            raise JavaUnprintable(f"{value!r} is not a boolean")
        return "true" if value else "false"
    if name in ("double", "Double", "float", "Float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise JavaUnprintable(f"{value!r} is not a {name}")
        if name in ("float", "Float"):
            raise JavaUnprintable(
                "Float.toString uses single-precision shortest digits, "
                "which no stored double answer is checked against")
        return java_double_text(value)
    if name in ("char", "Character"):
        if not (isinstance(value, str) and len(value) == 1):
            raise JavaUnprintable(f"{value!r} is not one char")
        return value
    if name in ("String", "CharSequence"):
        if not isinstance(value, str):
            raise JavaUnprintable(f"{value!r} is not a String")
        return value
    if name == "Object":
        return _java_natural_text(value)
    if name in _JAVA_LISTS:
        if not isinstance(value, (list, tuple)):
            raise JavaUnprintable(f"{value!r} is not a {name}")
        element = jtype.args[0] if jtype.args else JavaType("Object")
        return "[" + ", ".join(_java_element_text(v, element)
                               for v in value) + "]"
    if name in _JAVA_SETS:
        if not isinstance(value, (list, tuple)) or len(value) > 1:
            raise JavaUnprintable(
                f"a {name} prints in iteration order, which only a set of "
                f"at most one element fixes")
        element = jtype.args[0] if jtype.args else JavaType("Object")
        return "[" + ", ".join(_java_element_text(v, element)
                               for v in value) + "]"
    if name in _JAVA_MAPS:
        if not isinstance(value, dict) or len(value) > 1:
            raise JavaUnprintable(
                f"a {name} prints in iteration order, which only a map of "
                f"at most one entry fixes")
        key, val = (jtype.args + (JavaType("Object"),) * 2)[:2]
        return "{" + ", ".join(
            _java_element_text(k, key) + "=" + _java_element_text(v, val)
            for k, v in value.items()) + "}"
    raise JavaUnprintable(f"no rendering is modelled for {jtype}")


def _java_element_text(value, jtype):
    if jtype.dims:
        raise JavaUnprintable(f"a {jtype} element prints as an identity hash")
    return _java_scalar_text(value, jtype)


def _java_natural_text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return java_double_text(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_java_natural_text(v) for v in value) + "]"
    if value is None:
        return "null"
    return str(value)


def java_v1_render(value, jtype):
    """What `GENERIC_JAVA_WRAPPER` prints for `value` held as `jtype`."""
    if jtype == VOID:
        if value is not None:
            raise JavaUnprintable("a void method prints nothing")
        return ""
    if value is None and not (jtype.dims == 0 and jtype.name in _JAVA_PRIMITIVES):
        return ""                         # result == null prints nothing
    if jtype.dims == 1 and jtype.name in ("int", "double"):
        if not isinstance(value, (list, tuple)):
            raise JavaUnprintable(f"{value!r} is not a {jtype}")
        return " ".join(_java_scalar_text(v, JavaType(jtype.name))
                        for v in value)
    if jtype.dims == 1 and jtype.name not in _JAVA_PRIMITIVES:
        if not isinstance(value, (list, tuple)):
            raise JavaUnprintable(f"{value!r} is not a {jtype}")
        return " ".join(_java_element_text(v, jtype.element) for v in value)
    if jtype.dims:
        if isinstance(value, (list, tuple)) and not value and jtype.dims >= 2:
            return ""
        raise JavaUnprintable(f"a {jtype} prints as identity hashes")
    return _java_trim(_java_scalar_text(value, jtype))


def java_v2_render(value, jtype):
    """What `V2_JAVA_WRAPPER.render` prints (space-joined, recursively)."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        element = jtype.element if jtype.dims else (
            jtype.args[0] if jtype.args else JavaType("Object"))
        return " ".join(java_v2_render(v, element) for v in value)
    if jtype.name in _JAVA_LISTS | _JAVA_SETS and not jtype.dims:
        raise JavaUnprintable(f"{value!r} is not a {jtype}")
    return _java_scalar_text(value, JavaType(jtype.name, jtype.args))


def java_type_agrees(jtype, decl):
    """Whether a Java type can hold every value of the declared Python type."""
    kind = decl.kind
    if kind == "any":
        return True
    if kind == "optional":
        # A primitive cannot hold the None an Optional may return.
        return bool((jtype.name not in _JAVA_PRIMITIVES or jtype.dims)
                    and java_type_agrees(jtype, decl.args[0]))
    if kind == "none":
        return jtype == VOID
    if kind == "structural":
        return jtype.name in _JAVA_STRUCTURAL | {"Node"} and not jtype.dims
    if jtype.dims:
        if kind not in ("list", "tuple", "set"):
            return False
        element = decl.args[0] if decl.args and kind != "tuple" else ANY
        return java_type_agrees(jtype.element, element)
    name = jtype.name
    if kind == "int":
        return name in _JAVA_INTEGRAL
    if kind == "float":
        return name in ("double", "Double", "float", "Float")
    if kind == "bool":
        return name in ("boolean", "Boolean")
    if kind == "str":
        return name in ("String", "CharSequence", "char", "Character")
    if kind in ("list", "tuple"):
        if name not in _JAVA_LISTS:
            return name == "Object"
        element = decl.args[0] if decl.args and kind == "list" else ANY
        return java_type_agrees(jtype.args[0], element) if jtype.args else True
    if kind == "set":
        return name in _JAVA_SETS | _JAVA_LISTS
    if kind == "dict":
        return name in _JAVA_MAPS
    return name == "Object"


# ═══════════════════════════════════════════════════════════════════════
# JavaScript — starter and binding
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class JsMethod:
    name: str
    arity: int
    rest: bool = False


@dataclass(frozen=True)
class JsStarter:
    problem: str = ""
    cause: str = ""
    form: str = ""
    #: Own enumerable methods of Solution.prototype, in harness order.
    methods: tuple = ()
    #: Methods the starter defines where the harness does not look.
    elsewhere: tuple = ()


_JS_NOT_METHODS = frozenset({"constructor", "if", "for", "while", "switch",
                             "catch", "function", "return", "with"})


def _js_arity(params):
    parts = [p for p in _split_top(params, opens="([{", closes=")]}") if p]
    rest = any(p.startswith("...") for p in parts)
    plain = [p for p in parts if not p.startswith("...") and "=" not in p]
    return JsMethod("", len(plain) if not rest else len(parts) - 1, rest)


def javascript_starter(source):
    """
    `Solution` and the methods `GENERIC_JS_WRAPPER` finds on it:
    `Object.getOwnPropertyNames(Solution.prototype)` minus `constructor`, in
    property order — class methods in definition order, prototype
    assignments in assignment order. Static methods, `#private` methods and
    methods assigned to `this` in the constructor are not on the prototype.
    """
    masked = mask(source or "", template_literals=True)
    klass = None
    for match in re.finditer(r"\bclass\s+Solution\b", masked):
        if _depth_at(masked, match.start()) == 0:
            klass = match
            break
    if klass is not None:
        open_brace = masked.find("{", klass.end())
        close = _block_end(masked, open_brace) if open_brace >= 0 else -1
        if close < 0:
            return JsStarter("`class Solution` is not closed", JS_UNPARSEABLE,
                             "class")
        body = masked[open_brace + 1:close - 1]
        methods, elsewhere = [], []
        header, index = [], 0
        while index < len(body):
            char = body[index]
            if char == "{":
                text = "".join(header).strip()
                end = _block_end(body, index)
                if end < 0:
                    return JsStarter("unbalanced braces in Solution",
                                     JS_UNPARSEABLE, "class")
                match = re.search(r"(?:^|[;\s])((?:static\s+|async\s+|get\s+|"
                                  r"set\s+|\*\s*)*)(#?[\w$]+)\s*\((.*)\)\s*$",
                                  text, re.S)
                if match and "=" not in text.split("(")[0]:
                    prefix, name, params = match.groups()
                    arity = _js_arity(params)
                    entry = JsMethod(name, arity.arity, arity.rest)
                    if "static" in prefix.split() or name.startswith("#"):
                        elsewhere.append(entry)
                    elif name not in _JS_NOT_METHODS and not re.search(
                            r"\b(?:get|set)\s*$", prefix):
                        methods.append(entry)
                header, index = [], end
                continue
            if char == ";" or char == "\n":
                text = "".join(header).strip()
                field_fn = re.match(r"^(#?[\w$]+)\s*=\s*(?:async\s*)?"
                                    r"(?:function\b|\(|[\w$]+\s*=>)", text)
                if field_fn and char == ";":
                    elsewhere.append(JsMethod(field_fn.group(1), 0))
                if char == ";":
                    header = []
                else:
                    header.append(" ")
                index += 1
                continue
            header.append(char)
            index += 1
        if not methods:
            return JsStarter(
                "`Solution.prototype` holds no method: the harness finds "
                "nothing to call"
                + (f" ({', '.join(m.name for m in elsewhere)} are static, "
                   f"private or instance fields)" if elsewhere else ""),
                JS_NO_PROTOTYPE_METHOD, "class", (), tuple(elsewhere))
        return JsStarter(form="class", methods=tuple(methods),
                         elsewhere=tuple(elsewhere))

    constructor = re.search(
        r"(?:\bfunction\s+Solution\s*\(|\b(?:var|let|const)\s+Solution\s*=\s*"
        r"(?:function\b[^(]*)?\()", masked)
    if constructor is None or _depth_at(masked, constructor.start()) != 0:
        return JsStarter(
            "the starter defines no `Solution` constructor; the harness does "
            "`new Solution()`", JS_NO_SOLUTION_CONSTRUCTOR, "none")
    methods, elsewhere = [], []
    literal = re.search(r"\bSolution\.prototype\s*=\s*\{", masked)
    if literal is not None:
        close = _block_end(masked, literal.end() - 1)
        body = masked[literal.end():close - 1] if close > 0 else ""
        for part in _split_top(body, opens="([{", closes=")]}"):
            match = re.match(r"^([\w$]+)\s*(?::\s*(?:async\s*)?function\s*"
                             r"[\w$]*\s*)?\((.*?)\)", part, re.S)
            if match:
                arity = _js_arity(match.group(2))
                methods.append(JsMethod(match.group(1), arity.arity,
                                        arity.rest))
    for match in re.finditer(
            r"\bSolution\.prototype\.([\w$]+)\s*=\s*(?:async\s*)?"
            r"(?:function\b[^(]*\(([^)]*)\)|\(([^)]*)\)\s*=>|([\w$]+)\s*=>)",
            masked):
        if _depth_at(masked, match.start()) != 0:
            continue
        params = match.group(2) if match.group(2) is not None else (
            match.group(3) if match.group(3) is not None else match.group(4))
        arity = _js_arity(params or "")
        methods = [m for m in methods if m.name != match.group(1)]
        methods.append(JsMethod(match.group(1), arity.arity, arity.rest))
    for match in re.finditer(r"\b(?:this|Solution)\.([\w$]+)\s*=\s*"
                             r"(?:async\s*)?(?:function\b|\()", masked):
        if not masked[max(0, match.start() - 10):match.start()].endswith(
                "prototype."):
            elsewhere.append(JsMethod(match.group(1), 0))
    if not methods:
        return JsStarter(
            "`Solution.prototype` holds no method: the harness finds "
            "nothing to call"
            + (f" ({', '.join(m.name for m in elsewhere)} are assigned to "
               f"`this` or to the constructor itself)" if elsewhere else ""),
            JS_NO_PROTOTYPE_METHOD, "function", (), tuple(elsewhere))
    return JsStarter(form="function", methods=tuple(methods),
                     elsewhere=tuple(elsewhere))


def javascript_contract(starter):
    """The harness-level verdict on a parsed JavaScript starter."""
    if starter.cause:
        return _bad(starter.cause, starter.problem)
    method = starter.methods[0]
    return _ok(f"{method.name}/{method.arity}"
               + (f" (first of {len(starter.methods)})"
                  if len(starter.methods) > 1 else ""))


# ── JavaScript v1 binding ───────────────────────────────────────────────

#: ECMAScript WhiteSpace and LineTerminator — what String.prototype.trim
#: strips. Python's str.strip() differs: it also strips U+001C..U+001F and
#: U+0085, and it keeps U+FEFF.
_JS_WHITESPACE = ("\t\n\x0b\x0c\r \xa0\u1680\u2000\u2001\u2002\u2003\u2004"
                  "\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f"
                  "\u205f\u3000\ufeff")


def js_trim(text):
    return text.strip(_JS_WHITESPACE)


def _json_parse(text):
    """JSON.parse: Python's decoder minus NaN/Infinity, JSON whitespace only."""
    def reject(name):
        raise ValueError(f"{name} is not JSON")
    if text != text.strip(" \t\n\r"):
        text = text.strip(" \t\n\r")
    return json.loads(text, parse_constant=reject)


def js_v1_binding(prepared):
    """(mode, arguments) exactly as `GENERIC_JS_WRAPPER` derives them."""
    stdin = js_trim(prepared)
    try:
        parsed = _json_parse(stdin)
    except ValueError:
        lines = [js_trim(line) for line in stdin.split("\n")]
        lines = [line for line in lines if line]
        try:
            return "positional", [_json_parse(line) for line in lines]
        except ValueError:
            return "raw", [stdin]
    if isinstance(parsed, list):
        return "positional", parsed
    return "positional", [parsed]


def _beyond_js_integers(value):
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return abs(value) > JS_SAFE_INTEGER
    if isinstance(value, list):
        return any(_beyond_js_integers(v) for v in value)
    if isinstance(value, dict):
        return any(_beyond_js_integers(v) for v in value.values())
    return False


# ═══════════════════════════════════════════════════════════════════════
# Value comparison across languages
# ═══════════════════════════════════════════════════════════════════════

def same_value(left, right):
    """
    Equal as values a method can observe: type-strict for bool, numeric for
    int/float (an int bound where Python bound the same float is the same
    number), elementwise for sequences.
    """
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        if isinstance(left, float) and isinstance(right, float) and \
                math.isnan(left) and math.isnan(right):
            return True
        return left == right
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(
            same_value(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            same_value(left[k], right[k]) for k in left)
    return type(left) is type(right) and left == right


# ═══════════════════════════════════════════════════════════════════════
# Self-contained suites (C, C++)
# ═══════════════════════════════════════════════════════════════════════

def _line_class(line, decl=None):
    """
    The notation of one stdin line, as a program parsing it must know it.

    With the parameter's declared type, a line is classed by what that type's
    value looks like: a `str` line is QUOTED or plain TEXT whatever its first
    character (`{[]}` is a bracket string, not an object), a list line is an
    ARRAY or a BARE spelling such as `3,8,2`. Without one, by its first
    character.
    """
    text = line.strip()
    if not text:
        return "EMPTY"
    kind = decl.kind if decl is not None else "any"
    if kind == "optional":
        kind = decl.args[0].kind
    if kind == "str":
        return "QUOTED" if text[0] in "\"'" else "SCALAR"
    if kind in ("list", "tuple", "set"):
        return "ARRAY" if text[0] in "[(" else "BARE"
    if kind == "dict":
        return "OBJECT" if text[0] == "{" else "BARE"
    if kind in ("int", "float", "bool"):
        return "SCALAR"
    if text[0] == "[":
        return "ARRAY"
    if text[0] == "{":
        return "OBJECT"
    if text[0] in "\"'":
        return "QUOTED"
    return "SCALAR"


def stdin_shape(prepared, decls=()):
    """
    One class per line of the raw stdin a program reads. The declared types
    are used only when the case has one line per declared parameter — a
    case laid out differently is a different shape whatever its lines hold.
    """
    body = prepared[:-1] if prepared.endswith("\n") else prepared
    lines = body.split("\n")
    typed = len(decls) == len(lines)
    return tuple(_line_class(line, decls[index] if typed else None)
                 for index, line in enumerate(lines))


def _shapes_agree(left, right):
    if len(left) != len(right):
        return False
    return all(a == b or {a, b} == {"EMPTY", "SCALAR"}
               for a, b in zip(left, right))


def suite_stdin_consistency(prepared_inputs, decls=()):
    """VALID when every case's stdin has one shape a single parser reads."""
    shapes = [stdin_shape(text, decls) for text in prepared_inputs]
    if not shapes:
        return _ok("no cases")
    first = shapes[0]
    for index, shape in enumerate(shapes[1:], start=2):
        if not _shapes_agree(first, shape):
            return _bad(INCONSISTENT_STDIN_SHAPE,
                        f"case 1 has {len(first)} line(s) shaped "
                        f"{'/'.join(first)}, case {index} has {len(shape)} "
                        f"shaped {'/'.join(shape)}; one program reads one "
                        f"format")
    return _ok(f"{len(first)} line(s): {'/'.join(first)}")


def _answer_class(text):
    if not text:
        return "EMPTY"
    if text in ("true", "false"):
        return "BOOL"
    if text in ("True", "False"):
        return "PYBOOL"
    if text in ("None", "null"):
        return "NULL"
    if text[0] in "[(":
        inside = mask(text)
        if re.search(r",\s", inside):
            return "ARRAY_SPACED"
        if "," in inside:
            return "ARRAY_COMPACT"
        return "ARRAY"
    try:
        float(text)
        return "NUMBER"
    except ValueError:
        return "TEXT"


def suite_answer_consistency(answers, decl):
    """
    VALID when every stored answer is in ONE printable form for the declared
    return: true/false never mixed with True/False, list separators never
    mixed between ", " and ",". A text return is consistent by definition.
    """
    if decl.kind in ("str", "any"):
        return _ok("text answers")
    classes = [_answer_class(text) for text in answers]
    families = {c for c in classes if c not in ("EMPTY", "NULL", "ARRAY")}
    if decl.kind not in ("list", "tuple", "set", "dict"):
        families.discard("ARRAY_COMPACT")
        families.discard("ARRAY_SPACED")
    if len(families) > 1:
        return _bad(INCONSISTENT_ANSWER_FORM,
                    f"stored answers mix {', '.join(sorted(families))}; one "
                    f"program prints one form")
    return _ok(f"answers in form {next(iter(families), 'EMPTY')}")


# ═══════════════════════════════════════════════════════════════════════
# The per-language case verdicts
# ═══════════════════════════════════════════════════════════════════════

@dataclass
class Contract:
    """
    Everything about a question's declared contract a case check needs,
    derived once from its starters.

    `python_method` is the graded method's AST node (contract of record);
    `java` and `javascript` are the parsed starters (None when absent).
    """
    version: str
    python_method: object = None
    parameter_decls: tuple = ()
    return_decl: Declared = ANY
    java: object = None
    java_method: object = None
    javascript: object = None
    notes: list = field(default_factory=list)


def contract_of(python_method, java_source, javascript_source, version):
    params = ()
    returns = ANY
    if python_method is not None:
        params = tuple(declared(ast.unparse(a.annotation) if a.annotation
                                else "")
                       for a in python_method.args.args
                       if a.arg not in ("self", "cls"))
        returns = declared(ast.unparse(python_method.returns)
                           if python_method.returns is not None else "")
    java = java_starter(java_source) if java_source else None
    java_method = None
    if java is not None and not java.cause and len(java.public_methods) == 1:
        java_method = java.public_methods[0]
    javascript = javascript_starter(javascript_source) if javascript_source \
        else None
    return Contract(version, python_method, params, returns, java,
                    java_method, javascript)


def java_signature_agreement(contract):
    """Whether the Java starter grades the question's declared signature."""
    method = contract.java_method
    if method is None or contract.python_method is None:
        return _ok()
    if len(method.parameters) != len(contract.parameter_decls):
        return _bad(SIGNATURE_DISAGREES,
                    f"the Java method {method.name} takes "
                    f"{len(method.parameters)} parameter(s), the declared "
                    f"signature {contract.python_method.name} takes "
                    f"{len(contract.parameter_decls)}")
    for index, (parameter, decl) in enumerate(
            zip(method.parameters, contract.parameter_decls), start=1):
        if parameter.type is not None and not java_type_agrees(
                parameter.type, decl):
            return _bad(SIGNATURE_DISAGREES,
                        f"Java parameter {index} is {parameter.text}, the "
                        f"declared parameter is {decl}")
    if method.return_type is not None and not java_type_agrees(
            method.return_type, contract.return_decl):
        return _bad(SIGNATURE_DISAGREES,
                    f"Java returns {method.return_text}, the declared return "
                    f"is {contract.return_decl}")
    return _ok()


def javascript_signature_agreement(contract):
    starter = contract.javascript
    if starter is None or starter.cause or contract.python_method is None:
        return _ok()
    method = starter.methods[0]
    expected = contract.python_method.name
    if len(starter.methods) > 1 and method.name != expected:
        return _bad(SIGNATURE_DISAGREES,
                    f"the harness calls the FIRST prototype method, "
                    f"{method.name}, but the graded method is {expected}")
    if not method.rest and method.arity != len(contract.parameter_decls):
        return _bad(SIGNATURE_DISAGREES,
                    f"the JavaScript method {method.name} takes "
                    f"{method.arity} parameter(s), the declared signature "
                    f"{expected} takes {len(contract.parameter_decls)}")
    return _ok()


def intended_answer(contract, expected):
    """
    The value the stored answer means, read through the contract language.
    Raises `Unreadable` when the contract language cannot read it.
    """
    text = expected.strip()
    if contract.version == "v2":
        return _v2_reading(text, contract.return_decl)
    return python_v1_decode(text, contract.return_decl)


def _v2_reading(text, decl):
    """v2 prints space-joined tokens; read them by the declared element."""
    kind = decl.kind
    element = decl.args[0] if decl.args else ANY
    if kind in ("list", "tuple", "set"):
        tokens = text.split()
        if element.kind in ("list", "tuple", "set"):
            element = element.args[0] if element.args else ANY
        return Reading([_v2_token_value(t, element) for t in tokens], decl)
    if kind in ("int", "float", "bool"):
        return Reading(_v2_token_value(text, decl), decl)
    if kind in ("str", "any"):
        return Reading(text, decl, kind == "any")
    if kind == "optional":
        if text == "":
            return Reading(None, decl)
        return _v2_reading(text, decl.args[0])
    raise Unreadable(f"v2 output for {decl} is not modelled")


def _v2_token_value(token, decl):
    if decl.kind == "bool":
        if token in ("true", "false"):
            return token == "true"
        raise Unreadable(f"v2 prints a bool as true/false, not {token!r}")
    if decl.kind == "int":
        if _PY_INT.fullmatch(token):
            return int(token)
        raise Unreadable(f"{token!r} is not an int")
    if decl.kind == "float":
        try:
            value = float(token)
        except ValueError:
            raise Unreadable(f"{token!r} is not a float") from None
        if repr(value) != token:
            raise Unreadable(f"Python v2 prints {repr(value)!r}, not "
                             f"{token!r}")
        return value
    return token


def render(language, value, contract, reading):
    """What `language`'s harness prints for `value` under the contract."""
    v2 = contract.version == "v2"
    if language == "python":
        if v2:
            return python_v2_render(value)
        if reading.declared.kind == "tuple":
            return str(value)
        return python_v1_render(value)
    if language == "javascript":
        return js_v2_render(value) if v2 else js_v1_render(value)
    if language == "java":
        jtype = contract.java_method.return_type
        return java_v2_render(value, jtype) if v2 else java_v1_render(
            value, jtype)
    raise ValueError(language)


def output_verdict(language, contract, expected):
    """
    Whether `language`'s harness prints `expected` for the value it means.

    The value comes from the contract language. When the contract language
    cannot read the answer, Python is refused on form, and every other
    reflection language is refused because no intended value exists to print.
    """
    if not isinstance(expected, str):
        return _bad(NON_TEXT_CASE, "expected_output must be text")
    try:
        reading = intended_answer(contract, expected)
    except Unreadable as exc:
        if language == "python":
            return _bad(OUTPUT_NOT_IN_FORM, str(exc))
        return _bad(INTENT_UNESTABLISHED,
                    f"the contract language cannot read the stored answer "
                    f"({exc}), so no value exists for {language} to print")
    notes = [RETURN_TYPE_INFERRED] if reading.inferred else []
    try:
        printed = render(language, reading.value, contract, reading)
    except (JsUnrepresentable, JavaUnprintable) as exc:
        return _bad(OUTPUT_UNPRINTABLE,
                    f"{language} cannot print the stored answer: {exc}")
    if language == "java" and _has_float(reading.value):
        notes.append(FLOAT_FORMAT_ASSUMED)
    if printed.strip() != expected.strip():
        return _bad(OUTPUT_UNPRINTABLE,
                    f"for the value the stored answer means, {language} "
                    f"prints {printed[:40]!r}, not {expected.strip()[:40]!r}")
    return _ok("prints the stored answer", notes)


def _has_float(value):
    if isinstance(value, float):
        return True
    if isinstance(value, (list, tuple)):
        return any(_has_float(v) for v in value)
    if isinstance(value, dict):
        return any(_has_float(v) for v in value.values())
    return False


def javascript_input_verdict(contract, prepared, python_values):
    """
    Whether the JS v1 harness passes the values Python binds.

    `python_values` is Python's admitted binding (the case's intended
    arguments), or None when Python refused the case.
    """
    mode, arguments = js_v1_binding(prepared)
    arity = (contract.javascript.methods[0].arity
             if contract.javascript is not None and not contract.javascript.cause
             else len(contract.parameter_decls))
    if any(_beyond_js_integers(v) for v in arguments):
        return _bad(INPUT_MISBINDS,
                    "an integer beyond 2**53 loses precision in JSON.parse")
    if python_values is None:
        return _bad(INTENT_UNESTABLISHED,
                    "the contract language refuses this case, so there is no "
                    "intended value for JavaScript to receive")
    passed = arguments[:arity]
    if len(arguments) != len(python_values) or not all(
            same_value(a, b) for a, b in zip(passed, python_values)):
        shown = "the raw text" if mode == "raw" else f"{len(arguments)} value(s)"
        return _bad(INPUT_MISBINDS,
                    f"JavaScript passes {shown} {_short(arguments)} where "
                    f"Python binds {_short(python_values)}")
    return _ok(f"{mode}: {len(arguments)} argument(s)")


def java_input_verdict(contract, prepared, python_values):
    """Whether the Java harness passes the values Python binds."""
    method = contract.java_method
    try:
        values = java_bind(prepared, method, contract.version)
    except JavaThrows as exc:
        return _bad(INPUT_THROWS, f"the Java harness throws: {exc}")
    if python_values is None:
        return _bad(INTENT_UNESTABLISHED,
                    "the contract language refuses this case, so there is no "
                    "intended value for Java to receive")
    if len(values) != len(python_values) or not all(
            same_value(a, b) for a, b in zip(values, python_values)):
        return _bad(INPUT_MISBINDS,
                    f"Java passes {_short(values)} where Python binds "
                    f"{_short(python_values)}")
    return _ok(f"{len(values)} line-bound argument(s)")


def _short(values):
    return repr(values)[:60]
