# Production roles and grants (GR-152, QP-G94) — PREPARED, NOT APPLIED

**Status:** proposal proved locally; nothing here has been run on Neon or production. Applying it is an owner-authorized step (deployment runbook §3), on a Neon **branch** first.

**QP-G95 update (2026-12-18, local only):** all four writers that refused production outright now pass real production gates (GR-155, §7.1). Judge0 ledger tokens are readable only by the certification and Oracle roles (GR-159, §3.1). Two lists were corrected by tests: `learnlm_educate_rw` gains `SELECT ON groups_question`, and the ledger-operator list reads every event column except `token`. One gate hole was closed: a deny-list entry for a table-level INSERT or UPDATE now also refuses a column-level grant (§7.1). Results are in §8.1. The QP-G94 text below is kept as history.

**Source of truth:** `backend/LearnLM/groups/management/commands/_preimage_ops.py`. Every grant below is generated from `CANONICAL_COMMAND_GRANTS`, `LEGACY_ROLE_GRANTS` and `production_role_grants(role)`. If this document and the module ever disagree, the module wins: it is what the tests prove.

## 1. How it was proved [TEST]

`groups/test_qpg94_grants_canonical.py` runs every canonical (`--version`) command through the **real management command**. Each run uses a **real non-superuser login** built inside the test, connected the way production will connect:

- **service role:** `NOLOGIN`, holding exactly the list under test;
- **person login:** `LOGIN NOINHERIT`, no privileges of its own, a member of the service role, connecting with `-c role=<service role>`.

For each command:

| Property | How it is proved |
|---|---|
| **Sufficient** | With its complete list, the command succeeds through the **production** gates. For the call, the test database is named production, and the production allow-list names the test's service role. |
| **Minimal** | With **each single grant removed**, the command refuses for a privilege reason. Afterwards the full content of **every table** is byte-identical (an md5 over every row of every table). |
| **Exact writes** | The role holds no INSERT, UPDATE, DELETE, TRUNCATE, TRIGGER or REFERENCES anywhere in `public`, table- or column-level, beyond the declared write set. This is checked exhaustively over every table. |
| **Gate-derived probe** | `CANONICAL_COMMAND_PROBES[cmd]` (derived from the list) passes the full list and the command's deny-list. It refuses a role missing **any** table grant, with a `GateFailure`. |
| **Production role** | The union of a role's command lists passes **every** one of its commands' production gates, including their deny-lists. It holds no write on the identity mapping or policy, and no UPDATE/DELETE on append-only evidence. |
| **Identity tables** | No production role and no person login holds any privilege on `groups_operatoridentity` or `groups_operatoridentitypolicy` (`test_qpg94_identity_production.py`). |
| **Activations immutable** | Every `*_FORBIDDEN` deny-list, and every derived rollback deny-list, names UPDATE, DELETE and TRUNCATE on `groups_versionactivation`. |

Execution runs against Agent B's in-process **fake** of the Judge0 HTTP API, with `requests` as a network tripwire. It is a test double, not Judge0, and nothing here is Judge0 evidence.

Results: see §8.

## 2. Connection model

Every role in §4 is a **NOLOGIN service role**. People connect with their own `NOINHERIT` login and assume the service role at connection start (`-c role=…`). The exact per-person SQL, the mapping rows, the Django alias change and the direct-endpoint requirement are in `docs/OPERATOR_IDENTITY.md` §4. Grant `CONNECT` on the database to each person login. Schema `USAGE` comes through the service role.

## 3. Role matrix

| Role | Commands (canonical branch) | Writes (exact) | Never |
|---|---|---|---|
| `learnlm_version_rw` (new) | `version_record_canonical --apply`, `question_versions --apply --operator U` (own list `CANONICAL_COMMAND_GRANTS['question_versions']`, same lines; QP-G95) | INSERT `groups_questionversion`, `groups_artifact`, `groups_questionversionartifact` | any write on the question or on any evidence; UPDATE/DELETE on version tables |
| `learnlm_certify_rw` (new) | `certify_language --runner judge0 --record` | INSERT `groups_runtimeidentity`, `groups_runtimeobservation`, `groups_languagecertification`, `groups_certificationevidence`, `groups_judge0ledgerrun`, `groups_judge0ledgerevent` | question, approval, review, quality run, Oracle, activation; UPDATE/DELETE anywhere |
| `learnlm_oracle_rw` | `oracle_execute`, `quality_gate --record` (+ legacy reference authoring) | INSERT `groups_oracleexecution`, `groups_qualityrun`, ledger run/event; legacy: INSERT, UPDATE `groups_referencesolution` | question, approval, review, canonical evidence, UPDATE/DELETE on Oracle/quality rows |
| `learnlm_approve_rw` | `question_review`, `question_review_record`, `question_approve` | INSERT `groups_questionreview`, `groups_questionapproval` | question, Oracle, quality run, educational review, canonical evidence; UPDATE/DELETE on review/approval |
| `learnlm_educate_rw` (new) | `educational_review_record` | INSERT `groups_educationalreview` (reads the question since QP-G95) | everything else; **no ledger access** |
| `learnlm_activate_rw` (new) | `activate_version` | INSERT `groups_versionactivation`; EXECUTE `groups_lock_question_for_activation(bigint)` | **any** UPDATE on `groups_question` (see §5); every other canonical evidence |
| `learnlm_promote_rw` | `question_promote` (+ `question_demote`) | UPDATE (`trust_state`, `verified_language`) on question; UPDATE (`promoted_at`, `promoted_by_id`) on approval; legacy demotion: INSERT `groups_remediationaction` | status, content, keys; INSERT approval; canonical evidence |
| `learnlm_status_rw` | `question_status` | UPDATE (`status`) on question; INSERT `groups_remediationaction` | trust, content, keys; any evidence |
| `learnlm_census_ro` | `question_trust_report` (and the census) | **none** | any write |

**Ledger operator decisions (lead fix, review G-08).** `judge0_ledger reconcile|abandon` runs as `learnlm_oracle_rw` or `learnlm_certify_rw`. It holds no new privilege: both roles' lists already include `LEDGER_OPERATOR_GRANTS`: SELECT on `groups_judge0ledgerrun`, column-level SELECT on every `groups_judge0ledgerevent` column except `token` (GR-159, §3.1), and INSERT on `groups_judge0ledgerevent`. Since the QP-G95 review (M-1), the deny-lists of the version, educate, approve, activate, promote and status roles also name `SELECT (token)` (`LEDGER_TOKEN_DENY`): such a role holding a ledger read fails its production gate. The census role has no gate, so the §4 REVOKE and its check query are its only control. **Every** role's deny-list names UPDATE, DELETE and TRUNCATE on both ledger tables (`JUDGE0_LEDGER_IMMUTABLE`).

### 3.1 Judge0 ledger tokens (GR-159, QP-G95) [CODE][TEST]

`groups_judge0ledgerevent.token` holds the provider submission token. A resume needs it to re-poll a paid-for submission. Access is now:

| Who | Ledger access |
|---|---|
| `learnlm_certify_rw`, `learnlm_oracle_rw` (`LEDGER_TOKEN_ROLES`) | SELECT + INSERT on both ledger tables, **token included**. They open, drive and resume billed runs. No UPDATE, DELETE or TRUNCATE (G-08). |
| `judge0_ledger show / reconcile / abandon` (the command's list, `LEDGER_OPERATOR_GRANTS`) | SELECT on the run table; **column-level** SELECT on every event column **except `token`** (`LEDGER_EVENT_PUBLIC_COLUMNS`); INSERT on events. In production the command still runs only as `learnlm_oracle_rw` or `learnlm_certify_rw`, but its code never selects the token. A future dedicated operator role built from this list alone cannot read tokens. |
| every other production role (version, educate, approve, activate, promote, status, census) | **none** on either ledger table |

How the token-free reads work: `Ledger(run, tokens=False)` defers the column. Every event that carries a token also records `detail["token_held"] = true` (presence only, never the value), so the token-free view classifies each execution exactly as the token view does. That equivalence is tested on every interrupted shape. A run written before QP-G95 (a POST_ACCEPTED or POLLED event without the marker) is **refused** by the token-free view rather than guessed. Such rows exist only in local test databases, because the ledger is not on production.

**Census hazard.** Production carries `ALTER DEFAULT PRIVILEGES … neondb_owner → tables → learnlm_census_ro = SELECT` (P2_7_RESEED_MIGRATION_BLOCKED.md §6). Migration 0068 therefore gives the census role SELECT on both ledger tables, token included, without anyone granting it. The REVOKE in §4 must run right after 0068 is applied. The test proves both directions: the census role reads the token without the REVOKE, and holds nothing on the ledger with it.

Three people (owner policy QP-G94, GR-153): the technical reviewer and the approver both use `learnlm_approve_rw`, through **different person logins**. The educational reviewer uses `learnlm_educate_rw`. The code refuses an approval when the approver is the technical reviewer or recorded an educational review. Once identity is enforced, the 0062 trigger binds every recorded actor to the login.

## 4. SQL (run as the database owner, on the branch first)

```sql
-- Service roles: NOLOGIN. People connect through their own NOINHERIT logins.
CREATE ROLE learnlm_version_rw  NOLOGIN;
CREATE ROLE learnlm_certify_rw  NOLOGIN;
CREATE ROLE learnlm_educate_rw  NOLOGIN;
CREATE ROLE learnlm_activate_rw NOLOGIN;
-- Existing roles become NOLOGIN once person logins exist (OPERATOR_IDENTITY.md §4.6 step 8):
-- ALTER ROLE learnlm_oracle_rw NOLOGIN;  (and approve, promote, status)

-- learnlm_version_rw
GRANT CONNECT ON DATABASE neondb TO learnlm_version_rw;
GRANT USAGE ON SCHEMA public TO learnlm_version_rw;
GRANT SELECT ON groups_question TO learnlm_version_rw;
GRANT SELECT ON groups_questionversion TO learnlm_version_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_version_rw;
GRANT SELECT ON groups_artifact TO learnlm_version_rw;
GRANT INSERT ON groups_questionversion TO learnlm_version_rw;
GRANT INSERT ON groups_artifact TO learnlm_version_rw;
GRANT INSERT ON groups_questionversionartifact TO learnlm_version_rw;

-- learnlm_certify_rw
GRANT CONNECT ON DATABASE neondb TO learnlm_certify_rw;
GRANT USAGE ON SCHEMA public TO learnlm_certify_rw;
GRANT SELECT ON groups_questionversion TO learnlm_certify_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_certify_rw;
GRANT SELECT ON groups_artifact TO learnlm_certify_rw;
GRANT SELECT ON groups_referencesolution TO learnlm_certify_rw;
GRANT SELECT ON groups_runtimeidentity TO learnlm_certify_rw;
GRANT SELECT ON groups_runtimeobservation TO learnlm_certify_rw;
GRANT SELECT ON groups_languagecertification TO learnlm_certify_rw;
GRANT SELECT ON groups_certificationevidence TO learnlm_certify_rw;
GRANT SELECT (id) ON groups_user TO learnlm_certify_rw;
GRANT SELECT ON groups_judge0ledgerrun TO learnlm_certify_rw;
GRANT SELECT ON groups_judge0ledgerevent TO learnlm_certify_rw;
GRANT INSERT ON groups_judge0ledgerrun TO learnlm_certify_rw;
GRANT INSERT ON groups_judge0ledgerevent TO learnlm_certify_rw;
GRANT INSERT ON groups_runtimeidentity TO learnlm_certify_rw;
GRANT INSERT ON groups_runtimeobservation TO learnlm_certify_rw;
GRANT INSERT ON groups_languagecertification TO learnlm_certify_rw;
GRANT INSERT ON groups_certificationevidence TO learnlm_certify_rw;

-- learnlm_oracle_rw (existing grants kept; canonical + ledger added)
GRANT CONNECT ON DATABASE neondb TO learnlm_oracle_rw;
GRANT USAGE ON SCHEMA public TO learnlm_oracle_rw;
GRANT SELECT ON groups_question TO learnlm_oracle_rw;
GRANT SELECT, INSERT, UPDATE ON groups_referencesolution TO learnlm_oracle_rw;
GRANT SELECT, INSERT ON groups_oracleexecution TO learnlm_oracle_rw;
GRANT SELECT (id) ON groups_user TO learnlm_oracle_rw;
GRANT SELECT, INSERT ON groups_qualityrun TO learnlm_oracle_rw;
GRANT SELECT ON groups_questionversion TO learnlm_oracle_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_oracle_rw;
GRANT SELECT ON groups_artifact TO learnlm_oracle_rw;
GRANT SELECT ON groups_runtimeidentity TO learnlm_oracle_rw;
GRANT SELECT ON groups_runtimeobservation TO learnlm_oracle_rw;
GRANT SELECT ON groups_languagecertification TO learnlm_oracle_rw;
GRANT SELECT ON groups_certificationevidence TO learnlm_oracle_rw;
GRANT SELECT ON groups_versionactivation TO learnlm_oracle_rw;
GRANT SELECT ON groups_judge0ledgerrun TO learnlm_oracle_rw;
GRANT SELECT ON groups_judge0ledgerevent TO learnlm_oracle_rw;
GRANT INSERT ON groups_judge0ledgerrun TO learnlm_oracle_rw;
GRANT INSERT ON groups_judge0ledgerevent TO learnlm_oracle_rw;
-- QP-G95 (GR-159): `production_role_grants('learnlm_oracle_rw')` also emits the
-- judge0_ledger command's column-level line below. It is redundant for this role
-- (the table-level SELECT above covers it) and harmless:
-- GRANT SELECT (id, run_id, kind, source_sha256, stdin_sha256, occurrence, attempt,
--   result_class, outcome, status_id, category, verdict, detail, polls,
--   recorded_by_id, created_at) ON groups_judge0ledgerevent TO learnlm_oracle_rw;

-- learnlm_approve_rw (technical review + approval)
GRANT CONNECT ON DATABASE neondb TO learnlm_approve_rw;
GRANT USAGE ON SCHEMA public TO learnlm_approve_rw;
GRANT SELECT ON groups_question TO learnlm_approve_rw;
GRANT SELECT ON groups_referencesolution TO learnlm_approve_rw;
GRANT SELECT ON groups_oracleexecution TO learnlm_approve_rw;
GRANT SELECT (id) ON groups_user TO learnlm_approve_rw;
GRANT SELECT, INSERT ON groups_questionapproval TO learnlm_approve_rw;
GRANT SELECT ON groups_qualityrun TO learnlm_approve_rw;
GRANT SELECT, INSERT ON groups_questionreview TO learnlm_approve_rw;
GRANT SELECT ON groups_questionversion TO learnlm_approve_rw;
GRANT SELECT ON groups_educationalreview TO learnlm_approve_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_approve_rw;
GRANT SELECT ON groups_artifact TO learnlm_approve_rw;
GRANT SELECT ON groups_runtimeidentity TO learnlm_approve_rw;
GRANT SELECT ON groups_runtimeobservation TO learnlm_approve_rw;
GRANT SELECT ON groups_languagecertification TO learnlm_approve_rw;
GRANT SELECT ON groups_certificationevidence TO learnlm_approve_rw;
GRANT SELECT ON groups_versionactivation TO learnlm_approve_rw;

-- learnlm_educate_rw
GRANT CONNECT ON DATABASE neondb TO learnlm_educate_rw;
GRANT USAGE ON SCHEMA public TO learnlm_educate_rw;
GRANT SELECT ON groups_question TO learnlm_educate_rw;          -- QP-G95: REVISE/REJECT report
GRANT SELECT ON groups_questionversion TO learnlm_educate_rw;
GRANT SELECT ON groups_questionreview TO learnlm_educate_rw;
GRANT SELECT ON groups_questionapproval TO learnlm_educate_rw;
GRANT SELECT ON groups_educationalreview TO learnlm_educate_rw;
GRANT SELECT (id) ON groups_user TO learnlm_educate_rw;
GRANT INSERT ON groups_educationalreview TO learnlm_educate_rw;

-- learnlm_activate_rw (no UPDATE on groups_question: §5)
GRANT CONNECT ON DATABASE neondb TO learnlm_activate_rw;
GRANT USAGE ON SCHEMA public TO learnlm_activate_rw;
GRANT SELECT ON groups_question TO learnlm_activate_rw;
GRANT SELECT ON groups_questionversion TO learnlm_activate_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_activate_rw;
GRANT SELECT ON groups_artifact TO learnlm_activate_rw;
GRANT SELECT ON groups_versionactivation TO learnlm_activate_rw;
GRANT SELECT (id) ON groups_user TO learnlm_activate_rw;
GRANT INSERT ON groups_versionactivation TO learnlm_activate_rw;
GRANT EXECUTE ON FUNCTION groups_lock_question_for_activation(bigint) TO learnlm_activate_rw;

-- learnlm_promote_rw (promotion + demotion)
GRANT CONNECT ON DATABASE neondb TO learnlm_promote_rw;
GRANT USAGE ON SCHEMA public TO learnlm_promote_rw;
GRANT SELECT ON groups_question TO learnlm_promote_rw;
GRANT UPDATE (trust_state, verified_language) ON groups_question TO learnlm_promote_rw;
GRANT SELECT ON groups_referencesolution TO learnlm_promote_rw;
GRANT SELECT ON groups_oracleexecution TO learnlm_promote_rw;
GRANT SELECT ON groups_questionapproval TO learnlm_promote_rw;
GRANT UPDATE (promoted_at, promoted_by_id) ON groups_questionapproval TO learnlm_promote_rw;
GRANT SELECT ON groups_qualityrun TO learnlm_promote_rw;
GRANT SELECT ON groups_questionreview TO learnlm_promote_rw;
GRANT SELECT ON groups_questionversion TO learnlm_promote_rw;
GRANT SELECT ON groups_educationalreview TO learnlm_promote_rw;
GRANT SELECT ON groups_remediationbatch TO learnlm_promote_rw;
GRANT SELECT ON groups_questionpreimage TO learnlm_promote_rw;
GRANT SELECT ON groups_remediationaction TO learnlm_promote_rw;
GRANT INSERT ON groups_remediationaction TO learnlm_promote_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_promote_rw;
GRANT SELECT ON groups_artifact TO learnlm_promote_rw;
GRANT SELECT ON groups_runtimeidentity TO learnlm_promote_rw;
GRANT SELECT ON groups_runtimeobservation TO learnlm_promote_rw;
GRANT SELECT ON groups_languagecertification TO learnlm_promote_rw;
GRANT SELECT ON groups_certificationevidence TO learnlm_promote_rw;
GRANT SELECT ON groups_versionactivation TO learnlm_promote_rw;

-- learnlm_status_rw (publication)
GRANT CONNECT ON DATABASE neondb TO learnlm_status_rw;
GRANT USAGE ON SCHEMA public TO learnlm_status_rw;
GRANT SELECT ON groups_question TO learnlm_status_rw;
GRANT UPDATE (status) ON groups_question TO learnlm_status_rw;
GRANT SELECT ON groups_questionpreimage TO learnlm_status_rw;
GRANT SELECT ON groups_remediationbatch TO learnlm_status_rw;
GRANT SELECT, INSERT ON groups_remediationaction TO learnlm_status_rw;
GRANT SELECT ON groups_questionapproval TO learnlm_status_rw;
GRANT SELECT ON groups_referencesolution TO learnlm_status_rw;
GRANT SELECT ON groups_oracleexecution TO learnlm_status_rw;
GRANT SELECT ON groups_qualityrun TO learnlm_status_rw;
GRANT SELECT ON groups_questionreview TO learnlm_status_rw;
GRANT SELECT ON groups_questionversion TO learnlm_status_rw;
GRANT SELECT ON groups_educationalreview TO learnlm_status_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_status_rw;
GRANT SELECT ON groups_artifact TO learnlm_status_rw;
GRANT SELECT ON groups_runtimeidentity TO learnlm_status_rw;
GRANT SELECT ON groups_runtimeobservation TO learnlm_status_rw;
GRANT SELECT ON groups_languagecertification TO learnlm_status_rw;
GRANT SELECT ON groups_certificationevidence TO learnlm_status_rw;
GRANT SELECT ON groups_versionactivation TO learnlm_status_rw;

-- learnlm_census_ro (read-only; add to its existing census grants)
GRANT SELECT ON groups_questionversion, groups_questionversionartifact, groups_artifact,
  groups_referencesolution, groups_runtimeidentity, groups_runtimeobservation,
  groups_languagecertification, groups_certificationevidence, groups_versionactivation,
  groups_oracleexecution, groups_qualityrun, groups_questionreview,
  groups_educationalreview, groups_questionapproval, groups_question TO learnlm_census_ro;

-- QP-G95 (GR-159): run right AFTER migration 0068 is applied. Default privileges
-- gave the census role SELECT on the ledger, token included (§3.1).
REVOKE ALL ON groups_judge0ledgerrun FROM learnlm_census_ro;
REVOKE ALL ON groups_judge0ledgerevent FROM learnlm_census_ro;
```

**Ledger access check (QP-G95; run with the §6 checks).** Expect exactly `learnlm_certify_rw` and `learnlm_oracle_rw` (plus the owner) as the roles that can read the token. No other `learnlm_*` role may hold any privilege on either ledger table:

```sql
SELECT r.rolname,
       has_column_privilege(r.oid, 'groups_judge0ledgerevent', 'token', 'SELECT') AS token,
       has_any_column_privilege(r.oid, 'groups_judge0ledgerevent', 'SELECT') AS events,
       has_table_privilege(r.oid, 'groups_judge0ledgerrun', 'SELECT') AS runs
FROM pg_roles r WHERE r.rolname LIKE 'learnlm\_%' ORDER BY 1;
```

Not granted to any role, on purpose: any privilege on `groups_operatoridentity` or `groups_operatoridentitypolicy`; DELETE, TRUNCATE or TRIGGER anywhere; table-level UPDATE on any evidence table; sequence grants (all these primary keys are `GENERATED BY DEFAULT AS IDENTITY`, which needs none); ownership; `WITH GRANT OPTION`.

[ASSUMPTION] The oracle role's legacy reference lines (`SELECT, INSERT, UPDATE ON groups_referencesolution`) are the documented P2.7 grant (`docs/P2_7_ORACLE_WRITE_PATH.md`), proved by the reference-lifecycle tests of that phase, not re-proved here. The canonical branch needs only SELECT on that table.

## 5. Row locks (decision, GR-144)

PostgreSQL allows **any** row lock (FOR UPDATE, FOR NO KEY UPDATE, FOR SHARE, FOR KEY SHARE) only to a role holding UPDATE on at least one column of the table. One column grant enables every lock mode, and also that column's write. This was proved on PG 15 and 17.11 by `groups/test_qpg94_grants_locking.py`. Django's foreign keys are `DEFERRABLE INITIALLY DEFERRED`, so an INSERT referencing the question locks nothing until COMMIT. Even then, its KEY SHARE does not block a plain UPDATE. The foreign key therefore does not serialise activation.

**Decision:** `learnlm_activate_rw` holds **no** UPDATE on `groups_question`. Activation takes the question-row `FOR UPDATE` lock, the same lock and order as `question_promote`, through `groups_lock_question_for_activation(bigint)` (migration 0067). This is an owner-defined `SECURITY DEFINER` function with a pinned `search_path` and PUBLIC revoked. EXECUTE is granted to the activation role only. The role can lock a question row until its own transaction ends, and can write nothing on it.

Promotion and publication keep their column-scoped UPDATE grants. They need those grants for their writes, and the grants also cover their locks.

## 6. Post-grant validation (run on the branch, then production)

**6.1 Exact write privileges** (owner or census role). The output must equal the "Writes" column of §3, row for row. Any other row is an over-grant.

```sql
-- table-level writes
SELECT r.rolname, c.relname, p.priv
FROM pg_roles r
CROSS JOIN pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
CROSS JOIN unnest(ARRAY['INSERT','UPDATE','DELETE','TRUNCATE','TRIGGER','REFERENCES']) AS p(priv)
WHERE r.rolname LIKE 'learnlm\_%' AND n.nspname = 'public'
  AND c.relkind IN ('r', 'p') AND NOT c.relispartition
  AND has_table_privilege(r.oid, c.oid, p.priv)
ORDER BY 1, 2, 3;

-- column-level writes not covered by a table-level grant
SELECT r.rolname, c.relname, a.attname, p.priv
FROM pg_roles r
CROSS JOIN pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
CROSS JOIN unnest(ARRAY['INSERT','UPDATE']) AS p(priv)
WHERE r.rolname LIKE 'learnlm\_%' AND n.nspname = 'public'
  AND c.relkind IN ('r', 'p') AND NOT c.relispartition
  AND has_column_privilege(r.oid, c.oid, a.attnum, p.priv)
  AND NOT has_table_privilege(r.oid, c.oid, p.priv)
ORDER BY 1, 2, 3, 4;
```

**6.2 Identity tables untouched.** Expect zero rows:

```sql
SELECT r.rolname, t.tbl, p.priv
FROM pg_roles r
CROSS JOIN unnest(ARRAY['groups_operatoridentity','groups_operatoridentitypolicy']) AS t(tbl)
CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE']) AS p(priv)
WHERE (r.rolname LIKE 'learnlm\_%' OR r.rolname LIKE 'op\_%')
  AND has_table_privilege(r.oid, t.tbl, p.priv);
```

**6.3 The lock function.** Expect exactly `learnlm_activate_rw` (plus the owner) with EXECUTE, and PUBLIC without it:

```sql
SELECT r.rolname FROM pg_roles r
WHERE has_function_privilege(r.oid, 'groups_lock_question_for_activation(bigint)', 'EXECUTE')
ORDER BY 1;
```

**6.4 No owner, no superuser.** `SELECT rolname, rolsuper, rolinherit, rolcanlogin FROM pg_roles WHERE rolname LIKE 'learnlm\_%';` must show `rolsuper = f` for all. No `learnlm_*` role may own a `groups_*` table: `SELECT relname, pg_get_userbyid(relowner) FROM pg_class WHERE relname LIKE 'groups\_%' AND relkind IN ('r','p') AND pg_get_userbyid(relowner) LIKE 'learnlm\_%';` must return zero rows.

**6.5 Gates, without writing.** Through each operator alias (as a person login, see OPERATOR_IDENTITY.md §4.5), run each command **without** its write flag (dry run / preview). Then run a single scripted gate check per role, in a Django shell on an operator machine (no write):
`from groups.management.commands import _preimage_ops as ops; ops.gate_write_privilege('<alias>', required=ops.CANONICAL_COMMAND_PROBES['<command>'], forbidden=ops.<COMMAND>_FORBIDDEN)` must return `True` for every command of that role.

[TEST] The queries in 6.1 and 6.2 are executed, as written here, by `groups/test_qpg94_grants_validation.py` against a role built from each production list. Their output must equal the exhaustive per-table check.

## 7.1 QP-G95 update (2026-12-18): P3 / GR-155 done, GR-159 done [CODE][TEST]

- **P3 / GR-155 applied.** `version_record_canonical --apply`, `question_versions --apply`, `certify_language --runner judge0 --record|--resume` and `educational_review_record` no longer refuse production outright. Each one calls `ops.gate_canonical_writer(alias, '<command>', allowed=ops.ALLOWED_<X>_ROLES, forbidden=ops.<X>_FORBIDDEN)` before anything is read, written or sent:
  - **production:** the allow-listed role, **every** table grant of `CANONICAL_COMMAND_PROBES['<command>']` (reads included), and none of the deny-list;
  - **elsewhere:** the complete probe.
- **Certification.** `certify_language` runs this one complete check (`gate_canonical_probe`, which now includes the role and deny checks) before the provider metadata is read and before the first POST. `--plan-only` and the dry run stay request-free and write-free. `--runner local` is refused on production outright (D3).
- **`question_versions --apply`** has its own proved list (`CANONICAL_COMMAND_GRANTS['question_versions']`, the same lines as `version_record_canonical`). It requires `--operator` with `--apply` on every database (QP-G96, GR-199; QP-G95 required it on production only); the versions are attributed (`created_by_id`).
- **Unchanged:** the three-person rule, append-only evidence, and the identity-table and ledger deny-lists. Version writing through a non-default alias is proved (P1 holds).
- **List correction.** `learnlm_educate_rw` lacked `SELECT ON groups_question`. A REVISE/REJECT failed with "permission denied" **after** its review row had committed, at the step that reports what is already in force. Added; the gate now checks it first.
- **Gate hole closed (new finding).** `has_table_privilege` is false for a role that holds INSERT or UPDATE on only some columns. Every deny-list entry `(table, None, 'INSERT'|'UPDATE')` therefore missed column grants: for example, `GRANT UPDATE (status) ON groups_question` passed `VERSION_RECORD_FORBIDDEN`. `gate_write_privilege` now also checks `has_any_column_privilege` for those entries, and refuses. No production list holds such a grant, so every production role still passes all of its gates.
- **P4 / GR-156** (operator aliases) is Agent B's (QP-G95).

## 7. QP-G94 code changes (history; all applied, P3 done in QP-G95)

**Lead status (QP-G94, local):**
- **P1 / D-F1: applied.** `created_by_id` at both sites.
- **P2 / D-F2: applied.** `certify_language`, `oracle_execute` and `quality_gate` gate on `CANONICAL_COMMAND_PROBES[...]` before any provider call. The three XFAILs are gone.
- **D-F4: fixed (GR-157).** A ledger refusal is reported as "the execution ledger refused the campaign", and the test's `MISLABELLED` allowance was removed.
- **P5: applied.**
- **P3 and P4 remain open.** They are register GR-155 and GR-156.

| Id | What | Why |
|---|---|---|
| P1 / D-F1 | `groups/question_versions.py` lines ~256 and ~386: `created_by=created_by` → `created_by_id=getattr(created_by, "pk", None)` | The operator is resolved on `default`. Assigning that object to a row written through another alias raises Django's router error, so **no version can be recorded through the `version` alias at all.** Proved by `test_each_canonical_command_succeeds_with_exactly_its_grants[version_record_canonical]` (XFAIL naming D-F1). With P1 emulated, the list is proved (`test_version_list_with_patch_p1_emulated`). |
| P2 / D-F2 | In the canonical branches of `certify_language`, `oracle_execute` and `quality_gate`: gate with `required=ops.CANONICAL_COMMAND_PROBES['<command>']` **before** the first provider call | Today a missing SELECT is found only after Judge0 submissions are billed. The durable ledger then correctly keeps them, and the operator must abandon the run. The test records each such drop as `refused-after-billing`. `test_a_billed_command_refuses_a_missing_grant_before_any_provider_call` XFAILs until this is wired. |
| P3 | `version_record_canonical`, `question_versions --apply`, `certify_language` and `educational_review_record` still **refuse production outright**. Replace the blanket refusal with `ops.gate_writing_role(alias, allowed=ops.ALLOWED_<X>_ROLES)` + `ops.gate_write_privilege(alias, required=ops.CANONICAL_COMMAND_PROBES[...], forbidden=ops.<X>_FORBIDDEN)` (X = VERSION / VERSION_RECORD, CERTIFY, EDUCATIONAL / EDUCATIONAL_REVIEW) | Without it, the GR-130 cutover cannot start on production. The test proves each list in non-production mode, and asserts that the blanket refusal is still in place, so each writer is always either refused or gated. |
| D-F4 | `quality_gate` reports a server refusal of the Judge0 ledger event INSERT as "the provider failed during the campaign" (0 submissions; nothing recorded). The refusal is correct; the stated cause is wrong. Report the ledger write failure as such. | Agent B's code |
| P5 | `groups/test_question_demote.py::test_the_action_trail_stays_append_only`: after the `OPERATOR_IDENTITY_FORBIDDEN` skip, add `if entry in ops.CANONICAL_EVIDENCE_DENY: continue  # QP-G94: every writing role` | The lead asked for `CANONICAL_EVIDENCE_DENY` on `ACTION_RECORDING_FORBIDDEN`. That test asserts the list names only `groups_remediationaction`, so it fails until patched. |
| P4 | `settings.py`: aliases `version`, `certify`, `educate`, `activate`; every operator alias takes `<ALIAS>_ROLE` → `OPTIONS={'options': '-c role=…'}` and a direct-endpoint host | OPERATOR_IDENTITY.md §4.5. |

## 8. Results (QP-G94, local only)

| Server | Files | Result |
|---|---|---|
| PG 15 (:5432) | grants_canonical, grants_locking, grants_cutover, grants_validation, identity_production | **70 passed, 4 xfailed** |
| PG **17.11** exact (:5434) | grants_canonical, grants_locking, grants_cutover, identity_production; grants_validation | **61 passed, 4 xfailed**; **9 passed** |
| PG 17.12 (:5433) | grants_canonical; validation, locking, cutover, identity | **50 passed, 4 xfailed**; **20 passed** |

The 4 XFAILs are the open findings, by name: D-F1 (version writer, patch P1) and D-F2 for `certify_language`, `oracle_execute` and `quality_gate` (patch P2). Each turns into a pass once its patch is applied. None of them passes silently in the meantime.

Single-grant drops proved per command, identical on PG 15 and 17.11. Each drop refused, and every table was byte-identical afterwards (Judge0 ledger rows excepted under D-F2):

| Command | Drops | Refused by the production gate | Refused by the server / wrapped |
|---|---|---|---|
| version_record_canonical (P1 emulated) | 7 | 0 (no gate yet, P3) | 7 |
| certify_language | 17 | 0 (no gate yet, P3) | 17 (9 of them after billing, D-F2) |
| oracle_execute | 17 | 1 | 16 (2 after billing, D-F2) |
| quality_gate | 16 | 1 | 15 (2 after billing, D-F2; 1 mislabelled, D-F4) |
| question_review | 14 | 0 (read-only) | 14 |
| question_review_record | 16 | 1 | 15 |
| educational_review_record | 6 | 0 (no gate yet, P3) | 6 |
| question_approve | 16 | 1 | 15 |
| activate_version | 8 (incl. the lock EXECUTE) | 1 | 7 |
| question_promote | 17 | 2 | 15 |
| question_status | 20 | 1 | 19 |
| question_trust_report | 15 | 0 (read-only) | 15 |

Once P2/P3 wire `CANONICAL_COMMAND_PROBES` into each gate, every table-grant drop becomes a gate refusal before any read. `test_the_derived_probe_refuses_every_missing_grant_at_the_gate` already proves this for the probes themselves.

## 8.1 Results (QP-G95, 2026-12-18, local only)

New proofs: `groups/test_qpg95_writer_gates.py` (29 tests) and `groups/test_qpg95_ledger_access.py` (20 tests). The QP-G94 grant suite was updated: every canonical command now runs in production mode, and `test_no_writer_refuses_production_outright` replaces the blanket-refusal test.

| Server | Files | Result |
|---|---|---|
| PG 15 (:5432) | grants_canonical, grants_locking, grants_cutover, grants_validation, identity_production, review_fixes, judge0_ledger, qpg91_judge0_certify, question_versions, qpg95_writer_gates, qpg95_ledger_access | **240 passed** (before D-01); D-01 tests 5/5 |
| PG **17.11** exact (:5434) | the same files, D-01 included | **243 passed**, 0 xfailed |

The four QP-G94 XFAILs are gone (§7 history). Per writer, each single table-grant drop is now refused **by the production gate** (`GateFailure`, "cannot"), and every table is byte-identical afterwards. For certification, the refusal comes before any provider request (POST or metadata GET). The local tests use a fake provider, never Judge0.

Full `groups` suite, PG 15, on the integrated QP-G95 working tree with the other agents' in-progress changes: **7055 passed, 6 skipped, 4 xfailed, 0 failed**. None of the xfails is in the grant files.
