-- QP-G96 30_post_grant_validation.sql — PREPARED, NOT RUN on Neon or production.
-- NEON BRANCH = NOT RUN. PRODUCTION = NOT RUN.
--
-- READ-ONLY. Run after 10_roles_and_grants.sql and 20_census_revokes.sql, as
-- the owner or the census role. Queries V1..V5 are docs/PRODUCTION_ROLES_AND_
-- GRANTS.md §6.1–§6.4 and the §3.1 ledger check VERBATIM; V6..V9 are the
-- QP-G96 additions. EXPECTED results are the QP-G96 Agent B LOCAL rehearsal
-- (TESTED LOCALLY, PG 17.11, Neon default privileges emulated, roles from
-- _preimage_ops.production_role_grants). On Neon, pre-existing roles not
-- covered by the rehearsal (learnlm_remediate_rw, _preimage_rw,
-- _hidden_test_rw, _contract_rw, _boilerplate_rw, _pilot_rw) also appear in
-- V1/V8 with their EXISTING legacy grants — compare those to their own
-- legacy documents, not to the counts below.
-- scripts/qpg96_neon_verify.py runs the same checks and compares them with
-- the module automatically.

SET default_transaction_read_only = on;
-- One read-only transaction: a pasted write fails; nothing is ever committed.
BEGIN TRANSACTION READ ONLY;
SET statement_timeout = '120s';

-- V1 (§6.1a) table-level writes. EXPECT exactly the "Writes" column of §3:
--   activate  INSERT groups_versionactivation
--   approve   INSERT groups_questionapproval, groups_questionreview
--   certify   INSERT groups_certificationevidence, groups_judge0ledgerevent,
--             groups_judge0ledgerrun, groups_languagecertification,
--             groups_runtimeidentity, groups_runtimeobservation
--   educate   INSERT groups_educationalreview
--   oracle    INSERT groups_judge0ledgerevent, groups_judge0ledgerrun,
--             groups_oracleexecution, groups_qualityrun,
--             groups_referencesolution; UPDATE groups_referencesolution
--   promote   INSERT groups_remediationaction
--   status    INSERT groups_remediationaction
--   version   INSERT groups_artifact, groups_questionversion,
--             groups_questionversionartifact
--   census    (none)
-- TESTED LOCALLY: exactly these 21 rows.
SELECT r.rolname, c.relname, p.priv
FROM pg_roles r
CROSS JOIN pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
CROSS JOIN unnest(ARRAY['INSERT','UPDATE','DELETE','TRUNCATE','TRIGGER','REFERENCES']) AS p(priv)
WHERE r.rolname LIKE 'learnlm\_%' AND n.nspname = 'public'
  AND c.relkind IN ('r', 'p') AND NOT c.relispartition
  AND has_table_privilege(r.oid, c.oid, p.priv)
ORDER BY 1, 2, 3;

-- V2 (§6.1b) column-level writes not covered by a table-level grant. EXPECT:
--   promote UPDATE groups_question.trust_state, .verified_language,
--           groups_questionapproval.promoted_at, .promoted_by_id
--   status  UPDATE groups_question.status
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

-- V3 (§6.2) identity tables untouched. EXPECT zero rows (needs 20 part B).
SELECT r.rolname, t.tbl, p.priv
FROM pg_roles r
CROSS JOIN unnest(ARRAY['groups_operatoridentity','groups_operatoridentitypolicy']) AS t(tbl)
CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE']) AS p(priv)
WHERE (r.rolname LIKE 'learnlm\_%' OR r.rolname LIKE 'op\_%')
  AND has_table_privilege(r.oid, t.tbl, p.priv);

-- V4 (§6.3) the lock function. EXPECT learnlm_activate_rw + the owner (and
-- superusers, which always pass); PUBLIC must NOT hold EXECUTE (V9).
SELECT r.rolname FROM pg_roles r
WHERE has_function_privilege(r.oid, 'groups_lock_question_for_activation(bigint)', 'EXECUTE')
ORDER BY 1;

-- V5 (§6.4) no superuser, no learnlm_* owner. EXPECT rolsuper = f for all, and
-- zero rows from the second query.
SELECT rolname, rolsuper, rolinherit, rolcanlogin FROM pg_roles WHERE rolname LIKE 'learnlm\_%' ORDER BY 1;
SELECT relname, pg_get_userbyid(relowner) FROM pg_class WHERE relname LIKE 'groups\_%' AND relkind IN ('r','p') AND pg_get_userbyid(relowner) LIKE 'learnlm\_%';

-- V6 (§3.1) ledger access. EXPECT token = t ONLY for learnlm_certify_rw and
-- learnlm_oracle_rw; events/runs = f for every other learnlm_* role
-- (learnlm_census_ro and learnlm_pilot_rw included).
SELECT r.rolname,
       has_column_privilege(r.oid, 'groups_judge0ledgerevent', 'token', 'SELECT') AS token,
       has_any_column_privilege(r.oid, 'groups_judge0ledgerevent', 'SELECT') AS events,
       has_table_privilege(r.oid, 'groups_judge0ledgerrun', 'SELECT') AS runs
FROM pg_roles r WHERE r.rolname LIKE 'learnlm\_%' ORDER BY 1;

-- V7 (QP-G96) SELECT matrix of every learnlm_* role on every groups_* table
-- created or changed by 0055..0068 (t = can read). Compare with §3/§4.
SELECT r.rolname,
       string_agg(c.relname, ' ' ORDER BY c.relname)
         FILTER (WHERE has_table_privilege(r.oid, c.oid, 'SELECT')) AS can_select
FROM pg_roles r
CROSS JOIN pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE r.rolname LIKE 'learnlm\_%' AND n.nspname = 'public'
  AND c.relkind IN ('r', 'p') AND NOT c.relispartition
  AND c.relname IN ('groups_executionfailure', 'groups_submissionidempotencykey',
       'groups_qualityrun', 'groups_questionreview', 'groups_runtimeidentity',
       'groups_runtimeobservation', 'groups_artifact', 'groups_questionversion',
       'groups_questionversionartifact', 'groups_certificationevidence',
       'groups_adequacyreport', 'groups_educationalreview',
       'groups_operatoridentity', 'groups_operatoridentitypolicy',
       'groups_languagecertification', 'groups_versionactivation',
       'groups_judge0ledgerrun', 'groups_judge0ledgerevent')
GROUP BY r.rolname ORDER BY 1;

-- V8 (QP-G96) CONNECT on this database and USAGE on public, per role.
-- EXPECT t/t for all nine §3 roles. NOTE: PUBLIC holds CONNECT on a new
-- database and USAGE on schema public by default, so t/t is necessary, not
-- sufficient; on Neon also record whether PUBLIC CONNECT was revoked.
SELECT r.rolname,
       has_database_privilege(r.oid, current_database(), 'CONNECT') AS connect,
       has_schema_privilege(r.oid, 'public', 'USAGE') AS usage
FROM pg_roles r WHERE r.rolname LIKE 'learnlm\_%' ORDER BY 1;

-- V9 (QP-G96) the SECURITY DEFINER functions: owner, pinned search_path,
-- ACL. EXPECT owner = the table owner (neondb_owner); 0067 function proacl
-- WITHOUT a PUBLIC entry ("=X/…") and with learnlm_activate_rw=X; the three
-- 0062 functions have proacl NULL (default PUBLIC EXECUTE, by design).
SELECT p.proname, pg_get_userbyid(p.proowner) AS owner, p.prosecdef,
       p.proconfig, p.proacl::text
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public' AND p.prosecdef AND p.proname LIKE 'groups\_%'
ORDER BY 1;

ROLLBACK;
