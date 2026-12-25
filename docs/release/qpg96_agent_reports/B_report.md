# QP-G96 Agent B report (Neon migration + grants rehearsal preparation)

Status: IN PROGRESS (incremental). Resumed after usage-limit cut-off; owner decision in force: Neon = PREPARE ONLY.

## Facts
- Worktree wt-qpg96 HEAD 2189221 (QP-G95). Main = b90f005 (PR #27); main's groups leaf = `0054_contract_migration_action_class`. [DOCUMENTED ONLY: production assumed at main's leaf; must be verified read-only on the branch]
- Only `groups/migrations` differs between main and the branch (git diff --stat b90f005 2189221 -- '*/migrations/*': 16 files, +2470).
- Local servers: 5432 PG 15.4, 5433 PG 17.12, 5434 PG 17.11 — all reachable. No `learnlm_*` roles exist on any local cluster.
- 5434 has `vector` 1.0.0 (superuser-only, untrusted) — the rehearsal pre-creates it as postgres; on Neon it already exists (applied by 0028 long ago).

## Task 1 — migration audit (DOCUMENTED ONLY, from source)
Graph: 0054 forks into two chains merged at 0059.
- QP-G87/88 chain: 0055_quality_run_question_review → 0056_qpg88_evidence_guards
- D-core chain: 0055_dcore_phase0_safety → 0056_dcore_phase1_execution_provenance → 0057_dcore_phase3_versions_and_evidence → 0058_dcore_audit_integrity_guards
- 0059_merge_qpg88_dcore (deps 0056_qpg88 + 0058) → 0060 → 0061 → 0062 → 0063 → 0064 → 0065 → 0066 → 0067 → 0068 (linear)

| Mig | What | Lock-relevant | Reverse |
|---|---|---|---|
| 0055_dcore_phase0_safety | state-only AlterFields (PROTECT, choices); CREATE ExecutionFailure, SubmissionIdempotencyKey; trigger `groups_question_no_delete_trg` (BEFORE DELETE) | CREATE TRIGGER on groups_question (SHARE ROW EXCLUSIVE) | drops (no guard) |
| 0055_quality_run_question_review | CREATE QualityRun, QuestionReview; 2 nullable FKs + CHECK on questionapproval | ADD COLUMN + FK + index + CHECK validation on groups_questionapproval (ACCESS EXCLUSIVE, small table) | drops |
| 0056_dcore_phase1 | **8 nullable ADD COLUMN on partitioned groups_codesubmission** + `runtime_identity_id` FK + index (cascades to every partition); FKs on executionfailure/oracleexecution; CREATE RuntimeIdentity/Observation; Oracle trigger v2; `groups_dcore_append_only()` | ACCESS EXCLUSIVE on groups_codesubmission parent + all partitions for the whole (atomic) migration; FK validation scans every partition; CREATE INDEX on partitioned parent builds per partition (no CONCURRENTLY possible inside a migration) | drops |
| 0056_qpg88_evidence_guards | state default; CHECK rebuild on questionreview; append-only triggers (qualityrun, questionreview); review ownership + approval evidence triggers | small tables | reverse guard (RunPython, refuses while runs/reviews exist) |
| 0057_dcore_phase3 | Artifact, QuestionVersion, EducationalReview, CertificationEvidence, AdequacyReport, QuestionVersionArtifact; `source_class` (db_default '') on oracleexecution; **`question_version_id` FK + index on partitioned groups_codesubmission**; append-only triggers; Oracle trigger v3 | 2nd ACCESS EXCLUSIVE + FK + index pass over every submissions partition; ADD COLUMN with constant db_default is catalog-only on PG11+ | drops |
| 0058_dcore_audit_integrity | triggers: question trusted-content guard (BEFORE UPDATE groups_question), version lineage, manifest links (incl. DEFERRABLE constraint trigger), cross-links incl. **row trigger on partitioned groups_codesubmission** (cloned onto each partition), certification runtime-language | SHARE ROW EXCLUSIVE on groups_codesubmission + partitions, groups_question | drops (no guard) |
| 0059_merge | no-op forward | none | reverse guard (QP-G87/88 evidence) |
| 0060 | 2 CHECKs on educationalreview (empty table) | trivial | drops |
| 0061 | no-op forward | none | reverse guard over all D-core tables/columns |
| 0062_operator_identity | CREATE OperatorIdentity, OperatorIdentityPolicy; 3 **SECURITY DEFINER** functions (`SET search_path = public, pg_temp`; EXECUTE NOT revoked from PUBLIC — callable by any role, returns only the caller's own mapping/flag); 12 identity triggers | SHARE ROW EXCLUSIVE on 9 tables (question review/approval, remediation*, referencesolution, questionversion, questionpreimage …) | reverse guard (active mapping / enforced) |
| 0063 | `groups_questionapproval_append_only_trg` (whole-row jsonb compare except promotion stamp) | small | drops |
| 0064 | default bump (state); `case_id` db_default '' on oracleexecution; nullable `question_version_id` FK + index on qualityrun, questionreview, questionapproval; CHECK approval_version_rests_on_evidence; CREATE LanguageCertification, VersionActivation | CHECK validation on groups_questionapproval (existing rows have NULL → pass) | drops |
| 0065 | append-only (langcert, activation); Oracle trigger v4; cross-link triggers; educational advisory-lock trigger (ns 47033); identity triggers ×2 | small | reverse guard (Phase 5 evidence) |
| 0066 | `runtime_identity_id` FK on qualityrun; 3 CHECKs (qualityrun, approval, review) | CHECK validation over existing approvals/reviews: `artifact_schema_version = 2` rows must have a version — production rows are pre-canonical, expected schema 1 → pass; VERIFY on branch | reverse guard (runs with runtime) |
| 0067 | `groups_lock_question_for_activation(bigint)` SECURITY DEFINER, `SET search_path = pg_catalog, public`, table schema-qualified, `REVOKE ALL … FROM PUBLIC` | none | drops function |
| 0068 | CREATE Judge0LedgerRun, Judge0LedgerEvent (+ token column); 7 constraints, 1 index; append-only triggers (reuse groups_dcore_append_only); identity triggers ×2 | none on existing tables (FKs to questionversion, runtimeidentity, groups_user: SHARE ROW EXCLUSIVE briefly) | reverse guard (ledger runs) |

No RunPython touches existing rows anywhere in 0055–0068 (all RunPython are noop-forward reverse guards).

Neon vs local differences to watch:
1. Owner: on Neon every object (incl. the 0062/0067 SECURITY DEFINER functions) is owned by the role that runs `migrate` (Render's `default` login; expected `neondb_owner`). If the migrating login is NOT the table owner, CREATE TRIGGER / ALTER TABLE fail → preflight must check `pg_get_userbyid(relowner)` for groups_* tables == the migrating login.
2. Default privileges: production has `ALTER DEFAULT PRIVILEGES (neondb_owner) GRANT SELECT ON TABLES TO learnlm_census_ro` → every table created by 0055–0068 (incl. both ledger tables + token, and groups_operatoridentity*) gets census SELECT automatically. REVOKE on the ledger is in §4; operator-identity tables are NOT in the §4 REVOKE list — check with §6.2 (census role is not matched by 6.2's patterns? it is: `learnlm\_%` → census role WOULD show up on the identity tables). See rehearsal result below.
3. Function default privileges: if production also has ADP … ON FUNCTIONS, the 0067 function may gain EXECUTE for a role besides PUBLIC; check §6.3.
4. pgvector: present on Neon already; not touched by 0055–0068.
5. `vector` and partitions: number of codesubmission partitions on production unknown (0032 creates oldest-data-month..+3 plus DEFAULT; `ensure_submission_partitions` extends) — preflight lists them.

## Task 2 — LOCAL rehearsal (TESTED LOCALLY, PG 17.11 :5434)
Driver: scratchpad `g96/b/g96b_rehearsal.py` (loopback-only, `.env` never read, one alias, no manage.py). Objects created by NOLOGIN non-superuser stand-in owner `g96b_neondb_owner_standin` (via `-c role=`), ADP owner→tables→census SELECT, `learnlm_pilot_rw` member of census (as on production). Cluster footprint on :5434: NOLOGIN roles `g96b_neondb_owner_standin` + 11 pre-existing production role names (learnlm_census_ro, pilot, oracle, approve, promote, status, remediate, preimage, hidden_test, contract, boilerplate) — no LOGIN created; they hold privileges only inside my DBs.
DBs: `test_learnlm_g96_b_rehearsal` (300k submissions) and `test_learnlm_g96_b_rehearsal_x5` (1.5M submissions, 124 MB→~600 MB). Seeded at 0031 (flat), so 0032 built 24 partitions (23 monthly 2025-05..2027-03 + DEFAULT); then main state (groups 0054 + admin/auth/common/contenttypes/sessions/token_blacklist leaves), then 2,000 users/questions (6 ORACLE_VERIFIED+PUBLISHED, 1,500 PUBLISHED), 2,000 references, 2,400 Oracle rows, 50 schema-1 approvals.

Django's forward plan (= what Render's `migrate` will apply), each step `SET lock_timeout='5s'; SET statement_timeout='15min'`:

| # | Migration | 300k s | 1.5M s | max relation locks | notes |
|---|---|---|---|---|---|
| 1 | 0055_dcore_phase0_safety | 0.49 | 0.46 | 35 | |
| 2 | 0056_dcore_phase1_execution_provenance | 0.73 | 0.90 | 145 | ACCESS EXCLUSIVE on parent + all 24 partitions; also SHARE / SHARE ROW EXCLUSIVE (FK + index) |
| 3 | 0057_dcore_phase3_versions_and_evidence | 0.65 | 0.91 | 212 | same on submissions + groups_question SHARE ROW EXCLUSIVE |
| 4 | 0058_dcore_audit_integrity_guards | 0.11 | 0.10 | 4 | |
| 5 | 0055_quality_run_question_review | 0.39 | 0.37 | 60 | |
| 6 | 0056_qpg88_evidence_guards | 0.31 | 0.29 | 6 | |
| 7 | 0059_merge_qpg88_dcore | 0.10 | 0.09 | 0 | |
| 8 | 0060_educational_review_checks | 0.23 | 0.19 | 7 | |
| 9 | 0061_dcore_reverse_guard | 0.11 | 0.10 | 0 | |
| 10 | 0062_operator_identity | 0.16 | 0.15 | 43 | |
| 11 | 0063_questionapproval_append_only | 0.16 | 0.16 | 0 | |
| 12 | 0064_phase5_certification_schema | 0.57 | 0.89 | 86 | |
| 13 | 0065_phase5_certification_guards | 0.12 | 0.12 | 8 | |
| 14 | 0066_qpg91_canonical_chain | 0.37 | 0.38 | 8 | CHECKs validated over 50 schema-1 approvals: pass |
| 15 | 0067_qpg94_activation | 0.14 | 0.11 | 9 | |
| 16 | 0068_qpg94_judge0_ledger | 0.64 | 0.63 | 63 | |
Total ≈ 5.4 s (300k) / 6.0 s (1.5M). Timings barely scale with rows: the new FK columns are all NULL, so FK validation and the per-partition index builds are cheap. The risk on Neon is lock *acquisition* (waiting behind live readers/writers of groups_codesubmission), not duration.
Run 1 note: the 0056 lock sample in the 300k run read the pre-probe backend pid (fixed for run 2).

Lock probe (both runs): a concurrent reader holding ACCESS SHARE on groups_codesubmission → 0056_dcore_phase1 refused after 5.07 s / 5.12 s with "canceling statement due to lock timeout"; NOT recorded in django_migrations; `case_results` column absent (whole migration rolled back); re-run succeeded after the reader ended.
Post: `makemigrations --check --dry-run` = "No changes detected"; single groups leaf 0068; last applied 0068 (both DBs).
Function ownership: all four SECURITY DEFINER functions owned by the stand-in owner (on Neon: whoever runs migrate). 0067 proacl = owner only (PUBLIC revoked). 0062's three functions keep default PUBLIC EXECUTE (by design, documented).

**FINDING B-1 (TESTED LOCALLY): default privileges also hand the census role — and `learnlm_pilot_rw` by inheritance — SELECT on `groups_operatoridentity` and `groups_operatoridentitypolicy`, plus the ledger token.** Before any grant SQL: census token=t, identity=t, policy=t; pilot token=t, identity=t, policy=t. The §4 REVOKE covers only the two ledger tables. §6.2 ("expect zero rows") would therefore FAIL on production unless identity-table REVOKEs are added. Proposed in 20_census_revokes.sql (OWNER APPROVAL REQUIRED — beyond docs §4). Also: census (and pilot) receive SELECT on every other new table (executionfailure, submissionidempotencykey incl. stored `response` JSON, etc.) — consistent with the census already reading submissions; listed for the owner.

## Task 3 — SQL files (written; TESTED LOCALLY on both rehearsal DBs)
`wt-qpg96/docs/release/qpg96_sql/` (CRLF, no BOM):
- 00_preflight_readonly.sql — P1..P13, one READ ONLY transaction, ROLLBACK; syntax-run locally (post-migration DB, so P3/P5 show the tables — on the branch they must be empty/NULL).
- 10_roles_and_grants.sql — GENERATED from `_preimage_ops.production_role_grants` (generator scratchpad g96/b/gen_grants_sql.py), 157 grant lines, 9 roles, guarded CREATE ROLE ×4 NOLOGIN, CONNECT via `format(%I, current_database())`, one transaction with preconditions. Diff vs docs §4: identical except 3 module-only lines (census CONNECT + USAGE — doc says "add to existing census grants"; oracle column-level ledger SELECT — doc shows it commented as redundant). Applied twice (idempotent).
- 20_census_revokes.sql — Part A = docs §4 ledger REVOKEs; Part B = NEW identity-table REVOKEs (B-1, OWNER APPROVAL REQUIRED); Part C = in-transaction assertion. Negative test: Part A alone → RAISE "identity tables still accessible to: learnlm_census_ro, learnlm_pilot_rw", whole transaction rolled back. Full file applied twice OK.
- 30_post_grant_validation.sql — §6.1–6.4 + §3.1 verbatim, plus V7 SELECT matrix, V8 CONNECT/USAGE, V9 SECURITY DEFINER ACLs. Local result (both DBs byte-identical): V1 exactly 21 rows = §3 Writes; V2 5 column rows (promote ×4, status ×1); V3 0 rows; V4 owner + learnlm_activate_rw (+postgres superuser); V5 no superuser, no learnlm owner; V6 token=t only certify + oracle, census/pilot f; V9 0067 ACL = owner + activate only.
  Before 20: census + pilot token=t and V3 = 4 rows (census/pilot × 2 identity tables).
  Note: census/pilot also SELECT groups_adequacyreport, groups_executionfailure, groups_submissionidempotencykey (default privileges; not in §4) — owner to decide.
- 40_trigger_function_inventory.sql — I1 16 migrations/leaf 0068; I2 49 parent triggers all 'O'; I3 24 partition clones = 24 partitions; I4 20 functions (4 SECURITY DEFINER); I5 Oracle trigger v4; I6 10 new submission columns; I7 5 new CHECKs validated.

## Task 4 — verifier (TESTED LOCALLY, before Docker went down)
`wt-qpg96/backend/LearnLM/scripts/qpg96_neon_verify.py` (CRLF, `git add -N` done). Read-only: refuses `--alias default`; `default` neutralised to 127.0.0.1:1 before Django loads; `.env` never read; alias from settings or `--from-env PREFIX` (names only reported); `--expect-database` required and checked against config AND current_database(); non-loopback host needs `--expect-host-prefix`; `-pooler` refused; session `SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY` verified by SHOW; statement_timeout 60 s, lock_timeout 2 s.
Checks: 16 migrations/leaf; 49 triggers enabled; partition clones; 20 functions / 4 SECURITY DEFINER with pinned search_path; 0067 owner = table owner + PUBLIC revoked; all functions owned by table owner; roles exist; no learnlm superuser/owner; per role full probe held + writes exactly declared (from `_preimage_ops`); ledger token only certify+oracle, census false; §6.2 identity zero; §6.3 EXECUTE only activate.
Results: rehearsal DB → ALL PASS 20/20, exit 0; x5 `--stage migrations` → 6/6. Refusals (exit 2): default, wrong DB, remote w/o prefix, wrong prefix, pooler, unconfigured alias. Injected over-grants (census ledger SELECT, version UPDATE(status), PUBLIC EXECUTE on 0067 fn) → 4 FAIL, exit 1; restored with 20_census_revokes.sql + revokes → 20/20 again.
`groups/test_question_writer_guard.py` with the new script intent-added: 94 passed (PG 17.11, db test_learnlm_g96_b_pytest). No repo test added (not in B's file ownership).

## Resume (2026-12-24): 0069, driver, plan — Neon rehearsal preparation only — NOT EXECUTED
- Agent C's `0069_qpg96_operator_identity_multi_login` landed (deps 0068). Audit: drops partial unique index operator_identity_one_active_login_per_user; adds groups_operatoridentity_guard() (not SECDEF) + append-only trigger; reverse guarded (several active logins). ACCESS EXCLUSIVE on an empty table only. Inventory → 17 migrations, 50 triggers, 21 functions.
- NEW `docs/release/qpg96_sql/qpg96_branch_migrate.py` (DRAFT for lead review; `git add -N`): step-by-step migrate on a dedicated non-default alias (QPG96_BRANCH_*), refuses default/pooler/production prefix/wrong owner/unreviewed migrations; --apply/--resume/--extra-migration. TESTED LOCALLY on fresh `test_learnlm_g96_b_driver` (300k, at 0054): plan-only exit 0; 5 refusals exit 2; refused 0069 before it was added to the reviewed plan; blocked by a reader → stopped at 0056 after 5.09 s lock timeout (exit 1), 0055 applied only; rerun without --resume refused; --resume applied 0056..0069 (≈31.5 s total, cold Docker; 0064 7.3 s). Then 40 inventory all as expected (I8 = 0), makemigrations clean, verifier migrations 6/6, 10+20 (twice) applied, 30 byte-identical to run 1, verifier grants 20/20. Before 10/20: census+pilot token=t (B-1 reconfirmed).
- Verifier updated: leaf 0069, 50 triggers, 21 functions, `--extra-migration`.
- `groups/test_question_writer_guard.py`: 94 passed again (PG 17.11).
- Plan doc written: `docs/release/SPARKLM_QPG96_NEON_REHEARSAL_PLAN.md` (CRLF). Includes run tables, B-1..B-7, E-G96-01 ordering (migrate as owner → 10 → 20 immediately → 30/verifier → only then merge/deploy), Agent D cross-check (agrees: no reseed, no row-rewriting RunPython; D cites 0055–0068, should add 0069), owner-approval table, sha256 of every artifact.
- `docs/release/qpg96_sql/__pycache__/` was created by py_compile; it is gitignored and was left in place, not deleted.
- Local DBs (5434): test_learnlm_g96_b_rehearsal, _x5, _driver, test_learnlm_g96_b_pytest. Cluster NOLOGIN roles: g96b_neondb_owner_standin + 15 learnlm_* names (11 pre-existing names + 4 new from 10_*). No login created. Nothing dropped.
STATUS: DONE (preparation). Nothing ran on Neon or production.

## Review remediation (2026-12-25): F-05, F-06, F-11 — local only, NOT EXECUTED on Neon
- RED first: new `backend/LearnLM/groups/test_qpg96_neon_package.py` (55 tests, `git add -N`) on PG 17.11 → 21 failed / 34 passed. Failures = empty-host-as-loopback (both scripts), missing `clear_libpq_environment`, missing `connected_target_problem`, and the real gap: a settings alias with empty HOST + PGHOST=127.0.0.1 made the verifier connect to 127.0.0.1:5432 instead of refusing.
- F-05 fix (both `scripts/qpg96_neon_verify.py` and `docs/release/qpg96_sql/qpg96_branch_migrate.py`): empty host → NOT loopback; `LIBPQ_ENVIRONMENT` (same 11 names as the canary M-4) popped in prepare_environment; `assert_connected_target()` checks psycopg `ConnectionInfo.host/hostaddr` client-side right after connecting, before any statement (loopback target must reach a loopback address; remote must equal the configured host). Docstrings updated.
- GREEN: 55 passed on PG 17.11 (:5434) and 55 passed on PG 15 (:5432); with the writer guard: 149 passed (17.11). PG 15 left no learnlm_* or g96b_owner_* role behind; 5434 keeps only the earlier rehearsal roles (privileges stripped in the test DB).
- F-06 coverage: verifier + driver refusals (default, pooler, prefix/production/overlap, empty host, wrong DB, wrong owner, already applied w/o --resume, plan ≠ reviewed, applied unreviewed migration), wrong function owner (FAIL), read-only session (temp-table write refused), libpq vars ignored, positive verifier migrations 6/6 and grants 20/20 (10+20 applied committed then undone), driver plan-only writes nothing.
- Driver location: kept in docs/release/qpg96_sql/ (my call, for lead review); tests import it with dont_write_bytecode.
- F-11: removed `docs/release/qpg96_sql/__pycache__/` (contained only my qpg96_branch_migrate .pyc); not recreated by the tests.
- Plan doc §2 checksums updated + new §2.1. New sha256: verify e1e9e6f0…19a16, driver d5ee1861…fe855, test f967bf4b…098c1.
