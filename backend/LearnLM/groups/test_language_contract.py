"""
`language_contract` without a runtime: the starter readers, the type model,
the binders, the printers and the self-contained format checks (QP-L1).

PURE — no database, no subprocess. What each harness really does is pinned by
`test_language_parity`, which executes the real templates; these tests hold
the edges a corpus would not reach and the refusals that must stay refusals.
All values are synthetic.
"""

import ast
import math

import pytest

from groups import execution_adapter
from groups import language_contract as lc


def method_node(source):
    node, _is_method = execution_adapter.chosen_function(source)
    return node


# ═════════════════════════════════════════════════════════════
# Masking
# ═════════════════════════════════════════════════════════════

def test_braces_in_comments_and_strings_are_not_structure():
    source = ('class Solution { // }\n  String s = "}{";\n  /* { */ char c = \'}\';\n}')
    masked = lc.mask(source)
    assert masked.count("{") == masked.count("}") == 1
    assert len(masked) == len(source)


# ═════════════════════════════════════════════════════════════
# Java starters
# ═════════════════════════════════════════════════════════════

def java(body, head="class Solution"):
    return f"{head} {{\n{body}\n}}\n"


def test_the_one_public_method_and_its_types_are_read():
    starter = lc.java_starter(java(
        "    public Map<String, List<Integer>> group(String[] words, int k) {\n"
        "        return null;\n    }\n"
        "    private int helper(int x) { return x; }"))
    (method,) = starter.public_methods
    assert method.name == "group"
    assert str(method.return_type) == "Map<String, List<Integer>>"
    assert [p.text for p in method.parameters] == ["String[]", "int"]
    assert len(starter.methods) == 2


@pytest.mark.parametrize("parameter,expected", [
    ("final int[] nums", "int[]"),
    ("int nums[]", "int[]"),
    ("@Deprecated String s", "String"),
    ("List<List<Integer>> grid", "List<List<Integer>>"),
    ("java.util.List<Integer> xs", "List<Integer>"),
])
def test_parameter_spellings_read_to_one_type(parameter, expected):
    (method,) = lc.java_starter(java(
        f"    public int f({parameter}) {{ return 0; }}")).public_methods
    assert str(method.parameters[0].type) == expected


def test_varargs_generic_methods_and_throws_are_read():
    starter = lc.java_starter(java(
        "    public int f(int... xs) throws Exception { return 0; }"))
    (method,) = starter.public_methods
    assert method.parameters[0].varargs
    verdict = lc.java_contract(starter, "v1")
    assert verdict.cause == lc.JAVA_PARAMETER_UNBINDABLE
    generic = lc.java_starter(java("    public <T> T f(T x) { return x; }"))
    assert lc.java_contract(generic, "v1").cause == lc.JAVA_PARAMETER_UNBINDABLE


def test_fields_nested_types_and_initializers_are_not_methods():
    starter = lc.java_starter(java(
        "    private int[] seed = {1, 2};\n"
        "    static class Helper { public int g() { return 1; } }\n"
        "    interface Visitor { void visit(); }\n"
        "    static { System.out.println(); }\n"
        "    public int f(int x) { return x; }"))
    assert [m.name for m in starter.methods] == ["f"]


def test_a_class_named_in_a_comment_is_not_the_class():
    starter = lc.java_starter("// class Solution { public int f() }\n"
                              "class Other { public int f() { return 0; } }")
    assert starter.cause == lc.JAVA_NO_SOLUTION_CLASS


@pytest.mark.parametrize("head,body,cause", [
    ("public class Solution", "    public int f(int x) { return x; }",
     lc.JAVA_PUBLIC_SOLUTION_CLASS),
    ("abstract class Solution", "    public int f(int x) { return x; }",
     lc.JAVA_NOT_INSTANTIABLE),
    ("class Solution", "    Solution(int n) {}\n    public int f(int x) "
     "{ return x; }", lc.JAVA_NOT_INSTANTIABLE),
    ("class Solution", "    private Solution() {}\n    public int f(int x) "
     "{ return x; }", lc.JAVA_NOT_INSTANTIABLE),
    ("class Solution", "    int f(int x) { return x; }",
     lc.JAVA_NO_PUBLIC_METHOD),
    ("class Solution", "    public int f(int x) { return x; }\n"
     "    public int g(int x) { return x; }", lc.JAVA_AMBIGUOUS_PUBLIC_METHODS),
])
def test_starters_the_harness_cannot_run_are_named(head, body, cause):
    assert lc.java_contract(lc.java_starter(java(body, head)), "v1").cause == \
        cause


def test_a_no_argument_constructor_beside_others_is_instantiable():
    starter = lc.java_starter(java(
        "    Solution() {}\n    Solution(int n) {}\n"
        "    public int f(int x) { return x; }"))
    assert lc.java_contract(starter, "v1").valid


def test_a_starter_holding_literal_backslash_n_does_not_close():
    """A stored `\\n` turns the rest of a `//` comment line into comment."""
    source = ("class Solution {\\n    public int f(int x) {\\n"
              "        // Write your code here\\n        return 0;\\n    }\\n}")
    assert lc.java_starter(source).cause == lc.JAVA_UNPARSEABLE


@pytest.mark.parametrize("type_text", ["int", "Integer", "int[]", "double",
                                       "Double", "boolean", "Boolean",
                                       "String", "Object"])
def test_v1_binds_exactly_these_parameter_types(type_text):
    assert lc.java_binder(lc.java_type(type_text), "v1") is not None


@pytest.mark.parametrize("type_text", ["long", "Long", "char", "String[]",
                                       "int[][]", "List<Integer>", "char[]",
                                       "long[]", "float", "Map<String, Integer>"])
def test_every_other_parameter_type_is_unbindable_in_v1(type_text):
    assert lc.java_binder(lc.java_type(type_text), "v1") is None


def test_v2_binds_long_string_arrays_and_built_structures():
    for type_text in ("long", "String[]", "TreeNode", "ListNode"):
        assert lc.java_binder(lc.java_type(type_text), "v2") is not None
    assert lc.java_binder(lc.java_type("List<Integer>"), "v2") is None


@pytest.mark.parametrize("return_text", ["int[][]", "long[]", "char[]",
                                         "boolean[]", "String[][]",
                                         "List<int[]>"])
def test_returns_that_print_identity_hashes_are_unrenderable(return_text):
    starter = lc.java_starter(java(
        f"    public {return_text} f(int x) {{ return null; }}"))
    assert lc.java_contract(starter, "v1").cause == lc.JAVA_RETURN_UNRENDERABLE


def test_types_outside_the_harness_imports_are_unresolved_in_v1_only():
    starter = lc.java_starter(java(
        "    public BigInteger f(int x) { return null; }"))
    assert lc.java_contract(starter, "v1").cause == lc.JAVA_TYPE_UNRESOLVED
    assert lc.java_contract(starter, "v2").valid
    tree = lc.java_starter(java("    public int f(TreeNode root) { return 0; }"))
    assert lc.java_contract(tree, "v2").valid


def test_a_type_the_starter_itself_declares_resolves():
    starter = lc.java_starter(
        "class Pair { int a; }\n" + java("    public int f(int x) { return x; }")
        .replace("public int f(int x)", "public Pair f(int x)"))
    assert lc._unresolved(starter.public_methods[0].return_type, "v1",
                          starter.defined_types) == []


@pytest.mark.parametrize("text,expected", [
    ("Map<String,List<Integer>>", ("Map", 2, 0)),
    ("int[][]", ("int", 0, 2)),
    ("List<? extends Number>", ("List", 1, 0)),
    ("java.util.ArrayList<String>[]", ("ArrayList", 1, 1)),
])
def test_java_types_parse(text, expected):
    parsed = lc.java_type(text)
    assert (parsed.name, len(parsed.args), parsed.dims) == expected


@pytest.mark.parametrize("text", ["List<Integer", "int[", "", "<T>"])
def test_malformed_java_types_do_not_parse(text):
    assert lc.java_type(text) is None


# ── binding ──────────────────────────────────────────────────────────────

def bind(types, stdin, version="v1"):
    params = ", ".join(f"{t} a{i}" for i, t in enumerate(types))
    method = lc.java_starter(java(
        f"    public int f({params}) {{ return 0; }}")).public_methods[0]
    return lc.java_bind(stdin, method, version)


def test_java_v1_binds_lines_by_declared_type():
    assert bind(["int[]", "int", "String", "boolean", "double"],
                "[1, 2]\n+7\n  text  \nTRUE\n1e1") == [[1, 2], 7, "text",
                                                       True, 10.0]


def test_java_v1_flattens_nested_brackets_and_keeps_quotes():
    assert bind(["int[]"], "[[1,2],[3]]") == [[1, 2, 3]]
    assert bind(["String"], '"quoted"') == ['"quoted"']


@pytest.mark.parametrize("types,stdin", [
    (["int"], "1.0"), (["int"], "2147483648"), (["int[]"], '["a"]'),
    (["int", "int"], "1"), (["double"], "one")])
def test_java_v1_throws_where_the_harness_throws(types, stdin):
    with pytest.raises(lc.JavaThrows):
        bind(types, stdin)


def test_a_missing_line_binds_null_for_a_reference_type():
    assert bind(["int", "int[]"], "3") == [3, None]


def test_boolean_never_throws_but_misbinds_anything_but_true():
    assert bind(["boolean"], "1") == [False]
    assert bind(["boolean"], '"true"') == [False]


def test_v2_splits_whitespace_and_keeps_a_leading_empty_line():
    assert bind(["int[]", "int[]"], "\n1 2", "v2") == [[], [1, 2]]
    with pytest.raises(lc.JavaThrows):
        bind(["int[]"], "[1,2]", "v2")


# ── rendering ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("type_text,value,printed", [
    ("int[]", [3, 4], "3 4"),
    ("int[]", [], ""),
    ("List<Integer>", [3, 4], "[3, 4]"),
    ("List<List<Integer>>", [[1], [2, 3]], "[[1], [2, 3]]"),
    ("List<String>", ["a", "b"], "[a, b]"),
    ("String[]", ["a", "b c"], "a b c"),
    ("boolean", True, "true"),
    ("double", 2.0, "2.0"),
    ("double", 1e7, "1.0E7"),
    ("String", "  x  ", "x"),
    ("Integer", None, ""),
])
def test_java_v1_prints(type_text, value, printed):
    assert lc.java_v1_render(value, lc.java_type(type_text)) == printed


@pytest.mark.parametrize("type_text,value", [
    ("int", 2 ** 31), ("int", True), ("Set<Integer>", [1, 2]),
    ("Map<String, Integer>", {"a": 1, "b": 2}), ("int[][]", [[1]]),
    ("float", 1.5), ("char", "ab")])
def test_java_values_that_cannot_print_as_meant(type_text, value):
    with pytest.raises(lc.JavaUnprintable):
        lc.java_v1_render(value, lc.java_type(type_text))


@pytest.mark.parametrize("value,text", [
    (0.001, "0.001"), (0.0001, "1.0E-4"), (1e7, "1.0E7"),
    (9999999.0, "9999999.0"), (123.456, "123.456"), (-0.0, "-0.0"),
    (100.0, "100.0"), (1.5e-5, "1.5E-5"), (float("nan"), "NaN"),
    (float("-inf"), "-Infinity"), (2.5e300, "2.5E300")])
def test_java_double_text(value, text):
    assert lc.java_double_text(value) == text


@pytest.mark.parametrize("python_type,java_text,agrees", [
    ("list[int]", "int[]", True), ("list[int]", "List<Integer>", True),
    ("list[list[int]]", "int[]", False), ("int", "long", True),
    ("int", "String", False), ("str", "char", True),
    ("Optional[int]", "int", False), ("Optional[int]", "Integer", True),
    ("bool", "boolean", True), ("float", "int", False),
    ("dict[str, int]", "Map<String, Integer>", True), ("", "Object", True)])
def test_java_types_agree_with_the_declared_type(python_type, java_text,
                                                  agrees):
    assert lc.java_type_agrees(lc.java_type(java_text),
                               lc.declared(python_type)) is agrees


# ═════════════════════════════════════════════════════════════
# JavaScript starters
# ═════════════════════════════════════════════════════════════

def test_class_methods_in_definition_order_without_static_or_private():
    starter = lc.javascript_starter(
        "class Solution {\n  constructor() { this.x = 1; }\n"
        "  static make() { return 1; }\n  #hidden() { return 2; }\n"
        "  get size() { return 0; }\n  solve(a, b = 2, ...rest) { return 0; }\n"
        "  helper(x) { return x; }\n}\n")
    assert [m.name for m in starter.methods] == ["solve", "helper"]
    assert starter.methods[0].rest
    assert {m.name for m in starter.elsewhere} >= {"make", "#hidden"}


def test_prototype_assignments_in_assignment_order():
    starter = lc.javascript_starter(
        "var Solution = function() {};\n"
        "Solution.prototype.b = function(x, y) { return 0; };\n"
        "Solution.prototype.a = (x) => 0;\n")
    assert [(m.name, m.arity) for m in starter.methods] == [("b", 2), ("a", 1)]


def test_a_prototype_object_literal_is_read():
    starter = lc.javascript_starter(
        "function Solution() {}\n"
        "Solution.prototype = {\n  first(a) { return a; },\n"
        "  second: function(a, b) { return b; }\n};\n")
    assert [m.name for m in starter.methods] == ["first", "second"]


@pytest.mark.parametrize("source,cause", [
    ("var Solution = function() {\n  this.solve = function(n) {};\n};\n",
     lc.JS_NO_PROTOTYPE_METHOD),
    ("var Solution = function() {};\nSolution.solve = function(n) {};\n",
     lc.JS_NO_PROTOTYPE_METHOD),
    ("class Solution {\n  solve = (n) => n;\n}\n", lc.JS_NO_PROTOTYPE_METHOD),
    ("var twoSum = function(nums, target) {};\n", lc.JS_NO_SOLUTION_CONSTRUCTOR),
    ("class Solution {\n  solve(n) { return n; }\n]", lc.JS_UNPARSEABLE),
])
def test_starters_the_js_harness_cannot_call(source, cause):
    assert lc.javascript_contract(lc.javascript_starter(source)).cause == cause


def contract(python, javascript=None, java_source=None, version="v1"):
    return lc.contract_of(method_node(python), java_source, javascript,
                          version)


PY_TWO = ("class Solution:\n    def solve(self, nums: list[int], k: int) "
          "-> int:\n        pass\n")


def test_a_lone_js_method_may_be_named_differently_but_must_match_arity():
    ok = contract(PY_TWO, "class Solution {\n  other(a, b) { return 0; }\n}\n")
    assert lc.javascript_signature_agreement(ok).valid
    short = contract(PY_TWO, "class Solution {\n  solve(a) { return 0; }\n}\n")
    assert lc.javascript_signature_agreement(short).cause == \
        lc.SIGNATURE_DISAGREES


def test_with_several_js_methods_the_first_must_be_the_graded_one():
    # The helper takes the SAME arity, so only the first-method rule — not
    # the arity rule — can refuse it.
    helper_first = contract(
        PY_TWO, "class Solution {\n  helper(a, b) {}\n  solve(a, b) {}\n}\n")
    assert lc.javascript_signature_agreement(helper_first).cause == \
        lc.SIGNATURE_DISAGREES
    graded_first = contract(
        PY_TWO, "class Solution {\n  solve(a, b) {}\n  helper(a) {}\n}\n")
    assert lc.javascript_signature_agreement(graded_first).valid


# ── JavaScript binding and numbers ───────────────────────────────────────

@pytest.mark.parametrize("stdin,mode,arguments", [
    ("\ufeff[8]", "positional", [8]),
    ("\xa0[7]\xa0", "positional", [7]),
    ("NaN", "raw", ["NaN"]),
    ("[1]\n\xa05", "positional", [[1], 5]),
    ('{"a": 1}', "positional", [{"a": 1}]),
])
def test_js_binding_reads_like_json_parse_and_trim(stdin, mode, arguments):
    assert lc.js_v1_binding(stdin) == (mode, arguments)


@pytest.mark.parametrize("value,text", [
    (2.0, "2"), (1e21, "1e+21"), (1e-7, "1e-7"), (1e-6, "0.000001"),
    (123e-20, "1.23e-18"), (-0.0, "0"), (2 ** 53, "9007199254740992"),
    (1.5e300, "1.5e+300"), (0.1 + 0.2, "0.30000000000000004"),
    (float("nan"), "NaN"), (float("inf"), "Infinity"), (-12.5, "-12.5")])
def test_js_number_text(value, text):
    assert lc.js_number_text(value) == text


def test_js_orders_integer_keys_first_and_escapes_like_json_stringify():
    assert lc.js_v1_render({"b": 1, "2": 2, "1": 3}) == '{"1":3,"2":2,"b":1}'
    assert lc.js_v1_render(["\u00e9", "\x01", "\ud800"]) == '["\u00e9","\\u0001","\\ud800"]'


def test_js_cannot_print_an_integer_beyond_two_to_the_53():
    with pytest.raises(lc.JsUnrepresentable):
        lc.js_v1_render(2 ** 53 + 1)


# ═════════════════════════════════════════════════════════════
# The declared (Python) type model
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("text,kind", [
    ("int", "int"), ("List[int]", "list"), ("Optional[int]", "optional"),
    ("int | None", "optional"), ("Union[str, None]", "optional"),
    ("'TreeNode'", "structural"), ("dict[str, int]", "dict"),
    ("tuple[int, int]", "tuple"), ("Callable", "any"), ("", "any"),
    ("Union[int, str]", "any")])
def test_declarations_reduce_to_a_kind(text, kind):
    assert lc.declared(text).kind == kind


@pytest.mark.parametrize("value,text,fits", [
    (True, "int", False), (1, "float", True), ([1, 2], "list[int]", True),
    ([1, "a"], "list[int]", False), ({"1": 2}, "dict[int, int]", False),
    ({"a": 2}, "dict[str, int]", True), ([1, 2], "tuple[int, int]", True),
    ([1], "tuple[int, int]", False), (None, "Optional[int]", True),
    ([[1], [2]], "list[list[int]]", True), ([1], "list[list[int]]", False)])
def test_bound_values_fit_their_declaration(value, text, fits):
    assert lc.fits_input(value, lc.declared(text)) is fits


# ═════════════════════════════════════════════════════════════
# What the contract language prints, read back
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("text,decl", [
    ("[1, 2]", "list[int]"),            # Python strips every space
    ("['a']", "list[str]"),             # a Python repr, not JSON
    ("2", "float"),                     # a float prints as 2.0
    ("True", "bool"),                   # str(True).lower()
    ("1", "list[int]"),
    ("{1, 2}", "set[int]"),             # hash order
    ("[1,2]", "tuple[int, int]"),       # a tuple prints its repr
])
def test_answers_python_never_prints_are_unreadable(text, decl):
    with pytest.raises(lc.Unreadable):
        lc.python_v1_decode(text, lc.declared(decl))


@pytest.mark.parametrize("text,decl,value", [
    ("[1,2]", "list[int]", [1, 2]), ("2.0", "float", 2.0),
    ("false", "bool", False), ("None", "Optional[int]", None),
    ("(1, 2)", "tuple[int, int]", (1, 2)), ('{"a":[1]}', "dict[str, list[int]]",
                                            {"a": [1]}),
    ("anything at all", "str", "anything at all")])
def test_answers_python_prints_read_back(text, decl, value):
    assert lc.python_v1_decode(text, lc.declared(decl)).value == value


@pytest.mark.parametrize("text,kind", [
    ("true", "bool"), ("12", "int"), ("2.5", "float"), ("[1,2]", "list"),
    ("None", "none"), ("[1, 2]", "str"), ("hello", "str")])
def test_an_undeclared_return_is_read_by_its_most_specific_form(text, kind):
    reading = lc.python_v1_decode(text, lc.ANY)
    assert reading.inferred and reading.declared.kind == kind


def test_output_verdicts_name_the_language_that_cannot_print():
    py = ("class Solution:\n    def mean(self, nums: list[int]) -> float:\n"
          "        pass\n")
    java_source = java("    public double mean(int[] nums) { return 0; }")
    js_source = "class Solution {\n  mean(nums) { return 0; }\n}\n"
    c = contract(py, js_source, java_source)
    assert lc.output_verdict("python", c, "2.0").valid
    assert lc.output_verdict("java", c, "2.0").valid
    assert lc.output_verdict("javascript", c, "2.0").cause == \
        lc.OUTPUT_UNPRINTABLE
    assert lc.output_verdict("javascript", c, "2.5").valid
    unreadable = lc.output_verdict("java", c, "2")
    assert unreadable.cause == lc.INTENT_UNESTABLISHED
    assert lc.output_verdict("python", c, "2").cause == lc.OUTPUT_NOT_IN_FORM


def test_same_value_is_strict_about_bool_and_lenient_about_int_float():
    assert not lc.same_value(True, 1)
    assert lc.same_value(2, 2.0)
    assert lc.same_value([1, [2]], (1, [2.0]))
    assert not lc.same_value("1", 1)
    assert lc.same_value(math.nan, math.nan)


# ═════════════════════════════════════════════════════════════
# Self-contained (C, C++) suites
# ═════════════════════════════════════════════════════════════

STR = lc.declared("str")
LIST = lc.declared("list[int]")
INT = lc.declared("int")


def test_one_format_across_the_suite_is_consistent():
    assert lc.suite_stdin_consistency(["[1,2]\n3", "[]\n0"], (LIST, INT)).valid


def test_a_bracket_string_is_text_for_a_str_parameter():
    """`{[]}` is the INPUT of a bracket-matching problem, not an object."""
    assert lc.suite_stdin_consistency(["{[]}", "()", ""], (STR,)).valid


@pytest.mark.parametrize("inputs,decls", [
    (['"abc"', "abc"], (STR,)),              # quoted beside bare
    (["[1,2]\n3", "[[1,2],3]"], (LIST, INT)),  # per-line beside whole-JSON
    (["[1,2]", "1,2"], (LIST,)),              # JSON beside bare commas
])
def test_two_formats_in_one_suite_are_inconsistent(inputs, decls):
    assert lc.suite_stdin_consistency(inputs, decls).cause == \
        lc.INCONSISTENT_STDIN_SHAPE


@pytest.mark.parametrize("answers,decl,valid", [
    (["[1,2]", "[3,4]", "[]", "[5]"], "list[int]", True),
    (["[1,2]", "[3, 4]"], "list[int]", False),
    (["true", "False"], "bool", False),
    (["true", "false"], "bool", True),
    (["[1, 2]", "x"], "str", True),
    (["1", "None"], "Optional[int]", True),
])
def test_answer_forms_across_the_suite(answers, decl, valid):
    assert lc.suite_answer_consistency(answers, lc.declared(decl)).valid \
        is valid


def test_declared_kinds_reach_every_v2_harness_from_one_reading():
    """The Contract keeps the Python declarations a case is judged against."""
    c = contract(PY_TWO)
    assert [d.kind for d in c.parameter_decls] == ["list", "int"]
    assert c.return_decl.kind == "int"
    assert ast.unparse(c.python_method.returns) == "int"
