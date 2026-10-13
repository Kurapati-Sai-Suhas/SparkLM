"""
Canonicalisation census (D-core Phase 4). READ-ONLY.

For every question it answers one question: can the STORED content be
expressed in the canonical model (`groups.canonical`) WITHOUT a semantic
decision? Nothing here writes, executes code, calls Judge0 or repairs
anything. A decision that stored evidence does not make is reported as an
ambiguity and left to a person; it is never taken.

── Classes (the first that applies) ────────────────────────────────────────

    QUARANTINE             not a readable problem, or withheld by a recorded
                           decision: placeholder statement, no hidden tests,
                           every case malformed, a content-quarantine entry,
                           a broken trust invariant
    CANONICAL_ALREADY      the latest recorded version carries a
                           PROBLEM_SPEC artifact that parses and validates
    UNSUPPORTED            something the canonical model cannot represent: a
                           type outside the closed set (dict, Node, a custom
                           class, a 3-deep list ...), a variadic signature, a
                           stored value no canonical type holds (text outside
                           printable ASCII, a non-finite float ...)
    HUMAN_REVIEW_REQUIRED  representable, but only after a decision: integer
                           width, an undeclared type, the in-place target, an
                           operations or io-stream encoding, a comparator the
                           statement contradicts, a float tolerance, a name
                           no language may use, a case the contract language
                           refuses, a signature the languages disagree on
    SAFELY_CONVERTIBLE     every field derives from stored structure and
                           every case converts under the resolved types

── Where evidence comes from ───────────────────────────────────────────────

    signature      the Python starter, the contract of record
                   (`suite_admission._graded_method`, `language_contract`)
    integer width  the Java and C++ starters, ONLY where they declare it and
                   agree. Never the test values: a value can disprove a
                   width, it cannot prove one
    case values    the contract language's own binding (v1: what Python's
                   harness binds; v3: `execution_adapter.build_invocation`)
    answers        `language_contract.intended_answer`, a strict round trip
    comparator     the legacy grader compares normalised text exactly; a
                   statement that allows several answers contradicts it,
                   and a float answer leaves the tolerance undecided

── Per-language status ─────────────────────────────────────────────────────

    VERIFIED      certification evidence for this question and language on a
                  PINNED runtime. None can exist yet: no production
                  execution is possible (BLOCKED - PROVIDER CAPACITY)
    PARTIAL       supported only conditionally (JavaScript int64 needs a
                  declared range, which no legacy question has) or only once
                  an ambiguity is resolved
    UNSUPPORTED   the canonical adapter refuses a type or the kind
    NOT_TESTED    the adapter supports every type and the kind; no execution
                  evidence exists for this question in this language
"""

import ast
import json
import re
from dataclasses import dataclass, field

from groups import (content_quarantine, execution_adapter, execution_contract,
                    hidden_tests, language_contract, suite_admission)
from groups.canonical import kinds as ck
from groups.canonical import types as ct
from groups.utils import normalize_output

SCHEMA_VERSION = 1

# ── classes ───────────────────────────────────────────────────────────────

CANONICAL_ALREADY = "CANONICAL_ALREADY"
SAFELY_CONVERTIBLE = "SAFELY_CONVERTIBLE"
HUMAN_REVIEW_REQUIRED = "HUMAN_REVIEW_REQUIRED"
UNSUPPORTED = "UNSUPPORTED"
QUARANTINE = "QUARANTINE"
STATUSES = (CANONICAL_ALREADY, SAFELY_CONVERTIBLE, HUMAN_REVIEW_REQUIRED,
            UNSUPPORTED, QUARANTINE)

# ── per-language statuses ─────────────────────────────────────────────────

VERIFIED = "VERIFIED"
PARTIAL = "PARTIAL"
LANGUAGE_UNSUPPORTED = "UNSUPPORTED"
NOT_TESTED = "NOT_TESTED"
LANGUAGE_STATUSES = (VERIFIED, PARTIAL, LANGUAGE_UNSUPPORTED, NOT_TESTED)
SYMBOLS = {VERIFIED: "✅", PARTIAL: "⚠️", LANGUAGE_UNSUPPORTED: "❌",
           NOT_TESTED: "🔲"}

# ── candidate kinds ───────────────────────────────────────────────────────

FUNCTION = ck.FUNCTION
IN_PLACE = ck.IN_PLACE
OPERATIONS = ck.OPERATIONS
IO_STREAM = ck.IO_STREAM
UNDETERMINED = "undetermined"

# ── case outcomes ─────────────────────────────────────────────────────────

CONVERTIBLE = "CONVERTIBLE"
AMBIGUOUS = "AMBIGUOUS"
REFUSED = "REFUSED"

# ── finding codes, and the repair class each belongs to ───────────────────

WITHHOLD = "WITHHOLD"
MODEL_EXTENSION = "MODEL_EXTENSION"
KIND_DECISION = "KIND_DECISION"
TYPE_CONFIRMATION = "TYPE_CONFIRMATION"
NAME_DECISION = "NAME_DECISION"
COMPARATOR_DECISION = "COMPARATOR_DECISION"
CONTRACT_DISAGREEMENT = "CONTRACT_DISAGREEMENT"
CASE_REPAIR = "CASE_REPAIR"
STRUCTURAL_ENCODING_CONFIRMATION = "STRUCTURAL_ENCODING_CONFIRMATION"
MECHANICAL_CONVERSION = "MECHANICAL_CONVERSION"
NO_REPAIR = "NONE"
#: The order a reviewer would work in: a kind decision changes what the
#: types mean, a type decision changes which cases convert, and so on.
REPAIR_ORDER = (WITHHOLD, MODEL_EXTENSION, KIND_DECISION, TYPE_CONFIRMATION,
                NAME_DECISION, COMPARATOR_DECISION, CONTRACT_DISAGREEMENT,
                CASE_REPAIR, STRUCTURAL_ENCODING_CONFIRMATION,
                MECHANICAL_CONVERSION, NO_REPAIR)

REPAIR_CLASS = {
    # ambiguities
    "KIND_IN_PLACE_TARGET": KIND_DECISION,
    "KIND_OPERATIONS": KIND_DECISION,
    "KIND_IO_STREAM": KIND_DECISION,
    "NO_GRADED_METHOD": KIND_DECISION,
    "OWN_WRAPPER": KIND_DECISION,
    "KEYWORD_ONLY_PARAMETERS": KIND_DECISION,
    "WIDTH_UNDECLARED": TYPE_CONFIRMATION,
    "WIDTH_DISAGREES": TYPE_CONFIRMATION,
    "TYPE_UNDECLARED": TYPE_CONFIRMATION,
    "SET_MAPPING": TYPE_CONFIRMATION,
    "TUPLE_LIST_MAPPING": TYPE_CONFIRMATION,
    "STATEMENT_BOUND_EXCEEDS_WIDTH": TYPE_CONFIRMATION,
    "NAME_RESERVED": NAME_DECISION,
    "NAME_NOT_NORMALISABLE": NAME_DECISION,
    "RENAMED_NAME_IN_STATEMENT": NAME_DECISION,
    "STATEMENT_ALLOWS_SEVERAL_ANSWERS": COMPARATOR_DECISION,
    "FLOAT_TOLERANCE": COMPARATOR_DECISION,
    "JAVA_SIGNATURE_DISAGREES": CONTRACT_DISAGREEMENT,
    "JAVASCRIPT_SIGNATURE_DISAGREES": CONTRACT_DISAGREEMENT,
    "CPP_SIGNATURE_DISAGREES": CONTRACT_DISAGREEMENT,
    "VALUE_EXCEEDS_DECLARED_WIDTH": CONTRACT_DISAGREEMENT,
    "CASES_REFUSED": CASE_REPAIR,
    "CONTRADICTORY_CASES": CASE_REPAIR,
    "STRUCTURAL_ENCODING": STRUCTURAL_ENCODING_CONFIRMATION,
    # unsupported
    "TYPE_OUTSIDE_MODEL": MODEL_EXTENSION,
    "VARIADIC_SIGNATURE": MODEL_EXTENSION,
    "VALUE_OUTSIDE_MODEL": MODEL_EXTENSION,
}

#: Statement phrases that allow more than one correct output. The legacy
#: grader compares normalised text exactly, so each one is a contradiction a
#: person resolves (unordered comparator, checker, or a narrower statement).
#: A magnitude the statement names: 10^k, 10**k, 10<sup>k</sup>, 1ek, 2^k.
_MAGNITUDE = re.compile(
    r"10\s*(?:\^|\*\*)\s*\(?\s*(\d+)|10\s*<sup>\s*(\d+)\s*</sup>"
    r"|\b1e(\d+)\b|\b2\s*(?:\^|\*\*)\s*\(?\s*(\d+)"
    r"|\b2\s*<sup>\s*(\d+)\s*</sup>")

#: The largest magnitude each fixed width holds, as log10. A statement bound
#: of exactly 2^31 is the int32 convention (-2^31 <= x <= 2^31 - 1), so the
#: test is STRICTLY above it.
_WIDTH_LOG10 = {"int32": 31 * 0.30103, "int64": 63 * 0.30103}


def statement_magnitude(text):
    """(log10 of the largest magnitude the statement names, its spelling)."""
    best, spelled = 0.0, ""
    for match in _MAGNITUDE.finditer(text or ""):
        groups = match.groups()
        ten = next((g for g in groups[:3] if g), None)
        two = next((g for g in groups[3:] if g), None)
        value = float(ten) if ten else int(two) * 0.30103
        if value > best + 1e-9:
            best, spelled = value, match.group(0)
    return best, spelled


_SEVERAL_ANSWERS = re.compile(
    r"\b(?:in\s+any\s+order"
    r"|order\s+(?:does\s+not|doesn't|do\s+not|don't)\s+matter"
    r"|(?:return|output|print)\s+any\s+(?:one|of\s+them|valid|such)"
    r"|any\s+(?:valid|possible|correct)\s+(?:answer|solution|order|"
    r"permutation|ordering|arrangement)s?"
    r"|multiple\s+(?:valid\s+|possible\s+|correct\s+)?(?:answers|solutions)"
    r"|(?:there\s+(?:may|might|can)\s+be|if\s+there\s+are)\s+(?:multiple|"
    r"several|many)\s+(?:valid\s+|possible\s+|correct\s+)?"
    r"(?:answers|solutions|results))\b", re.I)


# ═══════════════════════════════════════════════════════════════════════
# Type shapes — a skeleton read from one language's declaration
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class Shape:
    """
    tag: int float64 bool string list fixed nullable tree linked_list set
         none undeclared unsupported unknown
    `width` is int32/int64 for an `int` a starter declares, "" when the
    declaration says nothing about width. `unknown` is a declaration this
    reader cannot interpret: it is no evidence either way.
    """
    tag: str
    child: object = None
    length: int = 0
    width: str = ""
    detail: str = ""


_UNKNOWN = Shape("unknown")
_STRUCTURE_SHAPES = {"TreeNode": "tree", "ListNode": "linked_list"}


def python_shape(decl):
    """The `Shape` of a `language_contract.Declared`."""
    kind = decl.kind
    if kind in ("int", "bool"):
        return Shape(kind)
    if kind == "float":
        return Shape("float64")
    if kind == "str":
        return Shape("string")
    if kind == "none":
        return Shape("none")
    if kind == "list":
        return Shape("list", python_shape(decl.args[0] if decl.args
                                          else language_contract.ANY))
    if kind == "set":
        return Shape("set", python_shape(decl.args[0] if decl.args
                                         else language_contract.ANY))
    if kind == "tuple":
        args = decl.args
        if len(args) == 2 and args[1].text == "...":
            return Shape("list", python_shape(args[0]))
        kinds = {a.kind for a in args}
        scalars = {"int", "float", "bool", "str"}
        if args and len(kinds) == 1 and kinds <= scalars:
            return Shape("fixed", python_shape(args[0]), length=len(args))
        return Shape("unsupported", detail=f"{decl}: a tuple of mixed or "
                                           f"compound elements has no "
                                           f"canonical type")
    if kind == "dict":
        return Shape("unsupported", detail=f"{decl}: no canonical map type")
    if kind == "optional":
        inner = decl.args[0]
        if inner.kind == "structural" and inner.text in _STRUCTURE_SHAPES:
            # The empty tree / list IS None in every starter convention.
            return Shape(_STRUCTURE_SHAPES[inner.text])
        return Shape("nullable", python_shape(inner))
    if kind == "structural":
        if decl.text in _STRUCTURE_SHAPES:
            return Shape(_STRUCTURE_SHAPES[decl.text])
        return Shape("unsupported", detail=f"{decl}: no canonical type")
    # "any": undeclared, `Any`, or a name the reader does not know.
    text = (decl.text or "").strip()
    if text in ("", "Any", "typing.Any", "object"):
        return Shape("undeclared", detail=text)
    return Shape("unsupported", detail=f"{text}: no canonical type")


_JAVA_INT32 = frozenset({"int", "Integer"})
_JAVA_INT64 = frozenset({"long", "Long"})
_JAVA_OTHER_INTEGRAL = frozenset({"short", "Short", "byte", "Byte"})
_JAVA_LISTS = frozenset({"List", "ArrayList", "LinkedList", "Collection",
                         "Iterable", "Deque", "ArrayDeque", "Queue"})
_JAVA_SETS = frozenset({"Set", "HashSet", "LinkedHashSet", "TreeSet",
                        "SortedSet"})


def java_shape(jtype):
    """The `Shape` of a `language_contract.JavaType` (None -> unknown)."""
    if jtype is None:
        return _UNKNOWN
    if jtype.dims:
        return Shape("list", java_shape(jtype.element))
    name = jtype.name
    if name in _JAVA_INT32:
        return Shape("int", width="int32")
    if name in _JAVA_INT64:
        return Shape("int", width="int64")
    if name in _JAVA_OTHER_INTEGRAL:
        return Shape("int")
    if name in ("double", "Double", "float", "Float"):
        return Shape("float64")
    if name in ("boolean", "Boolean"):
        return Shape("bool")
    if name in ("String", "CharSequence"):
        return Shape("string")
    if name in ("char", "Character"):
        return Shape("string", detail="char")
    if name in _JAVA_LISTS:
        return Shape("list", java_shape(jtype.args[0]) if jtype.args
                     else _UNKNOWN)
    if name in _JAVA_SETS:
        return Shape("set", java_shape(jtype.args[0]) if jtype.args
                     else _UNKNOWN)
    if name in _STRUCTURE_SHAPES:
        return Shape(_STRUCTURE_SHAPES[name])
    if name == "void":
        return Shape("none")
    return _UNKNOWN


_CPP_INT32 = frozenset({"int", "int32_t", "signed int", "signed"})
_CPP_INT64 = frozenset({"long long", "long long int", "long", "long int",
                        "int64_t", "signed long long"})
_CPP_OTHER_INTEGRAL = frozenset({"unsigned", "unsigned int", "size_t",
                                 "unsigned long long", "unsigned long",
                                 "uint64_t", "uint32_t", "short", "short int"})


def cpp_shape(text):
    """The `Shape` of a C++ type as written in a LeetCode-style starter."""
    s = (text or "").replace("std::", "").replace("&", " ")
    s = re.sub(r"\bconst\b", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s*\*\s*", "*", s)
    s = re.sub(r"\s*([<>,])\s*", r"\1", s)
    match = re.fullmatch(r"vector<(.*)>", s)
    if match:
        return Shape("list", cpp_shape(match.group(1)))
    match = re.fullmatch(r"(?:unordered_)?set<(.*)>", s)
    if match:
        return Shape("set", cpp_shape(match.group(1)))
    if s in _CPP_INT32:
        return Shape("int", width="int32")
    if s in _CPP_INT64:
        return Shape("int", width="int64")
    if s in _CPP_OTHER_INTEGRAL:
        return Shape("int")
    if s in ("double", "float", "long double"):
        return Shape("float64")
    if s == "bool":
        return Shape("bool")
    if s == "string":
        return Shape("string")
    if s == "char":
        return Shape("string", detail="char")
    if s in ("TreeNode*", "ListNode*"):
        return Shape(_STRUCTURE_SHAPES[s[:-1]])
    if s == "void":
        return Shape("none")
    return _UNKNOWN


def shape_text(shape):
    """A readable rendering, for evidence and candidates."""
    if shape is None:
        return "?"
    if shape.tag == "int":
        return shape.width or "int(width unstated)"
    if shape.tag in ("list", "set", "nullable"):
        return f"{shape.tag}<{shape_text(shape.child)}>"
    if shape.tag == "fixed":
        return f"fixed_list<{shape_text(shape.child)},{shape.length}>"
    if shape.tag in ("tree", "linked_list"):
        return f"{shape.tag}<int32>"
    return shape.detail or shape.tag


# ═══════════════════════════════════════════════════════════════════════
# The C++ starter — read for its declared types only
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class CppMethod:
    name: str
    return_text: str
    parameters: tuple          # ((type_text, name), ...)


_CPP_MEMBER = re.compile(
    r"(?P<ret>[A-Za-z_][\w<>,\s\*&:]*?)\s*\b(?P<name>[A-Za-z_]\w*)\s*"
    r"\((?P<params>[^()]*)\)\s*(?:const\s*)?\{\}")
_CPP_ACCESS = re.compile(r"\b(public|private|protected)\s*:")
_CPP_NOT_TYPES = frozenset({"static", "inline", "virtual", "explicit",
                            "constexpr", "friend"})


def _top_level(body):
    """`body` with every nested block emptied to `{}`."""
    out, depth = [], 0
    for char in body:
        if char == "{":
            if depth == 0:
                out.append("{")
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                out.append("}")
        elif depth == 0:
            out.append(char)
    return "".join(out)


def cpp_methods(source):
    """The public methods of a C++ `class Solution`, or () when unreadable."""
    text = language_contract.mask(source or "").replace("std::", "")
    match = re.search(r"\b(class|struct)\s+Solution\b[^{;]*\{", text)
    if not match:
        return ()
    start = match.end()
    depth, end = 1, None
    for index in range(start, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                end = index
                break
    if end is None:
        return ()
    body = _top_level(text[start:end])
    default_public = match.group(1) == "struct"
    labels = [(m.start(), m.group(1) == "public")
              for m in _CPP_ACCESS.finditer(body)]
    methods = []
    for member in _CPP_MEMBER.finditer(body):
        # Judged at the NAME: the lazy return-type group may begin at the
        # access label itself ("public:\n vector<int> f(...)").
        public = default_public
        for position, is_public in labels:
            if position < member.start("name"):
                public = is_public
        ret = " ".join(word for word in member.group("ret").split()
                       if word not in _CPP_NOT_TYPES)
        ret = re.sub(r"^.*\b(?:public|private|protected)\s*:", "", ret).strip()
        name = member.group("name")
        if not public or not ret or name == "Solution" or name in (
                "if", "for", "while", "switch"):
            continue
        parameters = []
        params = member.group("params").strip()
        if params and params != "void":
            for part in language_contract._split_top(params, ",", "<(",
                                                     ">)"):
                part = part.split("=")[0].strip()
                words = re.match(r"^(.*?)([A-Za-z_]\w*)\s*$", part)
                if words and words.group(1).strip():
                    parameters.append((words.group(1).strip(),
                                       words.group(2)))
                else:
                    parameters.append((part, ""))
        methods.append(CppMethod(name, ret, tuple(parameters)))
    return tuple(methods)


def cpp_method_for(source, name):
    """The C++ method the canonical harness would bind, or None."""
    methods = cpp_methods(source)
    named = [m for m in methods if m.name == name]
    if named:
        return named[0] if len(named) == 1 else None
    return methods[0] if len(methods) == 1 else None


# ═══════════════════════════════════════════════════════════════════════
# Resolution — Python skeleton x width evidence -> canonical DSL
# ═══════════════════════════════════════════════════════════════════════

@dataclass
class Finding:
    code: str
    field: str
    detail: str = ""
    candidates: tuple = ()
    evidence: tuple = ()

    def as_dict(self):
        return {"code": self.code, "field": self.field, "detail": self.detail,
                "candidates": list(self.candidates),
                "evidence": list(self.evidence),
                "repair_class": REPAIR_CLASS.get(self.code, "")}


@dataclass
class Resolved:
    #: The canonical DSL when every decision is made, else None.
    dsl: object = None
    #: The widest DSL every candidate fits in (unresolved int -> bigint,
    #: set -> list), used only to tell a bad VALUE from an open DECISION.
    probe: object = None
    ambiguities: list = field(default_factory=list)
    unsupported: list = field(default_factory=list)
    #: (language, width) evidence per int position, for the report.
    widths: list = field(default_factory=list)


def _child(shape):
    return shape.child if shape is not None and shape.tag in (
        "list", "set", "fixed", "nullable") else None


def _evidence_child(shape, tag):
    """The evidence shape one level down, when it has the same structure."""
    if shape is None or shape.tag in ("unknown",):
        return None
    if tag in ("list", "fixed", "set") and shape.tag in ("list", "set"):
        return shape.child
    if tag == "nullable":
        # Java `Integer` for `Optional[int]`: the evidence IS the inner type.
        return shape if shape.tag != "nullable" else shape.child
    return None


def resolve(py, java, cpp, field_name):
    """Resolve one position's Python shape against the other starters."""
    out = Resolved()
    dsl, probe = _resolve(py, java, cpp, field_name, out)
    out.dsl, out.probe = dsl, probe
    for text, attr in ((dsl, "dsl"), (probe, "probe")):
        if text is None:
            continue
        try:
            ct.parse_type(text)
        except ct.CanonicalTypeError as exc:
            setattr(out, attr, None)
            if attr == "dsl" or out.dsl is None:
                # Named by the Python shape: a probe's "bigint" is a
                # placeholder for an undecided width, not a declaration.
                out.unsupported.append(Finding(
                    "TYPE_OUTSIDE_MODEL", field_name,
                    f"{shape_text(py)}: "
                    f"{str(exc).replace(text, shape_text(py))}"))
    # One finding per cause, however many nested positions raised it.
    seen, unique = set(), []
    for finding in out.unsupported:
        if (finding.code, finding.detail) not in seen:
            seen.add((finding.code, finding.detail))
            unique.append(finding)
    out.unsupported = unique
    return out


def _resolve(py, java, cpp, field_name, out):
    tag = py.tag
    if tag == "int":
        evidence = [(lang, shape.width) for lang, shape
                    in (("java", java), ("cpp", cpp))
                    if shape is not None and shape.tag == "int"
                    and shape.width]
        out.widths.append((field_name, tuple(evidence)))
        widths = {width for _lang, width in evidence}
        if len(widths) == 1:
            width = widths.pop()
            return width, width
        if not widths:
            out.ambiguities.append(Finding(
                "WIDTH_UNDECLARED", field_name,
                "Python declares int; no Java or C++ starter declares its "
                "width", ("int32", "int64", "bigint")))
        else:
            out.ambiguities.append(Finding(
                "WIDTH_DISAGREES", field_name,
                "the Java and C++ starters declare different widths",
                tuple(sorted(widths)),
                tuple(f"{lang}:{width}" for lang, width in evidence)))
        return None, "bigint"
    if tag in ("float64", "bool", "string"):
        return tag, tag
    if tag in ("tree", "linked_list"):
        return f"{tag}<int32>", f"{tag}<int32>"
    if tag == "list" and py.child is not None and py.child.tag == "fixed":
        # No list of fixed_list in the closed set; a list of lists with a
        # per-element length constraint holds the same values. Choosing it
        # is a decision, exactly like a set.
        inner = py.child
        dsl, probe = _resolve(inner.child, None, None, field_name, out)
        out.ambiguities.append(Finding(
            "TUPLE_LIST_MAPPING", field_name,
            "no canonical list of tuples: a list of lists with a length "
            "constraint is a decision",
            (f"list<list<{dsl or probe}>> + length {inner.length}",)))
        return None, None if probe is None else f"list<list<{probe}>>"
    if tag in ("list", "fixed", "set", "nullable"):
        dsl, probe = _resolve(py.child, _evidence_child(java, tag),
                              _evidence_child(cpp, tag), field_name, out)
        if tag == "list":
            wrap = "list<{}>"
        elif tag == "fixed":
            wrap = "fixed_list<{}," + str(py.length) + ">"
        elif tag == "nullable":
            wrap = "nullable<{}>"
        else:
            out.ambiguities.append(Finding(
                "SET_MAPPING", field_name,
                "no canonical set type: a list with a `distinct` constraint "
                "(and an unordered comparator when returned) is a decision",
                (f"list<{dsl or probe}> + distinct",)))
            return None, None if probe is None else f"list<{probe}>"
        return (None if dsl is None else wrap.format(dsl),
                None if probe is None else wrap.format(probe))
    if tag == "undeclared":
        candidates = tuple(sorted({shape_text(s) for s in (java, cpp)
                                   if s is not None and s.tag != "unknown"}))
        out.ambiguities.append(Finding(
            "TYPE_UNDECLARED", field_name,
            "the Python starter declares no type here",
            candidates, tuple(f"{lang}:{shape_text(s)}" for lang, s in
                              (("java", java), ("cpp", cpp))
                              if s is not None and s.tag != "unknown")))
        return None, None
    if tag == "unsupported":
        out.unsupported.append(Finding("TYPE_OUTSIDE_MODEL", field_name,
                                       py.detail))
        return None, None
    return None, None          # "none" is handled by the kind, not here


def shapes_agree(py, other):
    """Whether another language's declaration can mean the Python one."""
    if other is None or other.tag == "unknown" or py.tag in (
            "undeclared", "unsupported"):
        return True
    if py.tag == "nullable":
        return shapes_agree(py.child, other if other.tag != "nullable"
                            else other.child)
    if py.tag in ("list", "fixed"):
        return other.tag in ("list",) and shapes_agree(py.child, other.child)
    if py.tag == "set":
        return other.tag in ("set", "list") and shapes_agree(py.child,
                                                             other.child)
    return py.tag == other.tag


# ═══════════════════════════════════════════════════════════════════════
# Names
# ═══════════════════════════════════════════════════════════════════════

_SNAKE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")


_UPPER = re.compile(r"^[A-Z][A-Za-z0-9]*$")


def canonical_name(name):
    """
    (lowerCamelCase name, None) or (None, reason).

    Only spellings with ONE mechanical reading are rewritten: snake_case
    (num_rows -> numRows), all-capitals (A -> a, IP -> ip) and UpperCamel
    (Matrix -> matrix). Anything else, or a result some language reserves,
    is a decision.
    """
    if not name:
        return None, "empty name"
    candidate = name
    if not ck._IDENTIFIER.match(candidate):
        if _UPPER.match(candidate):
            candidate = candidate.lower() if candidate.isupper() \
                else candidate[0].lower() + candidate[1:]
        elif _SNAKE.match(candidate):
            head, *rest = candidate.split("_")
            candidate = head + "".join(part[:1].upper() + part[1:]
                                       for part in rest)
        else:
            return None, (f"{name!r} is not lowerCamelCase, snake_case or "
                          f"capitalised")
    if candidate.lower() in ck.RESERVED:
        return None, (f"{name!r} is reserved in one of the five languages "
                      f"or by the harness")
    return candidate, None


# ═══════════════════════════════════════════════════════════════════════
# The context — read once, through the default alias
# ═══════════════════════════════════════════════════════════════════════

def _version_tables_present(using):
    """Whether every D-core version table exists — asked, never assumed."""
    from django.db import connections

    with connections[using].cursor() as cursor:
        cursor.execute("SELECT to_regclass('groups_questionversion') "
                       "IS NOT NULL AND to_regclass("
                       "'groups_questionversionartifact') IS NOT NULL "
                       "AND to_regclass('groups_artifact') IS NOT NULL")
        return bool(cursor.fetchone()[0])


@dataclass
class CensusContext:
    servable_ids: frozenset = frozenset()
    #: question id -> PROBLEM_SPEC artifact content on its latest version
    canonical_specs: dict = field(default_factory=dict)
    #: Whether the D-core version tables exist in this database at all.
    #: Production has not been migrated past Phase 0-3 schema, so the census
    #: must not even query them there.
    version_tables: bool = False

    @classmethod
    def load(cls, servable_ids=frozenset(), question_ids=None,
             using="default"):
        present = _version_tables_present(using)
        specs = {}
        if present:
            from django.db.models import Max

            from groups.models import (Artifact, QuestionVersion,
                                       QuestionVersionArtifact)

            versions = QuestionVersion.objects.using(using)
            links = QuestionVersionArtifact.objects.using(using).filter(
                artifact__kind=Artifact.KIND_PROBLEM_SPEC)
            if question_ids is not None:
                versions = versions.filter(question_id__in=question_ids)
                links = links.filter(version__question_id__in=question_ids)
            latest = dict(versions.values("question_id").annotate(
                n=Max("number")).values_list("question_id", "n"))
            for qid, number, content in links.values_list(
                    "version__question_id", "version__number",
                    "artifact__content"):
                if latest.get(qid) == number:
                    specs[qid] = content
        return cls(servable_ids=frozenset(servable_ids),
                   canonical_specs=specs, version_tables=present)


# ═══════════════════════════════════════════════════════════════════════
# The report
# ═══════════════════════════════════════════════════════════════════════

@dataclass
class CensusReport:
    question_id: int
    title: str
    servable: bool
    trust_state: str
    current_contract: dict
    candidate_kind: str
    canonicalization_status: str
    signature: dict
    languages: dict
    cases: dict
    ambiguous_fields: list
    unsupported_fields: list
    repair_class: str
    repair_classes: list
    quarantine_reason: str
    structural_issues: list
    answer_form_issues: dict
    hidden_test_issues: list
    contract_issues: list
    notes: list
    source_evidence: dict
    legacy: dict = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION

    def as_dict(self):
        out = {
            "schema_version": self.schema_version,
            "question_id": self.question_id,
            "title": self.title,
            "servable": self.servable,
            "trust_state": self.trust_state,
            "current_contract": self.current_contract,
            "candidate_kind": self.candidate_kind,
            "canonicalization_status": self.canonicalization_status,
            "signature": self.signature,
            "cases": self.cases,
            "ambiguous_fields": [f.as_dict() for f in self.ambiguous_fields],
            "unsupported_fields": [f.as_dict()
                                   for f in self.unsupported_fields],
            "repair_class": self.repair_class,
            "repair_classes": list(self.repair_classes),
            "quarantine_reason": self.quarantine_reason,
            "structural_issues": list(self.structural_issues),
            "answer_form_issues": dict(self.answer_form_issues),
            "hidden_test_issues": list(self.hidden_test_issues),
            "contract_issues": list(self.contract_issues),
            "notes": list(self.notes),
            "source_evidence": self.source_evidence,
            "legacy": self.legacy,
        }
        for language, status in self.languages.items():
            out[f"{language}_status"] = status
        return out


# ═══════════════════════════════════════════════════════════════════════
# Assessment
# ═══════════════════════════════════════════════════════════════════════

def _flatten_ints(value):
    if isinstance(value, bool):
        return
    if isinstance(value, int):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _flatten_ints(item)


def _strip_trailing_nulls(value):
    if not isinstance(value, list):
        return value
    value = list(value)
    while value and value[-1] is None:
        value.pop()
    return value


class _Question:
    """Everything one assessment reads from the question, read once."""

    def __init__(self, question):
        from groups.services import wrapper_for
        from common import languages

        self.question = question
        self.starters = question.boilerplate_code \
            if isinstance(question.boilerplate_code, dict) else {}
        self.python = self.starters.get("python") or ""
        try:
            self.version = execution_contract.contract_version(question)
            self.version_error = ""
        except execution_contract.UnknownExecutionContract as exc:
            self.version, self.version_error = None, str(exc)
        self.cases = question.hidden_test_cases if isinstance(
            question.hidden_test_cases, list) else []
        self.own_wrappers = [lang.key for lang in languages.REGISTRY
                             if wrapper_for(question, lang.key) is not None]
        self.node, self.method_problem = suite_admission._graded_method(
            self.python)


def _python_tree(source):
    try:
        return ast.parse(source or "")
    except SyntaxError:
        return None


def _undetermined_kind(source):
    """(kind, finding) when the Python starter has no graded method."""
    tree = _python_tree(source)
    if tree is None:
        return UNDETERMINED, Finding(
            "NO_GRADED_METHOD", "kind", "the Python starter does not parse")
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
    if len(classes) == 1 and classes[0].name != "Solution":
        methods = [n for n in classes[0].body
                   if isinstance(n, ast.FunctionDef)]
        public = [m for m in methods if not m.name.startswith("_")]
        if any(m.name == "__init__" for m in methods) and public:
            return OPERATIONS, Finding(
                "KIND_OPERATIONS", "kind",
                f"`{classes[0].name}` is a design class with methods "
                f"{[m.name for m in public][:6]}; an operations encoding of "
                f"its cases is not stored anywhere")
    if not classes and (any(isinstance(n, ast.FunctionDef)
                            and n.name == "main" for n in tree.body)
                        or "input(" in source or "sys.stdin" in source):
        return IO_STREAM, Finding(
            "KIND_IO_STREAM", "kind",
            "the starter reads stdin itself; an io grammar must be authored")
    return UNDETERMINED, Finding(
        "NO_GRADED_METHOD", "kind",
        "no `Solution` class with a public method, and no design class or "
        "stdin program either")


def _parameters(node):
    return [a for a in list(node.args.posonlyargs) + list(node.args.args)
            if a.arg not in ("self", "cls")]


def _annotation_text(annotation):
    return ast.unparse(annotation) if annotation is not None else ""


def assess(question, context, legacy=None):
    """The `CensusReport` for one question. Reads nothing beyond it."""
    q = _Question(question)
    ambiguities, unsupported = [], []
    structural, contract_issues, hidden_issues, notes = [], [], [], []
    answer_issues = {}
    quarantine_reason = ""

    # ── authored at all? ─────────────────────────────────────────────
    from groups.models import Question as QuestionModel

    if QuestionModel.PLACEHOLDER_MARKER.lower() in (
            question.content or "").lower():
        quarantine_reason = "NOT_AUTHORED: the statement is a placeholder"
    elif not q.cases:
        quarantine_reason = "NO_HIDDEN_TESTS"
    elif content_quarantine.is_quarantined(question.pk):
        quarantine_reason = ("CONTENT_QUARANTINE: "
                             + content_quarantine.entry_for(
                                 question.pk).found_in)
    elif legacy and any(b["code"] == "TRUST_INVARIANT_BROKEN"
                        for b in legacy.get("blockers", ())):
        quarantine_reason = "TRUST_INVARIANT_BROKEN"
    elif q.version is None:
        quarantine_reason = f"UNKNOWN_CONTRACT: {q.version_error}"

    # ── the signature ────────────────────────────────────────────────
    contract = None
    kind = UNDETERMINED
    param_shapes, return_shape = [], None
    param_res, return_res = [], None
    signature = {"name": None, "params": [], "returns": None,
                 "canonical_name": None}
    if q.node is not None:
        node = q.node
        kind = FUNCTION
        signature["name"] = node.name
        java_source = q.starters.get("java")
        contract = language_contract.contract_of(
            node, java_source, q.starters.get("javascript"),
            execution_contract.CONTRACT_V1)
        java_method = contract.java_method
        cpp_method = cpp_method_for(q.starters.get("cpp"), node.name)
        parameters = _parameters(node)

        if node.args.vararg or node.args.kwarg:
            unsupported.append(Finding(
                "VARIADIC_SIGNATURE", "signature",
                f"{node.name} takes *args or **kwargs; a canonical "
                f"signature names every parameter"))
        if node.args.kwonlyargs:
            ambiguities.append(Finding(
                "KEYWORD_ONLY_PARAMETERS", "signature",
                "keyword-only parameters: their position in a canonical "
                "signature is a decision"))
        if any(d is not None for d in node.args.defaults):
            notes.append("the Python signature has default values; a case "
                         "that omits an argument does not convert")

        java_params = (java_method.parameters if java_method is not None
                       and len(java_method.parameters) == len(parameters)
                       else None)
        cpp_params = (cpp_method.parameters if cpp_method is not None
                      and len(cpp_method.parameters) == len(parameters)
                      else None)
        if cpp_method is not None and cpp_params is None:
            contract_issues.append(
                f"CPP_SIGNATURE_DISAGREES: the C++ method takes "
                f"{len(cpp_method.parameters)} parameter(s), Python "
                f"{len(parameters)}")
            ambiguities.append(Finding(
                "CPP_SIGNATURE_DISAGREES", "signature",
                "the C++ starter's arity differs from Python's"))

        names = []
        for index, argument in enumerate(parameters):
            text = _annotation_text(argument.annotation)
            py = python_shape(language_contract.declared(text))
            java = java_shape(java_params[index].type) if java_params \
                else None
            cpp = cpp_shape(cpp_params[index][0]) if cpp_params else None
            if cpp is not None and not shapes_agree(py, cpp):
                ambiguities.append(Finding(
                    "CPP_SIGNATURE_DISAGREES", argument.arg,
                    f"C++ declares {cpp_params[index][0]}, Python {text}"))
            res = resolve(py, java, cpp, argument.arg)
            param_shapes.append(py)
            param_res.append(res)
            name, problem = canonical_name(argument.arg)
            names.append(name)
            if problem:
                ambiguities.append(Finding("NAME_RESERVED" if "reserved"
                                           in problem else
                                           "NAME_NOT_NORMALISABLE",
                                           argument.arg, problem))
            elif name != argument.arg:
                notes.append(f"parameter {argument.arg} -> {name} "
                             f"(lowerCamelCase)")
            signature["params"].append({
                "name": argument.arg, "canonical_name": name,
                "python": text or None, "canonical": res.dsl,
                "java": java_params[index].text if java_params else None,
                "cpp": cpp_params[index][0] if cpp_params else None})

        method_name, problem = canonical_name(node.name)
        signature["canonical_name"] = method_name
        if problem:
            ambiguities.append(Finding(
                "NAME_RESERVED" if "reserved" in problem
                else "NAME_NOT_NORMALISABLE", "method", problem))
        if len(set(n for n in names if n)) != len([n for n in names if n]):
            ambiguities.append(Finding(
                "NAME_NOT_NORMALISABLE", "signature",
                "two parameters normalise to the same lowerCamelCase name"))

        return_text = _annotation_text(node.returns)
        return_shape = python_shape(language_contract.declared(return_text))
        java_return = java_shape(java_method.return_type) \
            if java_method is not None else None
        cpp_return = cpp_shape(cpp_method.return_text) \
            if cpp_method is not None else None
        signature["returns"] = {"python": return_text or None,
                                "java": java_method.return_text
                                if java_method is not None else None,
                                "cpp": cpp_method.return_text
                                if cpp_method is not None else None}
        if return_shape.tag == "none":
            kind = IN_PLACE
            lists = [p.arg for p, s in zip(parameters, param_shapes)
                     if s.tag == "list"]
            ambiguities.append(Finding(
                "KIND_IN_PLACE_TARGET", "kind",
                "the method returns None: which parameter is graded, and "
                "whether a returned length bounds a prefix, is not stored",
                tuple(lists)))
        else:
            if cpp_return is not None and not shapes_agree(return_shape,
                                                           cpp_return):
                ambiguities.append(Finding(
                    "CPP_SIGNATURE_DISAGREES", "return",
                    f"C++ returns {cpp_method.return_text}, Python "
                    f"{return_text}"))
            return_res = resolve(return_shape, java_return, cpp_return,
                                 "return")
            signature["returns"]["canonical"] = return_res.dsl

        for agreement, code in (
                (language_contract.java_signature_agreement(contract),
                 "JAVA_SIGNATURE_DISAGREES"),
                (language_contract.javascript_signature_agreement(contract),
                 "JAVASCRIPT_SIGNATURE_DISAGREES")):
            if not agreement.valid:
                contract_issues.append(f"{code}: {agreement.detail}")
                ambiguities.append(Finding(code, "signature",
                                           agreement.detail))
    else:
        kind, finding = _undetermined_kind(q.python)
        ambiguities.append(finding)

    for res in param_res + ([return_res] if return_res else []):
        ambiguities.extend(res.ambiguities)
        unsupported.extend(res.unsupported)

    # ── the current contract ─────────────────────────────────────────
    if q.own_wrappers:
        ambiguities.append(Finding(
            "OWN_WRAPPER", "contract",
            f"graded by the question's own wrapper in {q.own_wrappers}, "
            f"which defines its own input format",
            evidence=tuple(q.own_wrappers)))
    current_contract = {
        "version": q.version or "unknown",
        "comparison": "normalised_text_exact",
        "own_wrappers": q.own_wrappers,
        "c_cpp": "self_contained_raw_stdin",
    }

    # ── names and bounds the statement states (safe-conversion audit) ─
    statement = question.content or ""
    for param in signature["params"]:
        old, new = param["name"], param["canonical_name"]
        if new and new != old and re.search(
                rf"(?<![A-Za-z0-9_]){re.escape(old)}(?![A-Za-z0-9_])",
                statement):
            # The regenerated starter would say `new` where the statement
            # still says `old` — a learner-facing mismatch, not a rename.
            ambiguities.append(Finding(
                "RENAMED_NAME_IN_STATEMENT", old,
                f"the statement names {old!r}, which the canonical starter "
                f"would call {new!r}", (new,)))
    magnitude, spelled = statement_magnitude(statement)
    for res in param_res + ([return_res] if return_res else []):
        for width, limit in _WIDTH_LOG10.items():
            if res.dsl and width in res.dsl and magnitude > limit + 1e-6:
                # The starters agree on a width the statement's own bound
                # exceeds (q400: n <= 10^18 with `int n`). Agreement between
                # two starters is not evidence against the statement.
                ambiguities.append(Finding(
                    "STATEMENT_BOUND_EXCEEDS_WIDTH", "signature",
                    f"the starters declare {width}, but the statement "
                    f"names {spelled!r}", ("int64", "bigint"),
                    (spelled,)))

    # ── the comparator the statement implies ─────────────────────────
    several = _SEVERAL_ANSWERS.search(statement)
    if several:
        ambiguities.append(Finding(
            "STATEMENT_ALLOWS_SEVERAL_ANSWERS", "comparator",
            "the statement allows more than one correct output; the legacy "
            "grader accepts exactly one",
            ("unordered", "checker"), (several.group(0)[:60],)))
        contract_issues.append("STATEMENT_ALLOWS_SEVERAL_ANSWERS")
    if return_shape is not None and any(
            s.tag == "float64" for s in _walk(return_shape)):
        ambiguities.append(Finding(
            "FLOAT_TOLERANCE", "comparator",
            "a float answer: the legacy grader compares its text exactly; "
            "keeping that or choosing a tolerance is a decision",
            ("exact", "float(abs,rel)")))
    if return_shape is not None and return_shape.tag == "string":
        notes.append("LEGACY_WHITESPACE: legacy grading ignores a returned "
                     "string's edge whitespace; canonical exact comparison "
                     "does not")

    # ── structure ────────────────────────────────────────────────────
    structural_positions = [s for s in param_shapes + [return_shape]
                            if s is not None and s.tag in ("tree",
                                                           "linked_list")]
    from groups import deliverability

    blocker = deliverability.blocker(question)
    if blocker is not None:
        structural.append(f"{getattr(blocker, 'cause', '')}: "
                          f"{getattr(blocker, 'reason', '')}"[:200])
    if structural_positions and q.version == execution_contract.CONTRACT_V1:
        ambiguities.append(Finding(
            "STRUCTURAL_ENCODING", "cases",
            "v1 never builds a tree or linked list, so these cases have "
            "never executed as intended; reading them as level-order lists "
            "is the convention, not evidence"))

    # ── cases ────────────────────────────────────────────────────────
    cases_out = _assess_cases(q, contract, kind, param_res, return_res,
                              param_shapes, return_shape,
                              structural_positions, ambiguities, unsupported,
                              hidden_issues, answer_issues)

    if q.cases and cases_out["malformed"] == len(q.cases):
        quarantine_reason = quarantine_reason or "MALFORMED_SUITE"

    # ── canonical already? ───────────────────────────────────────────
    spec_problems = None
    recorded = context.canonical_specs.get(question.pk)
    if recorded is not None:
        # The SAME reading derived trust uses (question_versions), so the
        # census and trust can never disagree on whether a spec is valid.
        from groups.question_versions import parse_recorded_spec

        _spec, problem = parse_recorded_spec(recorded)
        spec_problems = [problem] if problem else []
        if spec_problems:
            contract_issues.append(f"RECORDED_SPEC_INVALID: {problem[:200]}")

    # ── classification ───────────────────────────────────────────────
    ambiguities = _dedupe(ambiguities)
    unsupported = _dedupe(unsupported)
    if quarantine_reason:
        status = QUARANTINE
    elif recorded is not None and not spec_problems:
        status = CANONICAL_ALREADY
    elif unsupported:
        status = UNSUPPORTED
    elif ambiguities:
        status = HUMAN_REVIEW_REQUIRED
    else:
        status = SAFELY_CONVERTIBLE

    classes = {REPAIR_CLASS.get(f.code, CASE_REPAIR)
               for f in ambiguities + unsupported}
    if status == QUARANTINE:
        classes.add(WITHHOLD)
    elif status == SAFELY_CONVERTIBLE:
        classes.add(MECHANICAL_CONVERSION)
    elif status == CANONICAL_ALREADY:
        classes = {NO_REPAIR}
    ordered = [c for c in REPAIR_ORDER if c in classes]

    languages_out = _language_statuses(kind, param_res, return_res,
                                       ambiguities, unsupported, status)

    return CensusReport(
        question_id=question.pk,
        title=question.title,
        servable=question.pk in context.servable_ids,
        trust_state=question.trust_state,
        current_contract=current_contract,
        candidate_kind=kind,
        canonicalization_status=status,
        signature=signature,
        languages=languages_out,
        cases=cases_out,
        ambiguous_fields=ambiguities,
        unsupported_fields=unsupported,
        repair_class=ordered[0] if ordered else NO_REPAIR,
        repair_classes=ordered,
        quarantine_reason=quarantine_reason,
        structural_issues=structural,
        answer_form_issues=answer_issues,
        hidden_test_issues=hidden_issues,
        contract_issues=contract_issues,
        notes=notes,
        source_evidence={
            "python_signature": _python_signature_text(q.node),
            "java_signature": _java_signature_text(contract),
            "cpp_signature": _cpp_signature_text(
                q.starters.get("cpp"), q.node),
            "starters": sorted(k for k, v in q.starters.items() if v),
            "width_evidence": [
                {"position": position,
                 "declared": [f"{lang}:{width}" for lang, width in found]}
                for res in param_res + ([return_res] if return_res else [])
                for position, found in res.widths],
            "statement_phrase": several.group(0)[:60] if several else None,
        },
        legacy=legacy or {},
    )


def _walk(shape):
    while shape is not None:
        yield shape
        shape = shape.child


def _dedupe(findings):
    """One finding per (code, field): the first detail is the one kept."""
    seen, out = set(), []
    for finding in findings:
        key = (finding.code, finding.field)
        if key not in seen:
            seen.add(key)
            out.append(finding)
    return out


def _python_signature_text(node):
    if node is None:
        return None
    args = ", ".join(
        a.arg + (f": {ast.unparse(a.annotation)}" if a.annotation else "")
        for a in _parameters(node))
    returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{node.name}({args}){returns}"


def _java_signature_text(contract):
    method = getattr(contract, "java_method", None)
    if method is None:
        return None
    params = ", ".join(p.text for p in method.parameters)
    return f"{method.return_text} {method.name}({params})"


def _cpp_signature_text(source, node):
    if node is None or not source:
        return None
    method = cpp_method_for(source, node.name)
    if method is None:
        return None
    params = ", ".join(f"{t} {n}".strip() for t, n in method.parameters)
    return f"{method.return_text} {method.name}({params})"


# ── cases ─────────────────────────────────────────────────────────────────

#: Why a stored value does not convert. Only the first is the MODEL's
#: limit; the others are the case's (or the starters') own defect.
VALUE_OUTSIDE_MODEL = "VALUE_OUTSIDE_MODEL"
VALUE_EXCEEDS_DECLARED_WIDTH = "VALUE_EXCEEDS_DECLARED_WIDTH"
VALUE_SHAPE = "VALUE_SHAPE"
_MODEL_LIMITS = ("outside printable ASCII", "is not finite")


def _structural_values(q, context):
    """
    (values, refusal code) for a structural question under v1.

    v1 refuses the declared structure before it binds anything, so no v1
    reading exists. The stored text is read the way every structure-building
    harness reads it (v2, canonical): one JSON value per non-empty line, one
    line per parameter. v1's own rule would splat a single tree's level-order
    list into separate arguments.
    """
    lines = [line for line in context.prepared("python").strip().split("\n")
             if line.strip()]
    if len(lines) != len(_parameters(q.node)):
        return None, "INPUT_ARITY"
    try:
        return [json.loads(line) for line in lines], None
    except ValueError:
        return None, "INPUT_NOT_JSON"


def _case_values(q, context, check, structural_positions):
    """(values, refusal code) for one case under the contract language."""
    if structural_positions and q.version == execution_contract.CONTRACT_V1:
        return _structural_values(q, context)
    if check is None or check.refused or check.outcome != \
            suite_admission.VALIDATED:
        stage = getattr(check, "stage", "") or "contract"
        cause = getattr(check, "cause", "") or "REFUSED"
        return None, f"PYTHON_{stage.upper()}:{cause}"
    if q.version == execution_contract.CONTRACT_V3:
        invocation = execution_adapter.build_invocation(context.stdin,
                                                        q.python)
        if not invocation.ok or invocation.warnings:
            return None, "PYTHON_INPUT:V3_INVOCATION"
        return list(invocation.arguments), None
    values = context.python_values()
    if values is None:
        return None, "PYTHON_INPUT:UNBOUND"
    return list(values), None


def _assess_cases(q, contract, kind, param_res, return_res, param_shapes,
                  return_shape, structural_positions, ambiguities,
                  unsupported, hidden_issues, answer_issues):
    out = {"total": len(q.cases), "convertible": 0, "ambiguous": 0,
           "refused": 0, "malformed": 0, "refusal_reasons": {},
           "int_ranges": {}}
    if not q.cases:
        return out

    for problem in hidden_tests.validate_suite(q.cases):
        message = problem.message
        if message.startswith("duplicate"):
            continue
        hidden_issues.append(
            ("suite: " if problem.index is None
             else f"case {problem.index + 1}: ") + message[:120])
    if len(q.cases) < hidden_tests.MIN_HIDDEN_TESTS:
        hidden_issues.append(f"BELOW_MIN_TESTS: {len(q.cases)} < "
                             f"{hidden_tests.MIN_HIDDEN_TESTS}")

    # Duplicates: harmless when the answers agree, a contradiction when not.
    answers_by_input = {}
    readable = 0
    for case in q.cases:
        if isinstance(case, dict) and isinstance(case.get("stdin"), str) \
                and isinstance(case.get("expected_output"), str):
            readable += 1
            answers_by_input.setdefault(
                normalize_output(case["stdin"]), set()).add(
                    normalize_output(case["expected_output"]))
    if readable - len(answers_by_input) > 0:
        hidden_issues.append(
            f"DUPLICATE_INPUTS: {readable - len(answers_by_input)}")
    contradictory = sum(1 for answers in answers_by_input.values()
                        if len(answers) > 1)
    if contradictory:
        ambiguities.append(Finding(
            "CONTRADICTORY_CASES", "cases",
            f"{contradictory} input(s) are stored with different answers"))

    reasons = {}
    values_seen = {}
    findings = {VALUE_OUTSIDE_MODEL: set(), VALUE_EXCEEDS_DECLARED_WIDTH: set()}
    inferred = False
    # A question graded by its own Python wrapper stores inputs in the
    # wrapper's format; reading them as JSON would invent a meaning.
    can_type = (kind in (FUNCTION, IN_PLACE) and q.node is not None
                and q.version is not None
                and suite_admission.CONTRACT_LANGUAGE not in q.own_wrappers)
    for case in q.cases:
        if not isinstance(case, dict) or not all(
                isinstance(case.get(f), str)
                for f in ("stdin", "expected_output")):
            out["malformed"] += 1
            out["refused"] += 1
            reasons["MALFORMED_CASE"] = reasons.get("MALFORMED_CASE", 0) + 1
            continue
        if not can_type:
            out["ambiguous"] += 1
            continue
        checks = suite_admission.check_case(q.question, case)
        python_check = next(
            (c for c in checks
             if c.language == suite_admission.CONTRACT_LANGUAGE), None)
        context = suite_admission._Context(q.question, q.version, case)
        outcome, code = _one_case(q, context, python_check, contract, kind,
                                  param_res, return_res, param_shapes,
                                  return_shape, structural_positions,
                                  values_seen, findings)
        if code == "RETURN_TYPE_INFERRED":
            inferred = True
        if outcome == REFUSED:
            out["refused"] += 1
            reasons[code] = reasons.get(code, 0) + 1
            if code.startswith("PYTHON_OUTPUT") or code == "ANSWER_FORM":
                answer_issues[code] = answer_issues.get(code, 0) + 1
        elif outcome == AMBIGUOUS:
            out["ambiguous"] += 1
        else:
            out["convertible"] += 1

    out["refusal_reasons"] = dict(sorted(reasons.items()))
    out["int_ranges"] = {name: [min(values), max(values)]
                         for name, values in values_seen.items() if values}
    case_refusals = {code: n for code, n in reasons.items()
                     if code not in (VALUE_OUTSIDE_MODEL,
                                     VALUE_EXCEEDS_DECLARED_WIDTH)}
    if case_refusals:
        ambiguities.append(Finding(
            "CASES_REFUSED", "cases",
            f"{sum(case_refusals.values())} of {out['total']} case(s) do "
            f"not convert: {sorted(case_refusals)[:6]}"))
    for position in sorted(findings[VALUE_OUTSIDE_MODEL]):
        unsupported.append(Finding(
            VALUE_OUTSIDE_MODEL, position,
            "a stored value no canonical type holds (text outside printable "
            "ASCII, or a non-finite float)"))
    for position in sorted(findings[VALUE_EXCEEDS_DECLARED_WIDTH]):
        ambiguities.append(Finding(
            VALUE_EXCEEDS_DECLARED_WIDTH, position,
            "a stored value is outside the width the Java/C++ starters "
            "declare"))
    if inferred:
        ambiguities.append(Finding(
            "TYPE_UNDECLARED", "return",
            "the answer's type is inferred from its text, not declared"))
    return out


def _value_refusal(exc):
    text = str(exc)
    if any(limit in text for limit in _MODEL_LIMITS):
        return VALUE_OUTSIDE_MODEL
    if "outside int32" in text or "outside int64" in text:
        return VALUE_EXCEEDS_DECLARED_WIDTH
    return VALUE_SHAPE


def _check_value(res, value, position, values_seen, findings, shape):
    """(CONVERTIBLE | AMBIGUOUS | REFUSED, refusal code) for one value."""
    if shape is not None and shape.tag == "tree":
        # The same tree, written without the trailing nulls the canonical
        # form drops: a spelling, not a meaning.
        value = _strip_trailing_nulls(value)
    ints = list(_flatten_ints(value))
    if ints:
        values_seen.setdefault(position, []).extend((min(ints), max(ints)))
    if res is None:
        return AMBIGUOUS, ""
    for text, success in ((res.dsl, CONVERTIBLE), (res.probe, AMBIGUOUS)):
        if text is None:
            continue
        try:
            ct.parse_type(text).from_json(value)
            return success, ""
        except ct.CanonicalTypeError as exc:
            code = _value_refusal(exc)
            if code in findings:
                findings[code].add(position)
            return REFUSED, code
    return AMBIGUOUS, ""


def _one_case(q, context, python_check, contract, kind, param_res,
              return_res, param_shapes, return_shape, structural_positions,
              values_seen, findings):
    values, code = _case_values(q, context, python_check,
                                structural_positions)
    if values is None:
        return REFUSED, code
    if len(values) != len(param_res):
        return REFUSED, "DEFAULT_ARGUMENT"
    # A structure v1 never built has never executed as intended: however
    # well its text reads, the case is at best ambiguous.
    worst = AMBIGUOUS if structural_positions and \
        q.version == execution_contract.CONTRACT_V1 else CONVERTIBLE
    for res, value, shape, argument in zip(param_res, values, param_shapes,
                                           _parameters(q.node)):
        verdict, code = _check_value(res, value, argument.arg, values_seen,
                                     findings, shape)
        if verdict == REFUSED:
            return REFUSED, code
        if verdict == AMBIGUOUS:
            worst = AMBIGUOUS

    if kind == IN_PLACE:
        return AMBIGUOUS, ""
    expected = context.expected
    if return_shape is not None and return_shape.tag in ("tree",
                                                         "linked_list"):
        try:
            answer = json.loads(expected.strip())
        except ValueError:
            return REFUSED, "ANSWER_FORM"
        verdict, code = _check_value(return_res, answer, "return",
                                     values_seen, findings, return_shape)
        # Never executed under v1 (STRUCTURAL_ENCODING): at best ambiguous.
        return (REFUSED, code) if verdict == REFUSED else (AMBIGUOUS, "")
    try:
        reading = language_contract.intended_answer(contract, expected)
    except language_contract.Unreadable:
        return REFUSED, "ANSWER_FORM"
    if reading.inferred:
        return AMBIGUOUS, "RETURN_TYPE_INFERRED"
    verdict, code = _check_value(return_res, reading.value, "return",
                                 values_seen, findings, return_shape)
    if verdict == REFUSED:
        return REFUSED, code
    if verdict == AMBIGUOUS or worst == AMBIGUOUS:
        return AMBIGUOUS, ""
    return CONVERTIBLE, ""


# ── languages ─────────────────────────────────────────────────────────────

_LANGUAGES = ct.LANGUAGES


_CONTRACT_CHANGE = {
    language: "learner contract change pending decision: whole program "
              "reading stdin -> generated function binding"
    for language in ("c", "cpp")}


def _language_statuses(kind, param_res, return_res, ambiguities,
                       unsupported, status):
    out = {}
    typed = [(ct.POSITION_PARAM, r) for r in param_res]
    if return_res is not None:
        typed.append((ct.POSITION_RETURN, return_res))
    open_decisions = bool(ambiguities) or kind == UNDETERMINED
    for language in _LANGUAGES:
        reasons, conditional = [], []
        if unsupported:
            reasons.append("the question needs a type or signature outside "
                           "the canonical model")
        if kind == OPERATIONS and language == "c":
            reasons.append("C has no classes; operations problems are "
                           "unsupported in C")
        for position, res in typed:
            text = res.dsl
            if text is None and res.probe is not None:
                # The probe's bigint is the widest candidate, not a
                # declaration. Support is judged at the widest FIXED width
                # (int64), and the open decision keeps the language PARTIAL:
                # choosing bigint would later refuse JS, C and C++.
                text = res.probe.replace("bigint", "int64")
                if "bigint" in res.probe:
                    conditional.append("integer width undecided (bigint "
                                       "would be unsupported in JavaScript, "
                                       "C and C++)")
            if text is None:
                continue
            try:
                ctype = ct.parse_type(text)
            except ct.CanonicalTypeError:
                continue
            for sub in ct.all_types_in(ctype):
                support = sub.support(language, position)
                if not support.supported:
                    reasons.append(f"{sub.dsl()}: {support.reason}")
                elif "js_safe_integer" in support.conditions:
                    conditional.append(
                        f"{sub.dsl()}: {support.reason}; no legacy question "
                        f"declares a range")
        if language in _CONTRACT_CHANGE and not reasons:
            # Legacy C/C++ grade a whole program reading raw stdin; every
            # canonical binding is a function the harness calls. That is a
            # learner-facing contract change awaiting a decision (audit
            # Part 9), so these languages are not "ready modulo testing".
            conditional.append(_CONTRACT_CHANGE[language])
        if reasons:
            state = LANGUAGE_UNSUPPORTED
        elif conditional or open_decisions or status == QUARANTINE:
            state = PARTIAL
            if open_decisions:
                conditional.append("open decisions: "
                                   + ", ".join(sorted({f.code for f in
                                                       ambiguities}))[:160])
            if status == QUARANTINE:
                conditional.append("withheld (quarantine)")
        else:
            state = NOT_TESTED
            conditional.append("adapter supports every type; no execution "
                               "evidence for this question (production: "
                               "BLOCKED - PROVIDER CAPACITY)")
        out[language] = {"status": state, "symbol": SYMBOLS[state],
                         "reasons": sorted(set(reasons))
                         + sorted(set(conditional))}
    return out


# ═══════════════════════════════════════════════════════════════════════
# Aggregates — counts only, no stored value, so they may be published
# ═══════════════════════════════════════════════════════════════════════

def _width_pattern(declared):
    langs = {entry.split(":")[0] for entry in declared}
    widths = {entry.split(":")[1] for entry in declared}
    if not declared:
        return "none"
    if len(widths) > 1:
        return "disagree"
    if langs == {"java", "cpp"}:
        return "java+cpp agree"
    return f"{langs.pop()} only"


def aggregate(reports):
    """The census in numbers. Every key is a count; nothing is quoted."""
    from collections import Counter

    status = Counter(r.canonicalization_status for r in reports)
    kinds = Counter(r.candidate_kind for r in reports)
    primary = Counter(r.repair_class for r in reports)
    any_class = Counter(c for r in reports for c in r.repair_classes)
    ambiguity = Counter(code for r in reports
                        for code in {f.code for f in r.ambiguous_fields})
    unsupported = Counter(code for r in reports
                          for code in {f.code for f in r.unsupported_fields})
    unsupported_types = Counter(
        f.detail.split(":")[0].strip()
        for r in reports for f in r.unsupported_fields
        if f.code == "TYPE_OUTSIDE_MODEL")
    quarantine = Counter(r.quarantine_reason.split(":")[0]
                         for r in reports if r.quarantine_reason)
    languages = {lang: Counter() for lang in _LANGUAGES}
    served = {lang: Counter() for lang in _LANGUAGES}
    for r in reports:
        for lang, entry in r.languages.items():
            languages[lang][entry["status"]] += 1
            if r.canonicalization_status != QUARANTINE:
                served[lang][entry["status"]] += 1
    cases = Counter()
    reasons = Counter()
    for r in reports:
        for key in ("total", "convertible", "ambiguous", "refused",
                    "malformed"):
            cases[key] += r.cases.get(key, 0)
        reasons.update(r.cases.get("refusal_reasons", {}))
    widths = Counter(_width_pattern(entry["declared"])
                     for r in reports
                     for entry in r.source_evidence.get("width_evidence", ()))
    types = Counter()
    for r in reports:
        for param in r.signature.get("params", ()):
            types[param.get("canonical") or "(unresolved)"] += 1
        returns = r.signature.get("returns") or {}
        if "canonical" in returns:
            types["return " + (returns["canonical"] or "(unresolved)")] += 1
    contract = Counter(issue.split(":")[0] for r in reports
                       for issue in set(r.contract_issues))
    hidden = Counter(issue.split(":")[0] for r in reports
                     for issue in r.hidden_test_issues
                     if issue.split(":")[0].isupper())
    cross = {}
    for r in reports:
        letter = (r.legacy or {}).get("category")
        if letter:
            cross.setdefault(letter, Counter())[r.canonicalization_status] += 1

    def ordered(counter, order):
        return {key: counter.get(key, 0) for key in order}

    return {
        "schema_version": SCHEMA_VERSION,
        "questions": len(reports),
        "canonicalization_status": ordered(status, STATUSES),
        "candidate_kind": dict(kinds.most_common()),
        "repair_class_primary": ordered(primary, REPAIR_ORDER),
        "repair_class_any": ordered(any_class, REPAIR_ORDER),
        "ambiguity_codes": dict(ambiguity.most_common()),
        "unsupported_codes": dict(unsupported.most_common()),
        "unsupported_types": dict(unsupported_types.most_common(30)),
        "quarantine_reasons": dict(quarantine.most_common()),
        "languages": {lang: ordered(c, LANGUAGE_STATUSES)
                      for lang, c in languages.items()},
        # Placeholders' stub signatures say nothing about any language.
        "languages_excluding_quarantine": {
            lang: ordered(c, LANGUAGE_STATUSES)
            for lang, c in served.items()},
        "cases": dict(cases),
        "case_refusal_reasons": dict(reasons.most_common()),
        "integer_width_evidence": dict(widths.most_common()),
        "signature_types": dict(types.most_common(40)),
        "contract_issues": dict(contract.most_common()),
        "hidden_test_issues": dict(hidden.most_common()),
        "servable": ordered(Counter(r.canonicalization_status
                                    for r in reports if r.servable),
                            STATUSES),
        "trusted": ordered(Counter(r.canonicalization_status
                                   for r in reports
                                   if r.trust_state == "ORACLE_VERIFIED"),
                           STATUSES),
        "legacy_category_x_status": {
            letter: ordered(counter, STATUSES)
            for letter, counter in sorted(cross.items())},
    }
