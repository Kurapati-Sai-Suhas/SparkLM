# D-core Phases 0–4: pre-PR hardening audit

This is an independent audit of `ecbfee5..qp-dcore-phases-0-4` against the D-core build contract. The fixes are listed in the commit message. This file records the decisions and preflight results the PR reviewer needs.

## 1. C/C++ learner contract (Part 9)

**Status: decision required. No switch is implemented.**

### What a learner does today (production, read-only, 2026-10-14)

| | C | C++ |
|---|---|---|
| Stored starters | 20 (all free-function signatures) | 1,759 (1,753 `class Solution`, 6 other) |
| Starters that contain `main` | **0** | **0** |
| Per-question wrappers | 0 | 0 |
| What the grader runs | the learner's text, unchanged (`self_contained`) | the same |
| Who owns `main` | the learner | the learner |
| Who parses stdin | the learner: the v1 JSON-per-line encoding, by hand | the same |
| Who prints stdout | the learner | the learner |
| Arrays, strings, structures | whatever the learner's parser makes of the stored text | the same |
| Editor content without a stored starter | a `main` skeleton that says "read stdin, print the answer" | the same |

The current contract contradicts itself. When a starter exists, the editor shows a C++ `class Solution` or a C function signature, but the grader compiles the learner's text as a whole program. A learner who fills in the method they are given gets a link error, because no `main` exists. To pass, they must write `main` themselves and hand-parse JSON-like stdin.

### What D-core generates

The harness owns `main`, stdin and stdout. It decodes the canonical token stream, calls the learner's function, and encodes the result.

| Type | C++ | C |
|---|---|---|
| Arrays | `vector<T>` | pointer + length, LeetCode style (`int* nums, int numsSize`) |
| Strings | `std::string` | `char*` |
| Trees | `TreeNode*` | `struct TreeNode*` |
| Linked lists | `ListNode*` | `struct ListNode*` |

The learner writes only the function body.

### Can both models coexist?

Yes, per question version and per language. The binding is part of what a version records.
- A **legacy snapshot version** records harness `{user_code}` for C/C++, which is the whole-program contract.
- A **canonical version** records the generated harness.

A submission already stores the harness digest it ran with, so old submissions stay interpretable after a switch.

### Recommendation

1. **New questions:** function binding only.
2. **Existing questions:** switch at canonicalisation, never in place.
   - The switch is a new version with change class `LANGUAGE_BINDING` for C and C++, so C/C++ certification must be re-earned.
   - The editor shows the generated starter of the version being served.
   - A learner's in-progress C/C++ code is not migrated. The UI should say the starter changed.
3. **`io_stream` problems** keep whole-program for every language, because the learner owns I/O there by design.
   - The generated `{user_code}` harness is **execution-tested locally** in all five languages: `groups/test_canonical_io_parity.py`, 83 tests, closing the audit's P2 gap.
   - That is adapter evidence only, not production evidence.
4. **Until you decide,** the census reports C and C++ as ⚠️ PARTIAL ("learner contract change pending decision") on every otherwise-convertible question.

## 2. Migration preflight, 0055–0058 (Part 14)

**Status: safe to apply to the production database as it is today. Not applied.**

| Check | Result |
|---|---|
| Production state | PostgreSQL 17.11; latest applied migration `0054_contract_migration_action_class` |
| Ordering | 0055 → 0056 → 0057 → 0058, a linear chain on 0054; `makemigrations --check` reports no drift |
| Forward / backward / forward | applied 0001–0058, rolled back to 0054 and re-applied on a disposable PG 15 database: clean |
| Table sizes | `groups_question` 2,926; `groups_codesubmission` 44 rows in 8 partitions; `groups_oracleexecution` 238 |
| Existing objects | Oracle triggers `append_only` and `ownership`; 0056/0057 replace the `append_only` function in place; no name collisions |
| Locks | every ALTER adds a nullable column or a column with a constant default (metadata-only on PG 11+); indexes are built on tables of ≤ 238 rows, so each lock lasts milliseconds |
| Partitions | new columns, foreign keys and the row trigger on `groups_codesubmission` propagate to existing partitions and are cloned onto partitions attached later (tested) |
| Deploy window | `source_class` keeps a database default, so code deployed before the migration can still insert Oracle rows |
| Behaviour change | the trusted-content trigger (0058) refuses any edit of the 6 trusted questions' graded content until they are demoted; nothing in the current workflow edits them |
| Data loss | none on apply. Rolling back after use drops the new tables and provenance columns with their data. |
| `lock_timeout` | 0 in production. Run the migration with `SET lock_timeout = '5s'` so it cannot queue behind a long transaction. |

**Deploy order:** migrate first, then deploy code. **Roll back** code first, then migrations, and only if no provenance data needs keeping.

## 3. "Safe to canonicalise" (Part 13)

These are the census classes.

**SAFE_TO_CANONICALIZE** (`SAFELY_CONVERTIBLE`) means the stored representation converts without any decision. Every condition below holds:
- every type is declared, and every integer width is declared by the Java and C++ starters and agrees between them;
- the statement names no bound beyond that width;
- every case converts under the contract language's own binding;
- no name the statement uses changes;
- the statement allows only one answer.

It **says nothing** about:
- whether the stored answers are correct (needs execution — BLOCKED — PROVIDER CAPACITY);
- whether the suite is adequate (185 of the 186 are below 12 cases);
- the C/C++ contract change.

**HUMAN_CONFIRMATION_REQUIRED** (`HUMAN_REVIEW_REQUIRED`) means representable, but a person must decide something first.

**QUARANTINE** means not a readable problem, or withheld by a recorded decision.

The audit found two classes of false SAFE results and closed both:

| Defect | Count | Example | Now |
|---|---|---|---|
| Statement bound above the starters' agreed width | 2 | q400 (`n <= 10^18`, `int n`), q564 (`n <= 10^14`) | `STATEMENT_BOUND_EXCEEDS_WIDTH` |
| Renamed parameter still named in the statement | 7 questions, 9 names | q363 (`A`, `K`) | `RENAMED_NAME_IN_STATEMENT` |

## 4. Security (Part 15)

- **No credential in the current tree or in any commit of this branch.** Checked by pattern count, without printing values.
- **The Judge0 key** comes from the environment only, never appears in a repr, and is sent only to a `*.rapidapi.com` host.
- **Gemini: still OPEN.** One Google-style key is reachable in 3 historical commits of the public repository. No key is in the local `.env`, so whether the deployed key is the exposed one cannot be checked from here. **Rotate it at the provider if that has not been done.**
- **New tables have no exposure path.** Versions, artifacts, evidence and runtime identities have no API, serializer or admin page. Artifacts duplicate hidden tests and must stay that way.
- **The per-question census report** holds hidden-input ranges. The command refuses to write it inside the repository.

## 5. Observability (Part 16)

A Java Wrong Answer can be reconstructed from the submission row. `test_dcore_observability` proves each item:
- question version and content digest;
- harness digest;
- grading-code digest, which now includes the comparator and the status machine;
- runtime identity and assurance;
- limits and their source;
- per-case outcome, provider status, output hash and token;
- verdict and frozen eligibility.

The trust state at the time is not a column. It is the frozen `adaptive_eligible` decision plus the promote and demote audit rows.
