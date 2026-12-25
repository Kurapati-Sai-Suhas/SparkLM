-- QP-G96 Agent C - identity_90_rollback.sql
-- Rollback of the operator-identity activation, in four independent
-- levels. Run ONE level per invocation by passing -v level=R1|R2|R3|R4.
-- Status: NOT RUN on Neon or production. OWNER APPROVAL REQUIRED.
-- Run as: neondb_owner, DIRECT endpoint:
--   psql "<direct endpoint dsn, neondb_owner>" -v ON_ERROR_STOP=1 \
--        -v level=R1 -v note='rollback: <reason>' -f identity_90_rollback.sql
--
-- Never: DELETE a mapping row, re-point a mapping row, migrate 0062 or
-- 0069 backwards, or disable a trigger. (Since 0069 the database itself
-- refuses DELETE, re-pointing and re-activation of a mapping row.) Evidence recorded while enforced stays
-- valid; nothing is rewritten.
--
--   R1  enforcement OFF (one statement; effective at the next command).
--       -v level=R1 -v note=...
--   R2  revoke ONE person-login: mapping revoked_at = now(), login NOLOGIN,
--       membership REVOKEd. The name is never reused.
--       -v level=R2 -v login=op_<person>_<alias> -v note=...
--   R3  remove a login that was NEVER mapped (e.g. created by mistake):
--       DROP ROLE, refused if any mapping row (active or revoked) names it.
--       -v level=R3 -v login=op_<person>_<alias>
--   R4  restore ONE legacy shared login (only while enforcement is OFF;
--       a shared login is always refused while enforced). The stored
--       password is reused; the operator machine returns to legacy mode
--       (<ALIAS>_ROLE unset). Not available for version/certify/educate/
--       activate (personal mode only).
--       -v level=R4 -v service=learnlm_<x>_rw

\set ON_ERROR_STOP on
\if :{?level}
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_90: pass -v level=R1|R2|R3|R4'; END$$;
\endif

SELECT :'level' = 'R1' AS r1, :'level' = 'R2' AS r2,
       :'level' = 'R3' AS r3, :'level' = 'R4' AS r4 \gset

BEGIN;

\if :r1
  \if :{?note}
  \else
    DO $$BEGIN RAISE EXCEPTION 'identity_90 R1: pass -v note=...'; END$$;
  \endif
  UPDATE groups_operatoridentitypolicy
     SET enforced = false, changed_at = now(), note = :'note'
   WHERE id = 1;
  SELECT id, enforced, changed_at, note,
         groups_operator_identity_enforced() AS function_says
  FROM groups_operatoridentitypolicy;

\elif :r2
  \if :{?login}
  \else
    DO $$BEGIN RAISE EXCEPTION 'identity_90 R2: pass -v login=...'; END$$;
  \endif
  \if :{?note}
  \else
    DO $$BEGIN RAISE EXCEPTION 'identity_90 R2: pass -v note=...'; END$$;
  \endif
  UPDATE groups_operatoridentity
     SET revoked_at = now(),
         note = note || CASE WHEN note = '' THEN '' ELSE ' | ' END || :'note'
   WHERE db_role = :'login' AND revoked_at IS NULL;
  SELECT format('ALTER ROLE %I NOLOGIN', :'login')
  WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'login') \gexec
  SELECT format('REVOKE %I FROM %I', r.rolname, p.rolname)
  FROM pg_auth_members m
  JOIN pg_roles p ON p.oid = m.member JOIN pg_roles r ON r.oid = m.roleid
  WHERE p.rolname = :'login' \gexec
  \echo '== sessions still open as this login (end them deliberately: SELECT pg_terminate_backend(pid))'
  SELECT pid, usename, backend_start FROM pg_stat_activity WHERE usename = :'login';
  SELECT db_role, user_id, revoked_at, note FROM groups_operatoridentity
   WHERE db_role = :'login';

\elif :r3
  \if :{?login}
  \else
    DO $$BEGIN RAISE EXCEPTION 'identity_90 R3: pass -v login=...'; END$$;
  \endif
  SELECT EXISTS (SELECT 1 FROM groups_operatoridentity WHERE db_role = :'login')
         AS ever_mapped,
         :'login' ~ '^op_[a-z0-9]{1,24}_[a-z]+$' AS personal \gset
  \if :ever_mapped
    DO $$BEGIN RAISE EXCEPTION 'identity_90 R3: login was mapped; use R2 (never drop an attributable login)'; END$$;
  \endif
  \if :personal
  \else
    DO $$BEGIN RAISE EXCEPTION 'identity_90 R3: only op_* personal logins are dropped here'; END$$;
  \endif
  SELECT format('REVOKE %I FROM %I', r.rolname, p.rolname)
  FROM pg_auth_members m
  JOIN pg_roles p ON p.oid = m.member JOIN pg_roles r ON r.oid = m.roleid
  WHERE p.rolname = :'login' \gexec
  SELECT format('REVOKE CONNECT ON DATABASE %I FROM %I', current_database(), :'login')
  WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'login') \gexec
  SELECT format('DROP ROLE %I', :'login')
  WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'login') \gexec

\elif :r4
  \if :{?service}
  \else
    DO $$BEGIN RAISE EXCEPTION 'identity_90 R4: pass -v service=learnlm_<x>_rw'; END$$;
  \endif
  SELECT COALESCE((SELECT enforced FROM groups_operatoridentitypolicy WHERE id = 1), false)
         AS enforced_now,
         :'service' IN ('learnlm_oracle_rw', 'learnlm_approve_rw',
                        'learnlm_promote_rw', 'learnlm_status_rw',
                        'learnlm_preimage_rw', 'learnlm_remediate_rw',
                        'learnlm_hidden_test_rw', 'learnlm_contract_rw',
                        'learnlm_boilerplate_rw') AS legacy \gset
  \if :enforced_now
    DO $$BEGIN RAISE EXCEPTION 'identity_90 R4: enforcement is ON; run R1 first'; END$$;
  \endif
  \if :legacy
  \else
    DO $$BEGIN RAISE EXCEPTION 'identity_90 R4: not a legacy shared role'; END$$;
  \endif
  SELECT format('ALTER ROLE %I LOGIN', :'service') \gexec
  SELECT rolname, rolcanlogin FROM pg_roles WHERE rolname = :'service';

\else
  DO $$BEGIN RAISE EXCEPTION 'identity_90: level must be R1, R2, R3 or R4'; END$$;
\endif

COMMIT;
