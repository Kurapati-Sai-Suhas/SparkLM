-- QP-G96 review F-16 (READ ONLY): census role memberships, before any authorised census.
-- The hardened census (D96-03 / F-03) refuses a census role, or a personal census login,
-- that is a member of ANY role other than the personal login -> learnlm_census_ro grant
-- (a role reachable with SET ROLE is a write path). A membership added by the Neon console
-- or the platform (for example pg_read_all_data, pg_monitor, neon_superuser) would make the
-- authorised census refuse. Run on the Neon branch first, then production, as neondb_owner.
-- Works on PostgreSQL 15 and 17 (no PG16-only columns).
BEGIN READ ONLY;

-- M1. Role attributes. Expected: rolsuper, rolcreaterole, rolcreatedb all false;
--     learnlm_census_ro rolcanlogin false (NOLOGIN service role).
SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolcanlogin, rolinherit
  FROM pg_roles
 WHERE rolname = 'learnlm_census_ro' OR rolname LIKE 'op\_%\_census'
 ORDER BY rolname;

-- M2. Memberships. Expected: NO row whose member is learnlm_census_ro;
--     for each op_<person>_census exactly ONE row, member_of = learnlm_census_ro.
SELECT r.rolname AS member, g.rolname AS member_of, m.admin_option
  FROM pg_auth_members m
  JOIN pg_roles r ON r.oid = m.member
  JOIN pg_roles g ON g.oid = m.roleid
 WHERE r.rolname = 'learnlm_census_ro' OR r.rolname LIKE 'op\_%\_census'
 ORDER BY 1, 2;

-- M3. Login defaults. Expected for each op_<person>_census:
--     default_transaction_read_only=on (identity_02 sets it).
SELECT r.rolname, s.setconfig
  FROM pg_db_role_setting s
  JOIN pg_roles r ON r.oid = s.setrole
 WHERE r.rolname = 'learnlm_census_ro' OR r.rolname LIKE 'op\_%\_census'
 ORDER BY 1;

ROLLBACK;
