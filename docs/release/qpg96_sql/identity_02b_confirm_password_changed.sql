-- QP-G96 Agent C - identity_02b_confirm_password_changed.sql
-- After the PERSON has replaced the one-time password with their own
-- (`\password op_<person>_<alias>`, connected WITHOUT any role option),
-- the owner removes the 24-hour expiry.
-- Status: NOT RUN on Neon or production. OWNER APPROVAL REQUIRED.
-- Run as: neondb_owner, DIRECT endpoint:
--   psql "<direct endpoint dsn, neondb_owner>" -v ON_ERROR_STOP=1 \
--        -v login=op_<person>_<alias> -f identity_02b_confirm_password_changed.sql
-- The owner cannot see whether the password changed (that is the point);
-- this rests on the person's confirmation. If the person never confirms,
-- do nothing: the one-time password expires by itself.

\set ON_ERROR_STOP on
\if :{?login}
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_02b: pass -v login=op_<person>_<alias>'; END$$;
\endif

SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'login'
               AND rolname LIKE 'op\_%' AND rolcanlogin AND NOT rolinherit
               AND NOT rolsuper) AS ok
\gset
\if :ok
  SELECT format('ALTER ROLE %I VALID UNTIL %L', :'login', 'infinity') \gexec
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_02b: not a personal NOINHERIT login'; END$$;
\endif
SELECT rolname, rolvaliduntil FROM pg_roles WHERE rolname = :'login';
