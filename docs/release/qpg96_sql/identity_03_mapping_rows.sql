-- QP-G96 Agent C - identity_03_mapping_rows.sql
-- OWNER-WRITTEN mapping: one personal login -> one staff account.
-- Status: NOT RUN on Neon or production. OWNER APPROVAL REQUIRED.
-- Run as: neondb_owner (the table owner; no operator role holds any
-- privilege on this table), Neon BRANCH first, DIRECT endpoint:
--   psql "<direct endpoint dsn, neondb_owner>" -v ON_ERROR_STOP=1 \
--        -v login=op_<person>_<alias> -v username=<staff username> \
--        -v note='QP-G96 <ticket/date>' -f identity_03_mapping_rows.sql
--
-- The staff user id is LOOKED UP here from groups_user by username, and
-- only an ACTIVE STAFF, NON-SUPERUSER account is accepted
-- (`resolve_operator` requires is_staff AND is_active; a superuser account
-- is refused here so that no operator act is attributed to it).
--
-- Idempotent: re-running with the same (login, username) changes nothing.
-- A login already mapped to a DIFFERENT account is refused (a mapping is
-- never re-pointed; revoke it and create a new login, identity_90 R2).
--
-- Several logins per staff account (finding C-01, option A, lead decision
-- QP-G96): migration 0069 drops 0062's one-active-login-per-account
-- constraint, so op_alice_approve, op_alice_activate, op_alice_promote and
-- op_alice_status may all map to alice. REQUIRES 0069 APPLIED (checked
-- below); on a database still at 0068 the second mapping of one account is
-- refused by `operator_identity_one_active_login_per_user`. Since 0069 the
-- table is append-only in the database (never re-pointed, renamed or
-- deleted; only revocation and extending the note).
--
-- Mapping rows are inert while enforcement is OFF (groups.operator_identity
-- .verify returns None and the 0062 trigger lets every row through); they
-- matter only from identity_06 on.

\set ON_ERROR_STOP on
\if :{?login}
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_03: pass -v login=...'; END$$;
\endif
\if :{?username}
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_03: pass -v username=...'; END$$;
\endif
\if :{?note}
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_03: pass -v note=...'; END$$;
\endif

BEGIN;

SELECT to_regprocedure('groups_operatoridentity_guard()') IS NOT NULL
       AS multi_login_schema
\gset
\if :multi_login_schema
\else
  \echo 'NOTE: migration 0069 is not applied: at most ONE active login per staff account (the second is refused)'
\endif

SELECT
  EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'login'
          AND rolname ~ '^op_[a-z0-9]{1,24}_[a-z]+$' AND rolcanlogin
          AND NOT rolinherit AND NOT rolsuper AND NOT rolcreaterole
          AND NOT rolbypassrls AND NOT rolreplication) AS login_ok,
  (SELECT count(*) FROM groups_user WHERE username = :'username'
          AND is_staff AND is_active AND NOT is_superuser) = 1 AS staff_ok,
  (SELECT i.user_id FROM groups_operatoridentity i
    WHERE i.db_role = :'login') AS existing_user_id,
  (SELECT id FROM groups_user WHERE username = :'username') AS staff_id
\gset

\if :login_ok
\else
  \echo 'REFUSED:' :login 'is not an existing personal LOGIN NOINHERIT role (run identity_02)'
  DO $$BEGIN RAISE EXCEPTION 'identity_03: login not ready'; END$$;
\endif
\if :staff_ok
\else
  \echo 'REFUSED: no single active, staff, non-superuser account named' :username
  DO $$BEGIN RAISE EXCEPTION 'identity_03: staff account not eligible'; END$$;
\endif

INSERT INTO groups_operatoridentity (db_role, user_id, created_at, revoked_at, note)
SELECT :'login', u.id, now(), NULL, :'note'
FROM groups_user u
WHERE u.username = :'username' AND u.is_staff AND u.is_active
  AND NOT u.is_superuser
ON CONFLICT (db_role) DO NOTHING;

-- Never re-pointed: the row for this login must name exactly this account
-- and be active.
SELECT (SELECT count(*) FROM groups_operatoridentity i
         WHERE i.db_role = :'login' AND i.user_id = :staff_id
           AND i.revoked_at IS NULL) = 1 AS mapped_ok
\gset
\if :mapped_ok
\else
  \echo 'REFUSED:' :login 'is mapped to another staff account or revoked; nothing changed'
  DO $$BEGIN RAISE EXCEPTION 'identity_03: existing mapping differs'; END$$;
\endif

\echo '== mapping rows of this staff account (expect one ACTIVE row per login of this account, each for one function)'
SELECT i.id, i.db_role, i.user_id, u.username, i.created_at, i.revoked_at, i.note
FROM groups_operatoridentity i JOIN groups_user u ON u.id = i.user_id
WHERE i.user_id = :staff_id ORDER BY i.id;

COMMIT;
