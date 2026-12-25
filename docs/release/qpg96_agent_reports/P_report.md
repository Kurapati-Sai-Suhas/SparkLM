# QP-G96 Agent P (canonical question pipeline) — report (incremental)

## Status log
- [start] Read COMMON_RULES, register GR-182/199/200, D_report D-03, D_review N-3/N-4.
- GR-182 design chosen: re-check inside `record_canonical` AFTER `SET CONSTRAINTS ALL IMMEDIATE`
  (the deferred FK of the new version takes KEY SHARE on the question row, which waits for
  question_promote/question_demote's FOR UPDATE; the version role has no UPDATE on
  groups_question, so it cannot take a row lock itself — test_qpg94_grants_locking fact 1/3).
  Then a fresh re-read of the question (READ COMMITTED: new statement sees the committed promotion).
- GR-199: reseed rehearsal script does NOT call question_versions (nothing to update there).
  Callers without --operator: test_question_versions.py (2 tests). Doc LEGACY_APPROVAL_CUTOVER.md:55 lacks
  --operator (not owned; patch for lead).

## GR-182 / GR-199 / GR-200 — implemented (local)
- `groups/question_versions.py`: NEW `RecordRefused`, `canonical_record_refusal(question, using)` (worded by origin:
  canonical trust -> "ORACLE_VERIFIED through its canonical versions (latest canonical version vN, id X) ... only after
  question_demote"; legacy trust -> "as a legacy question; converts only through S11 ... or after question_demote";
  hidden-suite sentence unchanged), `_recheck_under_the_question_lock` (SET CONSTRAINTS ALL IMMEDIATE -> the version FK's
  KEY SHARE waits for promote/demote FOR UPDATE; SET CONSTRAINTS ALL DEFERRED; fresh re-read; raise -> rollback).
  `record_canonical` checks at transaction start AND under the lock before commit.
- `version_record_canonical.py`: preflight uses the shared refusal; RecordRefused -> CommandError; unused Question import removed.
- `question_versions.py` (command): `--apply` requires `--operator` on every database (GR-199); docstring/help updated.
- Existing tests updated (not weakened):
  - `test_question_versions.py::test_the_version_command_records_with_apply` now passes `--operator` and asserts created_by.
  - `test_qpg95_gr154_race.py` test d: matcher also accepts the FK wait at `SET` (the re-check) besides `COMMIT`; the sibling
    is now asserted REFUSED under the lock with nothing written (was: recorded on a trusted question = the D-03 bug).
    Its sibling-REJECT half moved to `test_qpg96_pipeline_versions::test_gr154_d2_...` (sibling recorded before promotion);
    d now ends with the promoted version's own REJECT blocking publication. `import re` dropped (unused).
- NEW `groups/test_qpg96_pipeline_versions.py` (20 tests: 19 pass + 1 strict xfail) PG15: 19 passed, 1 xfailed.
- RED (plugin scratchpad/g96/p_red/p_red_head.py swaps in HEAD 2189221 modules, no worktree change): 8 failed
  (2 wording, 2 mid-record re-check, structure, GR-199, both races). Race on HEAD: recorder.error None (recorded on trusted q).
- Observed waits (PG 15.4): recorder waits ('transactionid','SET','transactionid','ShareLock'); promoter-after-recorder waits
  ('transactionid','SELECT',...,'ShareLock'); promoter then succeeds.
- GR-200: production learnlm_oracle_rw list holds SELECT on groups_questionversion(+artifact links), no write on version
  tables; ORACLE_FORBIDDEN / QUALITY_RUN_FORBIDDEN deny all 4 writes on the 3 version tables; 10_roles_and_grants.sql:156-157
  grants SELECT only. force_generic_plan test: production list records 7 executions; same list minus that SELECT ->
  "permission denied for table groups_questionversion" (GR-200 claim proved directly).
  RESIDUAL: ORACLE_LEGACY_ROLE_GRANTS alone (appends groups_oracleexecution) lacks the SELECT -> strict xfail test.
  Patch for lead (optional, read-only line):
      ORACLE_LEGACY_ROLE_GRANTS = (..., "GRANT SELECT, INSERT ON groups_oracleexecution TO {role}",
  +       # GR-200: the D-core trigger on groups_oracleexecution reads it (generic plans check it).
  +       "GRANT SELECT ON groups_questionversion TO {role}",
      )
  then delete the xfail marker on test_gr200_the_legacy_oracle_list_is_self_sufficient. (Union de-dup keeps 25 lines.)
  Note: the same trigger fires on groups_codesubmission (web app role); production web runs as owner today.
- Doc nit for lead: docs/LEGACY_APPROVAL_CUTOVER.md:55 shows `question_versions --question <Q> --alias version` then
  `--apply` without `--operator` -> add `--operator <author>`.

## Task 4/5 — lifecycle + matrix
- NEW `groups/test_qpg96_pipeline_lifecycle.py` (14 tests): five-language full chain on FakeJudge0 (MOCKED) incl.
  3-person approval, activation, promotion, publication, eligibility stage-by-stage, serving OFF/ON (real predicate,
  NextProblem, Submit accepted/wrong_answer, other language 409); changed version [suite, editorial]; failed cert [java,c];
  post-publication REJECT/REVISE; expired runtime observation; technical REJECT after approval; certification binding.
  Python vacuous suite certifies PASS (same reason QP-G90 negative-probe test excludes python) -> failed-cert test uses java/c.
- PG15: new files 33 passed + 1 xfailed (483 s). Five-language lifecycle ~20 s each.
- NEW doc `docs/release/SPARKLM_QPG96_FIVE_LANGUAGE_PIPELINE_MATRIX.md` (LIVE JUDGE0 = NOT RUN everywhere).
- PG15 affected existing suites (gr154_race, question_versions, writer_gates, activation, canonical_chain,
  grants_canonical, canary, qpg89_integration, qpg86b, qpg90_operator_identity, qpg94_identity_production):
  422 passed, 1 failed: test_qpg89_integration::test_an_unversioned_oracle_execution_needs_no_question_version_grant
  (passes alone; order-dependent; investigating).
- qpg89 failure: reproduced with ONLY test_qpg94_canary.py before test_qpg89_integration.py, and ALSO with the HEAD
  (QP-G95) versions of Agent P's three modules swapped in -> PRE-EXISTING, order-dependent, not caused by P.
  Cause (GR-200 family): `DISCARD PLANS` invalidates cached plans but does not reset the plancache's custom-plan
  statistics; after the canary's many Oracle inserts in the same session the trigger expression is re-planned GENERIC
  and the privilege check fires. Alphabetical full-suite order (qpg89 before qpg94) hides it.
  Patch for lead (test only, test_qpg89_integration.py `_record_as_probe`): after `SET LOCAL ROLE {PROBE_ROLE}` add
      cursor.execute("SET LOCAL plan_cache_mode = force_custom_plan")
  (pins the documented CUSTOM-plan case deterministically; the GENERIC case is proved by
  test_qpg96_pipeline_versions::test_gr200_generic_plan_needs_exactly_the_select).
- pyflakes clean on all P files after removing 3 unused imports.

## After owner authorisation (broad local scope) — fixes instead of patches
- GR-200 FIXED: `_preimage_ops.ORACLE_LEGACY_ROLE_GRANTS` += "GRANT SELECT ON groups_questionversion TO {role}"
  (read-only; production union unchanged — role already held it via QUALITY_RUN_ROLE_GRANTS + canonical lists; correction to
  my earlier note: the ROLE was never short, only the tuple). xfail replaced by
  `test_gr200_every_list_that_appends_oracle_rows_selects_versions` (scans every *_GRANTS tuple in ops). GR-200 tests: 7 pass.
- qpg89 order-dependence FIXED in test_qpg89_integration.py `_record_as_probe`: SET LOCAL plan_cache_mode = force_custom_plan
  (pins the documented CUSTOM case; GENERIC case proved by my GR-200 test). Verification run: canary+qpg89 order.
- Canary DB read-only check (learnlm_g95_canary, PG15.4 port 5432, default_transaction_read_only=on):
  q1000000 DRAFT/UNVERIFIED; v2 PIPELINE ref=python; 5 cert headers PASS cert-policy-1, judge0-rapidapi @
  judge0-ce.p.rapidapi.com, Python 3.11.2(92) / Node 12.14.0(63) / OpenJDK 13.0.1(62) / GCC 9.2.0(50) / G++ 9.2.0(54),
  assurance MONITORED; Oracle python 24 SUCCESS; QualityRun 1 PASS (5 mutants, python); NO reviews/approvals/
  activations/promotion. Matrix updated: LIVE JUDGE0 = certification x5 (+ python Oracle/gate); approval..serving live NOT RUN.
- GR-188 evidence: NEW test_gr188_serving_rederives_the_stored_harness_against_the_generator (serving re-derives the stored
  harness vs generator at serve time via predicate -> certification.binding_problems -> CERTIFICATION_STALE). Passes PG15+17.11.
- qpg89 order fix verified: canary->qpg89 28 passed (PG15); in PG17.11 rerun (178 passed).
- Docs: LEGACY_APPROVAL_CUTOVER.md:55 and PRODUCTION_ROLES_AND_GRANTS.md:324 now say --operator required everywhere (GR-199).
  Left for Agent D: SPARKLM_QPG96_LEGACY_CENSUS_AND_CUTOVER_PLAN.md:291 "(--operator required on production)" -> "on every database".
- Final runs: PG15 117 + 90 + 28 passed after last changes; PG17.11 184 (+1 xfail, pre-conversion) and 178 passed after changes.

## DONE (Agent P)
