# SparkLM QP-G96: Neon branch rehearsal plan (migrations 0055–0069, roles, grants)

> **Neon rehearsal preparation only — NOT EXECUTED.**
>
> **NEON BRANCH = NOT RUN. PRODUCTION = NOT RUN.** This plan is prepared only (owner decision: Neon is PREPARE ONLY). No Neon branch exists for it. Nothing here connected to Neon or to production.
> Every step marked **[OWNER]** is done by the owner, and only after the owner has explicitly authorised Neon branch access.
> Evidence labels used here: TESTED LOCALLY · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN.

Author: QP-G96 Agent B. Worktree `wt-qpg96`, branch `qp/g96-real-certification-release`, base `2189221`.

---

## 0. What this rehearses, in one paragraph

Production is assumed to be at main's leaf `groups.0054_contract_migration_action_class` (main = `b90f005`, PR #27). That is DOCUMENTED ONLY: step 3 checks it. The release line adds 17 `groups` migrations: 0055–0068, plus Agent C's `0069_qpg96_operator_identity_multi_login`, which landed during QP-G96. No other app's migrations change. It also adds four NOLOGIN service roles and new grants for five existing roles, plus REVOKEs for the census role. The rehearsal works like this:

1. Create a copy-on-write Neon **branch** of production.
2. Connect to it through a **dedicated, non-default alias**.
3. Prove the starting state, read-only.
4. Apply the migrations one at a time, with `lock_timeout` and `statement_timeout`, and time each one.
5. Apply the role and grant SQL, then the census REVOKEs.
6. Validate everything with SQL and with a read-only verifier.
7. Delete the branch.

Nothing touches production, and on Neon the roles are scoped to the branch.

## 1. Local rehearsal results (TESTED LOCALLY, PG 17.11 exact, port 5434)

The setup imitated Neon as closely as possible:

- **Object owner:** a non-superuser NOLOGIN owner stand-in created every object, as `neondb_owner` does on Neon.
- **Default privilege:** `ALTER DEFAULT PRIVILEGES FOR ROLE <owner> GRANT SELECT ON TABLES TO learnlm_census_ro`, the rule production carries.
- **Pilot membership:** `learnlm_pilot_rw` is an INHERIT member of `learnlm_census_ro`, as documented for production.
- **Pre-existing roles:** the production role names were created NOLOGIN.
- **Data:** before partitioning (at 0031) the database was seeded with 300,000 submissions (run 1) and 1,500,000 submissions (run 2), spread over 19 months. 0032 therefore built 24 partitions: 23 monthly plus DEFAULT.
- **Other rows:** 2,000 users and 2,000 questions (6 ORACLE_VERIFIED, 1,506 PUBLISHED), 2,000 references, 2,400 Oracle rows and 50 schema-1 approvals.

### 1.1 Order and timings

The order below is Django's own forward plan, so it is exactly what Render's `migrate --noinput` would apply. Each step ran with `SET lock_timeout='5s'; SET statement_timeout='15min'`.

| # | groups migration | 300k rows (s) | 1.5M rows (s) | what is locked / validated |
|---|---|---|---|---|
| 1 | 0055_dcore_phase0_safety | 0.49 | 0.46 | new tables; trigger on `groups_question` |
| 2 | 0056_dcore_phase1_execution_provenance | 0.73 | 0.90 | **ACCESS EXCLUSIVE on `groups_codesubmission` and all 24 partitions**; 8 nullable columns, FK and index across partitions |
| 3 | 0057_dcore_phase3_versions_and_evidence | 0.65 | 0.91 | **ACCESS EXCLUSIVE on submissions and all partitions again** (`question_version_id` FK and index); SHARE ROW EXCLUSIVE on `groups_question` |
| 4 | 0058_dcore_audit_integrity_guards | 0.11 | 0.10 | row trigger on the partitioned parent, cloned onto 24 partitions |
| 5 | 0055_quality_run_question_review | 0.39 | 0.37 | approval FKs and CHECK |
| 6 | 0056_qpg88_evidence_guards | 0.31 | 0.29 | triggers |
| 7 | 0059_merge_qpg88_dcore | 0.10 | 0.09 | no-op (reverse guard) |
| 8 | 0060_educational_review_checks | 0.23 | 0.19 | CHECKs on an empty table |
| 9 | 0061_dcore_reverse_guard | 0.11 | 0.10 | no-op (reverse guard) |
| 10 | 0062_operator_identity | 0.16 | 0.15 | 2 tables, 3 SECURITY DEFINER functions, 12 identity triggers |
| 11 | 0063_questionapproval_append_only | 0.16 | 0.16 | trigger |
| 12 | 0064_phase5_certification_schema | 0.57 | 0.89 | 2 tables; nullable FKs and CHECK on approvals |
| 13 | 0065_phase5_certification_guards | 0.12 | 0.12 | triggers |
| 14 | 0066_qpg91_canonical_chain | 0.37 | 0.38 | 3 CHECKs, validated over existing approvals |
| 15 | 0067_qpg94_activation | 0.14 | 0.11 | SECURITY DEFINER lock function, PUBLIC revoked |
| 16 | 0068_qpg94_judge0_ledger | 0.64 | 0.63 | 2 ledger tables (token column), append-only and identity triggers |
| 17 | 0069_qpg96_operator_identity_multi_login | n/a | n/a (1.60 in run 3) | drops the partial unique index `operator_identity_one_active_login_per_user`; append-only trigger and function on `groups_operatoridentity` (empty on production) |
| | **total** | **≈5.4** | **≈6.0** | |

**Run 3** used `qpg96_branch_migrate.py` itself, on a fresh 300k database, right after Docker restarted. It covered 0055–0069 and totalled **≈32 s** (0064: 7.3 s, 0068: 5.3 s, 0066: 3.4 s, 0057: 2.6 s). Each `call_command('migrate')` reruns Django's checks and post-migrate signals, and the caches were cold. Plan for **seconds to about a minute** in total. The 60 s per-step threshold in §6 has a wide margin.

**Audit of 0069** (DOCUMENTED ONLY, from source; then TESTED LOCALLY):

- **Forward:** RemoveConstraint drops the partial unique index on `groups_operatoridentity`. RunSQL adds `groups_operatoridentity_guard()` (not SECURITY DEFINER) and `groups_operatoridentity_append_only_trg`. The RunPython is a no-op forward.
- **Reverse:** refused while any staff account has more than one active mapping.
- **Locks:** ACCESS EXCLUSIVE on `groups_operatoridentity` only. That table was created by 0062 in the same run, so it is empty.
- **Effect on the plan and the scripts:** the leaf becomes 0069, with 50 triggers and 21 functions. The driver and the verifier now expect 0069.

The duration barely grows with row count, because every new foreign-key column is NULL. **The real risk on Neon is lock acquisition, not duration.** 0056 and 0057 must get ACCESS EXCLUSIVE on the submissions table and every partition. Without a `lock_timeout`, a waiting ACCESS EXCLUSIVE request queues every later reader and writer of submissions behind it, which stalls learner submits.

### 1.2 Other local results

- **Lock-timeout probe (both runs):** a concurrent reader held ACCESS SHARE on `groups_codesubmission`. 0056_dcore_phase1 was refused after 5.07 s and 5.12 s with `canceling statement due to lock timeout`. It was not recorded in `django_migrations`, and none of its columns existed afterwards (whole-migration rollback). It succeeded once the reader ended.
- **Post-migration state:** `makemigrations --check --dry-run` reported "No changes detected". There is a single `groups` leaf: `0068_qpg94_judge0_ledger` in runs 1–2, `0069_qpg96_operator_identity_multi_login` in run 3.
- **Driver (`qpg96_branch_migrate.py`, run 3):**
  - plan-only wrote nothing (exit 0);
  - every unsafe invocation was refused (exit 2): `--alias default`, wrong owner, remote host without `--refuse-host-prefix`, host matching the production prefix, `-pooler`;
  - an unreviewed migration (0069, before it was added to the reviewed plan) was refused;
  - with a reader holding the submissions table, it stopped at 0056 after 5.09 s with a lock timeout (exit 1), with 0055 applied and 0056 not;
  - a second `--apply` without `--resume` was refused;
  - `--resume` applied 0056–0069 (exit 0).
- **After 0069:** the inventory reported 17 migrations, 50 triggers, 24/24 clones, 21 functions and the old index gone. The verifier passed `--stage migrations` (6/6). After 10 and 20 it passed `--stage grants` (20/20), and `30_*` output was byte-identical to run 1.
- **Inventory:** 49 parent-level triggers, all enabled. 24 of 24 partition clones of the 0058 trigger. 20 `groups_*` functions, of which exactly 4 are SECURITY DEFINER with a pinned `search_path`. All are owned by the owner stand-in. The 0067 function ACL holds the owner only, with PUBLIC revoked.
- **Grants:**
  - `10_roles_and_grants.sql` was applied twice; it is idempotent.
  - `20_census_revokes.sql` was applied twice.
  - Running Part A alone (the docs §4 REVOKE) is refused by the file's own assertion. The transaction rolls back.
  - `30_post_grant_validation.sql` results:
    - V1 is exactly the 21 rows of §3's "Writes" column.
    - V2 has 5 column rows.
    - V3 (§6.2) has 0 rows.
    - V6 shows token access only for `learnlm_certify_rw` and `learnlm_oracle_rw`.
  - Both databases gave byte-identical output.
- **Verifier:** `scripts/qpg96_neon_verify.py` reported ALL PASS (20/20). It refused all 6 unsafe invocations (exit 2). With three injected over-grants it failed 4 checks (exit 1), and passed again after the fix.

### 1.3 Findings for the owner

- **B-1, OWNER APPROVAL REQUIRED.** Because of the default privilege, the census role can read `groups_operatoridentity` and `groups_operatoridentitypolicy` as well as the Judge0 ledger token. So can `learnlm_pilot_rw`, which inherits from it. This was TESTED LOCALLY. The REVOKE in docs §4 covers only the ledger, so the documented check §6.2 ("expect zero rows") **would fail on production**. `20_census_revokes.sql` Part B adds the two identity-table REVOKEs.
- **B-2.** Through the same default privilege, the census and pilot roles also read every other new table: `groups_executionfailure`, `groups_submissionidempotencykey` (stored submit responses), `groups_adequacyreport`, and the others. This matches the census already reading submissions. It is listed here for an owner decision, and nothing is revoked for it.
- **B-3 (by design, recorded).** The three 0062 identity functions keep the default PUBLIC EXECUTE. Each returns only the caller's own mapping or flag. Only the 0067 lock function has PUBLIC revoked.
- **B-4, the production consequence.** Render's start command runs `migrate --noinput` with **no** `lock_timeout`. If Render migrates production during learner traffic, 0056 and 0057 can queue submissions behind them. Recommendation: on production (separately authorised), run the migrations **manually first** with the same driver and timeouts, in a quiet window, and only then deploy. Once the deploy starts, Render's `migrate` then finds nothing to apply.
- **B-5.** On a new database PUBLIC holds CONNECT and USAGE on `public`, so V8 (t/t) is necessary but not sufficient.
- **B-6, stale document.** Runbook §2.5 still says "single leaf `0066`" and "identity triggers ×13". The correct values are leaf **0069** and **16** identity triggers (12 from 0062, 2 from 0065, 2 from 0068), plus 0069's append-only trigger, as listed in `40_trigger_function_inventory.sql`. Agent D's reseed report also cites "0055–0068": it should add 0069.
- **B-7, PG 16+ behaviour, TESTED LOCALLY.** The role that runs `CREATE ROLE` (`neondb_owner`) becomes an ADMIN member of each of the four new roles (P8 shows `member_of`). This is expected, and grants the owner nothing it does not already hold.
- **E-G96-01, ordering (lead).** The ledger tables exist only after 0068, so the census REVOKE cannot precede the migration. The order is fixed, on the branch and later on production:
  1. migrate as the owner (manually, with this driver);
  2. `10_roles_and_grants.sql`, then `20_census_revokes.sql` immediately;
  3. `30_*` and the verifier;
  4. **only then** merge or deploy, so Render's auto-`migrate` finds nothing to do and no ledger row is ever written while the census can still read tokens.

### 1.4 Cross-check with Agent D's reseed decision report

Agent D's verdict is no production reseed (`SPARKLM_QPG96_PRODUCTION_RESEED_DECISION_REPORT.md`). This audit agrees on the points that bear on migration:

- 0055–0069 hold no RunPython that rewrites rows. Every RunPython is a no-op forward with a reverse guard, and every RunSQL is trigger, function or index DDL.
- Rollback is a PITR point or branch, never a reverse migration.
- D96-09 says the census cannot run below 0055 and needs 0057, 0064 and 0067. Step 6.10 accordingly runs the census only after the full migration, on the branch.
- D96-02 says the census gate does not check reads. Until that is fixed, `20_census_revokes.sql` Part C and the verifier's ledger check are the controls.

## 2. Artifacts (all prepared; NONE run on Neon)

| File | Purpose | Kind |
|---|---|---|
| `docs/release/qpg96_sql/00_preflight_readonly.sql` | starting state, ownership, default privileges, partitions, collisions, current lock holders | READ ONLY transaction |
| `docs/release/qpg96_sql/05_census_membership_preflight_readonly.sql` | QP-G96 review F-16: census role attributes, memberships and login defaults (the hardened census refuses any membership other than op_<person>_census → learnlm_census_ro) | READ ONLY transaction |
| `docs/release/qpg96_sql/qpg96_branch_migrate.py` | step-by-step `migrate` on a dedicated non-default alias, with timeouts and timings. **Draft for lead review**; the lead may move it to `backend/LearnLM/scripts/` | writes the schema (branch) |
| `docs/release/qpg96_sql/40_trigger_function_inventory.sql` | leaf 0069, 50 triggers, clones, 21 functions, Oracle trigger v4, new columns, CHECKs valid, 0069 index dropped | READ ONLY |
| `docs/release/qpg96_sql/10_roles_and_grants.sql` | 4 NOLOGIN roles and 157 grant lines, **generated** from `_preimage_ops.production_role_grants` | DDL/DCL, one transaction |
| `docs/release/qpg96_sql/20_census_revokes.sql` | Part A = docs §4 ledger REVOKE; Part B = B-1 identity REVOKE; Part C = in-transaction assertion | DCL, one transaction |
| `docs/release/qpg96_sql/30_post_grant_validation.sql` | §6.1–§6.4 and §3.1 verbatim, plus SELECT matrix, CONNECT/USAGE and SECURITY DEFINER ACLs | READ ONLY |
| `backend/LearnLM/scripts/qpg96_neon_verify.py` | read-only verifier (refuses `default`; requires `--alias` and `--expect-database`) | READ ONLY |

`10_roles_and_grants.sql` was diffed against docs §4. They are identical except for three module-only lines: census CONNECT and USAGE (§4 says "add to its existing census grants"), and the Oracle column-level ledger SELECT (shown commented as redundant in §4). Regenerate the file whenever `_preimage_ops.py` changes.

Before running, verify the files against these checksums. They are the SHA-256 of each file **as stored in git** (LF line endings), so they are the same on every platform. Compute them from the commit you are running, not from the working copy: `git show <commit>:<path> | sha256sum`. A Windows checkout with `core.autocrlf=true` holds CRLF copies whose `sha256sum` differs; the values first published here were taken from such a copy. Recomputed on 2026-12-25 at `3cca57a`, after a trailing blank line was removed from `10_roles_and_grants.sql` (whitespace only). Recompute them whenever a file changes in review.

```
ac10bcafecb339d03f1119db343056da49eb6dfb69ceb5b65f3227d372231000  docs/release/qpg96_sql/00_preflight_readonly.sql
52cf775f1b09f9283ec66ec90d8ca0669a8e210d15afe7a6616330975ef909b8  docs/release/qpg96_sql/05_census_membership_preflight_readonly.sql
7e6c37150163d94a4d3651a9e76728d325f4d5e565427f10d065a40baa14710b  docs/release/qpg96_sql/10_roles_and_grants.sql
59b8a5137d705ebd4d13ba364ebe30199b2de653d446650f98ea39ba453b2913  docs/release/qpg96_sql/20_census_revokes.sql
1306353e83bced805924d977e2913f5a6140e2d9724210537376a6a50c8a51c3  docs/release/qpg96_sql/30_post_grant_validation.sql
6e5595da9195656f2cdd4e71cf976511b38bc81e8c10f5ef07b07bcbfc8e3931  docs/release/qpg96_sql/40_trigger_function_inventory.sql
dabc048e94a33d6f35e624ca59466325d03ad2e3edb53283c6dca36e0a77f7bc  docs/release/qpg96_sql/qpg96_branch_migrate.py
38264a8502ca54dc6a6ffbe5f5d9603830083bae362ffb6f2d1d7836357a0bf0  backend/LearnLM/scripts/qpg96_neon_verify.py
da2fbfef94650aeac35af1a6a0ff12ef998d224d52785046581b68d789ab54b8  backend/LearnLM/groups/test_qpg96_neon_package.py
46f006eb03f2d4aed11cbc2b119965feb1fb1bd15179a9433a5042cd9757d7f1  backend/LearnLM/groups/migrations/0069_qpg96_operator_identity_multi_login.py
```

### 2.1 Review remediation (Agent F findings F-05, F-06, F-11; TESTED LOCALLY)

- **F-05 (fixed).** Both scripts now treat an EMPTY host as non-loopback. Before the fix, a legacy operator alias with no HOST passed as loopback, and libpq followed `PGHOST`. That was reproduced: the subprocess reached 127.0.0.1:5432 instead of being refused. Both scripts also remove every libpq redirection variable before Django loads (`PGHOST`, `PGHOSTADDR`, `PGSERVICE`, `PGSERVICEFILE`, `PGOPTIONS`, `PGSSLMODE`, `PGDATABASE`, `PGUSER`, `PGPORT`, `PGPASSFILE`, `PGSYSCONFDIR`, the same list as the QP-G95 canary). Before the first statement they check the connected target client-side through psycopg's `ConnectionInfo.host`/`hostaddr`: a loopback target must reach a loopback address, and a remote target must report exactly the configured host. The `PG*` variables that §5 exports for `psql` stay in the shell; the two Python scripts drop them in their own process only.
- **F-06 (fixed).** New test file `backend/LearnLM/groups/test_qpg96_neon_package.py`, 55 tests. Before the fix 21 failed: the empty-host, libpq and connected-address cases. After it, all 55 pass on **PG 17.11 (:5434)** and **PG 15 (:5432)**. The tests cover:
  - refusals: default alias, pooler, missing or wrong prefix, production prefix and overlap, empty host, wrong database, wrong owner, already-applied plan without `--resume`, a plan that differs from the reviewed one, an applied but unreviewed migration (verifier FAIL, driver refusal);
  - a lock function with a foreign owner (FAIL), and the read-only session (a `CREATE TEMP TABLE` is refused);
  - libpq variables ignored;
  - positive runs: the verifier `--stage migrations` reports 6/6 on the test database at 0069; the verifier `--stage grants` reports 20/20 after `10_*` and `20_*` are applied, committed and then undone; the driver plan-only writes nothing.
  - The roles the test creates on PG 15 are dropped afterwards. On 5434 the pre-existing rehearsal roles are only stripped of their privileges in the test database.
- **Driver location (Agent B's call).** The driver stays at `docs/release/qpg96_sql/qpg96_branch_migrate.py` for lead review. The tests load it without writing bytecode, so no `__pycache__` appears beside it.
- **F-11 (fixed).** The stray `docs/release/qpg96_sql/__pycache__/` was removed.

## 3. Before anything [OWNER]

1. **Authorisation.** The owner explicitly authorises: Neon branch creation, connection to the branch as `neondb_owner`, DDL and DCL on the branch, and deleting the branch. This authorises **nothing on production.**
2. **Tools on the operator machine:**
   - the project venv's `python` (repository checkout of the release line);
   - `psql` 17, or the Neon SQL editor;
   - optionally `neonctl`.
3. **Shell only.** Never put branch credentials in `backend/LearnLM/.env`, and never change `POSTGRES_*` (the `default` alias is production). Both scripts ignore `.env` and neutralise `default`.

## 4. Create the branch [OWNER] (NOT RUN)

Naming: `qpg96-rehearsal-<YYYYMMDD>-<HHMM>` (UTC), for example `qpg96-rehearsal-20261224-1500`.

**Console.** Project → Branches → **Create branch**:

- **parent:** the production branch (the one Render's `default` points at);
- **include data up to:** "Current point in time" (or a specific timestamp inside the history-retention window, recorded as the rehearsal's PITR point);
- **name:** as above;
- **compute:** create a **read-write** compute.

Copy the **direct** (non-pooled) host. It must **not** contain `-pooler`.

**CLI (DOCUMENTED ONLY: check against `neonctl --help` first):**

```bash
neonctl branches create --project-id <project-id> --name qpg96-rehearsal-20261224-1500 --parent <production-branch-name>
neonctl connection-string qpg96-rehearsal-20261224-1500 --project-id <project-id> --database-name neondb --role-name neondb_owner
#   (no --pooled: the direct endpoint is required)
```

Record:

- branch name and branch id;
- parent branch;
- the parent timestamp or LSN;
- the **branch endpoint id** (`ep-…`, the first label of the host);
- the **production endpoint id**, from the Neon console, for `--refuse-host-prefix`.

Never copy a password into a document.

Neon notes (DOCUMENTED ONLY): a branch is a copy-on-write clone of data **and roles**. A role created on the branch, and every GRANT or REVOKE made there, exists only on the branch. The branch's `neondb_owner` has the same password as production's.

## 5. Point a non-default alias at the branch [OWNER] (NOT RUN)

QP-G95's operator aliases cannot be used for this. On purpose, they refuse `neondb_owner`, and the `canary` alias refuses any `neon.tech` host or `neondb`. So the rehearsal uses a **dedicated prefix**, read only by the two QP-G96 scripts. Nothing in `settings.py` changes, and the alias exists only inside those processes.

Git Bash. Only the variable names appear in any document; type the values interactively:

```bash
export QPG96_BRANCH_USER=neondb_owner
read -rsp 'branch neondb_owner password: ' QPG96_BRANCH_PASSWORD; echo; export QPG96_BRANCH_PASSWORD
export QPG96_BRANCH_HOST='<ep-branch-id>.<region>.aws.neon.tech'   # direct endpoint, no -pooler
export QPG96_BRANCH_PORT=5432 QPG96_BRANCH_DB=neondb QPG96_BRANCH_SSLMODE=require
# psql uses libpq variables (no connection string on the command line):
export PGHOST="$QPG96_BRANCH_HOST" PGPORT=5432 PGDATABASE=neondb PGUSER=neondb_owner PGPASSWORD="$QPG96_BRANCH_PASSWORD" PGSSLMODE=require
export BR=ep-<branch-id> PROD=ep-<production-id>
```

`PGPASSWORD` stays in this shell only. Close the shell when done.

## 6. Rehearsal sequence [OWNER] (NOT RUN)

Run from the repository root of the release-line checkout. `PY` = the project venv python. Save every output file under a dated folder (for example `reports/qpg96/neon_branch/`) and label it **NEON BRANCH**.

| Step | Command | Go / stop |
|---|---|---|
| 6.1 Preflight (read-only) | `psql -X -v ON_ERROR_STOP=1 -f docs/release/qpg96_sql/00_preflight_readonly.sql > 00_preflight.txt` | GO only if: P1 db `neondb` and current_user `neondb_owner`; P2 last = `0054_contract_migration_action_class`; P3 **0 rows**; P5 all NULL; P6 a single owner = `neondb_owner`; P10 `approvals_schema2 = 0`. Record P7 (default ACLs), P8 (roles), P9 (partitions/size). |
| 6.2 Plan only | `$PY docs/release/qpg96_sql/qpg96_branch_migrate.py --alias branch --from-env QPG96_BRANCH --expect-database neondb --expect-host-prefix $BR --refuse-host-prefix $PROD --expect-owner neondb_owner` | Prints preflight and the 17-step plan in the §1.1 order; writes nothing. A refusal (exit 2) is a STOP. If a later reviewed migration exists, pass `--extra-migration <name>` to the driver and to the verifier. |
| 6.3 Migrate | the same command plus `--apply --json-out 62_migrate_timings.json` (defaults `--lock-timeout 5s --statement-timeout 15min`). After a stop, fix the cause and rerun with `--apply --resume`; it accepts only a prefix of the reviewed plan. | Every step OK. Expected: each step around 0.1–1 s plus network latency, total under about 1 min. Any step over 60 s, or any lock timeout, is a STOP: record it and do not retry blindly (the branch has no traffic, so a lock wait means something else holds the table). |
| 6.4 Inventory | `psql -X -v ON_ERROR_STOP=1 -f docs/release/qpg96_sql/40_trigger_function_inventory.sql > 40_inventory.txt` | I1 17 / `0069`; I2 50 and `not_enabled_origin = 0`; I3 clones = partitions; I4 21 functions, 4 definers, owner `neondb_owner`; I5 all t; I6 10; I7 all valid; I8 0. |
| 6.5 Verifier, schema | `$PY backend/LearnLM/scripts/qpg96_neon_verify.py --alias rehearsal --from-env QPG96_BRANCH --expect-database neondb --expect-host-prefix $BR --stage migrations --json-out 65_verify_schema.json` | ALL PASS (6/6). |
| 6.6 Grants | `psql -X -v ON_ERROR_STOP=1 -f docs/release/qpg96_sql/10_roles_and_grants.sql` | COMMIT, no error. A failed precondition (missing pre-existing role) is a STOP: record which role. |
| 6.7 Census REVOKEs, **immediately after 6.6** | `psql -X -v ON_ERROR_STOP=1 -f docs/release/qpg96_sql/20_census_revokes.sql` | COMMIT. A Part C exception lists the roles that can still read; STOP. (Part B needs owner approval of B-1. Without it, run Part A only and expect §6.2 to fail.) |
| 6.8 Validation SQL | `psql -X -v ON_ERROR_STOP=1 -f docs/release/qpg96_sql/30_post_grant_validation.sql > 30_validation.txt` | V1–V9 as annotated in the file. Production-only roles (remediate, preimage, hidden_test, contract, boilerplate, pilot) appear with their legacy grants: compare them with their own documents. |
| 6.9 Verifier, grants | the same as 6.5 with `--stage grants --json-out 69_verify_grants.json` | ALL PASS (20/20). |
| 6.10 Optional | census sizing on the branch: Agent D's plan (`SPARKLM_QPG96_LEGACY_CENSUS_AND_CUTOVER_PLAN.md`). Person logins and identity: Agent C's `identity_*.sql`, on the same branch, only if authorised. | |

Also run a re-run test: run 6.6 and 6.7 a second time and confirm they are idempotent (no error). Then repeat 6.9.

## 7. Rollback [OWNER] (NOT RUN)

- **Branch rehearsal:** delete the branch. In the console: Branches → the branch → Delete. With the CLI: `neonctl branches delete qpg96-rehearsal-… --project-id <id>`. Production is untouched, and the roles and grants made on the branch disappear with it. If any step fails part-way, delete the branch and create a new one rather than repair it.
- **Never migrate backwards.** The reverse guards (0056_qpg88, 0059, 0061, 0062, 0065, 0066, 0068) refuse once evidence exists, and a backwards plan is not a rehearsed path.
- **Production (later, separate authorisation):** before migrating, record a PITR timestamp or create a branch at that point. Rollback means restoring or switching to it, as in runbook §4.

## 8. Go / no-go for asking to do the same on production

GO only if every item holds:

1. 6.1 shows production's starting state is exactly main's leaf 0054, with no stray migration and a single owner `neondb_owner`. Otherwise, STOP and re-plan.
2. All 17 migrations applied on the branch with no lock timeout, and each step took under 60 s.
3. Inventory 6.4 and verifier 6.5 report all PASS.
4. Grants and REVOKEs applied without error, and were idempotent on the re-run.
5. Verifier 6.9 reports ALL PASS. In particular: census and pilot token = false, §6.2 has zero rows, and only `learnlm_activate_rw` has EXECUTE on the lock function.
6. The owner has decided B-1 (identity REVOKE), B-2 (census reads of new tables) and B-4 (manual-first production migration in a quiet window, not Render's untimed auto-migrate).
7. The outputs are archived and labelled **NEON BRANCH**, with the branch name, parent timestamp and checksums of the files used.

NO-GO examples: production is not at 0054; a second owner on any `groups_*` table; a lock timeout on the branch; any verifier FAIL; a disabled trigger; a token readable by any role other than certify or oracle.

## 9. Operations that need owner approval (none performed)

| Operation | Where | Approval |
|---|---|---|
| Create, connect to and delete a Neon branch of production | Neon | OWNER APPROVAL REQUIRED (§3, §4, §7) |
| Read-only preflight, inventory, validation and verifier runs | Neon branch | OWNER APPROVAL REQUIRED (they connect to Neon) |
| `migrate` 0055–0069 with the driver | Neon branch | OWNER APPROVAL REQUIRED |
| `10_roles_and_grants.sql` (4 new NOLOGIN roles, 157 grants) | Neon branch | OWNER APPROVAL REQUIRED |
| `20_census_revokes.sql` Part A (docs §4) | Neon branch | OWNER APPROVAL REQUIRED |
| `20_census_revokes.sql` Part B (identity tables, B-1) | Neon branch, then production | OWNER APPROVAL REQUIRED (new decision) |
| B-2: whether the census keeps reading the other new tables | owner decision | OWNER APPROVAL REQUIRED |
| B-4: manual-first production migration in a quiet window, before any merge or deploy (E-G96-01) | production | OWNER APPROVAL REQUIRED, separately |
| Any of the above on production; PITR point; merge, push or deploy; Render | production | OWNER APPROVAL REQUIRED, separately; not covered by this plan |
| Moving `qpg96_branch_migrate.py` into `backend/LearnLM/scripts/` | repository | lead review |

## 10. What the local rehearsal could not prove

These are NOT RUN, to be learned on the branch:

- Neon compute size and cold start, real network latency, and real row and partition counts.
- `neondb_owner`'s exact privileges (a `neon_superuser` member, assumed able to CREATE ROLE and to own every `groups_*` table).
- Whether production has extra default-privilege rules (for example on functions, which would add EXECUTE on the SECURITY DEFINER functions: watch P7 and V9).
- The real legacy grants of the existing roles, and whether PUBLIC CONNECT has been revoked.
- The behaviour of the direct endpoint, including TLS and Neon's idle timeouts.
