-- QP-G96 Agent C - identity_05_verify_owner_side.sql
-- READ-ONLY owner-side verification of every personal login and mapping.
-- Status: NOT RUN on Neon or production. OWNER APPROVAL REQUIRED.
-- Run as: neondb_owner (the only role that can read the mapping table),
-- DIRECT endpoint, after identity_01..04 and before identity_06:
--   psql "<direct endpoint dsn>" -v ON_ERROR_STOP=1 -f identity_05_verify_owner_side.sql
-- Each section states what it must return. Every "expect zero rows"
-- section that returns a row is a STOP (do not run identity_06).
-- The person-side check is scripts/qpg96_identity_check.py (plan §5).

\set ON_ERROR_STOP on
BEGIN READ ONLY;

\echo '== 1. personal logins with a wrong attribute (expect zero rows)'
SELECT rolname, rolcanlogin, rolinherit, rolsuper, rolcreaterole,
       rolcreatedb, rolreplication, rolbypassrls
FROM pg_roles
WHERE rolname LIKE 'op\_%'
  AND (NOT rolcanlogin OR rolinherit OR rolsuper OR rolcreaterole
       OR rolcreatedb OR rolreplication OR rolbypassrls)
  AND rolname NOT IN (SELECT db_role FROM groups_operatoridentity
                      WHERE revoked_at IS NOT NULL);   -- revoked = NOLOGIN

\echo '== 2. personal logins not member of exactly one learnlm_*_rw role with INHERIT FALSE, SET TRUE, no ADMIN (expect zero rows)'
SELECT p.rolname,
       count(m.roleid) AS memberships,
       string_agg(r.rolname || ' inherit=' || m.inherit_option || ' set='
                  || m.set_option || ' admin=' || m.admin_option, '; ') AS detail
FROM pg_roles p
LEFT JOIN pg_auth_members m ON m.member = p.oid
LEFT JOIN pg_roles r ON r.oid = m.roleid
WHERE p.rolname LIKE 'op\_%' AND p.rolcanlogin
GROUP BY p.rolname
HAVING count(m.roleid) <> 1
    OR bool_or(r.rolname NOT LIKE 'learnlm\_%\_rw')
    OR bool_or(m.inherit_option) OR NOT bool_and(m.set_option)
    OR bool_or(m.admin_option);

\echo '== 3. login name does not match its service role (expect zero rows)'
SELECT p.rolname, r.rolname AS member_of
FROM pg_roles p
JOIN pg_auth_members m ON m.member = p.oid
JOIN pg_roles r ON r.oid = m.roleid
WHERE p.rolname LIKE 'op\_%'
  AND r.rolname <> CASE substring(p.rolname from '_([a-z]+)$')
                       WHEN 'hiddentest' THEN 'learnlm_hidden_test_rw'
                       ELSE 'learnlm_' || substring(p.rolname from '_([a-z]+)$') || '_rw'
                   END;

\echo '== 4. a personal login holding any table privilege BY ITSELF (expect zero rows)'
SELECT p.rolname, c.relname, x.priv
FROM pg_roles p
CROSS JOIN pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE',
                        'REFERENCES','TRIGGER']) AS x(priv)
WHERE p.rolname LIKE 'op\_%' AND n.nspname = 'public'
  AND c.relkind IN ('r', 'p', 'v', 'm')
  AND has_table_privilege(p.oid, c.oid, x.priv);

\echo '== 5. mapping rows: active logins, their staff accounts (expect each person''s accounts as planned)'
SELECT i.db_role, u.id AS user_id, u.username, u.is_staff, u.is_active,
       u.is_superuser, i.revoked_at,
       EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = i.db_role
               AND r.rolcanlogin) AS can_login
FROM groups_operatoridentity i JOIN groups_user u ON u.id = i.user_id
ORDER BY u.username, i.db_role;

\echo '== 6. active mapping problems (expect zero rows)'
SELECT i.db_role,
       CASE WHEN r.oid IS NULL THEN 'login role does not exist'
            WHEN NOT r.rolcanlogin THEN 'active mapping on a NOLOGIN role'
            WHEN NOT u.is_staff OR NOT u.is_active THEN 'staff account not active staff'
            WHEN u.is_superuser THEN 'staff account is a superuser'
            WHEN i.db_role LIKE 'learnlm\_%' OR i.db_role IN
                 ('postgres', 'neondb_owner', 'cloud_admin') THEN 'shared role mapped'
       END AS problem
FROM groups_operatoridentity i
JOIN groups_user u ON u.id = i.user_id
LEFT JOIN pg_roles r ON r.rolname = i.db_role
WHERE i.revoked_at IS NULL
  AND (r.oid IS NULL OR NOT r.rolcanlogin OR NOT u.is_staff OR NOT u.is_active
       OR u.is_superuser OR i.db_role LIKE 'learnlm\_%'
       OR i.db_role IN ('postgres', 'neondb_owner', 'cloud_admin'));

\echo '== 7. personal logins WITHOUT an active mapping (each would be REFUSED once enforced)'
SELECT p.rolname FROM pg_roles p
WHERE p.rolname LIKE 'op\_%' AND p.rolcanlogin
  AND NOT EXISTS (SELECT 1 FROM groups_operatoridentity i
                  WHERE i.db_role = p.rolname AND i.revoked_at IS NULL)
ORDER BY 1;

\echo '== 8. the three-person chain: technical reviewer, educational reviewer and approver logins map to THREE different staff accounts'
\echo '      (since 0069 one account may hold several logins: the rule compares ACCOUNTS; fill in the planned logins; expect distinct_accounts = 3)'
-- SELECT count(DISTINCT user_id) AS distinct_accounts FROM groups_operatoridentity
--  WHERE revoked_at IS NULL
--    AND db_role IN ('op_<techreviewer>_approve', 'op_<educator>_educate',
--                    'op_<approver>_approve');

\echo '== 9. identity tables untouched by any operator role (expect zero rows)'
SELECT r.rolname, t.tbl, x.priv
FROM pg_roles r
CROSS JOIN unnest(ARRAY['groups_operatoridentity','groups_operatoridentitypolicy']) AS t(tbl)
CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE']) AS x(priv)
WHERE (r.rolname LIKE 'learnlm\_%' OR r.rolname LIKE 'op\_%')
  AND has_table_privilege(r.oid, t.tbl, x.priv);

\echo '== 9b. logins per staff account (several = one person, several functions; check against the roster)'
SELECT u.username, count(*) AS active_logins,
       string_agg(i.db_role, ', ' ORDER BY i.db_role) AS logins
FROM groups_operatoridentity i JOIN groups_user u ON u.id = i.user_id
WHERE i.revoked_at IS NULL GROUP BY u.username ORDER BY u.username;

\echo '== 10. policy'
SELECT id, enforced, changed_at, note FROM groups_operatoridentitypolicy;

ROLLBACK;
