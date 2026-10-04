"""
The golden corpus (D-core Phase 2). PURE data.

Language-independent canonical values, keyed by type, chosen to cover the
categories every adapter must survive:

    zero, one, negative, minimum and maximum of each integer width, the
    JavaScript safe-integer edge, empty, singleton, nested and ragged, duplicate
    elements, null where the type allows it, floating-point edges (-0.0,
    subnormal, the largest double, values with no short decimal form), strings
    with spaces, punctuation and backslashes, and structural shapes (an
    unbalanced tree, a single node, an empty tree / list).

`ACCEPTED[type]` must round-trip unchanged through every language that
supports the type. `REJECTED[type]` must be refused by the type's validator
(the canonical side), so no adapter is ever handed one — Unicode is here,
because `string` is printable ASCII until a Unicode type exists.

The corpus is the same object for every language; `as_json()` renders it as
canonical JSON for anyone who wants to read it without Python.
"""

import json

from groups.canonical import types as t

INT32_MIN, INT32_MAX = t.INT32_MIN, t.INT32_MAX
INT64_MIN, INT64_MAX = t.INT64_MIN, t.INT64_MAX
JS_SAFE = t.JS_SAFE_INTEGER

PUNCTUATION = "!\"#$%&'()*+,-./:;<=>?@[" + chr(92) + "]^_`{|}~"

ACCEPTED = {
    "bool": [True, False],
    "int32": [0, 1, -1, 42, -100000, INT32_MIN, INT32_MAX],
    "int64": [0, 1, -1, INT64_MIN, INT64_MAX, JS_SAFE, -JS_SAFE,
              JS_SAFE + 1, 2 ** 32],
    "bigint": [0, -1, 10 ** 40, -(10 ** 40) + 7, INT64_MAX + 1],
    "float64": [0.0, -0.0, 1.0, -1.5, 0.1, 1e23, 5e-324,
                2.2250738585072014e-308, 1.7976931348623157e308,
                -1.7976931348623157e308, 3.141592653589793, 1e-07,
                123456789.125, 2.0, 1e21],
    "string": ["", "a", "hello world", "  padded  ", PUNCTUATION,
               "0123456789", "aaaa", "N", "V", "@@SPARKLM_RESULT@@"],
    "list<int32>": [[], [0], [1, 2, 3], [INT32_MIN, INT32_MAX], [5, 5, 5],
                    [-1, 0, 1]],
    "list<int64>": [[], [INT64_MAX, INT64_MIN], [JS_SAFE, -JS_SAFE]],
    "list<float64>": [[], [0.1, -0.0, 1e23], [5e-324]],
    "list<bool>": [[], [True, False, True]],
    "list<string>": [[], [""], ["a", "bb", "a b"], ["x", "x"]],
    "list<bigint>": [[], [1, -(10 ** 30)]],
    "list<list<int32>>": [[], [[]], [[1], [2, 3], []], [[1, 2], [3, 4]]],
    "list<list<string>>": [[], [["a"], [], ["b", "c d"]]],
    "list<nullable<int32>>": [[], [None], [1, None, 3]],
    "nullable<int32>": [None, 0, -5, INT32_MAX],
    "nullable<string>": [None, "", "x y"],
    "nullable<float64>": [None, -0.0, 0.5],
    "nullable<bool>": [None, True, False],
    "fixed_list<int32,2>": [[0, 1], [-1, -1]],
    "fixed_list<float64,3>": [[0.0, 1.5, -2.25]],
    "tree<int32>": [[], [1], [1, 2, 3], [1, None, 2, 3],
                    [5, 4, 8, 11, None, 13, 4, 7, 2, None, None, None, 1],
                    [INT32_MIN, None, INT32_MAX], [0, 0, 0]],
    "linked_list<int32>": [[], [1], [1, 2, 3, 4, 5], [7, 7, 7],
                           [INT32_MIN, INT32_MAX]],
}

REJECTED = {
    "bool": [0, 1, "true", None],
    "int32": [INT32_MAX + 1, INT32_MIN - 1, True, 1.5, "1", None],
    "int64": [INT64_MAX + 1, INT64_MIN - 1, False],
    "bigint": [True, 1.0, "10"],
    "float64": [float("nan"), float("inf"), float("-inf"), 1, True, "0.1"],
    "string": ["caf" + chr(0xE9), "tab" + chr(9) + "here",
               "line" + chr(10) + "break", chr(0x1F600), "del" + chr(127),
               chr(31), None, 5],
    "list<int32>": [None, [1, None], [INT32_MAX + 1], "1,2", (1, 2)],
    "nullable<int32>": [INT32_MAX + 1, "x"],
    "fixed_list<int32,2>": [[1], [1, 2, 3], []],
    "tree<int32>": [[None], [1, None], [1, None, None],
                    [1, None, None, 2], "1,2"],
    "linked_list<int32>": [[None], [1.0]],
}


def as_json():
    """The accepted corpus as canonical JSON (types as keys)."""
    payload = {
        name: [t.parse_type(name).to_json(v) for v in values]
        for name, values in ACCEPTED.items()
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))
