# QP-G96 Agent D report (incremental)

## Status log
- [start] Read COMMON_RULES. Worktree wt-qpg96 at 2189221.
- [resume] Coordinator resume message received; continuing (no prior work lost: nothing written to the worktree yet).

## Findings so far (read-only audit)
- "Reseed" means 4 different things in this repo:
  1. legacy `reseed_questions` (LLM bulk regen) — DELETED (QP-G86b/QP-G89); `test_qpg88_writer_protection.py:152-189` proves it is an unknown command that runs 0 queries.
  2. P2.7 governed "reseed" of the ~1,141 placeholder questions: `reseed_orchestrate`/`reseed_generate`/`reseed_statement`/`reseed_contract` + `ReseedLedger` (migration 0048). In-place, pre-imaged, per-column UPDATEs, slices <= 50 (`reseed_orchestrate.py:80`). Never deletes questions.
  3. Test-DB reseed rehearsal: `scripts/qpg92_local_reseed_rehearsal.py` (synthetic, loopback-only, `learnlm_g92_reseed*` name guard) — docs/LOCAL_RESEED_REHEARSAL.md.
  4. Runbook §12 "production reseed": "Not authorized and not required for deployment" (SPARKLM_PRODUCTION_DEPLOYMENT_RUNBOOK.md:100-102).
- `backend/LearnLM/census_production.json` is TRACKED in git (commit 6ddf898): 2026-08-13 aggregate census from production (role learnlm_census_ro, 2,926 questions all DRAFT/UNVERIFIED, 44 code submissions, 207 recommendation logs). Aggregates only, no titles. Useful baseline; note runbook says census outputs must not be committed (this one predates that rule; aggregates only).
- HISTORICAL_CENSUS_RUNBOOK.md §1 still says use DEFAULT alias (F-D3: no `census` alias). Confirmed: `historical_content_census.py:51` `--alias` default "default"; `common/operator_aliases.py:49-64` has no census alias. => Proposed patch (lead): CENSUS_* alias + refuse `default` on production.
- F-D2 is FIXED in code: `_preimage_ops.py:1621-1652` gate_no_write_privilege checks has_any_column_privilege. Gaps: gate runs only when db name == 'neondb' (`historical_content_census.py:60`); CENSUS_FORBIDDEN (`:35-41`) covers 8 tables only (not codesubmission, questionversion, ledger...); no check of default_transaction_read_only; no check that the role cannot read Judge0 ledger tokens (GR-195 says census role has no gate; REVOKE GR-183 is only control).
- CASCADE: on `main` (what production runs, leaf 0054) CodeSubmission.question, AgenticCoachLog.question, GlickoSnapshot.question are on_delete=CASCADE (`git show main:.../models.py` lines 1108, 1192, 1668). `seed_data` on main does `Question.objects.all().delete()` guarded only by require_disposable_environment + --wipe-all-questions. In the release (wt-qpg96): migration 0055 makes every FK to Question PROTECT (`0055_dcore_phase0_safety.py:59-100`), Question.delete/QuerySet.delete refuse (`models.py:331-352, 703-713`), DB trigger groups_question_no_delete_trg (`0055:33-46`). Destructive commands deleted (`test_qpg88_writer_protection.py:152-189`).
- Data migrations: only 0053 backfill_verified_language (already on production) and 0042 assert. 0055-0068 RunPython are all noop forward + reverse guards; RunSQL = triggers/functions only. No migration rewrites question content, approvals or submissions.
- Production facts (documented, not re-measured): leaf 0054 (docs/canonical_census/README.md:46), 2,926 questions, 6 ORACLE_VERIFIED (Python), 1,137 placeholders; 0047/0048 applied 2026-08-23 (P2_7_RESEED_MIGRATION_VERIFIED.md); governed reseed ran for 4 pilot questions only; bulk slice BLOCKED for missing specs (P2_21).
- [DONE] Local census rehearsal — TESTED LOCALLY, PG 17.11 (5434, db test_test_learnlm_g96_d) and PG 15 (5432, test_test_learnlm_g96_d15), 1 passed each, identical results. Scratch module (NOT in repo): `.../scratchpad/g96/d_work/test_g96d_census_rehearsal.py` + `sizing.sql`; outputs in `d_work/out_pg1711/` and `out_pg15/` (census.json, rehearsal_log.json). Results:
  - census via default alias: 8 statements, all SELECT; validate_evidence OK; 9 synthetic questions: EMPTY 1, LLM_UNVERIFIED 2, ORACLE_BACKED 1, ORIGIN_UNKNOWN 5; servable 8; trusted 1; approvals_without_bound_evidence 2.
  - via a SELECT-only NOINHERIT login (explicit alias) with default_transaction_read_only=on: same rows/summary; gate passed.
  - column-level `UPDATE (status)` grant: gate refuses; simulated production refuses without flag and with flag (F-D2 fixed).
  - GAP: gate passes a role with SELECT on groups_judge0ledgerevent (tokens) — census gate does not check reads (GR-195/GR-183).
  - Sizing SQL K0-K8 ran in READ ONLY tx through a SELECT-only login; categories A3/B1/C3/D1/OUT1; wrapper q96008 python; D q96004 has 0 real/0 stand-in certs in all 5 languages.
  - Deletion probes: raw SQL DELETE, model.delete, queryset.delete all REFUSED; content UPDATE on trusted question REFUSED (0058). Fingerprint unchanged.
  - Caveat: census `servable` is content-based, ignores status (RETIRED q96007 counted servable).
- [DONE] `wt-qpg96/docs/release/SPARKLM_QPG96_PRODUCTION_RESEED_DECISION_REPORT.md` (verdict: NO production reseed; findings D96-01..09). CRLF, no BOM.
- [DONE] `wt-qpg96/docs/release/SPARKLM_QPG96_LEGACY_CENSUS_AND_CUTOVER_PLAN.md`: census preconditions C1-C6, explicit census alias (needs D96-01; interim shell-override form), role SQL, pre-check SQL, output schema and caveats; sizing SQL K0-K8 (verified statement-identical to the executed sizing.sql); categories incl. GR-197 stale, GR-160/187 wrappers, six D not certified; per-question route steps 0-10; evidence preservation; owner approvals O1-O10; local rehearsal results §6. CRLF, no BOM.
- No code changed, nothing committed, no git add needed (docs only). Worktree untouched otherwise. No production/Neon/Judge0 contact. No manage.py.

## Phase 2 (lead request): implement D96-01..04 (+ D96-05 runbook, D96-07 cutover doc)
- [start] Ownership extended: historical_content_census.py, census gate code, operator_aliases.py (census alias only), HISTORICAL_CENSUS_RUNBOOK.md, LEGACY_APPROVAL_CUTOVER.md (keep §6 = 8 stmts), new groups/test_qpg96_census_hardening.py; alias-list pinning tests/docs only for the census alias.
- [resume 2] Found that my first Write had OVERWRITTEN the tracked module groups/census_gates.py (used by canonical_census, contract_impact, question_bank_census, question_readiness). RESTORED from HEAD (git show > file) and APPENDED the new gates; original API untouched (run_all, gate_* unchanged).
- Implemented: common/operator_aliases.py (CENSUS_ALIAS/CENSUS_SERVICE_ROLE/build_census_alias, built in build_operator_aliases, in ALL_ALIASES and ENVIRONMENT_VARIABLES; NOT in SERVICE_ROLES so Agent C's 13-alias pin and writer allow-lists stay); groups/census_gates.py (+gate_census_schema D96-09, held_writes/gate_census_role D96-03, ledger_reads D96-02, require_read_only_login, read_only_snapshot D96-04); historical_content_census.py (schema gate, gates on every target, default alias refused on prod, read-only login on prod, one REPEATABLE READ READ ONLY txn, GateFailure->CommandError); historical_census.py (servable excludes RETIRED/BLOCKED, D96-06).
- RED: initial 41 failed/2 passed (before any code); D96-06/09 tests 6 failed against HEAD code (AttributeError, DID NOT RAISE, ProgrammingError crash). GREEN: test_qpg96_census_hardening.py 50 passed on PG 17.11 (5434).
- Next: existing suites (qpg88 census helper needs a read-only role now), alias pins, FEATURE_FLAGS, docs.
- Existing tests edited (consequence only): test_qpg88_writer_protection.py `_census` helper now runs as a SELECT-only role (SET LOCAL ROLE; `as_superuser=True` for the writable-production test); its never-writes test now asserts data statements == {SELECT} and enumerates the allowed transaction control. test_qpg95_operator_aliases.py (15*7 vars, ALL_ALIASES incl. census). test_qpg86b ROLE_ALIASES += census. docs/FEATURE_FLAGS.md CENSUS_* row.
- PG 17.11 (5434): 16 files (hardening + qpg88 + qpg92 census gate + census/canonical/contract census + qpg95 aliases + qpg86b + feature flags + qpg94 cutover + Agent C identity + Agent A canary hardening + readiness + contract_impact + writer guard + destructive seed guard): 968 passed.
- Captured hardened production-path statement sequence (68 statements) for the runbook: scratch d_work/capture/capture.json.
- PG 15 run started in background; now writing docs (runbook D96-05, cutover P4 D96-07).
- Docs done: HISTORICAL_CENSUS_RUNBOOK.md (QP-G96 banner; §1 census alias + after-0055; §2 re-captured 68-statement sequence C*/G*/W*/L1/P1/T*; §4 servable semantics; §5 grants+REVOKE enforced+refusal list+residual; §8 one snapshot; §9 checklist; Appendix A new capture module). LEGACY_APPROVAL_CUTOVER.md: P4 done (D96-07), step 0 + §6 intro use census alias; §6 SQL block byte-identical to HEAD (verified). My two QP-G96 docs updated (findings implemented locally; no interim default-alias form; §6 rehearsal predates hardening).
- census_gates.py diff vs HEAD: only `from django.db import connections` -> `connections, transaction` + appended code (original API intact).
- PG 15 (5432) 16-file run: 967 passed, 1 skipped (Agent C's PG16+-only identity test), 0 failed.
- Re-runs after the cutover-doc edit and after migration 0069 (Agent C) landed, fresh --create-db on both servers:
  - hardening + qpg88 + qpg92 + census + qpg95 aliases + qpg94 cutover + feature flags: 327 passed on PG 17.11 and on PG 15.
  - Lead's request (qpg95 aliases + feature flags + qpg86b): 332 passed on PG 17.11 and on PG 15. The alias-pin test already cites D96-01.
- D96-07 re-verified after other agents' edits: question_versions.py:256, 459 use created_by_id.
- Production census: NOT PERFORMED. No Neon, no remote database, no migration added by D.

## FINAL (phase 2)
Complete. See final message.

## Phase 3 (lead request): production question-bank reset plan (PREPARATION ONLY)
- Wrote `docs/release/SPARKLM_QPG96_PRODUCTION_QUESTION_BANK_RESET_PLAN.md` plus `docs/release/qpg96_sql/reset_00_inventory_readonly.sql` (I0-I9) and `reset_90_verify_readonly.sql` (V1-V7). CRLF. Every statement executed locally through a SELECT-only login in a REPEATABLE READ READ ONLY transaction.
- Decision: "clear" = RETIRE through the reviewed writers (preimage_capture -> question_status --to RETIRED with the frozen pre-image digest; question_demote optional). Never DELETE. Pipeline data is kept as inert history.
- Rejected: literal DELETE (main cascades into submissions, coach logs, Glicko, QuestionSkill, references; release refuses); FK SET_NULL migration (strips history; ~19 FKs including partitions; append-only triggers); archive-schema move; BLOCKED (no inbound edge); PENDING_REVIEW (still served).
- Local rehearsal, scratch d_work/reset/test_g96d_bank_reset_rehearsal.py: PG 17.11 1 passed, PG 15 1 passed, and a confirming re-run with the final CRLF SQL.
  - 7 questions, 12 submissions, 3 learners plus progress/Elo/Glicko/coach/badges.
  - I5 counts and I7 learner + question-content digests identical before and after. V1-V3 = 0, V4 6/6/0, V5 2/2/6, V6 0, V7 12/0.
  - Delete probes (raw one, raw all, ORM one, ORM all, topic delete) all REFUSED.
  - Idempotent re-run wrote nothing; preimage_rollback refuses to un-retire (terminal).
  - Profile JSON identical; recompute_mastery identical; submit to a retired id = 409.
- Findings for the owner:
  - (a) after the reset, /api/code/next/ says "You have solved all available problems!" with mastery_percentage 100.0 — misleading with an empty bank.
  - (b) With D6 OFF, retiring the old bank leaves learners NOTHING to practise. Sequence the new bank first.
  - (c) Retirement is irreversible in the app; the only rollback is PITR, which loses later learner writes. A reversible serving-switch soak is proposed (needs a code change and a flag decision).
  - (d) main has no RETIRED status and cascades on ORM delete, so the reset requires the release to be deployed first.
  - (e) A production driver for 2,926 per-question calls is proposed, not built.
- Production reset: NOT PERFORMED. No Neon, no remote database, no migration.

## Phase 4 (lead request): remediate Agent F findings F-03, F-04, F-07, F-13, F-13b
- [start/resume] Read F_review.md and the F repro test. Plan:
  - F-03: gate also refuses any pg_auth_members membership of current_user (SET ROLE reachable, any option, PG15+16+); runs held_writes + ledger checks for session_user when it differs; the session login may be a member of current_user only.
  - F-04: refuse `--alias default` on a production-looking settings entry (name neondb / neon.tech host) BEFORE any query.
  - F-07: identity_02 + qpg96_identity_check accept `census` (service learnlm_census_ro; read-only login check).
  - F-13/F-13b: isolation-refusal and CREATEROLE tests.
- DONE (Phase 4):
  - F-03 (census_gates.py): connected_roles/memberships; held_writes and ledger_reads are parameterised by role; gate_census_role refuses (a) any membership of current_user (pg_auth_members, any option: SET ROLE reachable on PG15/16+), (b) the session login's own writes/CREATE/attributes/ledger reads, and any of its memberships other than current_user. Residual documented: a superuser session using SET SESSION AUTHORIZATION is undetectable in SQL.
  - F-04 (historical_content_census.py + operator_aliases.looks_like_production): `--alias default` refused before ANY query when settings say neondb or a neon.tech host; the post-S1 check stays as the second line.
  - F-07: scripts/qpg96_identity_check.py accepts `census` (service learnlm_census_ro; new check "login read-only by default"; mapping and a LOGIN legacy census role are INFO for census; superuser still FAIL). identity_02_person_logins.sql accepts op_<person>_census, derives learnlm_census_ro, and sets default_transaction_read_only=on plus timeouts for census logins. Runbook §5 documents the personal census login.
  - F-13/F-13b: test_the_census_refuses_a_snapshot_that_is_not_repeatable_read; a CREATEROLE row in test_any_write_anywhere.
- Tests:
  - New tests in test_qpg96_census_hardening.py: RED 12 failed / 52 passed before the fix (the F-13/F-13b tests pass on correct code by design). GREEN: hardening + qpg88 + identity + qpg92 = 166 passed on PG 17.11.
  - Targeted mutants KILLED: M4f, M4i, F03a, F03b-writes, F03b-members, F03b-ledger, F04. Source restored byte-identical (cmp).
  - Related 17-file set (census/identity/aliases/flags/cutover/canary/writer guard/multi-login), fresh databases: PG 17.11 993 passed; PG 15 992 passed, 1 skipped (Agent C's PG16+-only test).
- Test helpers changed: test_qpg88 census helper and my `default_as` use SET [LOCAL] SESSION AUTHORIZATION instead of SET ROLE (session_user is now checked). The SET ROLE test grants NOINHERIT before membership (PG16+ fixes INHERIT at grant time).
- Runbook re-captured: 74 statements (personal mode, production path).
- Production census: NOT PERFORMED.
