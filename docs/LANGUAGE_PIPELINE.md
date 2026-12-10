# Language-complete question readiness (QP-L1)

QP1 answered "how ready is this question?" with Python decided and Java and
JavaScript reported as UNKNOWN. QP-L1 answers the question per language:

> For this question, can a learner actually solve, execute, grade, trust and
> adapt in this language?

Every language the website offers gets a pipeline **state** and the blockers
holding it there. Nothing new is stored and no second trust system exists:
the states are read from the starters, the suite, the harness templates and
the trust rows that already exist.

```
python manage.py question_readiness                  # adds the per-language state table
python manage.py question_readiness --questions 121 --json   # per-language blockers
```

## 1. The languages a learner can use

Read from the code, not from older docs:

| Language | Frontend | Backend accepts | Judge0 id | Harness | Starter shape |
|---|---|---|---|---|---|
| Python | selector, every question | `python` | 92 (3.11), env-overridable | v1/v2/v3 reflection over `Solution` | stored for 2,926 questions |
| JavaScript | selector (`js`), every question | `javascript`, `js` | 63 | v1/v2 reflection over `Solution.prototype` | stored for 631 |
| Java | selector, every question | `java` | 62 | v1/v2 reflection over `Solution` (`public class Main` wrapper) | stored for 1,779 |
| C | selector, every question | `c` | 50 | none: self-contained program | stored for 20; otherwise the editor's `main()` skeleton |
| C++ | selector, every question | `cpp`, `c++` | 54 | none: self-contained program | stored for 1,759 (none has `main`); otherwise the editor's skeleton |

- **Registry:** `common/languages.py`. The frontend selector is generated from it
  (`studysphere-ai-11/src/lib/languages.generated.json`).
- **The selector offers all five languages for every question.** A language with
  no stored starter is labelled "no template", not removed.
- **The `languages.ready/blocked` field** of `NextProblemView` is informational,
  and the frontend does not read it.
- **v3 is Python-only:** `prepare_stdin` refuses every other language.

## 2. The execution contract of each language (v1)

Every production question is v1 except three on v3.

| | Python | JavaScript | Java | C / C++ |
|---|---|---|---|---|
| Method | first public method, alphabetical (`dir`) | first own method of `Solution.prototype`, definition order | the public method (reflection order is unspecified) | — |
| Input | whole stdin as JSON (array splatted, object as keywords), else one JSON value per line, else raw text | the same, with `JSON.parse` (no NaN or Infinity) and JS `trim` | one line per parameter: `int`/`Integer` parseInt; `int[]` brackets stripped, split on `[, ]+`; `double`; `boolean` (anything but `true` is false); `String`/`Object` the raw line, quotes and all; **any other type throws** | raw stdin |
| Output | list/dict: `json.dumps` with every space removed; bool: `true`/`false`; else `str()` | arrays/objects: `JSON.stringify` with spaces removed; numbers: JS formatting (`2.0` prints `2`) | `int[]`/`double[]`: space-joined; other arrays: elements space-joined (`int[][]` prints identity hashes); else `toString().trim()` (a List prints `[1, 2]`) | what the program prints |
| Compile | — | — | in `Main.java`: `public class Solution` cannot compile | gcc / g++ |

**The intended value.** The Python starter is the contract of record. "The
value a case means" is what Python binds when Python admits the case, and "the
value an answer means" is the value whose Python rendering is the stored
answer. Every other language is judged by whether it receives and prints that
value.

## 3. The per-language states

A language's state is the FIRST stage it fails, so a later state means every
earlier one holds.

| State | Meaning |
|---|---|
| `NOT_AUTHORED` | placeholder content or no suite (every language) |
| `QUARANTINED` | in the content quarantine (every language) |
| `NOT_SUPPORTED` | the contract defines no harness for the language (v3 outside Python) |
| `STARTER_MISSING` | a reflection language with no stored starter; the harness binds the method a starter declares |
| `CONTRACT_INVALID` | the starter or harness contract is broken (see the causes below) |
| `INPUT_BINDING_INVALID` | at least one case's stdin does not reach the method as the value it means |
| `OUTPUT_INVALID` | at least one stored answer is not what the language prints for that value |
| `EXECUTION_INVALID` | no executor is registered for the language (reserved; none today) |
| `REFERENCE_MISSING` | no APPROVED, active reference in this language |
| `REFERENCE_INVALID` | the reference lacks SUCCESS Oracle runs agreeing with every current case |
| `TEST_SUITE_INVALID` | duplicates, below `MIN_HIDDEN_TESTS`, or no passing quality approval for this language's reference |
| `TRUST_PENDING` | everything holds, but not ORACLE_VERIFIED **in this language** |
| `TRUST_VERIFIED` | ORACLE_VERIFIED in this language, not PUBLISHED |
| `ADAPTIVE_ELIGIBLE` | `adaptive_eligible_for(language)` |

A question already adaptive-eligible in a language whose state is earlier is
reported with `TRUST_INVARIANT_BROKEN`, never inherited.

**Causes reported under `CONTRACT_INVALID`:**
- **Java:**
  - `JAVA_PUBLIC_SOLUTION_CLASS`
  - `JAVA_NO_PUBLIC_METHOD`
  - `JAVA_AMBIGUOUS_PUBLIC_METHODS`
  - `JAVA_NOT_INSTANTIABLE`
  - `JAVA_PARAMETER_UNBINDABLE`
  - `JAVA_RETURN_UNRENDERABLE`
  - `JAVA_TYPE_UNRESOLVED`
  - `JAVA_UNPARSEABLE`
- **JavaScript:** `JS_NO_SOLUTION_CONSTRUCTOR`, `JS_NO_PROTOTYPE_METHOD`, `JS_UNPARSEABLE`.
- **Signature agreement:** `SIGNATURE_DISAGREES`, when the language's starter grades a different arity, type or method than the declared signature.
- **C/C++:** `NO_ENTRY_POINT`, for a stored starter with no `main`.
- **Question-level:** the existing structural causes and `OWN_WRAPPER`.

**Case causes:**
- `INPUT_THROWS`
- `INPUT_MISBINDS`
- `INPUT_ARITY`
- `NON_TEXT_CASE`
- `INTENT_UNESTABLISHED` (the contract language refuses the case, so no intended value exists)
- `OUTPUT_UNPRINTABLE`
- `OUTPUT_NOT_IN_FORM`
- for C/C++: `INCONSISTENT_STDIN_SHAPE` and `INCONSISTENT_ANSWER_FORM`

## 4. C and C++

> **Previous contract (GR-90).** This section, and every C/C++ state QP-L1
> reports, models the whole-program contract that is deployed today. The
> approved C/C++ function-binding contract (2026-10-14) is not modelled here,
> so a C/C++ signature that disagrees with the declared one is not detected.
> See §9.

The learner writes a complete program; nothing wraps, binds or renders. So
the checks are:
- **The starter must link.** A stored starter must define `main`. With no stored
  starter, the editor serves a compilable skeleton: `starter: platform_skeleton`,
  not a blocker.
- **One input format.** Every case's raw stdin has one shape: the same line count,
  and per parameter the same notation (quoted or bare text, a JSON array or bare
  commas).
- **One answer form.** `true`/`false` never mixed with `True`/`False`, and list
  separators never mixed between `,` and `, `.

These are fairness rules: a learner sees one sample stdin and writes one parser
and one printer.

## 5. Trust is per language, and today one language at a time

- **One reference per question.** The Oracle accepts ONE canonical reference per
  question. Two active references (in two languages) are refused as ambiguity.
- **One verified language.** `verified_language` names the single language a
  promotion verified.
- **What eligibility means.** A question is therefore adaptive-eligible in at most
  one language. Python verification never implies Java, JavaScript, C or C++
  eligibility: the other languages stop at `REFERENCE_MISSING`.
- **What multi-language trust would need.** Either per-language references with
  per-language trust state (the schema already permits one active reference per
  language), or several canonical references. That is a decision for QP5, not
  something this report works around.

## 6. The language regression rule (for QP2 onward)

Any remediation must compare the per-language states BEFORE and AFTER, and no
language may move to an earlier state silently.

What the model already establishes:
- **Output verdicts don't depend on stdin.** A stdin repair cannot change a
  language's output verdict, only its input verdict.
- **C/C++ get a format change, not a regression.** A stdin repair changes the raw
  text a C/C++ program reads. When the suite stays consistent, that is a format
  change recorded for review, not a regression.
- **M18's input repair**, after QP-L1:
  - Python, the contract language, must fully admit every repaired case.
  - Every other served language must receive the intended value.
  - A pre-existing answer-printing defect in another language is reported, not a
    blocker.

## 7. What is decided, and what is assumed

**Decided statically, and proven by execution:**
- Java and JavaScript starters, binding and printing.
- Python's output form.
- `test_language_parity` executes the real templates under local Python, Node,
  Java, gcc and g++, and every static refusal is shown to happen.

**Proven against production execution:**
- All 238 recorded Judge0 Oracle outputs fall inside the Python output model.

**Assumed, and stated on every verdict that depends on it:**
- Java `double` answers are compared under shortest-repr formatting (JDK 19+).
  Judge0's JDK 13 can print longer digit strings for some values (JDK-4511638).
  These verdicts carry `FLOAT_FORMAT_ASSUMED`.
- An undeclared Python return is read by its most specific form (`RETURN_TYPE_INFERRED`).

**Not modelled:**
- A question's own `hidden_wrapper_code` (5 questions) is `CONTRACT_INVALID` /
  `OWN_WRAPPER`.

**Local runners are not trust evidence.** They validate the contract. Judge0, or
another provider whose equivalence is proven, remains the only Oracle.

On a Windows machine whose Application Control refuses a freshly compiled
binary (WinError 4551), the C/C++ parity tests skip with that reason:
BLOCKED, never a pass. The policy decides per binary, so some may run and
others skip. CI's Linux image runs them all.

## 8. Baseline (production, read-only, 2026-10-02)

**Run:** 2,926 questions; 1,601 servable; 0 errors; 0 UNKNOWN verdicts remaining.

Per-language state, servable questions:

| State | Python | JavaScript | Java | C | C++ |
|---|---:|---:|---:|---:|---:|
| NOT_SUPPORTED (v3) | 0 | 3 | 3 | 3 | 3 |
| STARTER_MISSING | 0 | 1,059 | 1,053 | 0 | 0 |
| CONTRACT_INVALID | 368 | 19 | 176 | 20 | 543 |
| INPUT_BINDING_INVALID | 625 | 274 | 217 | 189 | 138 |
| OUTPUT_INVALID | 71 | 34 | 35 | 17 | 10 |
| REFERENCE_MISSING | 530 | 212 | 117 | 1,372 | 907 |
| REFERENCE_INVALID | 1 | 0 | 0 | 0 | 0 |
| ADAPTIVE_ELIGIBLE | 6 | 0 | 0 | 0 | 0 |

`REFERENCE_MISSING` means checkable in that language: starter, contract, input
and output all hold. The QP1 categories moved as the new validators decided
what UNKNOWN had hidden:

| Category | A | B | C | D | E | F | G | H | I |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| QP1 (10-02) | 6 | 195 | 1,380 | 598 | 469 | 9 | 108 | 96 | 65 |
| QP-L1 | 6 | 176 | 1,452 | 472 | 492 | 59 | 108 | 96 | 65 |

The main moves:
- **D → C (52):** Python answers stored in a form Python never prints, such as a
  list with spaces or a Python repr.
- **D → F (57):** a served Java or JavaScript harness misprints or misbinds.
- **B → E (13):** an input repair would leave a Python answer-form defect behind,
  so it is no longer a pure B repair.

These numbers are evidence of the day, not targets.

## 9. Integration into the release candidate (QP-L1i, 2026-12-01)

QP-L1 was cherry-picked onto the release candidate (`2759499`) on branch
`qp/l1-integration`. Before the cherry-pick, a 66-question fixture bank was
observed through the serving and trust seams and frozen into
`groups/qpl1_serving_baseline.json`. After it,
`groups/test_qpl1_serving_equivalence.py` shows these are unchanged:
- the servable set, candidate set and selection at 50 Elo targets;
- the undeliverable set and its causes;
- Python readiness;
- `adaptive_eligible_for` in all five languages and their aliases;
- status, trust state and the trust summary.

What that does and does not establish:

- **Readiness is not certification.** A language state says whether a
  starter and a suite fit that language's harness. It says nothing about
  whether the answer key is right. "0 UNKNOWN" means every cell is
  *classified*. It does not mean any cell is *certified*. With the bank's
  real evidence, no fixture is `ADAPTIVE_ELIGIBLE` in any language.
- **Trust is language-specific; there is no cross-language certification.**
  Under synthetic evidence that satisfies every rung in every language, a
  Python-verified question reaches `ADAPTIVE_ELIGIBLE` in Python only. Every
  other language stops at `TRUST_PENDING`. C and C++ do not share trust
  either.
- **Readiness is reported, not enforced (GR-91).** Serving still filters on
  deliverability alone. A question whose Java starter cannot compile stays
  servable. When the trust predicate and readiness disagree, the report adds
  `TRUST_INVARIANT_BROKEN`; it changes neither trust nor serving.
- **The C/C++ states reflect the previous contract (GR-90).** See §4. The
  disagreement is pinned by a strict expected-failure test, so reconciling
  the contracts must update it deliberately.
- **Local compiler parity is not Judge0 evidence.** `test_language_parity`
  runs the templates under this machine's toolchains (at integration: Node
  24, JDK 21, gcc/g++ 16.1). Judge0 CE 1.14.0 runs Java 13, Node 12 and
  GCC 9.2, so a local pass shows the contract is modelled correctly, not
  that Judge0 agrees. The only Oracle remains Judge0 (see §7).
- **What did change, and is advisory only.** Java and JavaScript cells that
  were UNKNOWN are now decided. The question payload's `languages.ready`
  list can lose a Java or JavaScript entry that QP-L1 proves `NOT_READY`.
  That field is reported, never enforced, and the SPA does not read it. The
  `question_readiness` census and `v2_migration_worklist` read the same
  verdicts, so their Java/JavaScript output changes too. None of them is a
  serving path. (`reseed_questions`, whose template check also read them,
  was deleted by D-core and is gone since QP-G89.)
- **An unknown contract version is not a named state (GR-94).** A row
  declaring a version no harness knows makes every readiness engine raise.
  That includes the release candidate's own. The census counts such a row
  as an assessment error. This is pinned by a strict expected-failure test.
- **The baseline in §8 is the QP-L1 production census of 2026-10-02.** It
  was not re-run during integration.
