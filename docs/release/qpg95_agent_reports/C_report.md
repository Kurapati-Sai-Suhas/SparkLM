# QP-G95 Agent C — GR-160 custom wrappers (incremental report)

## Status
- [x] Audit of `hidden_wrapper_code` (authoring, loading, learner surfaces, contracts)
- [x] RED tests (groups/test_qpg95_custom_wrappers.py written first; RED captured)
- [x] Implementation (services.py, coding_views.py, execution_contract.py docstring)
- [x] Targeted GREEN + regression set on PG 15
- [x] Full suite PG 15 and exact PG 17.11 :5434 (both done, below). TASK COMPLETE.

### FULL SUITE exact PG 17.11 (db test_learnlm_g95_c17_full, --create-db)
**11 failed, 7935 passed, 32 skipped, 5 xfailed in 1957 s.**
- Mine (7): same as PG 15 -> P1, P2, P5.
- NOT mine (4):
  - `common/test_feature_flags.py::test_the_register_lists_no_ghosts`, and
    `groups/test_qpg86b_legacy_reseed_retired.py::test_the_observer_covers_every_alias_settings_can_define`.
    Both come from Agent B's settings/alias refactor.
  - `common/test_execution_config.py::test_no_module_but_execution_config_reads_the_judge0_environment`
    -> `scripts/qpg95_canary_campaign.py` reads JUDGE0_API_KEY.
  - `groups/test_question_writer_guard.py::test_every_question_write_site_is_registered`
    -> `scripts/qpg95_canary_campaign.py:591` Question.objects.using().create, not registered.
  - The canary script is a new file that is not mine (lead's or another agent's).
- Coordinator note: I was NOT actually cut off; this report was current throughout.
- [x] docs/CUSTOM_WRAPPERS.md
- Migration: NONE created. Not needed: the allow-list is derived at call time from the
  generator constants in code; no schema or data change is required.

## Audit
[CODE] Authoring/storage of `hidden_wrapper_code`:
- No production code writes a non-empty value. Admin is view-only (`groups/admin.py:88-102`).
- `pre_image.py:316` restore puts back a captured prior value; `_preimage_ops.py` lists the
  column in grant/deny tables; `question_writers.py:56` registers it as a Question-only field;
  migration 0058 trigger treats it as trusted content; `remediate_contract`/`contract_migration`
  REFUSE questions that carry a wrapper; reseed (`reseed_authoring.py:221`) keeps such questions
  on v1 and never writes the column; `scripts/qpg92_local_reseed_rehearsal.py` writes `{}`.
[CODE] Loading + combination with learner code: one builder,
`services.GradingService._build_executable` (custom wrapper checked FIRST, before any contract,
`custom_wrapper.replace("{user_code}", raw_code)`), reached by:
- LEARNER: `CodeRunView.post` (coding_views), `GradingService.grade` -> Submit
  (`CodeSubmitView._grade_and_persist`) and agent `grade_submission` (agent/tools.py:526).
- INTERNAL (never learner-visible): oracle.py:247, `quality_execution_plan` (quality gate),
  `execution_identity.harness_template/harness_digest`, `reseed_example_check.py:300`.
- Readiness/admission treat it as not modelled: `question_readiness` OWN_WRAPPER -> class H /
  CONTRACT_INVALID; `suite_admission._own_wrapper` refuses; census modules report it.
[CODE] Contracts: the custom wrapper overrides v1/v2/v3 alike (version never consulted).
C/C++ have no generic legacy harness (self-contained); canonical (flag OFF, D6) never reads
`hidden_wrapper_code` — it executes the version's generated harness artifact; certification
binds evidence `harness_digest` to the CURRENT generator output (`trust_derivation._current_binding`).
[CODE] Learner-visible surfaces: Run returns stdout/stderr/compile_output (GR-122 redaction hides
only verbatim harness lines; an encoded self-print defeats it — D-04); Submit returns no program
output; NextProblemView returns statement, starters, case-1 stdin (public by design), languages;
no serializer or endpoint returns `hidden_wrapper_code`; coach webhook gets stored learner code
+ verdict class only; ExecutionFailure/logs are operator-only.

## RED evidence (unmodified code, PG 15, db test_learnlm_g95_c)
[TEST] Probe through the REAL Run view + real `_run_on_judge0` + FakeJudge0; learner program =
"print base64 of my own file" (D-04):
```
PROBE base64:                 status=200 provider_posts=1 wrapper_executed=True leaked=['ZQ95_HIDDEN_EX..:base64']
PROBE benign_no_secret_at_all:status=200 provider_posts=1 wrapper_executed=True leaked=[]
PROBE char_codes:             status=200 provider_posts=1 wrapper_executed=True leaked=[]   <- data present; substring detector misses it
PROBE direct_expected_output: status=200 provider_posts=1 wrapper_executed=True leaked=['ZQ95_HIDDEN_EX..:plain']
PROBE direct_hidden_input:    status=200 provider_posts=1 wrapper_executed=True leaked=['ZQ95_HIDDEN_ST..:plain']
PROBE hex:                    status=200 provider_posts=1 wrapper_executed=True leaked=['ZQ95_HIDDEN_ST..:hex']
PROBE reference_solution:     status=200 provider_posts=1 wrapper_executed=True leaked=['ZQ95_REFERENCE..:plain']
PROBE reversed:               status=200 provider_posts=1 wrapper_executed=True leaked=['ZQ95_HIDDEN_EX..:reversed']
PROBE split:                  status=200 provider_posts=1 wrapper_executed=True leaked=[]   <- data present; detector misses it
```
Full new file on unmodified code: **45 failed, 24 passed, 1 skipped** (Run executed every attack
wrapper; Submit graded them `accepted`; the agent tool graded them).

## Design (implemented)
Rule: learner execution accepts a per-question wrapper ONLY if it is byte-identical (sha256 of
exact UTF-8) to the generated generic template for that language (GENERIC_PYTHON/JAVA/JS_WRAPPER,
read from the module constants at call time). Everything else — including near-copies, CRLF
variants, another language's template, and ANY C/C++ wrapper — is refused before any provider
call. Content-independent: a wrapper with no secret at all is refused too. No scan/detector is
used (none is needed: nothing unreviewed runs for a learner).
- `services.learner_wrapper_refusal(question, language)` — THE predicate; fail closed on error.
- `services.GradingService.build_learner_executable` — raises `CustomWrapperRefused`
  (subclass of `ExecutionContractError`, details = question id, language, digest[:16]; never text).
- `GradingService._grade_within` builds through it -> Submit and agent refused by the service
  itself (agent's existing `except ExecutionContractError` -> "cannot be graded right now").
- Run: builds through it; 409 `{"error","detail":"language_not_available","reason":"harness_not_reviewed","message"}`.
- Submit: pre-check before the Idempotency-Key claim; same 409 shape.
- NextProblemView: `_withhold_refused_languages` moves refused languages ready -> blocked.
- `_build_executable` unchanged in behaviour (authoring internals keep the custom wrapper).

## Files changed (mine)
- `backend/LearnLM/groups/services.py` — import hashlib; GR-160 block after `wrapper_for`
  (`LEARNER_HARNESS_NOT_REVIEWED`, `LEARNER_HARNESS_MESSAGE`, `wrapper_digest`,
  `generated_wrapper_digests`, `learner_wrapper_refusal`); `CustomWrapperRefused`;
  `build_learner_executable`; `_grade_within` uses it; docstring/comment updates.
- `backend/LearnLM/groups/coding_views.py` — `grading_services` import; `_harness_refusal`,
  `_withhold_refused_languages`; Run uses `build_learner_executable`; Submit pre-check; NextProblemView languages block.
- `backend/LearnLM/groups/execution_contract.py` — module docstring paragraph only.
- NEW `backend/LearnLM/groups/test_qpg95_custom_wrappers.py` (70 tests, CRLF).
- NEW `docs/CUSTOM_WRAPPERS.md` (CRLF).
- NOT changed: `question_readiness.py`, `suite_admission.py` (already refuse/quarantine own
  wrappers); no migration.

## Note: harness generator digest changes (expected)
`execution_identity.harness_generator_digest()` hashes the SOURCE of `_build_executable` and
`_grade_within` (both edited), so its value changes. Correct by design (grading semantics changed);
no test pins a literal value.

## Tests (GREEN)
PG 15 (127.0.0.1:5432, db test_learnlm_g95_c):
- `groups/test_qpg95_custom_wrappers.py`: **70 passed** (after the CRLF conversion: see final run).
- Regression set (24 files: new file, test_qpg94_wrapper_invariant, test_execution_contract,
  test_cpp_execution_contract, test_coding_views, test_coding_loop_smoke, test_agent,
  test_agent_integration, test_deliverability_serving, test_direct_id_serving_boundary,
  test_qpg90_blocked_serving, test_qpg91_serving_equivalence, test_qpg91_serving_paths,
  test_qpg94_serving_cache, test_qpg94_serving_filters, test_qpl1_serving_equivalence,
  test_services, test_qpg90_exec_run_redaction, test_qpg90_exec_agent_servable,
  test_wrapper_contract, test_execution_identity, test_judge_secrecy,
  test_reference_solution_secrecy, test_submission_idempotency):
  **6 failed, 655 passed, 5 skipped, 4 xfailed** — the 6 are exactly the tests that pinned
  "Run executes a custom wrapper" (patches P1, P2 below; verified: patched copies 7 passed).

Exact PG 17.11 (127.0.0.1:5434, container `learnlm_pg1711_g91`, image postgres:17.11,
db test_learnlm_g95_c17, --create-db): same 24-file set -> **6 failed, 655 passed, 5 skipped,
4 xfailed** (the same 6; P1/P2).

FULL SUITE PG 15 (db test_learnlm_g95_c_full, --create-db, shared worktree incl. other agents'
in-progress edits): **11 failed, 7882 passed, 35 skipped, 4 xfailed in 2339 s**.
- Mine (7): the 6 above (P1, P2) + `test_input_contract.py::SharedContractTests::test_identity_holds_under_a_per_question_wrapper`
  (pinned grader == oracle executable under a hand-written wrapper; grader now refuses) -> P5,
  verified by a patched copy (1 passed).
- NOT mine (4), re-run in isolation:
  - `common/test_feature_flags.py::test_the_register_lists_no_ghosts` — FAILS: FEATURE_FLAGS.md
    lists APPROVE_*/BOILERPLATE_* vars "nothing reads" -> Agent B's settings.py/operator_aliases refactor.
  - `groups/test_qpg86b_legacy_reseed_retired.py::test_the_observer_covers_every_alias_settings_can_define`
    — FAILS: alias set {'default'} vs expected aliases -> Agent B (settings.py aliases).
  - `groups/test_qpg94_judge0_ledger.py::test_show_never_prints_a_token`,
    `groups/test_qpg94_review_fixes.py::test_g08_the_operator_list_is_exactly_sufficient_on_production`
    — PASS in isolation now (transient during Agent A's concurrent edits).
PG 15 post-CRLF: new file + test_input_contract + test_oracle_pipeline + test_quality_gate_seam +
test_reseed_example_check -> 1 failed (P5 target), 207 passed.

## Patches for files I do not own (verified by running patched copies: 7 + 1 passed)

### P5 — `backend/LearnLM/groups/test_input_contract.py` (replace `test_identity_holds_under_a_per_question_wrapper`, ~line 391)
```python
    def test_identity_holds_under_a_per_question_wrapper(self):
        """The branch checked first in `_build_executable`. Since QP-G95
        (GR-160) the grader executes a per-question wrapper only when it is a
        generated template, and then builds exactly what the oracle builds; a
        hand-written one is refused before the runner is called, while the
        oracle (an authoring internal) still builds through it."""
        accepted = build_question(
            hidden_wrapper_code={"python": services.GENERIC_PYTHON_WRAPPER})
        reference = build_reference(accepted)
        grading_runner = CapturingRunner(stdout="true")
        services.GradingService(grading_runner).grade(
            accepted, "python", reference.source_code)
        oracle_runner = CapturingRunner(stdout="true")
        oracle.OracleService(oracle_runner).run(
            accepted, reference, "110", verify_determinism=False)
        self.assertEqual(grading_runner.calls[0][0], oracle_runner.calls[0][0])

        custom = build_question(
            hidden_wrapper_code={"python": "# custom\n{user_code}\n"})
        reference = build_reference(custom)
        refused_runner = CapturingRunner(stdout="true")
        with self.assertRaises(services.CustomWrapperRefused):
            services.GradingService(refused_runner).grade(
                custom, "python", reference.source_code)
        self.assertEqual(refused_runner.calls, [])
        oracle_runner = CapturingRunner(stdout="true")
        oracle.OracleService(oracle_runner).run(
            custom, reference, "110", verify_determinism=False)
        self.assertTrue(oracle_runner.calls[0][0].startswith("# custom"))
```

### P1 — `backend/LearnLM/groups/test_qpg90_exec_run_redaction.py` (5 tests)
```diff
 import groups.coding_views as coding_views
+from groups import services
 from groups.models import CodingPortal, Question, Topic
@@
 def run(user, question, runner, monkeypatch, caplog):
+    # GR-160 (QP-G95): a custom wrapper that is not a generated template is
+    # refused for learners before execution (test_qpg95_custom_wrappers.py).
+    # GR-122's redaction is the layer BEHIND that refusal, so it is exercised
+    # here as if this wrapper had been accepted.
+    monkeypatch.setattr(services, "learner_wrapper_refusal",
+                        lambda question, language: None)
     monkeypatch.setattr(coding_views, "_run_on_judge0", runner)
```

### P2 — `backend/LearnLM/groups/test_coding_views.py` (1 test; replace the whole test)
```python
@pytest.mark.django_db
def test_run_refuses_a_per_question_wrapper_that_is_not_generated(
    api_client, user, question, monkeypatch
):
    # GR-160 (QP-G95): Run used to prefer ANY per-question wrapper over the
    # generic harness. A wrapper a person wrote can carry hidden data and a
    # learner's program can print its own file, so only a wrapper identical
    # to a generated template is executed for a learner; this one is refused
    # before the provider is called.
    reshape(question,
            hidden_wrapper_code={"python": "# CUSTOM\n{user_code}\nprint(1)"})

    sink = {}
    monkeypatch.setattr(coding_views, "_run_on_judge0", _capturing_judge0(sink))
    api_client.force_authenticate(user=user)
    response = run_code(api_client, question, code=SOLUTION_CODE, language="python")

    assert response.status_code == 409
    assert response.data["detail"] == "language_not_available"
    assert sink == {}
    assert "# CUSTOM" not in str(response.data)
```
(replaces `test_run_prefers_a_per_question_wrapper_over_the_generic_harness`, lines ~866-879)

### P3 (optional, recommended) — `backend/LearnLM/groups/execution_identity.py`
Add the learner gate to the generator digest so provenance names it:
```diff
         inspect.getsource(services.GradingService._build_executable),
+        inspect.getsource(services.GradingService.build_learner_executable),
+        inspect.getsource(services.learner_wrapper_refusal),
         inspect.getsource(services.GradingService.prepare_stdin),
```
(Changes the digest value again; no test pins a literal.)

### P4 (optional defence in depth, canonical path; flag OFF) — `groups/canonical_serving.py`
`Serving.executable` could refuse a stored harness artifact that is not byte-identical to
`bindings.generate(self.spec.kind, key)[1]`. Today this is guaranteed indirectly
(certification evidence digest must equal the CURRENT generator's harness digest, and version
artifacts are immutable) but not re-checked at serving time.

## Impact
- [CODE] Production writers: none emit non-empty wrappers; new/reseeded questions carry `{}`.
- [TEST] Full suite: 7 tests in 3 files relied on learner execution of a custom wrapper (P1, P2, P5).
  All other wrapper-bearing tests exercise internal paths and stay green.
- [ASSUMPTION, earlier documented snapshots, not re-measured] Production: 5 questions carry
  their own wrapper (docs/LANGUAGE_PIPELINE.md), 3 per canonical_census README; known q3307 (Java),
  q27 (Python, already fails on its own data). They become unavailable to learners in the wrapped
  language only; the other languages keep the generic harness. Already OWN_WRAPPER/class H.

## Residual risks
- R1 [CODE] The allow-list only admits generic templates; a reviewed hand-written wrapper has
  no path to learners (by design; widening needs an owner decision + new GR).
- R2 [CODE] Questions with custom wrappers stay SERVED (other languages work); a learner may be
  served a question whose preferred language is blocked (reported in `languages.blocked`).
- R3 [CODE] Canonical harness relies on certification digest binding + artifact immutability (P4).
- R4 [CODE] Authoring internals still execute custom wrappers on the provider (Oracle/quality
  gate) — not learner-visible, but provider-side logs/storage hold the text (unchanged).
- R5 [CODE] Questions' expected outputs minted under a custom wrapper may not match the generic
  harness in other languages (pre-existing correctness issue, not secrecy).
- R6 The generator digest value changes (expected).
