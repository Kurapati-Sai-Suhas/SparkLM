# Canonicalisation census — D-core Phase 4

## Current counts: 2026-10-14, after the pre-PR audit

**These counts supersede the 2026-10-04 counts below and every earlier census.**

- **Snapshot:** one REPEATABLE READ, READ ONLY transaction.
- **Run size:** 2,926 questions, 0 errors.
- **Aggregates:** `aggregates-2026-10-14.json`.

| Class | 2026-10-04 | **2026-10-14** | Servable now | Trusted |
|---|---:|---:|---:|---:|
| CANONICAL_ALREADY | 0 | **0** | 0 | 0 |
| SAFELY_CONVERTIBLE (= SAFE_TO_CANONICALIZE) | 195 | **186** | 186 | 0 |
| HUMAN_REVIEW_REQUIRED (= HUMAN_CONFIRMATION_REQUIRED) | 1,547 | **1,556** | 1,388 | 6 |
| UNSUPPORTED | 38 | **38** | 20 | 0 |
| QUARANTINE | 1,146 | **1,146** | 7 | 0 |

**Why 9 questions left SAFE.** The audit found two kinds of false "safe" (details in `docs/dcore_audit/PRE_PR_AUDIT.md` §3):
- **Statement bound above the starters' width:** q400 (`n <= 10^18`) and q564 (`n <= 10^14`) declare `int` in both Java and C++. Across the whole bank, `STATEMENT_BOUND_EXCEEDS_WIDTH` covers 4 questions.
- **Renamed parameter still named in the statement:** 7 questions, e.g. q363's `A` and `K`. Across the bank, `RENAMED_NAME_IN_STATEMENT` covers 118 questions; most were already non-safe for other reasons.

**Per-language status, quarantine excluded:**

| Language | ✅ VERIFIED | ⚠️ PARTIAL | ❌ UNSUPPORTED | 🔲 NOT TESTED |
|---|---:|---:|---:|---:|
| Python | 0 | 1,556 | 38 | 186 |
| JavaScript | 0 | 1,556 | 38 | 186 |
| Java | 0 | 1,556 | 38 | 186 |
| C | 0 | 1,596 | 184 | **0** |
| C++ | 0 | 1,740 | 40 | **0** |

C and C++ show 0 NOT TESTED by design. Every otherwise-convertible question is ⚠️ PARTIAL there until you decide on the learner contract (whole program today, generated function binding in D-core). See `docs/dcore_audit/PRE_PR_AUDIT.md` §1.

**What SAFE does not mean:**
- It says nothing about whether the stored answers are correct; that needs execution (BLOCKED — PROVIDER CAPACITY).
- It says nothing about whether the suite is adequate.
- It does not cover the C/C++ contract change.

## Original Phase 4 run: 2026-10-04 (superseded)

**Run:** 2026-10-04 17:20 UTC against production. The run was read-only.

- **Database:** `neondb`
- **Role:** `learnlm_census_ro`. It holds no write privilege on any guarded table, and it has no database `CREATE`.
- **Latest applied migration:** `0054`. The D-core tables from 0055–0057 are **absent** from production, so the census checked for them with `to_regclass` and never queried them.
- **Run size:** 2,926 questions, 0 errors, 7 queries, 25.4 s.
- **Aggregates:** `aggregates-2026-10-04.json`. It holds counts only and quotes no stored value.
- **Per-question report:** written outside the repository. It contains hidden-input ranges, so it is grading data, and the command refuses to write it inside the repository.

```bash
python manage.py canonical_census --out <outside-repo>/census.json --summary-out docs/canonical_census/aggregates-<date>.json
```

## What it answers

Can the **stored** content of a question be expressed in the canonical model (`groups/canonical`) **without a semantic decision**?

The census never converts, repairs, executes or writes anything. When stored evidence does not settle a question, the census reports it as an ambiguity for a person to resolve; it never makes the decision itself.

| Class | Meaning |
|---|---|
| `QUARANTINE` | Not a readable problem, or withheld by a recorded decision. This covers a placeholder statement, no hidden tests, every case malformed, a content-quarantine entry, or a broken trust invariant. |
| `CANONICAL_ALREADY` | The latest version carries a `PROBLEM_SPEC` artifact that parses and validates. |
| `UNSUPPORTED` | Something the canonical model cannot represent. Examples are `dict`, `Node`, a custom class, a 3-deep list, a variadic signature, or text outside printable ASCII. |
| `HUMAN_REVIEW_REQUIRED` | Representable, but only after a decision. Typical decisions are integer width, an undeclared type, the in-place target, an operations encoding, the comparator, a float tolerance, or a refused case. |
| `SAFELY_CONVERTIBLE` | Every field derives from stored structure, and every stored case converts under the resolved types. |

### Rules that keep it from guessing

- **Integer width** comes only from the Java and C++ starters, and only where they declare it and agree. Test values never decide a width: they can disprove one, but they cannot prove one.
- **Case values** are read through the contract language's own binding: v1 through Python's harness binding, and v3 through `build_invocation`.
- **Answers** are read with a strict round trip (`intended_answer`).
- **Tree and linked-list questions** under v1 have never executed as intended. Their cases are read as one JSON value per line, and are at best **ambiguous** (`STRUCTURAL_ENCODING`).
- **Comparators:** the legacy grader compares normalised text exactly.
  - A statement that allows several answers ("in any order", "return any of them") contradicts that, and is flagged.
  - A float answer leaves the tolerance undecided, and is flagged.
- **Names:** `snake_case`, all-capitals and UpperCamel names are rewritten to lowerCamelCase. Each of these has exactly one mechanical reading. A name that some language reserves is a decision.

## Results

### Class per question

| Class | Questions | Servable now | Trusted (`ORACLE_VERIFIED`) |
|---|---:|---:|---:|
| CANONICAL_ALREADY | **0** | 0 | 0 |
| SAFELY_CONVERTIBLE | **195** | 195 | 0 |
| HUMAN_REVIEW_REQUIRED | **1,547** | 1,379 | 6 |
| UNSUPPORTED | **38** | 20 | 0 |
| QUARANTINE | **1,146** | 7 | 0 |
| **Total** | **2,926** | 1,601 | 6 |

- **CANONICAL_ALREADY is 0 by construction, not by measurement.** No canonical spec has been written anywhere yet, and the tables do not exist in production.
- **SAFELY_CONVERTIBLE does not mean ready.**
  - 194 of the 195 have fewer than 12 hidden tests (`MIN_HIDDEN_TESTS`).
  - None has a canonical reference, adequacy evidence or certification.
  - 45 return a string. Legacy grading ignores a returned string's edge whitespace, but canonical exact comparison does not.
- **All six trusted questions need review:**
  - Four have a generic `Object f(Object...)` Java starter, so the signatures disagree.
  - The other two have an undeclared integer width or return type.
  - The census changes nothing about their trust.
- **Most quarantines are placeholders:**

  | Reason | Questions |
  |---|---:|
  | Unauthored placeholders (`NOT_AUTHORED`) | 1,137 |
  | Malformed suites | 7 |
  | Empty suite | 1 |
  | q98 (content quarantine) | 1 |

### Primary repair class

A question's primary class is the first decision a reviewer would face.

| Repair class | Questions |
|---|---:|
| WITHHOLD | 1,146 |
| TYPE_CONFIRMATION | 1,050 |
| CASE_REPAIR | 319 |
| MECHANICAL_CONVERSION | 195 |
| KIND_DECISION | 108 |
| COMPARATOR_DECISION | 41 |
| MODEL_EXTENSION | 38 |
| STRUCTURAL_ENCODING_CONFIRMATION | 17 |
| CONTRACT_DISAGREEMENT | 11 |
| NAME_DECISION | 1 |

### Ambiguities

These counts exclude quarantine. One question can carry several ambiguities.

| Ambiguity | Questions |
|---|---:|
| CASES_REFUSED (the contract language refuses ≥ 1 stored case) | 1,033 |
| WIDTH_UNDECLARED (Python `int` with no Java/C++ width) | 732 |
| TYPE_UNDECLARED (an unannotated parameter or return) | 335 |
| STRUCTURAL_ENCODING (tree/linked list never executed under v1) | 111 |
| STATEMENT_ALLOWS_SEVERAL_ANSWERS | 84 |
| KIND_OPERATIONS (design class) | 49 |
| NO_GRADED_METHOD | 37 |
| JAVA_SIGNATURE_DISAGREES | 24 |
| FLOAT_TOLERANCE | 22 |
| KIND_IN_PLACE_TARGET | 20 |
| CPP_SIGNATURE_DISAGREES | 19 |
| TUPLE_LIST_MAPPING | 9 |
| JAVASCRIPT_SIGNATURE_DISAGREES | 6 |
| CONTRADICTORY_CASES | 4 |
| OWN_WRAPPER | 3 |
| VALUE_EXCEEDS_DECLARED_WIDTH | 3 |
| SET_MAPPING | 1 |
| NAME_RESERVED | 1 |

**Integer width evidence:** 2,372 int positions in the bank were checked.

| Evidence | Positions |
|---|---:|
| Java and C++ agree | 756 |
| C++ only | 3 |
| None | 1,613 |
| Disagree | 0 |

**Outside the model:** 38 questions, counted by first cause. Every one is `UNSUPPORTED` in all five languages.

| Cause | Questions |
|---|---:|
| `Node` | 13 |
| `dict` (several forms) | 6 |
| Text outside printable ASCII | 6 |
| Heterogeneous or nested tuples | 4 |
| `list<tree>` / `list<linked_list>` | 3 |
| Other: `ImmutableListNode`, `Employee`, a tuple of trees, a 3-deep list, a nullable list | 5 |
| Variadic | 1 |

### Per-language status

These counts exclude quarantine (1,780 questions).

| Language | ✅ VERIFIED | ⚠️ PARTIAL | ❌ UNSUPPORTED | 🔲 NOT TESTED |
|---|---:|---:|---:|---:|
| Python | 0 | 1,547 | 38 | 195 |
| JavaScript | 0 | 1,547 | 38 | 195 |
| Java | 0 | 1,547 | 38 | 195 |
| C | 0 | 1,408 | 184 | 188 |
| C++ | 0 | 1,545 | 40 | 195 |

- **✅ VERIFIED is 0 in every language.** Certification requires execution evidence on a PINNED runtime, and production execution is **BLOCKED — PROVIDER CAPACITY**.
- **🔲 NOT TESTED** means the canonical adapter supports every type and the kind, but nothing has executed for that question.
- **⚠️ PARTIAL** means an open decision. JavaScript `int64` is also always PARTIAL, because no legacy question declares a range.
- **C's extra refusals:**
  - operations problems (C has no classes);
  - nested-list returns, which need a deferred out-parameter protocol;
  - `list<list<string>>`;
  - nullable scalars.
- **C++ refuses nullable scalars:** gnu++14 has no `std::optional`.

### Cases

| | Cases |
|---|---:|
| Stored | 6,628 |
| Convertible | 851 |
| Ambiguous (wait on a decision) | 2,232 |
| Refused | 3,545 |

| Refusal reason | Cases |
|---|---:|
| Python input arity | 2,554 |
| Python input mis-binds | 388 |
| Answer not in Python's printed form | 223 |
| Malformed | 96 |
| Structural input not one JSON value per line, or wrong arity | 165 |
| Other | 119 |

Hidden-test issues: 1,781 questions are below `MIN_HIDDEN_TESTS`, and 6 have duplicate inputs.

### Against the legacy QP1 categories

| Legacy | SAFELY_CONVERTIBLE | HUMAN_REVIEW | UNSUPPORTED | QUARANTINE |
|---|---:|---:|---:|---:|
| A safe as is | 0 | 6 | 0 | 0 |
| B automated repair | 0 | 176 | 0 | 0 |
| C human review | 0 | 300 | 8 | 1,144 |
| D reference required | 152 | 313 | 7 | 0 |
| E contract repair | 0 | 490 | 2 | 0 |
| F language repair | 43 | 13 | 3 | 0 |
| G structural repair | 0 | 107 | 1 | 0 |
| H quarantine | 0 | 77 | 17 | 2 |
| I design flawed | 0 | 65 | 0 | 0 |

The canonical bar is higher than the legacy one. A legacy "safe as is" question still needs its integer width and starter signatures confirmed before it has a canonical spec.

## Contract changes every conversion carries

- **C and C++ are graded today as self-contained programs** that read raw stdin. The canonical C/C++ bindings are functions, so converting any question changes the C/C++ learner contract. This is a learner-facing change, and it needs its own rollout decision.
- **Legacy grading compares normalised text.** Canonical comparison is typed: floats get an explicit tolerance decision, and strings are compared exactly.
