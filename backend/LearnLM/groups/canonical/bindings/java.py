"""
The Java binding (D-core Phase 2). Target: OpenJDK 13.0.1 (Judge0 id 62).

Everything generated compiles under `javac --release 13`, which the tests use
so that a newer local JDK cannot hide an API the target lacks (records,
`Stream.toList`, pattern matching, text blocks).

The harness calls the learner's method DIRECTLY — no reflection — so a
signature that does not match the canonical one is a compile error the
learner sees, not a silent mis-binding (the v1 harness bound only five types
by reflection and threw for every other).

Floating-point output is `%.17g` (Locale.ROOT): 17 significant digits always
round-trip a double, independent of the JDK's `Double.toString`, which
changed in JDK 19 (JDK-4511638).
"""

from groups.canonical import kinds as k
from groups.canonical import types as t
from groups.canonical.bindings import mangle, ordered_dependencies, types_used

NAME = "java"

IMPORTS = """import java.util.*;
import java.util.function.*;
import java.util.stream.*;
import java.io.*;
import java.math.*;
import java.nio.charset.StandardCharsets;
"""

STRUCTURES = """class TreeNode {
    int val;
    TreeNode left;
    TreeNode right;
    TreeNode() {}
    TreeNode(int val) { this.val = val; }
    TreeNode(int val, TreeNode left, TreeNode right) {
        this.val = val;
        this.left = left;
        this.right = right;
    }
}

class ListNode {
    int val;
    ListNode next;
    ListNode() {}
    ListNode(int val) { this.val = val; }
    ListNode(int val, ListNode next) { this.val = val; this.next = next; }
}
"""

RUNTIME = r"""    static final class SparklmTypeError extends RuntimeException {
        SparklmTypeError(String message) { super(message); }
    }

    static String sparklmText;
    static int sparklmPos;

    static byte[] sparklmReadAll(InputStream in) throws IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        byte[] chunk = new byte[65536];
        int n;
        while ((n = in.read(chunk)) > 0) { buffer.write(chunk, 0, n); }
        return buffer.toByteArray();
    }

    static String sparklmToken() {
        int pos = sparklmPos;
        while (pos < sparklmText.length() && " \t\r\n".indexOf(sparklmText.charAt(pos)) >= 0) { pos++; }
        int start = pos;
        while (pos < sparklmText.length() && " \t\r\n".indexOf(sparklmText.charAt(pos)) < 0) { pos++; }
        if (start == pos) { throw new IllegalStateException("unexpected end of input"); }
        sparklmPos = pos;
        return sparklmText.substring(start, pos);
    }

    static boolean sparklmAtEnd() {
        int pos = sparklmPos;
        while (pos < sparklmText.length() && " \t\r\n".indexOf(sparklmText.charAt(pos)) >= 0) { pos++; }
        return pos >= sparklmText.length();
    }

    static int sparklmCount() {
        String raw = sparklmToken();
        if (!raw.matches("0|[1-9][0-9]*")) { throw new IllegalStateException("bad count"); }
        return Integer.parseInt(raw);
    }

    static String sparklmRaw(int length) {
        if (sparklmPos >= sparklmText.length() || sparklmText.charAt(sparklmPos) != ' ') {
            throw new IllegalStateException("string length must be followed by one space");
        }
        int start = sparklmPos + 1;
        int end = start + length;
        if (end > sparklmText.length()) { throw new IllegalStateException("string too short"); }
        sparklmPos = end;
        return sparklmText.substring(start, end);
    }

    static String sparklmIntToken() {
        String token = sparklmToken();
        if (!token.matches("0|-?[1-9][0-9]*")) { throw new IllegalStateException("bad integer"); }
        return token;
    }

    static String sparklmFloatText(double value) {
        if (Double.isNaN(value) || Double.isInfinite(value)) { throw new SparklmTypeError("not finite"); }
        return String.format(Locale.ROOT, "%.17g", value);
    }

    static String sparklmStringText(String value) {
        if (value == null) { throw new SparklmTypeError("null string"); }
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            if (c < 32 || c > 126) { throw new SparklmTypeError("non-printable-ASCII character"); }
        }
        return value.length() + " " + value;
    }

    static TreeNode sparklmTreeFromLevels(List<Integer> levels) {
        if (levels.isEmpty()) { return null; }
        TreeNode root = new TreeNode(levels.get(0));
        List<TreeNode> queue = new ArrayList<>();
        queue.add(root);
        int head = 0, i = 1;
        while (i < levels.size()) {
            TreeNode node = queue.get(head++);
            if (levels.get(i) != null) { node.left = new TreeNode(levels.get(i)); queue.add(node.left); }
            i++;
            if (i < levels.size() && levels.get(i) != null) {
                node.right = new TreeNode(levels.get(i)); queue.add(node.right);
            }
            i++;
        }
        return root;
    }

    static List<Integer> sparklmTreeToLevels(TreeNode root) {
        List<Integer> levels = new ArrayList<>();
        List<TreeNode> queue = new ArrayList<>();
        queue.add(root);
        int head = 0, seen = 0;
        while (head < queue.size()) {
            TreeNode node = queue.get(head++);
            if (node == null) { levels.add(null); continue; }
            if (++seen > 1000000) { throw new SparklmTypeError("tree too large or cyclic"); }
            levels.add(node.val);
            queue.add(node.left);
            queue.add(node.right);
        }
        while (!levels.isEmpty() && levels.get(levels.size() - 1) == null) { levels.remove(levels.size() - 1); }
        return levels;
    }

    static void sparklmEmit(String payload) {
        System.out.print("\n@@SPARKLM_RESULT@@\n" + payload + "\n");
        System.out.flush();
    }

    static void sparklmLoad() throws IOException {
        sparklmText = new String(sparklmReadAll(System.in), StandardCharsets.ISO_8859_1);
        sparklmPos = 0;
    }
"""

_BOXED = {"bool": "Boolean", "int32": "Integer", "int64": "Long",
          "float64": "Double", "string": "String", "bigint": "BigInteger"}
_PRIMITIVE = {"bool": "boolean", "int32": "int", "int64": "long",
              "float64": "double", "string": "String", "bigint": "BigInteger"}
_DEFAULTS = {"boolean": "false", "int": "0", "long": "0L", "double": "0.0",
             "String": "\"\"", "BigInteger": "BigInteger.ZERO"}


def jtype(ctype):
    if isinstance(ctype, t.Tree):
        return "TreeNode"
    if isinstance(ctype, t.LinkedList):
        return "ListNode"
    if isinstance(ctype, t.ListOf):
        return jtype(ctype.element) + "[]"
    if isinstance(ctype, t.Nullable):
        return _BOXED[ctype.inner.name]
    return _PRIMITIVE[ctype.name]


def _new_array(element_jtype, size):
    base = element_jtype.replace("[]", "")
    dims = element_jtype.count("[]")
    return f"new {base}[{size}]" + "[]" * dims


def default_value(ctype):
    j = jtype(ctype)
    if j.endswith("[]"):
        return _new_array(j[:-2], "0")
    return _DEFAULTS.get(j, "null")


def _codec(ctype):
    m = mangle(ctype)
    j = jtype(ctype)
    r = [f"    static {j} read_{m}() {{"]
    w = [f"    static void write_{m}({j} v, List<String> out) {{"]
    if isinstance(ctype, t.Bool):
        r += ["        String token = sparklmToken();",
              "        if (!token.equals(\"0\") && !token.equals(\"1\")) { throw new IllegalStateException(\"bad bool\"); }",
              "        return token.equals(\"1\");"]
        w += ["        out.add(v ? \"1\" : \"0\");"]
    elif isinstance(ctype, t.Int32):
        r += ["        return Integer.parseInt(sparklmIntToken());"]
        w += ["        out.add(Integer.toString(v));"]
    elif isinstance(ctype, t.Int64):
        r += ["        return Long.parseLong(sparklmIntToken());"]
        w += ["        out.add(Long.toString(v));"]
    elif isinstance(ctype, t.BigInt):
        r += ["        return new BigInteger(sparklmIntToken());"]
        w += ["        if (v == null) { throw new SparklmTypeError(\"null integer\"); }",
              "        out.add(v.toString());"]
    elif isinstance(ctype, t.Float64):
        r += ["        String token = sparklmToken();",
              "        if (!token.matches(\"-?([0-9]+(\\\\.[0-9]*)?|\\\\.[0-9]+)([eE][-+]?[0-9]+)?\")) { throw new IllegalStateException(\"bad float\"); }",
              "        double value = Double.parseDouble(token);",
              "        if (Double.isInfinite(value)) { throw new IllegalStateException(\"bad float\"); }",
              "        return value;"]
        w += ["        out.add(sparklmFloatText(v));"]
    elif isinstance(ctype, t.String):
        r += ["        return sparklmRaw(sparklmCount());"]
        w += ["        out.add(sparklmStringText(v));"]
    elif isinstance(ctype, t.Tree):
        r += ["        int n = sparklmCount();",
              "        List<Integer> levels = new ArrayList<>();",
              "        for (int i = 0; i < n; i++) {",
              "            String token = sparklmToken();",
              "            if (token.equals(\"N\")) { levels.add(null); }",
              "            else {",
              "                if (!token.matches(\"0|-?[1-9][0-9]*\")) { throw new IllegalStateException(\"bad tree value\"); }",
              "                levels.add(Integer.parseInt(token));",
              "            }",
              "        }",
              "        return sparklmTreeFromLevels(levels);"]
        w += ["        List<Integer> levels = sparklmTreeToLevels(v);",
              "        out.add(Integer.toString(levels.size()));",
              "        for (Integer item : levels) { out.add(item == null ? \"N\" : Integer.toString(item)); }"]
    elif isinstance(ctype, t.LinkedList):
        r += ["        int n = sparklmCount();",
              "        ListNode dummy = new ListNode(0), tail = dummy;",
              "        for (int i = 0; i < n; i++) { tail.next = new ListNode(read_int32()); tail = tail.next; }",
              "        return dummy.next;"]
        w += ["        List<String> values = new ArrayList<>();",
              "        int count = 0;",
              "        for (ListNode node = v; node != null; node = node.next) {",
              "            if (++count > 1000000) { throw new SparklmTypeError(\"linked list too long or cyclic\"); }",
              "            values.add(Integer.toString(node.val));",
              "        }",
              "        out.add(Integer.toString(count));",
              "        out.addAll(values);"]
    elif isinstance(ctype, t.ListOf):
        e = mangle(ctype.element)
        ej = jtype(ctype.element)
        r += ["        int n = sparklmCount();",
              f"        {j} value = {_new_array(ej, 'n')};",
              f"        for (int i = 0; i < n; i++) {{ value[i] = read_{e}(); }}"]
        if isinstance(ctype, t.FixedList):
            r += [f"        if (n != {ctype.length}) {{ throw new IllegalStateException(\"wrong fixed length\"); }}"]
        r += ["        return value;"]
        w += ["        if (v == null) { throw new SparklmTypeError(\"null array\"); }"]
        if isinstance(ctype, t.FixedList):
            w += [f"        if (v.length != {ctype.length}) {{ throw new SparklmTypeError(\"wrong fixed length\"); }}"]
        w += ["        out.add(Integer.toString(v.length));",
              f"        for (int i = 0; i < v.length; i++) {{ write_{e}(v[i], out); }}"]
    elif isinstance(ctype, t.Nullable):
        e = mangle(ctype.inner)
        r += ["        String marker = sparklmToken();",
              "        if (marker.equals(\"N\")) { return null; }",
              "        if (!marker.equals(\"V\")) { throw new IllegalStateException(\"bad nullable marker\"); }",
              f"        return read_{e}();"]
        w += ["        if (v == null) { out.add(\"N\"); return; }",
              "        out.add(\"V\");",
              f"        write_{e}(v, out);"]
    else:
        raise ValueError(f"no Java codec for {ctype.dsl()}")
    return "\n".join(r + ["    }"]) + "\n\n" + "\n".join(w + ["    }"]) + "\n"


def codec(ctypes):
    needed = list(ctypes)
    if any(isinstance(c, t.LinkedList) for c in needed):
        needed.append(t.Int32())         # the list reader uses read_int32
    return "\n".join(_codec(c) for c in ordered_dependencies(needed))


def _structures_comment(kind):
    used = {type(c) for c in types_used(kind)}
    lines = []
    if t.Tree in used:
        lines += ["/**", " * class TreeNode {", " *     int val;",
                  " *     TreeNode left;", " *     TreeNode right;",
                  " *     TreeNode(int val) { this.val = val; }", " * }",
                  " */"]
    if t.LinkedList in used:
        lines += ["/**", " * class ListNode {", " *     int val;",
                  " *     ListNode next;",
                  " *     ListNode(int val) { this.val = val; }", " * }",
                  " */"]
    return ("\n".join(lines) + "\n") if lines else ""


def _method(signature, indent="    ", public=True):
    params = ", ".join(f"{jtype(p.ctype)} {p.name}" for p in signature.params)
    returns = "void" if signature.returns is None else jtype(signature.returns)
    body = "" if signature.returns is None else \
        f"{indent}    return {default_value(signature.returns)};\n"
    return (f"{indent}{'public ' if public else ''}{returns} "
            f"{signature.name}({params}) {{\n{body}{indent}}}\n")


def starter(kind):
    if isinstance(kind, k.IoStreamKind):
        return ("import java.util.*;\nimport java.io.*;\n\n"
                "public class Main {\n"
                "    public static void main(String[] args) throws IOException {\n"
                "        BufferedReader in = new BufferedReader(new InputStreamReader(System.in));\n"
                "    }\n}\n")
    head = _structures_comment(kind)
    if isinstance(kind, k.OperationsKind):
        ctor = ", ".join(f"{jtype(p.ctype)} {p.name}" for p in kind.constructor)
        body = (f"class {kind.class_name} {{\n"
                f"    public {kind.class_name}({ctor}) {{\n    }}\n")
        for method in kind.methods:
            body += "\n" + _method(method)
        return head + body + "}\n"
    return head + "class Solution {\n" + _method(kind.signature) + "}\n"


def _main_function(kind):
    sig = kind.signature
    lines = ["    public static void main(String[] args) throws IOException {",
             "        sparklmLoad();"]
    for i, p in enumerate(sig.params):
        lines.append(f"        {jtype(p.ctype)} a{i} = read_{mangle(p.ctype)}();")
    args = ", ".join(f"a{i}" for i in range(len(sig.params)))
    call = f"new Solution().{sig.name}({args})"
    if sig.returns is None:
        lines.append(f"        {call};")
    else:
        lines.append(f"        {jtype(sig.returns)} result = {call};")
    lines += ["        List<String> out = new ArrayList<>();",
              "        String payload;",
              "        try {"]
    if isinstance(kind, k.InPlaceKind):
        index = [p.name for p in sig.params].index(kind.graded_param)
        graded = mangle(kind.graded_type)
        if kind.prefix_from_return:
            lines += [f"            if (result < 0 || result > a{index}.length) {{ throw new SparklmTypeError(\"bad prefix length\"); }}",
                      f"            write_{graded}(Arrays.copyOf(a{index}, result), out);"]
        else:
            lines.append(f"            write_{graded}(a{index}, out);")
    else:
        lines.append(f"            write_{mangle(sig.returns)}(result, out);")
    lines += ["            payload = String.join(\" \", out);",
              "        } catch (SparklmTypeError e) {",
              "            payload = \"TYPE_ERROR\";",
              "        }",
              "        sparklmEmit(payload);",
              "    }"]
    return "\n".join(lines) + "\n"


def _main_operations(kind):
    lines = ["    public static void main(String[] args) throws IOException {",
             "        sparklmLoad();"]
    ctor = []
    for i, p in enumerate(kind.constructor):
        lines.append(f"        {jtype(p.ctype)} c{i} = read_{mangle(p.ctype)}();")
        ctor.append(f"c{i}")
    lines += [f"        {kind.class_name} obj = new {kind.class_name}({', '.join(ctor)});",
              "        int calls = sparklmCount();",
              "        List<String> out = new ArrayList<>();",
              "        out.add(Integer.toString(calls));",
              "        boolean failed = false;",
              "        for (int call = 0; call < calls; call++) {",
              "            String name = sparklmRaw(sparklmCount());",
              "            switch (name) {"]
    for method in kind.methods:
        lines.append(f"                case \"{method.name}\": {{")
        args = []
        for i, p in enumerate(method.params):
            lines.append(f"                    {jtype(p.ctype)} m{i} = read_{mangle(p.ctype)}();")
            args.append(f"m{i}")
        call = f"obj.{method.name}({', '.join(args)})"
        if method.returns is None:
            lines += [f"                    {call};", "                    out.add(\"N\");"]
        else:
            ret = method.returns
            inner = ret.inner if isinstance(ret, t.Nullable) else ret
            lines.append(f"                    {jtype(ret)} value = {call};")
            if isinstance(ret, t.Nullable):
                lines.append("                    if (value == null) { out.add(\"N\"); break; }")
            lines += ["                    try {",
                      "                        List<String> part = new ArrayList<>();",
                      f"                        write_{mangle(inner)}(value, part);",
                      "                        out.add(\"V\");",
                      "                        out.addAll(part);",
                      "                    } catch (SparklmTypeError e) {",
                      "                        failed = true;",
                      "                    }"]
        lines += ["                    break;", "                }"]
    lines += ["                default:",
              "                    throw new IllegalStateException(\"unknown method \" + name);",
              "            }",
              "        }",
              "        sparklmEmit(failed ? \"TYPE_ERROR\" : String.join(\" \", out));",
              "    }"]
    return "\n".join(lines) + "\n"


def _program(body_codec, main):
    return ("public class Main {\n" + RUNTIME + "\n" + body_codec + "\n"
            + main + "}\n")


def harness(kind):
    """`{user_code}` is the learner's code with its imports removed (the
    grader strips Java imports before wrapping, as it always has)."""
    if isinstance(kind, k.IoStreamKind):
        return "{user_code}"
    used = types_used(kind)
    main = _main_operations(kind) if isinstance(kind, k.OperationsKind) \
        else _main_function(kind)
    return (IMPORTS + "\n" + STRUCTURES + "\n{user_code}\n\n"
            + _program(codec(used), main))


def roundtrip_driver(ctypes):
    lines = ["    public static void main(String[] args) throws IOException {",
             "        sparklmLoad();",
             "        List<String> out = new ArrayList<>();",
             "        while (!sparklmAtEnd()) {",
             "            int index = sparklmCount();",
             "            out.add(Integer.toString(index));",
             "            switch (index) {"]
    for i, ctype in enumerate(ctypes):
        m = mangle(ctype)
        lines.append(f"                case {i}: write_{m}(read_{m}(), out); break;")
    lines += ["                default: throw new IllegalStateException(\"unknown type index\");",
              "            }",
              "        }",
              "        System.out.print(String.join(\" \", out) + \"\\n\");",
              "    }"]
    return (IMPORTS + "\n" + STRUCTURES + "\n"
            + _program(codec(ctypes), "\n".join(lines) + "\n"))
