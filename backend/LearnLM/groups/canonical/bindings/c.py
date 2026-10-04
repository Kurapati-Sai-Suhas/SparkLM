"""
The C binding (D-core Phase 2). Target: GCC 9.2.0, its default dialect
(gnu11), with NO compiler options sent (Judge0 id 50: `gcc %s main.c`).

── The scoped contract ──────────────────────────────────────────────────────

C is supported for a deliberately narrower set than the other languages, and
the limits are part of the contract, not omissions:

  * lists use LeetCode's convention: a parameter `nums` of `list<int32>`
    arrives as `int* nums, int numsSize`; a nested list as
    `int** grid, int gridSize, int* gridColSize`;
  * a returned list is `T*` with a trailing `int* returnSize` out-parameter
    (a `fixed_list` must report exactly its length);
  * strings are NUL-terminated `char*` of printable ASCII;
  * trees and linked lists are `struct TreeNode*` / `struct ListNode*`;
  * UNSUPPORTED (raises `LanguageUnsupported`): nullable scalars (C has no
    null for an int), lists of nullables, `bigint`, returning a nested list
    (no agreed column-size protocol), `list<list<string>>`, and OPERATIONS
    problems (C has no classes).

Memory the learner allocates for a return value is never freed: the process
exits immediately after writing the result. Only `printf`-family formatting
and `<math.h>` macros are used, so no `-lm` is needed.
"""

from groups.canonical import kinds as k
from groups.canonical import types as t
from groups.canonical.bindings import mangle, ordered_dependencies, types_used

NAME = "c"

PRELUDE = r"""#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdbool.h>
#include <limits.h>
#include <errno.h>
#include <math.h>

struct TreeNode {
    int val;
    struct TreeNode *left;
    struct TreeNode *right;
};

struct ListNode {
    int val;
    struct ListNode *next;
};
"""

RUNTIME = r"""
static char *sparklm_text;
static size_t sparklm_len, sparklm_pos;
static char *sparklm_out;
static size_t sparklm_out_len, sparklm_out_cap;
static int sparklm_type_error;
static char sparklm_tok[512];

static void sparklm_die(const char *message) {
    fprintf(stderr, "sparklm harness: %s\n", message);
    exit(3);
}

static void sparklm_load(void) {
    size_t cap = 65536;
    sparklm_text = (char *) malloc(cap);
    sparklm_len = 0;
    for (;;) {
        if (sparklm_len == cap) {
            cap *= 2;
            sparklm_text = (char *) realloc(sparklm_text, cap);
        }
        size_t n = fread(sparklm_text + sparklm_len, 1, cap - sparklm_len, stdin);
        if (n == 0) break;
        sparklm_len += n;
    }
    sparklm_pos = 0;
}

static int sparklm_is_space(char c) {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

static int sparklm_at_end(void) {
    size_t pos = sparklm_pos;
    while (pos < sparklm_len && sparklm_is_space(sparklm_text[pos])) pos++;
    return pos >= sparklm_len;
}

static const char *sparklm_token(void) {
    while (sparklm_pos < sparklm_len && sparklm_is_space(sparklm_text[sparklm_pos])) sparklm_pos++;
    size_t start = sparklm_pos;
    while (sparklm_pos < sparklm_len && !sparklm_is_space(sparklm_text[sparklm_pos])) sparklm_pos++;
    size_t n = sparklm_pos - start;
    if (n == 0) sparklm_die("unexpected end of input");
    if (n >= sizeof(sparklm_tok)) sparklm_die("token too long");
    memcpy(sparklm_tok, sparklm_text + start, n);
    sparklm_tok[n] = '\0';
    return sparklm_tok;
}

static int sparklm_valid_int(const char *s) {
    if (strcmp(s, "0") == 0) return 1;
    if (*s == '-') s++;
    if (*s < '1' || *s > '9') return 0;
    for (s++; *s; s++) if (*s < '0' || *s > '9') return 0;
    return 1;
}

static long long sparklm_read_ll(long long low, long long high) {
    const char *token = sparklm_token();
    if (!sparklm_valid_int(token)) sparklm_die("bad integer");
    errno = 0;
    char *end;
    long long value = strtoll(token, &end, 10);
    if (errno == ERANGE || *end != '\0' || value < low || value > high) sparklm_die("integer out of range");
    return value;
}

static int sparklm_count(void) {
    const char *token = sparklm_token();
    if (!(strcmp(token, "0") == 0 || (token[0] >= '1' && token[0] <= '9'))) sparklm_die("bad count");
    for (const char *p = token; *p; p++) if (*p < '0' || *p > '9') sparklm_die("bad count");
    long long value = strtoll(token, NULL, 10);
    if (value > 100000000LL) sparklm_die("count too large");
    return (int) value;
}

static void sparklm_append(const char *data, size_t n) {
    if (sparklm_out_len + n + 1 > sparklm_out_cap) {
        sparklm_out_cap = (sparklm_out_len + n + 1) * 2 + 64;
        sparklm_out = (char *) realloc(sparklm_out, sparklm_out_cap);
    }
    memcpy(sparklm_out + sparklm_out_len, data, n);
    sparklm_out_len += n;
    sparklm_out[sparklm_out_len] = '\0';
}

static void sparklm_put(const char *token) {
    if (sparklm_out_len > 0) sparklm_append(" ", 1);
    sparklm_append(token, strlen(token));
}

static void sparklm_put_ll(long long value) {
    char buffer[32];
    snprintf(buffer, sizeof buffer, "%lld", value);
    sparklm_put(buffer);
}

static void sparklm_emit(void) {
    fflush(stdout);
    fputs("\n@@SPARKLM_RESULT@@\n", stdout);
    if (sparklm_type_error) fputs("TYPE_ERROR", stdout);
    else if (sparklm_out) fputs(sparklm_out, stdout);
    fputs("\n", stdout);
    fflush(stdout);
}

static struct TreeNode *sparklm_tree_node(int value) {
    struct TreeNode *node = (struct TreeNode *) malloc(sizeof(struct TreeNode));
    node->val = value;
    node->left = NULL;
    node->right = NULL;
    return node;
}
"""

_SCALAR_C = {"bool": "bool", "int32": "int", "int64": "long long",
             "float64": "double", "string": "char*"}


def _struct_name(ctype):
    return f"sparklm_{mangle(ctype)}_t"


def ctype_name(ctype):
    """The C type a READER returns for `ctype` (lists are structs)."""
    if isinstance(ctype, t.Tree):
        return "struct TreeNode*"
    if isinstance(ctype, t.LinkedList):
        return "struct ListNode*"
    if isinstance(ctype, t.ListOf):
        return _struct_name(ctype)
    return _SCALAR_C[ctype.name]


def _element_c(ctype):
    """The C element type stored inside a list struct."""
    if isinstance(ctype, t.ListOf) and not isinstance(ctype, t.LinkedList):
        return _element_c(ctype.element) + "*"
    return _SCALAR_C[ctype.name]


def _codec(ctype):
    m = mangle(ctype)
    out = []
    if isinstance(ctype, t.ListOf) and not isinstance(ctype, t.LinkedList):
        element = ctype.element
        nested = isinstance(element, t.ListOf)
        fields = [f"    {_element_c(element)} *data;", "    int size;"]
        if nested:
            fields.append("    int *cols;")
        out.append("typedef struct {\n" + "\n".join(fields) + "\n} "
                   f"{_struct_name(ctype)};\n")
    reader = [f"static {ctype_name(ctype)} sparklm_read_{m}(void) {{"]
    if isinstance(ctype, t.Bool):
        reader += ["    const char *token = sparklm_token();",
                   "    if (strcmp(token, \"0\") != 0 && strcmp(token, \"1\") != 0) sparklm_die(\"bad bool\");",
                   "    return token[0] == '1';"]
        writer = ["static void sparklm_write_bool(bool v) {",
                  "    sparklm_put(v ? \"1\" : \"0\");"]
    elif isinstance(ctype, t.Int32):
        reader += ["    return (int) sparklm_read_ll(INT_MIN, INT_MAX);"]
        writer = ["static void sparklm_write_int32(int v) {",
                  "    sparklm_put_ll(v);"]
    elif isinstance(ctype, t.Int64):
        reader += ["    return sparklm_read_ll(LLONG_MIN, LLONG_MAX);"]
        writer = ["static void sparklm_write_int64(long long v) {",
                  "    sparklm_put_ll(v);"]
    elif isinstance(ctype, t.Float64):
        reader += ["    const char *token = sparklm_token();",
                   "    char *end;",
                   "    double value = strtod(token, &end);",
                   "    if (*end != '\\0' || !isfinite(value)) sparklm_die(\"bad float\");",
                   "    return value;"]
        writer = ["static void sparklm_write_float64(double v) {",
                  "    char buffer[64];",
                  "    if (!isfinite(v)) { sparklm_type_error = 1; return; }",
                  "    snprintf(buffer, sizeof buffer, \"%.17g\", v);",
                  "    sparklm_put(buffer);"]
    elif isinstance(ctype, t.String):
        reader += ["    int n = sparklm_count();",
                   "    if (sparklm_pos >= sparklm_len || sparklm_text[sparklm_pos] != ' ') sparklm_die(\"string length must be followed by one space\");",
                   "    sparklm_pos++;",
                   "    if (sparklm_pos + (size_t) n > sparklm_len) sparklm_die(\"string too short\");",
                   "    char *value = (char *) malloc((size_t) n + 1);",
                   "    memcpy(value, sparklm_text + sparklm_pos, (size_t) n);",
                   "    value[n] = '\\0';",
                   "    sparklm_pos += (size_t) n;",
                   "    return value;"]
        writer = ["static void sparklm_write_string(const char *v) {",
                  "    char buffer[32];",
                  "    if (v == NULL) { sparklm_type_error = 1; return; }",
                  "    size_t n = strlen(v);",
                  "    for (size_t i = 0; i < n; i++) {",
                  "        if ((unsigned char) v[i] < 32 || (unsigned char) v[i] > 126) { sparklm_type_error = 1; return; }",
                  "    }",
                  "    snprintf(buffer, sizeof buffer, \"%zu\", n);",
                  "    sparklm_put(buffer);",
                  "    sparklm_append(\" \", 1);",
                  "    sparklm_append(v, n);"]
    elif isinstance(ctype, t.Tree):
        reader += ["    int n = sparklm_count();",
                   "    if (n == 0) return NULL;",
                   "    int *present = (int *) malloc(sizeof(int) * (size_t) n);",
                   "    int *values = (int *) malloc(sizeof(int) * (size_t) n);",
                   "    for (int i = 0; i < n; i++) {",
                   "        const char *token = sparklm_token();",
                   "        if (strcmp(token, \"N\") == 0) { present[i] = 0; values[i] = 0; continue; }",
                   "        if (!sparklm_valid_int(token)) sparklm_die(\"bad tree value\");",
                   "        long long value = strtoll(token, NULL, 10);",
                   "        if (value < INT_MIN || value > INT_MAX) sparklm_die(\"tree value out of range\");",
                   "        present[i] = 1;",
                   "        values[i] = (int) value;",
                   "    }",
                   "    if (!present[0]) sparklm_die(\"null root\");",
                   "    struct TreeNode **queue = (struct TreeNode **) malloc(sizeof(struct TreeNode *) * (size_t) n);",
                   "    int head = 0, tail = 0, i = 1;",
                   "    struct TreeNode *root = sparklm_tree_node(values[0]);",
                   "    queue[tail++] = root;",
                   "    while (i < n) {",
                   "        struct TreeNode *node = queue[head++];",
                   "        if (present[i]) { node->left = sparklm_tree_node(values[i]); queue[tail++] = node->left; }",
                   "        i++;",
                   "        if (i < n && present[i]) { node->right = sparklm_tree_node(values[i]); queue[tail++] = node->right; }",
                   "        i++;",
                   "    }",
                   "    return root;"]
        writer = ["static void sparklm_write_tree_int32(struct TreeNode *root) {",
                  "    size_t cap = 64, head = 0, tail = 0, seen = 0, last = 0;",
                  "    struct TreeNode **queue = (struct TreeNode **) malloc(sizeof(struct TreeNode *) * cap);",
                  "    queue[tail++] = root;",
                  "    while (head < tail) {",
                  "        struct TreeNode *node = queue[head++];",
                  "        if (node == NULL) continue;",
                  "        if (++seen > 1000000) { sparklm_type_error = 1; return; }",
                  "        last = head;",
                  "        if (tail + 2 > cap) { cap *= 2; queue = (struct TreeNode **) realloc(queue, sizeof(struct TreeNode *) * cap); }",
                  "        queue[tail++] = node->left;",
                  "        queue[tail++] = node->right;",
                  "    }",
                  "    sparklm_put_ll((long long) last);",
                  "    for (size_t i = 0; i < last; i++) {",
                  "        if (queue[i] == NULL) sparklm_put(\"N\");",
                  "        else sparklm_put_ll(queue[i]->val);",
                  "    }"]
    elif isinstance(ctype, t.LinkedList):
        reader += ["    int n = sparklm_count();",
                   "    struct ListNode dummy;",
                   "    struct ListNode *tail = &dummy;",
                   "    dummy.next = NULL;",
                   "    for (int i = 0; i < n; i++) {",
                   "        struct ListNode *node = (struct ListNode *) malloc(sizeof(struct ListNode));",
                   "        node->val = (int) sparklm_read_ll(INT_MIN, INT_MAX);",
                   "        node->next = NULL;",
                   "        tail->next = node;",
                   "        tail = node;",
                   "    }",
                   "    return dummy.next;"]
        writer = ["static void sparklm_write_linked_int32(struct ListNode *head) {",
                  "    long long count = 0;",
                  "    for (struct ListNode *node = head; node != NULL; node = node->next) {",
                  "        if (++count > 1000000) { sparklm_type_error = 1; return; }",
                  "    }",
                  "    sparklm_put_ll(count);",
                  "    for (struct ListNode *node = head; node != NULL; node = node->next) sparklm_put_ll(node->val);"]
    elif isinstance(ctype, t.ListOf):
        element = ctype.element
        e = mangle(element)
        nested = isinstance(element, t.ListOf)
        name = _struct_name(ctype)
        reader += [f"    {name} value;",
                   "    value.size = sparklm_count();",
                   f"    value.data = ({_element_c(element)} *) malloc(sizeof({_element_c(element)}) * (size_t) (value.size ? value.size : 1));"]
        if nested:
            reader += ["    value.cols = (int *) malloc(sizeof(int) * (size_t) (value.size ? value.size : 1));",
                       "    for (int i = 0; i < value.size; i++) {",
                       f"        {_struct_name(element)} row = sparklm_read_{e}();",
                       "        value.data[i] = row.data;",
                       "        value.cols[i] = row.size;",
                       "    }"]
        else:
            reader += [f"    for (int i = 0; i < value.size; i++) value.data[i] = sparklm_read_{e}();"]
        if isinstance(ctype, t.FixedList):
            reader += [f"    if (value.size != {ctype.length}) sparklm_die(\"wrong fixed length\");"]
        reader += ["    return value;"]
        params = f"{_element_c(element)} *data, int size"
        if nested:
            params += ", const int *cols"
        writer = [f"static void sparklm_write_{m}({params}) {{",
                  "    if (size < 0 || (size > 0 && data == NULL)) { sparklm_type_error = 1; return; }"]
        if isinstance(ctype, t.FixedList):
            writer += [f"    if (size != {ctype.length}) {{ sparklm_type_error = 1; return; }}"]
        writer += ["    sparklm_put_ll(size);"]
        if nested:
            writer += ["    if (size > 0 && cols == NULL) { sparklm_type_error = 1; return; }",
                       f"    for (int i = 0; i < size; i++) sparklm_write_{e}(data[i], cols[i]);"]
        else:
            writer += [f"    for (int i = 0; i < size; i++) sparklm_write_{e}(data[i]);"]
    else:
        raise ValueError(f"no C codec for {ctype.dsl()}")
    out.append("\n".join(reader + ["}"]))
    out.append("\n".join(writer + ["}"]))
    return "\n\n".join(out) + "\n"


def codec(ctypes):
    needed = [c for c in ordered_dependencies(ctypes)]
    return "\n".join(_codec(c) for c in needed)


# ═══════════════════════════════════════════════════════════════════════
# Signatures, starters, harnesses
# ═══════════════════════════════════════════════════════════════════════

def _param_decl(param):
    ctype, name = param.ctype, param.name
    if isinstance(ctype, t.Tree):
        return [f"struct TreeNode* {name}"]
    if isinstance(ctype, t.LinkedList):
        return [f"struct ListNode* {name}"]
    if isinstance(ctype, t.ListOf):
        element = ctype.element
        if isinstance(element, t.ListOf):
            return [f"{_element_c(element.element)}** {name}",
                    f"int {name}Size", f"int* {name}ColSize"]
        return [f"{_element_c(element)}* {name}", f"int {name}Size"]
    return [f"{_SCALAR_C[ctype.name]} {name}"]


def _return_decl(ctype):
    if ctype is None:
        return "void"
    if isinstance(ctype, t.Tree):
        return "struct TreeNode*"
    if isinstance(ctype, t.LinkedList):
        return "struct ListNode*"
    if isinstance(ctype, t.ListOf):
        return f"{_element_c(ctype.element)}*"
    return _SCALAR_C[ctype.name]


def _returns_list(ctype):
    return isinstance(ctype, t.ListOf) and not isinstance(ctype, t.LinkedList)


def _prototype(signature):
    params = []
    for p in signature.params:
        params.extend(_param_decl(p))
    if _returns_list(signature.returns):
        params.append("int* returnSize")
    return (f"{_return_decl(signature.returns)} {signature.name}"
            f"({', '.join(params) if params else 'void'})")


def _default_return(ctype):
    if ctype is None:
        return ""
    if isinstance(ctype, (t.Tree, t.LinkedList, t.ListOf, t.String)):
        return "    return NULL;\n"
    if isinstance(ctype, t.Bool):
        return "    return false;\n"
    if isinstance(ctype, t.Float64):
        return "    return 0.0;\n"
    return "    return 0;\n"


def starter(kind):
    if isinstance(kind, k.IoStreamKind):
        return ("#include <stdio.h>\n#include <stdlib.h>\n\n"
                "int main(void) {\n    return 0;\n}\n")
    sig = kind.signature
    lines = []
    used = {type(c) for c in types_used(kind)}
    if t.Tree in used:
        lines += ["/**", " * struct TreeNode {", " *     int val;",
                  " *     struct TreeNode *left;",
                  " *     struct TreeNode *right;", " * };", " */"]
    if t.LinkedList in used:
        lines += ["/**", " * struct ListNode {", " *     int val;",
                  " *     struct ListNode *next;", " * };", " */"]
    body = ""
    if _returns_list(sig.returns):
        body += "    *returnSize = 0;\n"
    body += _default_return(sig.returns)
    return ("\n".join(lines) + ("\n" if lines else "")
            + f"{_prototype(sig)} {{\n{body}}}\n")


def _call_args(signature, names):
    args = []
    for p, name in zip(signature.params, names):
        if _returns_list(p.ctype):
            if isinstance(p.ctype.element, t.ListOf):
                args += [f"{name}.data", f"{name}.size", f"{name}.cols"]
            else:
                args += [f"{name}.data", f"{name}.size"]
        else:
            args.append(name)
    return args


def _main_function(kind):
    sig = kind.signature
    names = [f"a{i}" for i in range(len(sig.params))]
    lines = ["int main(void) {", "    sparklm_load();"]
    for name, p in zip(names, sig.params):
        lines.append(f"    {ctype_name(p.ctype)} {name} = "
                     f"sparklm_read_{mangle(p.ctype)}();")
    args = _call_args(sig, names)
    if _returns_list(sig.returns):
        lines.append("    int sparklm_return_size = 0;")
        args.append("&sparklm_return_size")
    call = f"{sig.name}({', '.join(args)})"
    if sig.returns is None:
        lines.append(f"    {call};")
    else:
        lines.append(f"    {_return_decl(sig.returns)} sparklm_result = {call};")
    if isinstance(kind, k.InPlaceKind):
        index = [p.name for p in sig.params].index(kind.graded_param)
        graded = mangle(kind.graded_type)
        if kind.prefix_from_return:
            lines += [f"    if (sparklm_result < 0 || sparklm_result > a{index}.size) sparklm_type_error = 1;",
                      f"    else sparklm_write_{graded}(a{index}.data, sparklm_result);"]
        else:
            lines.append(f"    sparklm_write_{graded}(a{index}.data, a{index}.size);")
    elif _returns_list(sig.returns):
        lines.append(f"    sparklm_write_{mangle(sig.returns)}(sparklm_result, sparklm_return_size);")
    else:
        lines.append(f"    sparklm_write_{mangle(sig.returns)}(sparklm_result);")
    lines += ["    sparklm_emit();", "    return 0;", "}"]
    return "\n".join(lines) + "\n"


def harness(kind):
    if isinstance(kind, k.IoStreamKind):
        return "{user_code}"
    if isinstance(kind, k.OperationsKind):
        raise ValueError("C has no operations harness")
    used = types_used(kind)
    return (PRELUDE + RUNTIME + "\n" + codec(used) + "\n{user_code}\n\n"
            + _main_function(kind))


def roundtrip_driver(ctypes):
    lines = ["int main(void) {",
             "    sparklm_load();",
             "    while (!sparklm_at_end()) {",
             "        int index = sparklm_count();",
             "        sparklm_put_ll(index);",
             "        switch (index) {"]
    for i, ctype in enumerate(ctypes):
        m = mangle(ctype)
        if _returns_list(ctype):
            extra = ", value.cols" if isinstance(ctype.element, t.ListOf) \
                else ""
            lines.append(f"        case {i}: {{ {ctype_name(ctype)} value = "
                         f"sparklm_read_{m}(); sparklm_write_{m}(value.data, "
                         f"value.size{extra}); break; }}")
        else:
            lines.append(f"        case {i}: sparklm_write_{m}("
                         f"sparklm_read_{m}()); break;")
    lines += ["        default: sparklm_die(\"unknown type index\");",
              "        }",
              "    }",
              "    if (sparklm_out) fputs(sparklm_out, stdout);",
              "    fputs(\"\\n\", stdout);",
              "    return sparklm_type_error;",
              "}"]
    return PRELUDE + RUNTIME + "\n" + codec(ctypes) + "\n" + "\n".join(lines) + "\n"
