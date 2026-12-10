"""
The canonical model as pure code (D-core Phase 2): types, comparators, kinds,
constraints, the problem spec and code generation. No database, no
execution — `test_canonical_parity` runs the generated code.
"""

import ast
import json
import math

import pytest

from groups.canonical import bindings
from groups.canonical import comparators as cmp
from groups.canonical import constraints as cons
from groups.canonical import golden_corpus as gc
from groups.canonical import kinds as k
from groups.canonical import spec as sp
from groups.canonical import types as t
from groups.canonical.bindings import profiles


# ═════════════════════════════════════════════════════════════
# Types: the closed set
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("text", sorted(gc.ACCEPTED))
def test_every_corpus_type_parses_and_round_trips_its_name(text):
    assert t.parse_type(text).dsl() == text


@pytest.mark.parametrize("text", [
    "int", "list<int>", "map<string,int32>", "char", "tuple<int32,string>",
    "list<list<list<int32>>>",                 # deeper than two levels
    "nullable<list<int32>>",                   # only scalars are nullable
    "list<tree<int32>>", "nullable<tree<int32>>",
    "tree<int64>", "linked_list<string>",      # structural: int32 only
    "fixed_list<list<int32>,2>", "fixed_list<int32,0>",
    "fixed_list<int32,9>", "list<fixed_list<int32,2>>",
    "list<nullable<list<int32>>>", "", "list<>", "list<int32",
])
def test_types_outside_the_closed_set_are_refused(text):
    with pytest.raises(t.CanonicalTypeError):
        t.parse_type(text)


def test_a_type_must_be_written_as_text():
    with pytest.raises(t.CanonicalTypeError):
        t.parse_type(["list", "int32"])


@pytest.mark.parametrize("name,values", sorted(gc.ACCEPTED.items()))
def test_every_accepted_corpus_value_validates(name, values):
    ctype = t.parse_type(name)
    for value in values:
        assert ctype.problems(value) == [], (name, value)


@pytest.mark.parametrize("name,values", sorted(gc.REJECTED.items()))
def test_every_rejected_corpus_value_is_refused(name, values):
    ctype = t.parse_type(name)
    for value in values:
        assert ctype.problems(value), (name, value)


@pytest.mark.parametrize("name,values", sorted(gc.ACCEPTED.items()))
def test_canonical_wire_encoding_round_trips_in_python(name, values):
    ctype = t.parse_type(name)
    for value in values:
        decoded = ctype.decode(ctype.encode(value))
        assert ctype.same(value, decoded), (name, value, decoded)


@pytest.mark.parametrize("name,values", sorted(gc.ACCEPTED.items()))
def test_canonical_json_round_trips(name, values):
    ctype = t.parse_type(name)
    for value in values:
        text = json.dumps(ctype.to_json(value))
        assert ctype.same(value, ctype.from_json(json.loads(text)))


def test_a_float_stored_as_a_json_integer_is_that_float():
    """JSON cannot tell 2 from 2.0; the TYPE can."""
    assert t.parse_type("float64").from_json(2) == 2.0
    assert isinstance(t.parse_type("list<float64>").from_json([1, 2.5])[0],
                      float)


def test_an_integer_stored_for_an_int_type_is_never_coerced_from_a_float():
    with pytest.raises(t.CanonicalTypeError):
        t.parse_type("int32").from_json(2.0)


def test_negative_zero_is_preserved_by_strict_equality():
    f = t.Float64()
    assert f.same(-0.0, -0.0)
    assert not f.same(-0.0, 0.0)
    assert f.decode(f.encode(-0.0)) == 0.0 and \
        math.copysign(1, f.decode(f.encode(-0.0))) == -1


@pytest.mark.parametrize("name,text", [
    ("int32", "007"), ("int32", "+5"), ("int32", "-0"), ("int32", "1.0"),
    ("int32", "2147483648"), ("bool", "true"), ("float64", "nan"),
    ("float64", "inf"), ("float64", "1_000"), ("string", "3 ab"),
    ("string", "2abc"), ("list<int32>", "2 1"), ("list<int32>", "1 1 1"),
    ("nullable<int32>", "X 1"), ("tree<int32>", "2 1 Z"),
    ("fixed_list<int32,2>", "1 5"),
])
def test_malformed_wire_text_is_refused(name, text):
    with pytest.raises(t.CanonicalTypeError):
        t.parse_type(name).decode(text)


def test_a_string_payload_may_contain_spaces_and_markers():
    s = t.String()
    for value in ("a b", "  ", "N V 3", "@@SPARKLM_RESULT@@"):
        assert s.decode(s.encode(value)) == value


@pytest.mark.parametrize("levels,valid", [
    ([], True), ([1], True), ([1, None, 2], True), ([1, 2, None, 3], True),
    ([None], False), ([1, None], False), ([1, None, None, 2], False),
])
def test_tree_level_order_is_canonical_and_well_formed(levels, valid):
    assert (t.parse_type("tree<int32>").problems(levels) == []) == valid


# ═════════════════════════════════════════════════════════════
# Types: the five-language support matrix
# ═════════════════════════════════════════════════════════════

SUPPORT = {
    # type: {language: supported?}   (P = param, R = return)
    "bool": dict.fromkeys(t.LANGUAGES, True),
    "int32": dict.fromkeys(t.LANGUAGES, True),
    "int64": dict.fromkeys(t.LANGUAGES, True),     # JS: conditional
    "float64": dict.fromkeys(t.LANGUAGES, True),
    "string": dict.fromkeys(t.LANGUAGES, True),
    "bigint": {"python": True, "java": True, "javascript": False,
               "c": False, "cpp": False},
    "nullable<int32>": {"python": True, "javascript": True, "java": True,
                        "c": False, "cpp": False},
    "list<nullable<int32>>": {"python": True, "javascript": True,
                              "java": True, "c": False, "cpp": False},
    "list<list<string>>": {"python": True, "javascript": True, "java": True,
                           "c": False, "cpp": True},
    "tree<int32>": dict.fromkeys(t.LANGUAGES, True),
    "linked_list<int32>": dict.fromkeys(t.LANGUAGES, True),
}


@pytest.mark.parametrize("name", sorted(SUPPORT))
@pytest.mark.parametrize("language", t.LANGUAGES)
def test_the_support_matrix_is_what_the_contract_says(name, language):
    support = t.parse_type(name).support(language)
    assert support.supported == SUPPORT[name][language]
    if not support.supported:
        assert support.reason


def test_c_receives_a_nested_list_but_cannot_return_one():
    nested = t.parse_type("list<list<int32>>")
    assert nested.support("c", t.POSITION_PARAM).supported
    assert not nested.support("c", t.POSITION_RETURN).supported


def test_javascript_int64_support_is_conditional_on_a_safe_range():
    support = t.Int64().support("javascript")
    assert support.supported and "js_safe_integer" in support.conditions


# ═════════════════════════════════════════════════════════════
# Comparators
# ═════════════════════════════════════════════════════════════

def compare(spec, type_name, expected, actual):
    return cmp.compare(cmp.parse_comparator(spec), t.parse_type(type_name),
                       expected, actual).equal


def test_exact_comparison_is_typed_not_textual():
    assert compare({"kind": "exact"}, "list<int32>", [1, 2], [1, 2])
    assert not compare({"kind": "exact"}, "list<int32>", [1, 2], [2, 1])
    # -0.0 and 0.0 are equal numbers; text comparison called them different.
    assert compare({"kind": "exact"}, "float64", 0.0, -0.0)


def test_a_mistyped_output_is_never_equal():
    assert not compare({"kind": "exact"}, "int32", 1, True)
    assert not compare({"kind": "exact"}, "list<int32>", [1], [1.0])


def test_float_tolerance_applies_to_every_float_leaf():
    spec = {"kind": "float", "abs": 1e-6, "rel": 0}
    assert compare(spec, "list<float64>", [0.1, 0.2], [0.1000001, 0.2])
    assert not compare(spec, "list<float64>", [0.1], [0.101])


@pytest.mark.parametrize("bad", [
    {"kind": "float", "abs": 0, "rel": 0}, {"kind": "float", "abs": 0.5},
    {"kind": "float", "abs": -1}, {"kind": "unordered", "depth": 3},
    {"kind": "checker", "name": "whatever-I-like"}, {"kind": "set"},
    {"kind": "text"}, {}, "exact",
])
def test_malformed_comparators_are_refused(bad):
    with pytest.raises(cmp.ComparatorError):
        cmp.parse_comparator(bad)


def test_unordered_is_a_multiset_not_a_set():
    spec = {"kind": "unordered", "depth": 1}
    assert compare(spec, "list<int32>", [1, 2, 2], [2, 1, 2])
    assert not compare(spec, "list<int32>", [1, 2, 2], [1, 2])
    assert not compare(spec, "list<int32>", [1, 2], [1, 2, 2])


def test_unordered_depth_two_ignores_inner_order_too():
    spec1 = {"kind": "unordered", "depth": 1}
    spec2 = {"kind": "unordered", "depth": 2}
    a, b = [[1, 2], [3]], [[3], [2, 1]]
    assert not compare(spec1, "list<list<int32>>", a, b)
    assert compare(spec2, "list<list<int32>>", a, b)


@pytest.mark.parametrize("spec,type_name", [
    ({"kind": "float", "abs": 1e-6}, "list<int32>"),
    ({"kind": "unordered"}, "int32"),
    ({"kind": "unordered"}, "list<float64>"),
    ({"kind": "unordered", "depth": 2}, "list<int32>"),
    ({"kind": "tokens"}, "int32"),
])
def test_incompatible_comparator_and_type_are_reported(spec, type_name):
    assert cmp.compatibility_problems(cmp.parse_comparator(spec),
                                      t.parse_type(type_name))


@pytest.mark.parametrize("name", sorted(cmp.CHECKERS))
def test_every_library_checker_passes_its_self_test(name):
    checker = cmp.CHECKERS[name]
    assert checker.self_test, "a checker without a self-test is not approved"
    for inputs, output, must_accept in checker.self_test:
        verdict = checker.check({}, inputs, output)
        assert verdict.equal == must_accept, (inputs, output, verdict)


def test_the_io_comparators():
    tokens, lines = cmp.parse_comparator({"kind": "tokens"}), \
        cmp.parse_comparator({"kind": "lines"})
    floats = cmp.parse_comparator({"kind": "tokens_float", "abs": 1e-6})
    assert cmp.compare_io(tokens, "1 2\n3", "1\n2 3\n").equal
    assert not cmp.compare_io(lines, "1 2\n3", "1\n2 3\n").equal
    assert cmp.compare_io(lines, "a b\nc", "a b  \nc\n\n").equal
    assert cmp.compare_io(floats, "0.1 x", "0.1000001 x").equal
    assert not cmp.compare_io(floats, "0.1 x", "0.1000001 y").equal
    with pytest.raises(cmp.ComparatorError):
        cmp.compare_io(cmp.parse_comparator({"kind": "exact"}), "a", "a")


# ═════════════════════════════════════════════════════════════
# Kinds
# ═════════════════════════════════════════════════════════════

def sig(name, params, returns):
    return {"name": name,
            "params": [{"name": n, "type": ty} for n, ty in params],
            "returns": returns}


FUNCTION = {"kind": "function",
            "signature": sig("stats", [("nums", "list<int32>"),
                                       ("flag", "bool")], "list<int64>")}
IN_PLACE = {"kind": "in_place", "graded_param": "nums",
            "prefix_from_return": True,
            "signature": sig("removeValue", [("nums", "list<int32>"),
                                             ("val", "int32")], "int32")}
OPERATIONS = {"kind": "operations", "class_name": "Counter",
              "constructor": [{"name": "start", "type": "int32"}],
              "methods": [sig("add", [("x", "int32")], None),
                          sig("total", [], "int64")]}
IO = {"kind": "io_stream", "fields": [
    {"name": "n", "type": "int32"},
    {"name": "values", "type": "int64", "list": True, "length_from": "n"}]}


@pytest.mark.parametrize("obj", [FUNCTION, IN_PLACE, OPERATIONS, IO])
def test_each_kind_parses_and_serialises_back(obj):
    assert k.parse_kind(obj).to_json() == k.parse_kind(
        k.parse_kind(obj).to_json()).to_json()


@pytest.mark.parametrize("obj,message", [
    ({**FUNCTION, "signature": sig("f", [], None)}, "void"),
    ({**IN_PLACE, "graded_param": "val"}, "list of scalars"),
    ({**IN_PLACE, "prefix_from_return": False}, "must be void"),
    ({**OPERATIONS, "class_name": "counter"}, "UpperCamelCase"),
    ({**OPERATIONS, "methods": []}, "at least one method"),
    ({**OPERATIONS, "methods": [sig("add", [], None),
                                sig("add", [], None)]}, "duplicate"),
    ({"kind": "function", "signature": sig("f", [("class", "int32")],
                                           "int32")}, "reserved"),
    ({"kind": "function", "signature": sig("f", [("a", "int32"),
                                                 ("a", "int32")], "int32")},
     "duplicate"),
    ({"kind": "function", "signature": sig("Bad_Name", [], "int32")},
     "lowerCamelCase"),
    ({**IO, "fields": [{"name": "values", "type": "int64", "list": True,
                        "length_from": "n"}]}, "earlier integer"),
    ({"kind": "interactive"}, "out of scope"),
])
def test_ill_formed_kinds_are_refused(obj, message):
    with pytest.raises(k.KindError, match=message):
        k.parse_kind(obj)


def test_in_place_is_not_treated_as_a_function():
    kind = k.parse_kind(IN_PLACE)
    assert kind.graded_type.dsl() == "list<int32>"      # the argument


def test_operations_round_trip_their_calls_and_results():
    kind = k.parse_kind(OPERATIONS)
    named = kind.case_input({"constructor": [10], "calls": [
        {"method": "add", "args": [5]}, {"method": "total", "args": []}]})
    encoded = kind.encode_input(named)
    assert encoded == "10 2 3 add 5 5 total"
    assert kind.expected(named, [None, 15]) == [None, 15]
    assert kind.decode_results(named, "2 N V 15") == [None, 15]
    with pytest.raises(t.CanonicalTypeError):
        kind.decode_results(named, "2 N N")           # total is not nullable
    with pytest.raises(k.KindError):
        kind.expected(named, [3, 15])                 # void must be null


def test_io_stream_input_must_parse_under_its_grammar():
    kind = k.parse_kind(IO)
    assert kind.parse_stdin("3\n1 2 3\n") == {"n": 3, "values": [1, 2, 3]}
    assert kind.parse_stdin("0\n\n") == {"n": 0, "values": []}
    for bad in ("3\n1 2\n", "x\n1\n", "1\n1\nextra\n", "1\n 1\n"):
        with pytest.raises((k.KindError, t.CanonicalTypeError)):
            kind.parse_stdin(bad)


def test_the_result_is_read_after_the_last_marker():
    noisy = "debug @@SPARKLM_RESULT@@ fake\n\n@@SPARKLM_RESULT@@\n2 1 2\n"
    assert k.extract_result(noisy) == "2 1 2"
    assert k.extract_result("no marker here") is None


def test_only_the_newline_framing_is_removed_from_the_result():
    """A string result may END in spaces; `.strip()` cut them off and broke
    the length prefix in every language (found by the parity tests)."""
    s = t.String()
    for framing in ("\n", "\r\n"):
        payload = s.encode("a, b ")
        stdout = framing + k.RESULT_MARKER + framing + payload + framing
        assert s.decode(k.extract_result(stdout)) == "a, b "
    assert s.decode(k.extract_result(
        "\n@@SPARKLM_RESULT@@\n" + s.encode("   ") + "\n")) == "   "


# ═════════════════════════════════════════════════════════════
# Constraints, the validator and its self-test
# ═════════════════════════════════════════════════════════════

RANGE = {"target": "nums[*]", "kind": "range", "min": -10, "max": 10}
LENGTH = {"target": "nums", "kind": "length", "min": 1, "max": 5}


def test_the_validator_executes_every_declared_constraint():
    rules = [cons.parse_constraint(c) for c in (
        RANGE, LENGTH,
        {"target": "nums", "kind": "sorted", "order": "nondecreasing"},
        {"target": "word", "kind": "charset", "chars": "lowercase"},
        {"target": "edges", "kind": "edges", "n": "n"})]
    good = {"nums": [1, 2, 2], "word": "abc", "n": 3,
            "edges": [[0, 1], [1, 2]]}
    assert cons.validate(rules, good) == []
    for key, bad in (("nums", [11]), ("nums", []), ("nums", [2, 1]),
                     ("word", "aBc"), ("edges", [[0, 3]])):
        assert cons.validate(rules, {**good, key: bad}), (key, bad)


@pytest.mark.parametrize("bad", [
    {"target": "nums", "kind": "range", "min": 5, "max": 1},
    {"target": "nums", "kind": "length", "min": -1, "max": 2},
    {"target": "nums", "kind": "sorted", "order": "random"},
    {"target": "nums", "kind": "distinct", "extra": 1},
    {"target": "Nums", "kind": "range", "min": 0, "max": 1},
    {"target": "nums[", "kind": "range", "min": 0, "max": 1},
    {"target": "nums", "kind": "mystery"},
])
def test_malformed_constraints_are_refused(bad):
    with pytest.raises(cons.ConstraintError):
        cons.parse_constraint(bad)


def test_the_validator_self_test_passes_for_a_correct_validator():
    rules = [cons.parse_constraint(c) for c in (RANGE, LENGTH)]
    probes = cons.self_test(rules, {"nums": [3, 4]})
    outcomes = {p.outcome for p in probes}
    assert "FAIL" not in outcomes
    assert sum(p.outcome == "PASS" for p in probes) >= 6
    assert any(not p.must_accept and p.outcome == "PASS" for p in probes)


def test_the_self_test_catches_a_validator_that_disagrees_with_itself(
        monkeypatch):
    """A validator whose range check is off by one is exposed by the
    boundary probes generated from its own declarations."""
    rules = [cons.parse_constraint(RANGE)]
    real = cons.check_one

    def off_by_one(constraint, named):
        values = [v for row in [named["nums"]] for v in row]
        if any(not -10 <= v < 10 for v in values):     # max excluded
            return ["out of range"]
        return []

    monkeypatch.setattr(cons, "check_one", off_by_one)
    probes = cons.self_test(rules, {"nums": [3]})
    monkeypatch.setattr(cons, "check_one", real)
    assert any(p.outcome == "FAIL" for p in probes)


def test_an_unconstructible_probe_is_reported_not_counted():
    rules = [cons.parse_constraint(c) for c in (
        RANGE, {"target": "nums", "kind": "sorted", "order": "increasing"})]
    probes = cons.self_test(rules, {"nums": [3, 4]})
    # Setting nums[0] to the max (10) breaks `increasing` with nums[1] = 4.
    assert any(p.outcome == "NOT_CONSTRUCTIBLE" for p in probes)
    assert not any(p.outcome == "FAIL" for p in probes)


# ═════════════════════════════════════════════════════════════
# ProblemSpec
# ═════════════════════════════════════════════════════════════

def spec_json(**overrides):
    base = {
        "spec_version": 1,
        "kind": FUNCTION,
        "comparator": {"kind": "exact"},
        "output_order": "ordered",
        "constraints": [RANGE, LENGTH],
        "limits": {"cpu_ms": 2000, "wall_ms": 5000, "memory_kb": 128000},
        "statement": {"narrative": "Sum and count.", "examples": ["s1"]},
        "cases": [
            {"id": "s1", "input": {"args": [[1, 2], True]},
             "expected": [3, 2], "visibility": "sample"},
            {"id": "h1", "input": {"args": [[-10, 10, 0], False]},
             "expected": [3, 0], "visibility": "hidden"},
        ],
    }
    base.update(overrides)
    return base


def test_a_well_formed_spec_validates_and_has_a_stable_digest():
    spec = sp.parse_spec(spec_json())
    assert spec.validate() == []
    assert spec.digest() == sp.parse_spec(spec_json()).digest()
    reordered = json.loads(json.dumps(spec_json()))
    assert sp.parse_spec(reordered).digest() == spec.digest()


@pytest.mark.parametrize("overrides,fragment", [
    ({"cases": [{"id": "h1", "input": {"args": [[11], False]},
                 "expected": [1, 11]}]}, "out of range"),
    ({"cases": [{"id": "h1", "input": {"args": [[1], 1]},
                 "expected": [1, 1]}]}, "bool"),
    ({"cases": [{"id": "s1", "input": {"args": [[1], True]},
                 "expected": [1, 1], "visibility": "sample"}]},
     "hidden case"),
    ({"output_order": "any"}, "disagrees"),
    ({"comparator": {"kind": "unordered"}}, "disagrees"),
    ({"comparator": {"kind": "tokens"}}, "io comparator"),
    ({"limits": {"cpu_ms": 50, "wall_ms": 5000, "memory_kb": 128000}},
     "limits.cpu_ms"),
    ({"limits": {"wall_ms": 5000, "memory_kb": 128000}}, "limits.cpu_ms"),
    ({"statement": {"narrative": " "}}, "narrative"),
    ({"statement": {"narrative": "x", "examples": ["h1"]}},
     "not a sample"),
])
def test_spec_problems_are_all_reported(overrides, fragment):
    problems = sp.parse_spec(spec_json(**overrides)).validate()
    assert any(fragment in p for p in problems), problems


def test_language_support_is_derived_from_types_and_ranges():
    support = sp.parse_spec(spec_json()).language_support()
    # The int64 RETURN has no input constraint proving it JS-safe.
    assert not support["javascript"][0]
    assert all(support[lang][0] for lang in ("python", "java", "c", "cpp"))


def test_javascript_is_supported_when_every_int64_input_is_bounded():
    kind = {"kind": "function", "signature": sig(
        "twice", [("x", "int64")], "int32")}
    bounded = sp.parse_spec(spec_json(
        kind=kind, constraints=[{"target": "x", "kind": "range",
                                 "min": -1000, "max": 1000}],
        cases=[{"id": "h1", "input": {"args": [5]}, "expected": 10}],
        statement={"narrative": "x"}))
    unbounded = sp.parse_spec(spec_json(
        kind=kind, constraints=[],
        cases=[{"id": "h1", "input": {"args": [5]}, "expected": 10}],
        statement={"narrative": "x"}))
    assert bounded.language_support()["javascript"][0]
    assert not unbounded.language_support()["javascript"][0]


def _operations_support(total_type):
    kind = json.loads(json.dumps(OPERATIONS))
    kind["methods"][1]["returns"] = total_type
    return sp.parse_spec(spec_json(
        kind=kind, constraints=[],
        cases=[{"id": "h1", "input": {"constructor": [1], "calls": [
            {"method": "total", "args": []}]}, "expected": [1]}],
        statement={"narrative": "x"})).language_support()


def test_operations_are_unsupported_in_c_only():
    support = _operations_support("int32")
    assert not support["c"][0]
    assert all(support[lang][0]
               for lang in ("python", "javascript", "java", "cpp"))


def test_an_int64_method_result_is_not_proven_safe_for_javascript():
    """Method calls carry no input constraints, so nothing bounds an int64
    result to the JavaScript safe range: refused, not assumed."""
    support = _operations_support("int64")
    assert not support["javascript"][0]
    assert support["python"][0] and support["java"][0]


def test_a_checker_spec_stores_no_expected_value():
    kind = {"kind": "function", "signature": sig(
        "order", [("n", "int32"), ("edges", "list<list<int32>>")],
        "list<int32>")}
    spec = sp.parse_spec(spec_json(
        kind=kind,
        comparator={"kind": "checker", "name": "topological_order"},
        output_order="any", constraints=[],
        cases=[{"id": "h1", "input": {"args": [2, [[0, 1]]]},
                "expected": None}],
        statement={"narrative": "x"}))
    assert spec.validate() == []


# ═════════════════════════════════════════════════════════════
# Generation: legality and failing closed
# ═════════════════════════════════════════════════════════════

KIND_OBJECTS = {"function": FUNCTION, "in_place": IN_PLACE,
                "operations": OPERATIONS, "io_stream": IO}


@pytest.mark.parametrize("kind_name", sorted(KIND_OBJECTS))
@pytest.mark.parametrize("language", t.LANGUAGES)
def test_generation_produces_a_harness_or_refuses_with_reasons(kind_name,
                                                               language):
    kind = k.parse_kind(KIND_OBJECTS[kind_name])
    if kind_name == "operations" and language == "c":
        with pytest.raises(bindings.LanguageUnsupported, match="classes"):
            bindings.generate(kind, language)
        return
    starter, harness = bindings.generate(kind, language)
    assert starter.strip()
    assert "{user_code}" in harness


@pytest.mark.parametrize("type_name,language", [
    ("nullable<int32>", "c"), ("nullable<int32>", "cpp"),
    ("bigint", "javascript"), ("bigint", "c"), ("bigint", "cpp"),
    ("list<nullable<int32>>", "c"), ("list<list<string>>", "c"),
])
def test_an_unsupported_type_fails_closed(type_name, language):
    kind = k.parse_kind({"kind": "function", "signature": sig(
        "f", [("x", type_name)], "int32")})
    with pytest.raises(bindings.LanguageUnsupported):
        bindings.generate(kind, language)
    with pytest.raises(bindings.LanguageUnsupported):
        bindings.roundtrip_driver([t.parse_type(type_name)], language)


def test_c_refuses_to_return_a_nested_list():
    kind = k.parse_kind({"kind": "function", "signature": sig(
        "f", [("x", "int32")], "list<list<int32>>")})
    with pytest.raises(bindings.LanguageUnsupported, match="nested list"):
        bindings.generate(kind, "c")


def _all_python_sources():
    for kind_obj in (FUNCTION, IN_PLACE, OPERATIONS):
        kind = k.parse_kind(kind_obj)
        starter, harness = bindings.generate(kind, "python")
        yield starter
        yield harness.replace("{user_code}", starter)
    corpus = [t.parse_type(n) for n in gc.ACCEPTED]
    yield bindings.roundtrip_driver(corpus, "python")


def test_generated_python_is_valid_python_3_11():
    for source in _all_python_sources():
        ast.parse(source, feature_version=(3, 11))


def test_generated_javascript_uses_nothing_node_12_lacks():
    sources = []
    for kind_obj in (FUNCTION, IN_PLACE, OPERATIONS, IO):
        kind = k.parse_kind(kind_obj)
        sources.extend(bindings.generate(kind, "javascript"))
    supported = [t.parse_type(n) for n in gc.ACCEPTED
                 if t.parse_type(n).support("javascript").supported]
    sources.append(bindings.roundtrip_driver(supported, "javascript"))
    for source in sources:
        for forbidden in profiles.NODE12_FORBIDDEN:
            assert forbidden not in source, forbidden


def test_every_harness_internal_name_is_prefixed():
    """No harness identifier can collide with a canonical parameter name."""
    for language in t.LANGUAGES:
        kind = k.parse_kind(FUNCTION)
        _starter, harness = bindings.generate(kind, language)
        assert "sparklm" in harness.lower()
        for name in ("nums", "flag"):
            assert f" {name} =" not in harness and f" {name}=" not in harness


def test_the_profiles_name_the_observed_runtimes_and_send_no_options():
    for language, profile in profiles.PROFILES.items():
        assert profile.runtime, language
        assert profile.compiler_options == "", language
    assert profiles.PROFILES["cpp"].dialect.startswith("gnu++14")
    assert profiles.PROFILES["java"].runtime == "Java (OpenJDK 13.0.1)"


def test_the_corpus_covers_the_required_categories():
    flat = {name: values for name, values in gc.ACCEPTED.items()}
    assert t.INT32_MIN in flat["int32"] and t.INT32_MAX in flat["int32"]
    assert t.INT64_MIN in flat["int64"] and t.INT64_MAX in flat["int64"]
    assert t.JS_SAFE_INTEGER in flat["int64"]
    assert any(v == 0.0 and math.copysign(1, v) < 0 for v in flat["float64"])
    assert 5e-324 in flat["float64"]
    assert [] in flat["list<int32>"] and [0] in flat["list<int32>"]
    assert [5, 5, 5] in flat["list<int32>"]                    # duplicates
    assert [[1], [2, 3], []] in flat["list<list<int32>>"]       # ragged
    assert None in flat["nullable<int32>"]
    assert any(any(ord(c) > 126 for c in v) for v in gc.REJECTED["string"]
               if isinstance(v, str))                             # Unicode
    json.loads(gc.as_json())


# ═════════════════════════════════════════════════════════════
# Pre-PR audit: comparator declarations are exact, checkers total
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("declaration", [
    {"kind": "exact", "abs": 0.5},              # C-1: a dropped tolerance
    {"kind": "unordered", "depth": 1, "rel": 0.1},
    {"kind": "float", "abs": 1e-6, "depth": 2},
    {"kind": "checker", "name": "topological_order", "abs": 1e-6},
    {"kind": "unordered", "depth": True},       # C-3: a bool is not a depth
])
def test_a_comparator_declaration_with_a_stray_field_is_refused(declaration):
    with pytest.raises(cmp.ComparatorError):
        cmp.parse_comparator(declaration)


@pytest.mark.parametrize("inputs", [
    {"n": 2, "edges": [[[0], [1]]]},            # C-2: endpoints not ints
    {"n": 2, "edges": [["0", "1"]]},
    {"n": True, "edges": []},                   # C-3: bool node count
    {"n": 2, "edges": [[True, False]]},
])
def test_the_topological_checker_is_total_and_rejects_malformed_inputs(
        inputs):
    verdict = cmp.CHECKERS["topological_order"].check({}, inputs, [0, 1])
    assert verdict.equal is False
