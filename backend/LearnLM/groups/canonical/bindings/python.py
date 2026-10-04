"""
The Python binding (D-core Phase 2). Target: Python 3.11 (Judge0 id 92).

Generated code uses no syntax newer than 3.11 (checked with
`ast.parse(feature_version=(3, 11))` in the tests) and only the standard
library. Annotations use PEP 585 builtins (`list[int]`), which 3.11 accepts
and which every Python starter in the bank already relies on.
"""

from groups.canonical import kinds as k
from groups.canonical import types as t
from groups.canonical.bindings import mangle, ordered_dependencies, types_used

NAME = "python"

PRELUDE = r'''import math as _sparklm_math
import sys as _sparklm_sys


class TreeNode(object):
    def __init__(self, val=0, left=None, right=None):
        self.val = val
        self.left = left
        self.right = right


class ListNode(object):
    def __init__(self, val=0, next=None):
        self.val = val
        self.next = next


class _SparklmTypeError(Exception):
    pass


class _SparklmReader(object):
    def __init__(self, text):
        self.text = text
        self.pos = 0

    def token(self):
        text, pos = self.text, self.pos
        while pos < len(text) and text[pos] in " \t\r\n":
            pos += 1
        start = pos
        while pos < len(text) and text[pos] not in " \t\r\n":
            pos += 1
        if start == pos:
            raise ValueError("unexpected end of input")
        self.pos = pos
        return text[start:pos]

    def count(self):
        raw = self.token()
        if not raw.isdigit() or (len(raw) > 1 and raw[0] == "0"):
            raise ValueError("bad count")
        return int(raw)

    def raw(self, length):
        if self.pos >= len(self.text) or self.text[self.pos] != " ":
            raise ValueError("string length must be followed by one space")
        start = self.pos + 1
        end = start + length
        if end > len(self.text):
            raise ValueError("string shorter than its length")
        self.pos = end
        return self.text[start:end]


def _sparklm_int(token, low, high):
    body = token[1:] if token.startswith("-") else token
    if not body.isdigit() or (len(body) > 1 and body[0] == "0") \
            or token == "-0":
        raise ValueError("bad integer")
    value = int(token)
    if low is not None and not low <= value <= high:
        raise ValueError("integer out of range")
    return value


def _sparklm_check_int(value, low, high):
    if isinstance(value, bool) or not isinstance(value, int):
        raise _SparklmTypeError("expected an integer")
    if low is not None and not low <= value <= high:
        raise _SparklmTypeError("integer out of range")
    return str(value)


def _sparklm_check_float(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _SparklmTypeError("expected a number")
    value = float(value)
    if not _sparklm_math.isfinite(value):
        raise _SparklmTypeError("not finite")
    return repr(value)


def _sparklm_check_string(value):
    if not isinstance(value, str):
        raise _SparklmTypeError("expected a string")
    for ch in value:
        if not 32 <= ord(ch) <= 126:
            raise _SparklmTypeError("non-printable-ASCII character")
    return str(len(value)) + " " + value


def _sparklm_tree_from_levels(levels):
    if not levels:
        return None
    root = TreeNode(levels[0])
    queue = [root]
    head, i = 0, 1
    while i < len(levels):
        node = queue[head]
        head += 1
        if levels[i] is not None:
            node.left = TreeNode(levels[i])
            queue.append(node.left)
        i += 1
        if i < len(levels) and levels[i] is not None:
            node.right = TreeNode(levels[i])
            queue.append(node.right)
        i += 1
    return root


def _sparklm_tree_to_levels(root):
    levels, queue, head, seen = [], [root], 0, 0
    while head < len(queue):
        node = queue[head]
        head += 1
        if node is None:
            levels.append(None)
            continue
        seen += 1
        if seen > 1000000:
            raise _SparklmTypeError("tree too large or cyclic")
        levels.append(node.val)
        queue.append(node.left)
        queue.append(node.right)
    while levels and levels[-1] is None:
        levels.pop()
    return levels


def _sparklm_list_from_values(values):
    head = None
    for value in reversed(values):
        head = ListNode(value, head)
    return head


def _sparklm_list_to_values(head):
    values = []
    while head is not None:
        values.append(head.val)
        if len(values) > 1000000:
            raise _SparklmTypeError("linked list too long or cyclic")
        head = head.next
    return values


def _sparklm_emit(payload):
    _sparklm_sys.stdout.write("\n@@SPARKLM_RESULT@@\n" + payload + "\n")
'''

_INT_RANGES = {"int32": ("-2147483648", "2147483647"),
               "int64": ("-9223372036854775808", "9223372036854775807"),
               "bigint": ("None", "None")}


def _codec(ctype):
    """(reader, writer) source for one type; children already defined."""
    m = mangle(ctype)
    r, w = [f"def _sparklm_read_{m}(r):"], [f"def _sparklm_write_{m}(v, out):"]
    if isinstance(ctype, t.Bool):
        r += ["    token = r.token()",
              "    if token not in ('0', '1'):",
              "        raise ValueError('bad bool')",
              "    return token == '1'"]
        w += ["    if not isinstance(v, bool):",
              "        raise _SparklmTypeError('expected a bool')",
              "    out.append('1' if v else '0')"]
    elif isinstance(ctype, (t.Int32, t.Int64, t.BigInt)):
        low, high = _INT_RANGES[ctype.name]
        r += [f"    return _sparklm_int(r.token(), {low}, {high})"]
        w += [f"    out.append(_sparklm_check_int(v, {low}, {high}))"]
    elif isinstance(ctype, t.Float64):
        r += ["    value = float(r.token())",
              "    if not _sparklm_math.isfinite(value):",
              "        raise ValueError('bad float')",
              "    return value"]
        w += ["    out.append(_sparklm_check_float(v))"]
    elif isinstance(ctype, t.String):
        r += ["    return r.raw(r.count())"]
        w += ["    out.append(_sparklm_check_string(v))"]
    elif isinstance(ctype, t.Tree):
        e = mangle(ctype.element)
        r += ["    levels = []",
              "    for _ in range(r.count()):",
              "        token = r.token()",
              "        levels.append(None if token == 'N' else "
              "_sparklm_int(token, -2147483648, 2147483647))",
              "    return _sparklm_tree_from_levels(levels)"]
        w += ["    if v is not None and not isinstance(v, TreeNode):",
              "        raise _SparklmTypeError('expected a TreeNode')",
              "    levels = _sparklm_tree_to_levels(v)",
              "    out.append(str(len(levels)))",
              "    for item in levels:",
              "        if item is None:",
              "            out.append('N')",
              "        else:",
              f"            _sparklm_write_{e}(item, out)"]
    elif isinstance(ctype, t.LinkedList):
        e = mangle(ctype.element)
        r += [f"    return _sparklm_list_from_values("
              f"[_sparklm_read_{e}(r) for _ in range(r.count())])"]
        w += ["    if v is not None and not isinstance(v, ListNode):",
              "        raise _SparklmTypeError('expected a ListNode')",
              "    values = _sparklm_list_to_values(v)",
              "    out.append(str(len(values)))",
              "    for item in values:",
              f"        _sparklm_write_{e}(item, out)"]
    elif isinstance(ctype, t.ListOf):
        e = mangle(ctype.element)
        r += [f"    value = [_sparklm_read_{e}(r) for _ in range(r.count())]"]
        if isinstance(ctype, t.FixedList):
            r += [f"    if len(value) != {ctype.length}:",
                  "        raise ValueError('wrong fixed length')"]
        r += ["    return value"]
        w += ["    if not isinstance(v, (list, tuple)):",
              "        raise _SparklmTypeError('expected a list')"]
        if isinstance(ctype, t.FixedList):
            w += [f"    if len(v) != {ctype.length}:",
                  "        raise _SparklmTypeError('wrong fixed length')"]
        w += ["    out.append(str(len(v)))",
              "    for item in v:",
              f"        _sparklm_write_{e}(item, out)"]
    elif isinstance(ctype, t.Nullable):
        e = mangle(ctype.inner)
        r += ["    marker = r.token()",
              "    if marker == 'N':",
              "        return None",
              "    if marker != 'V':",
              "        raise ValueError('bad nullable marker')",
              f"    return _sparklm_read_{e}(r)"]
        w += ["    if v is None:",
              "        out.append('N')",
              "    else:",
              "        out.append('V')",
              f"        _sparklm_write_{e}(v, out)"]
    else:
        raise ValueError(f"no Python codec for {ctype.dsl()}")
    return "\n".join(r) + "\n\n\n" + "\n".join(w) + "\n"


def codec(ctypes):
    return "\n\n".join(_codec(c) for c in ordered_dependencies(ctypes))


# ═══════════════════════════════════════════════════════════════════════
# Annotations and starters
# ═══════════════════════════════════════════════════════════════════════

def annotation(ctype):
    if isinstance(ctype, t.Bool):
        return "bool"
    if isinstance(ctype, (t.Int32, t.Int64, t.BigInt)):
        return "int"
    if isinstance(ctype, t.Float64):
        return "float"
    if isinstance(ctype, t.String):
        return "str"
    if isinstance(ctype, t.Tree):
        return "TreeNode"
    if isinstance(ctype, t.LinkedList):
        return "ListNode"
    if isinstance(ctype, t.ListOf):
        return f"list[{annotation(ctype.element)}]"
    if isinstance(ctype, t.Nullable):
        return annotation(ctype.inner)
    raise ValueError(ctype.dsl())


def _def(signature, indent="    "):
    params = "".join(f", {p.name}: {annotation(p.ctype)}"
                     for p in signature.params)
    returns = "None" if signature.returns is None else \
        annotation(signature.returns)
    return (f"{indent}def {signature.name}(self{params}) -> {returns}:\n"
            f"{indent}    pass\n")


def _structural_comment(kind):
    used = {type(c) for c in types_used(kind)}
    lines = []
    if t.Tree in used:
        lines += ["# class TreeNode:",
                  "#     def __init__(self, val=0, left=None, right=None):",
                  "#         self.val = val",
                  "#         self.left = left",
                  "#         self.right = right"]
    if t.LinkedList in used:
        lines += ["# class ListNode:",
                  "#     def __init__(self, val=0, next=None):",
                  "#         self.val = val",
                  "#         self.next = next"]
    return ("\n".join(lines) + "\n\n") if lines else ""


def starter(kind):
    if isinstance(kind, k.IoStreamKind):
        return ("import sys\n\n\ndef main():\n"
                "    data = sys.stdin.read().split()\n\n\nmain()\n")
    head = _structural_comment(kind)
    if isinstance(kind, k.OperationsKind):
        ctor = "".join(f", {p.name}: {annotation(p.ctype)}"
                       for p in kind.constructor)
        body = (f"class {kind.class_name}:\n"
                f"    def __init__(self{ctor}) -> None:\n        pass\n")
        for method in kind.methods:
            body += "\n" + _def(method)
        return head + body
    return head + "class Solution:\n" + _def(kind.signature)


# ═══════════════════════════════════════════════════════════════════════
# Harness
# ═══════════════════════════════════════════════════════════════════════

def _main_function(kind):
    sig = kind.signature
    lines = ["def _sparklm_main():",
             "    r = _SparklmReader(_sparklm_sys.stdin.read())"]
    for i, p in enumerate(sig.params):
        lines.append(f"    a{i} = _sparklm_read_{mangle(p.ctype)}(r)")
    args = ", ".join(f"a{i}" for i in range(len(sig.params)))
    lines.append(f"    result = Solution().{sig.name}({args})")
    lines += ["    out = []", "    try:"]
    if isinstance(kind, k.InPlaceKind):
        index = [p.name for p in sig.params].index(kind.graded_param)
        graded = mangle(kind.graded_type)
        if kind.prefix_from_return:
            lines += ["        if isinstance(result, bool) or "
                      "not isinstance(result, int) or "
                      f"not 0 <= result <= len(a{index}):",
                      "            raise _SparklmTypeError('bad prefix "
                      "length')",
                      f"        _sparklm_write_{graded}("
                      f"list(a{index}[:result]), out)"]
        else:
            lines.append(f"        _sparklm_write_{graded}(a{index}, out)")
    else:
        lines.append(f"        _sparklm_write_{mangle(sig.returns)}("
                     f"result, out)")
    lines += ["        payload = ' '.join(out)",
              "    except _SparklmTypeError:",
              "        payload = 'TYPE_ERROR'",
              "    _sparklm_emit(payload)",
              "", "", "_sparklm_main()"]
    return "\n".join(lines) + "\n"


def _main_operations(kind):
    lines = ["def _sparklm_main():",
             "    r = _SparklmReader(_sparklm_sys.stdin.read())"]
    ctor = []
    for i, p in enumerate(kind.constructor):
        lines.append(f"    c{i} = _sparklm_read_{mangle(p.ctype)}(r)")
        ctor.append(f"c{i}")
    lines += [f"    obj = {kind.class_name}({', '.join(ctor)})",
              "    calls = r.count()",
              "    out = [str(calls)]",
              "    failed = False",
              "    for _ in range(calls):",
              "        name = r.raw(r.count())"]
    first = True
    for method in kind.methods:
        keyword = "if" if first else "elif"
        first = False
        lines.append(f"        {keyword} name == {method.name!r}:")
        args = []
        for i, p in enumerate(method.params):
            lines.append(f"            m{i} = _sparklm_read_{mangle(p.ctype)}"
                         f"(r)")
            args.append(f"m{i}")
        call = f"obj.{method.name}({', '.join(args)})"
        if method.returns is None:
            lines += [f"            {call}", "            out.append('N')"]
        else:
            ret = method.returns
            inner = ret.inner if isinstance(ret, t.Nullable) else ret
            lines += [f"            value = {call}",
                      "            if value is None and "
                      f"{isinstance(ret, t.Nullable)}:",
                      "                out.append('N')",
                      "            else:",
                      "                try:",
                      "                    part = []",
                      f"                    _sparklm_write_{mangle(inner)}"
                      "(value, part)",
                      "                    out.append('V')",
                      "                    out.extend(part)",
                      "                except _SparklmTypeError:",
                      "                    failed = True"]
    lines += ["        else:",
              "            raise ValueError('unknown method ' + name)",
              "    _sparklm_emit('TYPE_ERROR' if failed else ' '.join(out))",
              "", "", "_sparklm_main()"]
    return "\n".join(lines) + "\n"


def harness(kind):
    """The full program, with `{user_code}` where the learner's code goes."""
    if isinstance(kind, k.IoStreamKind):
        return "{user_code}"
    used = types_used(kind)
    if isinstance(kind, k.OperationsKind):
        main = _main_operations(kind)
    else:
        main = _main_function(kind)
    return (PRELUDE + "\n\n" + codec(used) + "\n\n"
            + "{user_code}\n\n\n" + main)


def roundtrip_driver(ctypes):
    """Reads `<index> <value>` pairs until end of input; echoes each value."""
    lines = ["def _sparklm_roundtrip():",
             "    r = _SparklmReader(_sparklm_sys.stdin.read())",
             "    out = []",
             "    while True:",
             "        try:",
             "            index = r.count()",
             "        except ValueError:",
             "            break",
             "        out.append(str(index))"]
    for i, ctype in enumerate(ctypes):
        lines += [f"        {'if' if i == 0 else 'elif'} index == {i}:",
                  f"            _sparklm_write_{mangle(ctype)}("
                  f"_sparklm_read_{mangle(ctype)}(r), out)"]
    lines += ["        else:",
              "            raise ValueError('unknown type index')",
              "    _sparklm_sys.stdout.write(' '.join(out) + '\\n')",
              "", "", "_sparklm_roundtrip()"]
    return PRELUDE + "\n\n" + codec(ctypes) + "\n\n" + "\n".join(lines) + "\n"
