-- QP-G96 Agent C - identity_00_inspect_readonly.sql
-- READ-ONLY inventory before any operator-identity change.
-- Status: NOT RUN on Neon or production. OWNER APPROVAL REQUIRED.
-- Run as: the database owner (neondb_owner) on the Neon BRANCH first, then
--         production, through the DIRECT endpoint (host without -pooler):
--   psql "host=<direct endpoint> dbname=neondb user=neondb_owner sslmode=require" \
--        -v ON_ERROR_STOP=1 -v staff="'<username1>','<username2>'" \
--        -f identity_00_inspect_readonly.sql
-- (-v staff: the staff usernames proposed for the operator chain; quoted
--  list. If omitted, the staff query lists every active staff account.)
-- Writes nothing: everything below is SELECT inside a READ ONLY transaction.

\set ON_ERROR_STOP on
BEGIN READ ONLY;

\echo '== server'
SELECT current_setting('server_version') AS server_version,
       current_database() AS database, session_user, current_user;

\echo '== 1. service roles (expect NOLOGIN for all four new ones; the nine legacy ones may still be LOGIN)'
SELECT r.rolname, r.rolcanlogin, r.rolinherit, r.rolsuper, r.rolcreaterole,
       r.rolbypassrls,
       pg_has_role(current_user, r.oid, 'MEMBER WITH ADMIN OPTION') AS owner_has_admin
FROM pg_roles r
WHERE r.rolname IN ('learnlm_remediate_rw', 'learnlm_preimage_rw',
                    'learnlm_hidden_test_rw', 'learnlm_contract_rw',
                    'learnlm_boilerplate_rw', 'learnlm_oracle_rw',
                    'learnlm_approve_rw', 'learnlm_promote_rw',
                    'learnlm_status_rw', 'learnlm_version_rw',
                    'learnlm_certify_rw', 'learnlm_educate_rw',
                    'learnlm_activate_rw', 'learnlm_census_ro')
ORDER BY 1;
-- owner_has_admin = false on a service role means neondb_owner cannot
-- `GRANT <service role> TO <person>` on PostgreSQL 16+ (plan §4.5, risk N-3).

\echo '== 2. every login role (who can connect at all)'
SELECT rolname, rolinherit, rolsuper, rolcreaterole, rolcreatedb,
       rolreplication, rolbypassrls, rolvaliduntil
FROM pg_roles WHERE rolcanlogin ORDER BY 1;

\echo '== 3. existing personal logins and their memberships (op_*)'
SELECT p.rolname AS login, r.rolname AS member_of, m.inherit_option,
       m.set_option, m.admin_option
FROM pg_roles p
LEFT JOIN pg_auth_members m ON m.member = p.oid
LEFT JOIN pg_roles r ON r.oid = m.roleid
WHERE p.rolname LIKE 'op\_%'
ORDER BY 1, 2;
-- (pg_auth_members.inherit_option / set_option exist on PostgreSQL 16+;
--  production is 17.11.)

\echo '== 4. identity mechanism present (migration 0062)'
SELECT to_regclass('public.groups_operatoridentity') IS NOT NULL AS mapping_table,
       to_regclass('public.groups_operatoridentitypolicy') IS NOT NULL AS policy_table,
       to_regprocedure('groups_operator_identity_enforced()') IS NOT NULL AS enforced_fn,
       to_regprocedure('groups_operator_identity_session_user_id()') IS NOT NULL AS lookup_fn;

\echo '== 5. policy row (absent = not enforced)'
SELECT id, enforced, changed_at, note FROM groups_operatoridentitypolicy;

\echo '== 6. mapping rows'
SELECT i.id, i.db_role, i.user_id, u.username, u.is_staff, u.is_active,
       i.created_at, i.revoked_at, i.note,
       EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = i.db_role) AS role_exists
FROM groups_operatoridentity i JOIN groups_user u ON u.id = i.user_id
ORDER BY i.db_role;

\echo '== 7. staff accounts (the user ids the mapping rows will name)'
\if :{?staff}
SELECT id, username, is_staff, is_active, is_superuser
FROM groups_user WHERE username IN (:staff) ORDER BY username;
\else
SELECT id, username, is_staff, is_active, is_superuser
FROM groups_user WHERE is_staff AND is_active ORDER BY username;
\endif

\echo '== 8. nobody but the owner may touch the identity tables (expect zero rows)'
SELECT r.rolname, t.tbl, p.priv
FROM pg_roles r
CROSS JOIN unnest(ARRAY['groups_operatoridentity','groups_operatoridentitypolicy']) AS t(tbl)
CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE']) AS p(priv)
WHERE (r.rolname LIKE 'learnlm\_%' OR r.rolname LIKE 'op\_%')
  AND has_table_privilege(r.oid, t.tbl, p.priv);

\echo '== 8b. migration 0069 (several logins per account; mapping append-only): expect t, f'
SELECT EXISTS (SELECT 1 FROM pg_trigger
               WHERE tgname = 'groups_operatoridentity_append_only_trg') AS append_only_trigger,
       EXISTS (SELECT 1 FROM pg_indexes
               WHERE indexname = 'operator_identity_one_active_login_per_user') AS old_one_login_constraint;

\echo '== 9. guarded actor triggers present (expect 16 = 12 from 0062 + 2 from 0065 + 2 from 0068; local 17.11 count)'
SELECT count(*) AS identity_triggers
FROM pg_trigger WHERE tgname LIKE '%\_identity\_trg' AND NOT tgisinternal;

ROLLBACK;
