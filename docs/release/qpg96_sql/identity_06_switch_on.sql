-- QP-G96 Agent C - identity_06_switch_on.sql
-- SWITCH ON operator-identity enforcement (the owner's policy row).
-- Status: NOT RUN on Neon or production. OWNER APPROVAL REQUIRED - a
-- separate, explicit owner decision AFTER the branch rehearsal (plan §6,
-- steps 13-14). Not part of any first-certification step by itself.
-- Run as: neondb_owner, DIRECT endpoint:
--   psql "<direct endpoint dsn, neondb_owner>" -v ON_ERROR_STOP=1 \
--        -v note='QP-G96 switch-on <ticket/date>' \
--        -v expected_logins=<number of personal logins that must be mapped> \
--        -f identity_06_switch_on.sql
--
-- Effect: from the next statement, every operator command is refused
-- unless it connects as a mapped personal login whose staff account is the
-- --operator (groups/operator_identity.py), and the 0062/0065/0068 triggers
-- refuse any guarded actor that is not the login's staff account. The
-- legacy shared logins stop working for every guarded write.
-- The web application (`default`) should be unaffected: the trigger
-- passes a row whose actor is NULL, and no view or admin class writes a
-- guarded table with a non-NULL actor. [CODE, QP-G96 grep only: guarded
-- models are written by management commands and their modules; admin.py
-- registers none of them. Re-check on the branch (plan §6 step 15).]
--
-- Preconditions checked here (refuses otherwise, nothing changed):
--   * migration 0069 is applied (several logins per account possible,
--     mapping append-only in the database);
--   * every personal login (op_*, LOGIN) has an ACTIVE mapping;
--   * the number of active mappings equals -v expected_logins;
--   * no active mapping names a NOLOGIN role, a shared role, or a
--     non-staff / inactive / superuser account.

\set ON_ERROR_STOP on
\if :{?note}
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_06: pass -v note=...'; END$$;
\endif
\if :{?expected_logins}
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_06: pass -v expected_logins=N'; END$$;
\endif

BEGIN;
-- Serialise with any concurrent owner change to the mapping or policy.
LOCK TABLE groups_operatoridentity, groups_operatoridentitypolicy
  IN SHARE ROW EXCLUSIVE MODE;

SELECT
  to_regprocedure('groups_operatoridentity_guard()') IS NOT NULL
    AS multi_login_schema,
  (SELECT count(*) FROM pg_roles p WHERE p.rolname LIKE 'op\_%' AND p.rolcanlogin
     AND NOT EXISTS (SELECT 1 FROM groups_operatoridentity i
                     WHERE i.db_role = p.rolname AND i.revoked_at IS NULL)) = 0
    AS every_login_mapped,
  (SELECT count(*) FROM groups_operatoridentity WHERE revoked_at IS NULL)
    = :expected_logins AS count_ok,
  (SELECT count(*) FROM groups_operatoridentity i
     JOIN groups_user u ON u.id = i.user_id
     LEFT JOIN pg_roles r ON r.rolname = i.db_role
    WHERE i.revoked_at IS NULL
      AND (r.oid IS NULL OR NOT r.rolcanlogin OR r.rolinherit OR r.rolsuper
           OR NOT u.is_staff OR NOT u.is_active OR u.is_superuser
           OR i.db_role LIKE 'learnlm\_%'
           OR i.db_role IN ('postgres', 'neondb_owner', 'cloud_admin'))) = 0
    AS mappings_clean
\gset

\if :multi_login_schema
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_06: migration 0069 is not applied'; END$$;
\endif
\if :every_login_mapped
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_06: a personal login has no active mapping (identity_05 section 7)'; END$$;
\endif
\if :count_ok
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_06: active mapping count differs from expected_logins'; END$$;
\endif
\if :mappings_clean
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_06: an active mapping is unsafe (identity_05 section 6)'; END$$;
\endif

INSERT INTO groups_operatoridentitypolicy (id, enforced, changed_at, note)
VALUES (1, true, now(), :'note')
ON CONFLICT (id) DO UPDATE
  SET enforced = true, changed_at = now(), note = EXCLUDED.note;

SELECT id, enforced, changed_at, note,
       groups_operator_identity_enforced() AS function_says
FROM groups_operatoridentitypolicy;
COMMIT;
