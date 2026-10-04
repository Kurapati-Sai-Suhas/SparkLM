"""
The JavaScript binding (D-core Phase 2). Target: Node.js 12.14 (Judge0 63).

Node 12 predates optional chaining, nullish coalescing, `replaceAll` and
`Array.prototype.at`; the generated code uses none of them (the tests lint for
them, because a newer local Node would accept them silently).

The harness is NOT strict-mode: learner code is, like LeetCode's, sloppy-mode
JavaScript, and strict mode would turn an undeclared assignment into a
runtime error the learner never asked for.

Integers travel as JavaScript numbers, which are exact only within
+-(2^53 - 1): the reader REFUSES anything outside that range rather than
rounding it, and `int64` is supported for JavaScript only when the spec's
constraints keep every value inside it. `bigint` is not mapped yet.
"""

from groups.canonical import kinds as k
from groups.canonical import types as t
from groups.canonical.bindings import mangle, ordered_dependencies, types_used

NAME = "javascript"

PRELUDE = r"""function TreeNode(val, left, right) {
    this.val = (val === undefined ? 0 : val);
    this.left = (left === undefined ? null : left);
    this.right = (right === undefined ? null : right);
}

function ListNode(val, next) {
    this.val = (val === undefined ? 0 : val);
    this.next = (next === undefined ? null : next);
}

function SparklmTypeError(message) {
    this.message = message;
}

function SparklmReader(text) {
    this.text = text;
    this.pos = 0;
}

SparklmReader.prototype.token = function () {
    var text = this.text, pos = this.pos;
    while (pos < text.length && ' \t\r\n'.indexOf(text[pos]) >= 0) { pos++; }
    var start = pos;
    while (pos < text.length && ' \t\r\n'.indexOf(text[pos]) < 0) { pos++; }
    if (start === pos) { throw new Error('unexpected end of input'); }
    this.pos = pos;
    return text.substring(start, pos);
};

SparklmReader.prototype.count = function () {
    var raw = this.token();
    if (!/^(0|[1-9][0-9]*)$/.test(raw)) { throw new Error('bad count'); }
    return Number(raw);
};

SparklmReader.prototype.raw = function (length) {
    if (this.pos >= this.text.length || this.text[this.pos] !== ' ') {
        throw new Error('string length must be followed by one space');
    }
    var start = this.pos + 1, end = start + length;
    if (end > this.text.length) { throw new Error('string too short'); }
    this.pos = end;
    return this.text.substring(start, end);
};

function sparklm_int(token, low, high) {
    if (!/^(0|-?[1-9][0-9]*)$/.test(token)) { throw new Error('bad integer'); }
    var value = Number(token);
    if (!Number.isSafeInteger(value)) {
        throw new Error('integer beyond the safe range of a JavaScript number');
    }
    if (value < low || value > high) { throw new Error('integer out of range'); }
    return value;
}

function sparklm_check_int(value, low, high) {
    if (typeof value !== 'number' || !Number.isInteger(value)) {
        throw new SparklmTypeError('expected an integer');
    }
    if (!Number.isSafeInteger(value) || value < low || value > high) {
        throw new SparklmTypeError('integer out of range');
    }
    return String(value);
}

function sparklm_float(token) {
    if (!/^-?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][-+]?[0-9]+)?$/.test(token)) {
        throw new Error('bad float');
    }
    var value = Number(token);
    if (!isFinite(value)) { throw new Error('bad float'); }
    return value;
}

function sparklm_check_float(value) {
    if (typeof value !== 'number' || !isFinite(value)) {
        throw new SparklmTypeError('expected a finite number');
    }
    return Object.is(value, -0) ? '-0' : String(value);
}

function sparklm_check_string(value) {
    if (typeof value !== 'string') { throw new SparklmTypeError('expected a string'); }
    for (var i = 0; i < value.length; i++) {
        var code = value.charCodeAt(i);
        if (code < 32 || code > 126) {
            throw new SparklmTypeError('non-printable-ASCII character');
        }
    }
    return value.length + ' ' + value;
}

function sparklm_tree_from_levels(levels) {
    if (levels.length === 0) { return null; }
    var root = new TreeNode(levels[0]);
    var queue = [root], head = 0, i = 1;
    while (i < levels.length) {
        var node = queue[head++];
        if (levels[i] !== null) { node.left = new TreeNode(levels[i]); queue.push(node.left); }
        i++;
        if (i < levels.length && levels[i] !== null) {
            node.right = new TreeNode(levels[i]); queue.push(node.right);
        }
        i++;
    }
    return root;
}

function sparklm_tree_to_levels(root) {
    var levels = [], queue = [root], head = 0, seen = 0;
    while (head < queue.length) {
        var node = queue[head++];
        if (node === null || node === undefined) { levels.push(null); continue; }
        if (++seen > 1000000) { throw new SparklmTypeError('tree too large or cyclic'); }
        levels.push(node.val);
        queue.push(node.left === undefined ? null : node.left);
        queue.push(node.right === undefined ? null : node.right);
    }
    while (levels.length > 0 && levels[levels.length - 1] === null) { levels.pop(); }
    return levels;
}

function sparklm_list_from_values(values) {
    var head = null;
    for (var i = values.length - 1; i >= 0; i--) { head = new ListNode(values[i], head); }
    return head;
}

function sparklm_list_to_values(head) {
    var values = [];
    while (head !== null && head !== undefined) {
        values.push(head.val);
        if (values.length > 1000000) {
            throw new SparklmTypeError('linked list too long or cyclic');
        }
        head = head.next;
    }
    return values;
}

function sparklm_emit(payload) {
    process.stdout.write('\n@@SPARKLM_RESULT@@\n' + payload + '\n');
}

function sparklm_stdin() {
    return require('fs').readFileSync(0, 'utf8');
}
"""

_RANGES = {"int32": ("-2147483648", "2147483647"),
           "int64": ("-9007199254740991", "9007199254740991")}


def _codec(ctype):
    m = mangle(ctype)
    r = [f"function sparklm_read_{m}(r) {{"]
    w = [f"function sparklm_write_{m}(v, out) {{"]
    if isinstance(ctype, t.Bool):
        r += ["    var token = r.token();",
              "    if (token !== '0' && token !== '1') { throw new Error('bad bool'); }",
              "    return token === '1';"]
        w += ["    if (typeof v !== 'boolean') { throw new SparklmTypeError('expected a boolean'); }",
              "    out.push(v ? '1' : '0');"]
    elif isinstance(ctype, (t.Int32, t.Int64)):
        low, high = _RANGES[ctype.name]
        r += [f"    return sparklm_int(r.token(), {low}, {high});"]
        w += [f"    out.push(sparklm_check_int(v, {low}, {high}));"]
    elif isinstance(ctype, t.Float64):
        r += ["    return sparklm_float(r.token());"]
        w += ["    out.push(sparklm_check_float(v));"]
    elif isinstance(ctype, t.String):
        r += ["    return r.raw(r.count());"]
        w += ["    out.push(sparklm_check_string(v));"]
    elif isinstance(ctype, t.Tree):
        e = mangle(ctype.element)
        r += ["    var n = r.count(), levels = [];",
              "    for (var i = 0; i < n; i++) {",
              "        var token = r.token();",
              "        levels.push(token === 'N' ? null : sparklm_int(token, -2147483648, 2147483647));",
              "    }",
              "    return sparklm_tree_from_levels(levels);"]
        w += ["    if (v !== null && v !== undefined && !(v instanceof TreeNode) &&",
              "            typeof v.val === 'undefined') {",
              "        throw new SparklmTypeError('expected a TreeNode');",
              "    }",
              "    var levels = sparklm_tree_to_levels(v === undefined ? null : v);",
              "    out.push(String(levels.length));",
              "    for (var i = 0; i < levels.length; i++) {",
              "        if (levels[i] === null) { out.push('N'); }",
              f"        else {{ sparklm_write_{e}(levels[i], out); }}",
              "    }"]
    elif isinstance(ctype, t.LinkedList):
        e = mangle(ctype.element)
        r += ["    var n = r.count(), values = [];",
              f"    for (var i = 0; i < n; i++) {{ values.push(sparklm_read_{e}(r)); }}",
              "    return sparklm_list_from_values(values);"]
        w += ["    var values = sparklm_list_to_values(v === undefined ? null : v);",
              "    out.push(String(values.length));",
              f"    for (var i = 0; i < values.length; i++) {{ sparklm_write_{e}(values[i], out); }}"]
    elif isinstance(ctype, t.ListOf):
        e = mangle(ctype.element)
        r += ["    var n = r.count(), value = [];",
              f"    for (var i = 0; i < n; i++) {{ value.push(sparklm_read_{e}(r)); }}"]
        if isinstance(ctype, t.FixedList):
            r += [f"    if (value.length !== {ctype.length}) {{ throw new Error('wrong fixed length'); }}"]
        r += ["    return value;"]
        w += ["    if (!Array.isArray(v)) { throw new SparklmTypeError('expected an array'); }"]
        if isinstance(ctype, t.FixedList):
            w += [f"    if (v.length !== {ctype.length}) {{ throw new SparklmTypeError('wrong fixed length'); }}"]
        w += ["    out.push(String(v.length));",
              f"    for (var i = 0; i < v.length; i++) {{ sparklm_write_{e}(v[i], out); }}"]
    elif isinstance(ctype, t.Nullable):
        e = mangle(ctype.inner)
        r += ["    var marker = r.token();",
              "    if (marker === 'N') { return null; }",
              "    if (marker !== 'V') { throw new Error('bad nullable marker'); }",
              f"    return sparklm_read_{e}(r);"]
        w += ["    if (v === null || v === undefined) { out.push('N'); return; }",
              "    out.push('V');",
              f"    sparklm_write_{e}(v, out);"]
    else:
        raise ValueError(f"no JavaScript codec for {ctype.dsl()}")
    return "\n".join(r + ["}"]) + "\n\n" + "\n".join(w + ["}"]) + "\n"


def codec(ctypes):
    return "\n".join(_codec(c) for c in ordered_dependencies(ctypes))


def jsdoc(ctype):
    if isinstance(ctype, t.Bool):
        return "boolean"
    if isinstance(ctype, (t.Int32, t.Int64, t.Float64)):
        return "number"
    if isinstance(ctype, t.String):
        return "string"
    if isinstance(ctype, t.Tree):
        return "TreeNode"
    if isinstance(ctype, t.LinkedList):
        return "ListNode"
    if isinstance(ctype, t.ListOf):
        return f"{jsdoc(ctype.element)}[]"
    if isinstance(ctype, t.Nullable):
        return f"({jsdoc(ctype.inner)}|null)"
    raise ValueError(ctype.dsl())


def _method(signature, indent="    "):
    doc = [f"{indent}/**"]
    doc += [f"{indent} * @param {{{jsdoc(p.ctype)}}} {p.name}"
            for p in signature.params]
    doc.append(f"{indent} * @return {{"
               f"{'void' if signature.returns is None else jsdoc(signature.returns)}}}")
    doc.append(f"{indent} */")
    params = ", ".join(p.name for p in signature.params)
    return "\n".join(doc) + f"\n{indent}{signature.name}({params}) {{\n\n{indent}}}\n"


def starter(kind):
    if isinstance(kind, k.IoStreamKind):
        return ("const data = require('fs').readFileSync(0, 'utf8')"
                ".split(/\\s+/).filter(Boolean);\n")
    if isinstance(kind, k.OperationsKind):
        ctor = ", ".join(p.name for p in kind.constructor)
        body = f"class {kind.class_name} {{\n    constructor({ctor}) {{\n\n    }}\n"
        for method in kind.methods:
            body += "\n" + _method(method)
        return body + "}\n"
    return "class Solution {\n" + _method(kind.signature) + "}\n"


def _main_function(kind):
    sig = kind.signature
    lines = ["(function () {",
             "    var r = new SparklmReader(sparklm_stdin());"]
    for i, p in enumerate(sig.params):
        lines.append(f"    var a{i} = sparklm_read_{mangle(p.ctype)}(r);")
    args = ", ".join(f"a{i}" for i in range(len(sig.params)))
    lines += [f"    var result = new Solution().{sig.name}({args});",
              "    var out = [], payload;",
              "    try {"]
    if isinstance(kind, k.InPlaceKind):
        index = [p.name for p in sig.params].index(kind.graded_param)
        graded = mangle(kind.graded_type)
        if kind.prefix_from_return:
            lines += [f"        if (typeof result !== 'number' || !Number.isInteger(result) || result < 0 || result > a{index}.length) {{",
                      "            throw new SparklmTypeError('bad prefix length');",
                      "        }",
                      f"        sparklm_write_{graded}(a{index}.slice(0, result), out);"]
        else:
            lines.append(f"        sparklm_write_{graded}(a{index}, out);")
    else:
        lines.append(f"        sparklm_write_{mangle(sig.returns)}(result, out);")
    lines += ["        payload = out.join(' ');",
              "    } catch (e) {",
              "        if (e instanceof SparklmTypeError) { payload = 'TYPE_ERROR'; } else { throw e; }",
              "    }",
              "    sparklm_emit(payload);",
              "})();"]
    return "\n".join(lines) + "\n"


def _main_operations(kind):
    lines = ["(function () {",
             "    var r = new SparklmReader(sparklm_stdin());"]
    ctor = []
    for i, p in enumerate(kind.constructor):
        lines.append(f"    var c{i} = sparklm_read_{mangle(p.ctype)}(r);")
        ctor.append(f"c{i}")
    lines += [f"    var obj = new {kind.class_name}({', '.join(ctor)});",
              "    var calls = r.count(), out = [String(calls)], failed = false;",
              "    for (var call = 0; call < calls; call++) {",
              "        var name = r.raw(r.count());",
              "        switch (name) {"]
    for method in kind.methods:
        lines.append(f"        case {method.name!r}: {{")
        args = []
        for i, p in enumerate(method.params):
            lines.append(f"            var m{i} = sparklm_read_{mangle(p.ctype)}(r);")
            args.append(f"m{i}")
        call = f"obj.{method.name}({', '.join(args)})"
        if method.returns is None:
            lines += [f"            {call};", "            out.push('N');"]
        else:
            ret = method.returns
            inner = ret.inner if isinstance(ret, t.Nullable) else ret
            nullable = "true" if isinstance(ret, t.Nullable) else "false"
            lines += [f"            var value = {call};",
                      f"            if ((value === null || value === undefined) && {nullable}) {{ out.push('N'); }}",
                      "            else {",
                      "                try {",
                      "                    var part = [];",
                      f"                    sparklm_write_{mangle(inner)}(value, part);",
                      "                    out.push('V');",
                      "                    for (var j = 0; j < part.length; j++) { out.push(part[j]); }",
                      "                } catch (e) {",
                      "                    if (e instanceof SparklmTypeError) { failed = true; } else { throw e; }",
                      "                }",
                      "            }"]
        lines += ["            break;", "        }"]
    lines += ["        default:",
              "            throw new Error('unknown method ' + name);",
              "        }",
              "    }",
              "    sparklm_emit(failed ? 'TYPE_ERROR' : out.join(' '));",
              "})();"]
    return "\n".join(lines) + "\n"


def harness(kind):
    if isinstance(kind, k.IoStreamKind):
        return "{user_code}"
    used = types_used(kind)
    main = _main_operations(kind) if isinstance(kind, k.OperationsKind) \
        else _main_function(kind)
    return PRELUDE + "\n" + codec(used) + "\n{user_code}\n\n" + main


def roundtrip_driver(ctypes):
    lines = ["(function () {",
             "    var r = new SparklmReader(sparklm_stdin()), out = [];",
             "    while (true) {",
             "        var index;",
             "        try { index = r.count(); } catch (e) { break; }",
             "        out.push(String(index));",
             "        switch (index) {"]
    for i, ctype in enumerate(ctypes):
        m = mangle(ctype)
        lines.append(f"        case {i}: sparklm_write_{m}(sparklm_read_{m}(r), out); break;")
    lines += ["        default: throw new Error('unknown type index');",
              "        }",
              "    }",
              "    process.stdout.write(out.join(' ') + '\\n');",
              "})();"]
    return PRELUDE + "\n" + codec(ctypes) + "\n" + "\n".join(lines) + "\n"
