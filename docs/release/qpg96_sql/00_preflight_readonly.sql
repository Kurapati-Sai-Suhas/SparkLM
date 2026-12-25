-- QP-G96 00_preflight_readonly.sql — PREPARED, NOT RUN on Neon or production.
-- NEON BRANCH = NOT RUN. PRODUCTION = NOT RUN.
--
-- READ-ONLY. Run on the Neon BRANCH (and, later and separately authorised, on
-- production) BEFORE migrating. Every statement is a catalog/table read; the
-- session is put in read-only mode first, so a pasted write would fail.
-- Prints no secret: no password, no connection string.
-- Works in psql and in the Neon SQL editor (no psql meta-commands).
-- Expected values are from the QP-G96 Agent B LOCAL rehearsal (TESTED LOCALLY)
-- or from the repository (DOCUMENTED ONLY); production values are UNKNOWN.

SET default_transaction_read_only = on;
-- One read-only transaction: a pasted write fails; nothing is ever committed.
BEGIN TRANSACTION READ ONLY;
SET statement_timeout = '60s';

-- P1. Where am I. EXPECT: server 17.x; the database the plan names
-- (neondb on the branch); current_user = the migrating owner (neondb_owner).
SELECT current_database() AS db, current_user, session_user,
       current_setting('server_version') AS server_version,
       current_setting('transaction_read_only') AS read_only;

-- P2. Applied groups migrations. EXPECT (assumption, DOCUMENTED ONLY): last =
-- 0054_contract_migration_action_class, and ZERO rows in P3.
SELECT count(*) AS groups_applied,
       max(name) FILTER (WHERE name < '0055') AS last_below_0055
  FROM django_migrations WHERE app = 'groups';

-- P3. Anything at or beyond 0055 already applied? EXPECT 0 rows. If rows
-- appear, STOP: the plan's sequence assumes a 0054 starting point.
SELECT name, applied FROM django_migrations
 WHERE app = 'groups' AND name >= '0055' ORDER BY name;

-- P4. Other apps' last migration (must equal main b90f005's leaves).
SELECT app, max(name) AS last FROM django_migrations GROUP BY app ORDER BY app;

-- P5. Name collisions with what 0055..0068 create. EXPECT every column NULL.
SELECT to_regclass('public.groups_executionfailure')          AS t1,
       to_regclass('public.groups_submissionidempotencykey')  AS t2,
       to_regclass('public.groups_qualityrun')                AS t3,
       to_regclass('public.groups_questionreview')            AS t4,
       to_regclass('public.groups_runtimeidentity')           AS t5,
       to_regclass('public.groups_runtimeobservation')        AS t6,
       to_regclass('public.groups_artifact')                  AS t7,
       to_regclass('public.groups_questionversion')           AS t8,
       to_regclass('public.groups_questionversionartifact')   AS t9,
       to_regclass('public.groups_certificationevidence')     AS t10,
       to_regclass('public.groups_adequacyreport')            AS t11,
       to_regclass('public.groups_educationalreview')         AS t12,
       to_regclass('public.groups_operatoridentity')          AS t13,
       to_regclass('public.groups_operatoridentitypolicy')    AS t14,
       to_regclass('public.groups_languagecertification')     AS t15,
       to_regclass('public.groups_versionactivation')         AS t16,
       to_regclass('public.groups_judge0ledgerrun')           AS t17,
       to_regclass('public.groups_judge0ledgerevent')         AS t18;

-- P6. Ownership. EXPECT exactly one owner for every groups_* table/partition
-- and it equals P1.current_user (the role that will run migrate). Any other
-- owner => CREATE TRIGGER / ALTER TABLE in 0055..0068 will fail: STOP.
SELECT pg_get_userbyid(c.relowner) AS owner, c.relkind, count(*)
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'public' AND c.relname LIKE 'groups\_%'
   AND c.relkind IN ('r', 'p')
 GROUP BY 1, 2 ORDER BY 1, 2;

-- P7. Default privileges (the census hazard, GR-159 / B-1). EXPECT on
-- production (DOCUMENTED ONLY): neondb_owner, objtype r, acl containing
-- learnlm_census_ro=r. Record every row; an objtype f (functions) row would
-- add EXECUTE on the 0062/0067 SECURITY DEFINER functions — see 30 §6.3.
SELECT pg_get_userbyid(d.defaclrole) AS for_role,
       CASE WHEN d.defaclnamespace = 0 THEN '(all schemas)'
            ELSE d.defaclnamespace::regnamespace::text END AS in_schema,
       d.defaclobjtype AS objtype, d.defaclacl::text AS acl
  FROM pg_default_acl d ORDER BY 1, 2, 3;

-- P8. Application roles, attributes and memberships. EXPECT: no learnlm_* role
-- is superuser; learnlm_pilot_rw member of learnlm_census_ro (documented).
SELECT r.rolname, r.rolsuper, r.rolinherit, r.rolcanlogin, r.rolcreaterole,
       r.rolbypassrls,
       ARRAY(SELECT g.rolname FROM pg_auth_members m
               JOIN pg_roles g ON g.oid = m.roleid
              WHERE m.member = r.oid ORDER BY 1) AS member_of
  FROM pg_roles r
 WHERE r.rolname LIKE 'learnlm\_%' OR r.rolname LIKE 'op\_%'
    OR r.rolname = current_user
 ORDER BY 1;

-- P9. Partitioned submissions: partitions, rows, size. 0056 and 0057 take
-- ACCESS EXCLUSIVE on the parent AND every partition (TESTED LOCALLY: 24
-- partitions, 1.5M rows, 0.90 s / 0.91 s). Size the window from this.
SELECT count(*) AS partitions,
       sum(c.reltuples)::bigint AS est_rows,
       pg_size_pretty(sum(pg_total_relation_size(c.oid))) AS total_size
  FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
 WHERE i.inhparent = 'public.groups_codesubmission'::regclass;

-- P10. Row counts of the tables whose CHECKs/constraints 0055..0068 validate.
-- EXPECT approvals_schema2 = 0 (0066 CHECK approval_canonical_schema_binds_
-- version would reject them: question_version does not exist yet).
SELECT (SELECT count(*) FROM groups_questionapproval) AS approvals,
       (SELECT count(*) FROM groups_questionapproval
         WHERE artifact_schema_version = 2) AS approvals_schema2,
       (SELECT count(*) FROM groups_question) AS questions,
       (SELECT count(*) FROM groups_question
         WHERE trust_state = 'ORACLE_VERIFIED') AS trusted,
       (SELECT count(*) FROM groups_oracleexecution) AS oracle_rows,
       (SELECT count(*) FROM groups_referencesolution) AS references;

-- P11. Existing groups triggers and functions (baseline for 40_*). EXPECT at
-- main's leaf (TESTED LOCALLY): triggers groups_oracleexecution_append_only_trg
-- and groups_oracleexecution_ownership_trg only.
SELECT c.relname, t.tgname
  FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE NOT t.tgisinternal AND t.tgparentid = 0 AND n.nspname = 'public'
 ORDER BY 1, 2;
SELECT p.proname, pg_get_userbyid(p.proowner) AS owner, p.prosecdef
  FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
 WHERE n.nspname = 'public' AND p.proname LIKE 'groups\_%' ORDER BY 1;

-- P12. Extensions (pgvector present since 0028; 0055..0068 add none).
SELECT extname, extversion FROM pg_extension ORDER BY 1;

-- P13. Who is using the submissions table right now (pick a quiet window;
-- 0056/0057 wait at most lock_timeout = 5 s, then roll back whole).
SELECT a.pid, a.usename, a.application_name, a.state,
       now() - a.xact_start AS xact_age, l.mode
  FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid
 WHERE l.relation = 'public.groups_codesubmission'::regclass
   AND a.pid <> pg_backend_pid();

ROLLBACK;
