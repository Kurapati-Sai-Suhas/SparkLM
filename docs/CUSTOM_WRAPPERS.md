# Custom wrappers and learner execution (GR-160, QP-G95)

## The rule

A question may store its own per-language harness in
`Question.hidden_wrapper_code`. That is called a **custom wrapper**. It is text a
person wrote.

**A learner never executes a custom wrapper unless it is byte-for-byte a
generated template for that language.** Every other custom wrapper is refused
for that language. The refusal happens before any provider call. This holds on
every learner path: Run, Submit, and the agent's `grade_submission`. The
refusal does not depend on what the wrapper contains.

Authoring internals keep using the custom wrapper. These are the Oracle, the
hidden-test quality gate, the execution-identity digests and the reseed example
check. Their output never reaches a learner.

## Why the rule is identity, not a scan

The learner's code and the wrapper are joined into one program and executed. A
learner's program can print its own file in any encoding (review D-04, GR-128).
So everything a wrapper holds is visible to the learner.

QP-G94 proved that the generated harnesses hold no hidden stdin, no expected
output and no reference (`groups/test_qpg94_wrapper_invariant.py`). Nothing can
prove the same about arbitrary text. Hidden data can be hidden in many ways:
plain text, base64, reversed text, split strings, character codes, or hex. The
RED run of `groups/test_qpg95_custom_wrappers.py` shows this through the real
Run view. Six of the nine attack wrappers leaked data that a substring check
found. The `split` and `char_codes` wrappers carried the data too, but the
same check missed them.

A detector would give false confidence. So none is used as the guarantee, and
none is needed for learners: no custom wrapper that is not a generated template
ever runs for one.

## What is accepted

| Stored wrapper for language L | Learner Run / Submit / agent |
|---|---|
| none, or a blank entry (`""`, whitespace, a non-string, a non-dict column) | the generated harness for the question's contract, unchanged |
| exactly `GENERIC_PYTHON_WRAPPER` / `GENERIC_JAVA_WRAPPER` / `GENERIC_JS_WRAPPER` for L (sha256 of the exact text) | accepted. It builds exactly what the generic path builds |
| anything else: a hand-written harness, a near-copy (an extra newline, CRLF, one edited line), or another language's template | **refused** |
| any wrapper for C or C++ | **refused**. The legacy path has no generated C/C++ wrapper: the source is self-contained. The 2026-10-14 function binding is served only through the canonical generated harness |

Each language is decided on its own. A question with a refused Python wrapper
can still be run and graded in Java, JavaScript, C and C++ through the
generated harnesses.

The allow-list is `services.generated_wrapper_digests(language)`. It is
computed from the module constants each time it is called, so a template edit
moves the allow-list with it. There is no list stored in the database to go
stale, and no migration.

## What the learner sees

- **Run** returns `409` with this body:
  `{"error": "This question cannot be run in this language right now.", "detail": "language_not_available", "reason": "harness_not_reviewed", "message": "This question is not available in this language right now."}`
- **Submit** returns `409` with the same `detail`, `reason` and `message`, and
  `"error": "Language not available for this question"`. The refusal comes
  before the `Idempotency-Key` is claimed. No `CodeSubmission`,
  `ExecutionFailure` or learner-state change is written.
- **Agent:** `ToolError("this question cannot be graded right now")`, which is
  the existing message for an ungradable question.
- **NextProblemView** moves the language from `languages.ready` to
  `languages.blocked`, with the same message. The editor then does not offer a
  language that Run and Submit would refuse.

None of these responses contains the wrapper, a line of it, its digest, or a
case. The `reason` code is the same for every refused wrapper, so it says
nothing about what the wrapper holds. The operator log records the question id,
the language and the first 16 hex characters of the wrapper's sha256. It never
records the text.

## Where it is enforced

- `groups/services.py`
  - `learner_wrapper_refusal(question, language)` is THE predicate. It fails
    closed: an exception raised while deciding counts as a refusal.
  - `GradingService.build_learner_executable(...)` raises
    `CustomWrapperRefused` (an `ExecutionContractError`) before anything is
    built.
  - `GradingService.grade` calls it, so Submit and the agent are refused by
    the service on its own authority, even without the view's pre-check.
  - `GradingService._build_executable` is unchanged and stays the builder for
    authoring internals. Its docstring says it is not for learner execution.
- `groups/coding_views.py`
  - Run builds through `build_learner_executable` and answers `409` on a
    refusal.
  - Submit pre-checks before claiming a key.
  - `_withhold_refused_languages` adjusts the `languages` block that
    NextProblemView returns.
- Canonical questions (`SPARKLM_CANONICAL_SERVING`, OFF, D6) never use
  `hidden_wrapper_code`. They execute the version's generated harness artifact
  through `canonical_grading`.

## Impact (measured on code and test data, not production)

- [CODE] (QP-G95 review M-3) The learner gate is part of the grader identity (`execution_identity.harness_generator_digest`, GR-112). Every legacy quality run, approval and legacy snapshot recorded before QP-G95 is therefore stale: re-run the gate and re-approve. Expect `question_versions --apply` to record one new version per question although its content did not change. Production holds none yet (GR-130). Editing `build_learner_executable` or `learner_wrapper_refusal` later has the same effect.
- [CODE] No production code path writes a non-empty `hidden_wrapper_code`.
  - The admin is view-only.
  - The only writers are the pre-image restore and raw SQL. The pre-image
    restore only puts back a value that existed before.
  - New and reseeded questions carry `{}`.
- [TEST] In the full test suite, exactly 7 existing tests in 3 files asserted
  that learner execution uses a hand-written wrapper. The lead holds the
  patches for them; they are in the QP-G95 Agent C report.
  - `test_input_contract.py::SharedContractTests::test_identity_holds_under_a_per_question_wrapper`.
    The grader and the Oracle still build the same program for every wrapper
    the grader accepts.
  - `test_coding_views.py::test_run_prefers_a_per_question_wrapper_over_the_generic_harness`
  - the 5 tests of `test_qpg90_exec_run_redaction.py`. Their GR-122 redaction
    is now exercised behind the refusal.
- [ASSUMPTION, earlier documented snapshot, not re-measured] Earlier reports
  say how many production questions carry their own wrapper:
  - `docs/LANGUAGE_PIPELINE.md` says 5. Those are already `CONTRACT_INVALID` /
    `OWN_WRAPPER` in readiness, and quarantine class H in
    `docs/QUESTION_PIPELINE.md`.
  - `canonical_census` says 3.
  - Known examples are q3307 (a Java linked-list wrapper) and q27 (a Python
    wrapper that already fails on its own stored data).

  For learners, these questions become unavailable in the wrapped language
  only. To count them on a database without writing anything, run the
  existing `audit_wrapper_templates` command. It lists every question with a
  wrapper; apply `learner_wrapper_refusal` to each language that is listed.

## How a question with a custom wrapper becomes servable again

Do not add a hand-written wrapper to an allow-list. A reviewed digest is still
a reviewed claim, not a proof. Do one of these instead:

1. Move the question to a generated contract (`v1`/`v2`/`v3`, or a canonical
   version with a function binding), and clear its wrapper through the gated
   writers (`remediate_contract` / the reseed pipeline). Its expected outputs
   must then be re-minted and approved under the new harness.
2. Replace the wrapper with the exact generated template, through the same
   gated writers.

Widening the allow-list beyond generated templates would need an owner
decision and a new GR entry.

## Tests

`groups/test_qpg95_custom_wrappers.py` drives the real Run and Submit views,
the real `_run_on_judge0` against the in-process `FakeJudge0`, and the agent
tool. `requests` is a tripwire. It covers:

- direct, expected-output, reference and encoded embedding (base64, reversed,
  split, character codes, hex), and a wrapper with no secret at all
- every language and language spelling
- that the service refuses on its own authority
- generated-template identity: near-copies and cross-language copies are
  refused
- every supported contract and language still runs and grades, and the D-04
  echo of the executable carries nothing hidden
- the other languages of the same question are unaffected
- authoring internals still build through the wrapper
- the one predicate is consulted by Run, Submit and the agent
- NextProblemView's language block
- compile errors never carry hidden data
