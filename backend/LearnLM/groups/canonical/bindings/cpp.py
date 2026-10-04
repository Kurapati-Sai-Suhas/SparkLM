"""
The C++ binding (D-core Phase 2). Target: GCC 9.2.0 with its DEFAULT dialect,
gnu++14, and NO compiler options sent (Judge0 id 54: `g++ %s main.cpp`).

The dialect is explicit because it decides the contract: C++17's
`std::optional` does not exist under gnu++14, so `nullable<T>` is
UNSUPPORTED in C++ rather than mapped to a pointer or a sentinel. The local
tests compile with `-std=gnu++14` so a newer local GCC cannot hide that.

LeetCode's C++ environment provides `using namespace std;` and the standard
headers, and learner code is written against it; the harness does the same
before the learner's code, and uses fully qualified names itself.
"""

from groups.canonical import kinds as k
from groups.canonical import types as t
from groups.canonical.bindings import mangle, ordered_dependencies, types_used

NAME = "cpp"

PRELUDE = r"""#include <bits/stdc++.h>
using namespace std;

struct TreeNode {
    int val;
    TreeNode *left;
    TreeNode *right;
    TreeNode() : val(0), left(nullptr), right(nullptr) {}
    TreeNode(int x) : val(x), left(nullptr), right(nullptr) {}
    TreeNode(int x, TreeNode *left, TreeNode *right) : val(x), left(left), right(right) {}
};

struct ListNode {
    int val;
    ListNode *next;
    ListNode() : val(0), next(nullptr) {}
    ListNode(int x) : val(x), next(nullptr) {}
    ListNode(int x, ListNode *next) : val(x), next(next) {}
};
"""

RUNTIME = r"""
namespace sparklm {

struct TypeError {};

static std::string text;
static std::size_t pos = 0;
static std::vector<std::string> out;
static bool type_error = false;

[[noreturn]] static void die(const char *message) {
    std::fprintf(stderr, "sparklm harness: %s\n", message);
    std::exit(3);
}

static void load() {
    std::ostringstream buffer;
    buffer << std::cin.rdbuf();
    text = buffer.str();
    pos = 0;
}

static bool is_space(char c) { return c == ' ' || c == '\t' || c == '\r' || c == '\n'; }

static bool at_end() {
    std::size_t p = pos;
    while (p < text.size() && is_space(text[p])) p++;
    return p >= text.size();
}

static std::string token() {
    while (pos < text.size() && is_space(text[pos])) pos++;
    std::size_t start = pos;
    while (pos < text.size() && !is_space(text[pos])) pos++;
    if (start == pos) die("unexpected end of input");
    return text.substr(start, pos - start);
}

static bool valid_int(const std::string &s) {
    if (s == "0") return true;
    std::size_t i = (!s.empty() && s[0] == '-') ? 1 : 0;
    if (i >= s.size() || s[i] < '1' || s[i] > '9') return false;
    for (std::size_t j = i + 1; j < s.size(); j++) if (s[j] < '0' || s[j] > '9') return false;
    return true;
}

static long long read_ll(long long low, long long high) {
    std::string s = token();
    if (!valid_int(s)) die("bad integer");
    errno = 0;
    char *end = nullptr;
    long long value = std::strtoll(s.c_str(), &end, 10);
    if (errno == ERANGE || *end != '\0' || value < low || value > high) die("integer out of range");
    return value;
}

static int count() {
    std::string s = token();
    if (!(s == "0" || (s[0] >= '1' && s[0] <= '9'))) die("bad count");
    for (char c : s) if (c < '0' || c > '9') die("bad count");
    if (s.size() > 9) die("count too large");
    return std::atoi(s.c_str());
}

static std::string raw(int length) {
    if (pos >= text.size() || text[pos] != ' ') die("string length must be followed by one space");
    std::size_t start = pos + 1;
    if (start + static_cast<std::size_t>(length) > text.size()) die("string too short");
    pos = start + static_cast<std::size_t>(length);
    return text.substr(start, static_cast<std::size_t>(length));
}

static void put(const std::string &token_text) { out.push_back(token_text); }

static std::string float_text(double value) {
    if (!std::isfinite(value)) throw TypeError();
    char buffer[64];
    std::snprintf(buffer, sizeof buffer, "%.17g", value);
    return buffer;
}

static std::string string_text(const std::string &value) {
    for (unsigned char c : value) if (c < 32 || c > 126) throw TypeError();
    return std::to_string(value.size()) + " " + value;
}

static std::string joined() {
    std::string result;
    for (std::size_t i = 0; i < out.size(); i++) {
        if (i) result += ' ';
        result += out[i];
    }
    return result;
}

static void emit() {
    std::cout << std::flush;
    std::cout << "\n@@SPARKLM_RESULT@@\n" << (type_error ? std::string("TYPE_ERROR") : joined()) << "\n" << std::flush;
}

}  // namespace sparklm
"""

_SCALAR = {"bool": "bool", "int32": "int", "int64": "long long",
           "float64": "double", "string": "std::string"}


def cpp_type(ctype, qualified=True):
    if isinstance(ctype, t.Tree):
        return "TreeNode*"
    if isinstance(ctype, t.LinkedList):
        return "ListNode*"
    if isinstance(ctype, t.ListOf):
        prefix = "std::" if qualified else ""
        return f"{prefix}vector<{cpp_type(ctype.element, qualified)}>"
    name = _SCALAR[ctype.name]
    return name if qualified else name.replace("std::", "")


def _codec(ctype):
    m = mangle(ctype)
    c = cpp_type(ctype)
    r = [f"static {c} read_{m}() {{"]
    w = [f"static void write_{m}(const {c} &v) {{" if not isinstance(
        ctype, (t.Tree, t.LinkedList)) else f"static void write_{m}({c} v) {{"]
    if isinstance(ctype, t.Bool):
        r += ["    std::string s = sparklm::token();",
              "    if (s != \"0\" && s != \"1\") sparklm::die(\"bad bool\");",
              "    return s == \"1\";"]
        w += ["    sparklm::put(v ? \"1\" : \"0\");"]
    elif isinstance(ctype, t.Int32):
        r += ["    return static_cast<int>(sparklm::read_ll(INT_MIN, INT_MAX));"]
        w += ["    sparklm::put(std::to_string(v));"]
    elif isinstance(ctype, t.Int64):
        r += ["    return sparklm::read_ll(LLONG_MIN, LLONG_MAX);"]
        w += ["    sparklm::put(std::to_string(v));"]
    elif isinstance(ctype, t.Float64):
        r += ["    std::string s = sparklm::token();",
              "    char *end = nullptr;",
              "    double value = std::strtod(s.c_str(), &end);",
              "    if (*end != '\\0' || !std::isfinite(value)) sparklm::die(\"bad float\");",
              "    return value;"]
        w += ["    sparklm::put(sparklm::float_text(v));"]
    elif isinstance(ctype, t.String):
        r += ["    return sparklm::raw(sparklm::count());"]
        w += ["    sparklm::put(sparklm::string_text(v));"]
    elif isinstance(ctype, t.Tree):
        r += ["    int n = sparklm::count();",
              "    if (n == 0) return nullptr;",
              "    std::vector<int> present(n), values(n);",
              "    for (int i = 0; i < n; i++) {",
              "        std::string s = sparklm::token();",
              "        if (s == \"N\") { present[i] = 0; continue; }",
              "        if (!sparklm::valid_int(s)) sparklm::die(\"bad tree value\");",
              "        long long value = std::strtoll(s.c_str(), nullptr, 10);",
              "        if (value < INT_MIN || value > INT_MAX) sparklm::die(\"tree value out of range\");",
              "        present[i] = 1;",
              "        values[i] = static_cast<int>(value);",
              "    }",
              "    if (!present[0]) sparklm::die(\"null root\");",
              "    std::vector<TreeNode*> queue;",
              "    TreeNode *root = new TreeNode(values[0]);",
              "    queue.push_back(root);",
              "    std::size_t head = 0;",
              "    int i = 1;",
              "    while (i < n) {",
              "        TreeNode *node = queue[head++];",
              "        if (present[i]) { node->left = new TreeNode(values[i]); queue.push_back(node->left); }",
              "        i++;",
              "        if (i < n && present[i]) { node->right = new TreeNode(values[i]); queue.push_back(node->right); }",
              "        i++;",
              "    }",
              "    return root;"]
        w += ["    std::vector<TreeNode*> queue;",
              "    queue.push_back(v);",
              "    std::size_t head = 0, last = 0, seen = 0;",
              "    while (head < queue.size()) {",
              "        TreeNode *node = queue[head++];",
              "        if (node == nullptr) continue;",
              "        if (++seen > 1000000) throw sparklm::TypeError();",
              "        last = head;",
              "        queue.push_back(node->left);",
              "        queue.push_back(node->right);",
              "    }",
              "    sparklm::put(std::to_string(last));",
              "    for (std::size_t i = 0; i < last; i++) {",
              "        sparklm::put(queue[i] == nullptr ? std::string(\"N\") : std::to_string(queue[i]->val));",
              "    }"]
    elif isinstance(ctype, t.LinkedList):
        r += ["    int n = sparklm::count();",
              "    ListNode dummy;",
              "    ListNode *tail = &dummy;",
              "    for (int i = 0; i < n; i++) {",
              "        tail->next = new ListNode(static_cast<int>(sparklm::read_ll(INT_MIN, INT_MAX)));",
              "        tail = tail->next;",
              "    }",
              "    return dummy.next;"]
        w += ["    std::vector<std::string> values;",
              "    for (ListNode *node = v; node != nullptr; node = node->next) {",
              "        if (values.size() >= 1000000) throw sparklm::TypeError();",
              "        values.push_back(std::to_string(node->val));",
              "    }",
              "    sparklm::put(std::to_string(values.size()));",
              "    for (const std::string &item : values) sparklm::put(item);"]
    elif isinstance(ctype, t.ListOf):
        e = mangle(ctype.element)
        r += ["    int n = sparklm::count();",
              f"    {c} value;",
              "    value.reserve(static_cast<std::size_t>(n));",
              f"    for (int i = 0; i < n; i++) value.push_back(read_{e}());"]
        if isinstance(ctype, t.FixedList):
            r += [f"    if (n != {ctype.length}) sparklm::die(\"wrong fixed length\");"]
        r += ["    return value;"]
        if isinstance(ctype, t.FixedList):
            w += [f"    if (v.size() != {ctype.length}) throw sparklm::TypeError();"]
        w += ["    sparklm::put(std::to_string(v.size()));",
              f"    for (std::size_t i = 0; i < v.size(); i++) write_{e}(v[i]);"]
    else:
        raise ValueError(f"no C++ codec for {ctype.dsl()}")
    return "\n".join(r + ["}"]) + "\n\n" + "\n".join(w + ["}"]) + "\n"


def codec(ctypes):
    return "\n".join(_codec(c) for c in ordered_dependencies(ctypes))


def _param_decl(param):
    if isinstance(param.ctype, t.ListOf) and \
            not isinstance(param.ctype, t.LinkedList):
        return f"{cpp_type(param.ctype, qualified=False)}& {param.name}"
    return f"{cpp_type(param.ctype, qualified=False)} {param.name}"


def _default_return(ctype):
    if ctype is None:
        return ""
    if isinstance(ctype, (t.Tree, t.LinkedList)):
        return "        return nullptr;\n"
    if isinstance(ctype, (t.ListOf, t.String)):
        return "        return {};\n"
    if isinstance(ctype, t.Bool):
        return "        return false;\n"
    if isinstance(ctype, t.Float64):
        return "        return 0.0;\n"
    return "        return 0;\n"


def _method(signature):
    params = ", ".join(_param_decl(p) for p in signature.params)
    returns = "void" if signature.returns is None else \
        cpp_type(signature.returns, qualified=False)
    return (f"    {returns} {signature.name}({params}) {{\n"
            f"{_default_return(signature.returns)}    }}\n")


def _structures_comment(kind):
    used = {type(c) for c in types_used(kind)}
    lines = []
    if t.Tree in used:
        lines += ["/**", " * struct TreeNode {", " *     int val;",
                  " *     TreeNode *left;", " *     TreeNode *right;",
                  " *     TreeNode(int x) : val(x), left(nullptr), right(nullptr) {}",
                  " * };", " */"]
    if t.LinkedList in used:
        lines += ["/**", " * struct ListNode {", " *     int val;",
                  " *     ListNode *next;",
                  " *     ListNode(int x) : val(x), next(nullptr) {}",
                  " * };", " */"]
    return ("\n".join(lines) + "\n") if lines else ""


def starter(kind):
    if isinstance(kind, k.IoStreamKind):
        return ("#include <bits/stdc++.h>\nusing namespace std;\n\n"
                "int main() {\n    return 0;\n}\n")
    head = _structures_comment(kind)
    if isinstance(kind, k.OperationsKind):
        ctor = ", ".join(_param_decl(p) for p in kind.constructor)
        body = (f"class {kind.class_name} {{\npublic:\n"
                f"    {kind.class_name}({ctor}) {{\n    }}\n")
        for method in kind.methods:
            body += "\n" + _method(method)
        return head + body + "};\n"
    return head + "class Solution {\npublic:\n" + _method(kind.signature) + "};\n"


def _main_function(kind):
    sig = kind.signature
    lines = ["int main() {", "    sparklm::load();"]
    for i, p in enumerate(sig.params):
        lines.append(f"    {cpp_type(p.ctype)} a{i} = read_{mangle(p.ctype)}();")
    args = ", ".join(f"a{i}" for i in range(len(sig.params)))
    lines += ["    Solution sparklm_solution;"]
    call = f"sparklm_solution.{sig.name}({args})"
    if sig.returns is None:
        lines.append(f"    {call};")
    else:
        lines.append(f"    {cpp_type(sig.returns)} sparklm_result = {call};")
    lines.append("    try {")
    if isinstance(kind, k.InPlaceKind):
        index = [p.name for p in sig.params].index(kind.graded_param)
        graded = mangle(kind.graded_type)
        if kind.prefix_from_return:
            lines += [f"        if (sparklm_result < 0 || static_cast<std::size_t>(sparklm_result) > a{index}.size()) throw sparklm::TypeError();",
                      f"        {cpp_type(kind.graded_type)} prefix(a{index}.begin(), a{index}.begin() + sparklm_result);",
                      f"        write_{graded}(prefix);"]
        else:
            lines.append(f"        write_{graded}(a{index});")
    else:
        lines.append(f"        write_{mangle(sig.returns)}(sparklm_result);")
    lines += ["    } catch (const sparklm::TypeError &) {",
              "        sparklm::type_error = true;",
              "    }",
              "    sparklm::emit();",
              "    return 0;",
              "}"]
    return "\n".join(lines) + "\n"


def _main_operations(kind):
    lines = ["int main() {", "    sparklm::load();"]
    ctor = []
    for i, p in enumerate(kind.constructor):
        lines.append(f"    {cpp_type(p.ctype)} c{i} = read_{mangle(p.ctype)}();")
        ctor.append(f"c{i}")
    lines += [f"    {kind.class_name} *sparklm_obj = new {kind.class_name}({', '.join(ctor)});",
              "    int calls = sparklm::count();",
              "    sparklm::put(std::to_string(calls));",
              "    for (int call = 0; call < calls; call++) {",
              "        std::string name = sparklm::raw(sparklm::count());"]
    first = True
    for method in kind.methods:
        keyword = "if" if first else "else if"
        first = False
        lines.append(f"        {keyword} (name == \"{method.name}\") {{")
        args = []
        for i, p in enumerate(method.params):
            lines.append(f"            {cpp_type(p.ctype)} m{i} = read_{mangle(p.ctype)}();")
            args.append(f"m{i}")
        call = f"sparklm_obj->{method.name}({', '.join(args)})"
        if method.returns is None:
            lines += [f"            {call};", "            sparklm::put(\"N\");"]
        else:
            lines += [f"            {cpp_type(method.returns)} value = {call};",
                      "            try {",
                      "                std::size_t before = sparklm::out.size();",
                      "                sparklm::put(\"V\");",
                      f"                try {{ write_{mangle(method.returns)}(value); }}",
                      "                catch (...) { sparklm::out.resize(before); throw; }",
                      "            } catch (const sparklm::TypeError &) {",
                      "                sparklm::type_error = true;",
                      "            }"]
        lines.append("        }")
    lines += ["        else sparklm::die(\"unknown method\");",
              "    }",
              "    sparklm::emit();",
              "    return 0;",
              "}"]
    return "\n".join(lines) + "\n"


def harness(kind):
    if isinstance(kind, k.IoStreamKind):
        return "{user_code}"
    used = types_used(kind)
    main = _main_operations(kind) if isinstance(kind, k.OperationsKind) \
        else _main_function(kind)
    return PRELUDE + RUNTIME + "\n" + codec(used) + "\n{user_code}\n\n" + main


def roundtrip_driver(ctypes):
    lines = ["int main() {", "    sparklm::load();",
             "    while (!sparklm::at_end()) {",
             "        int index = sparklm::count();",
             "        sparklm::put(std::to_string(index));",
             "        try {",
             "            switch (index) {"]
    for i, ctype in enumerate(ctypes):
        m = mangle(ctype)
        lines.append(f"            case {i}: write_{m}(read_{m}()); break;")
    lines += ["            default: sparklm::die(\"unknown type index\");",
              "            }",
              "        } catch (const sparklm::TypeError &) {",
              "            sparklm::type_error = true;",
              "        }",
              "    }",
              "    std::cout << sparklm::joined() << \"\\n\";",
              "    return sparklm::type_error ? 1 : 0;",
              "}"]
    return PRELUDE + RUNTIME + "\n" + codec(ctypes) + "\n" + "\n".join(lines) + "\n"
