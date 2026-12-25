-- QP-G96 Agent C - identity_02_person_logins.sql
-- ONE personal login for ONE person and ONE function (operator alias).
-- Status: NOT RUN on Neon or production. OWNER APPROVAL REQUIRED.
-- Run as: neondb_owner, Neon BRANCH first, DIRECT endpoint, once per login:
--   psql "<direct endpoint dsn, neondb_owner>" -v ON_ERROR_STOP=1 \
--        -v login=op_<person>_<alias> -f identity_02_person_logins.sql
--
--   <person>: short lowercase letters/digits, NO underscore (e.g. alice).
--   <alias>:  exactly one of remediate preimage hiddentest contract
--             boilerplate oracle approve promote status version certify
--             educate activate census. The SERVICE ROLE is derived from it
--             here (hiddentest -> learnlm_hidden_test_rw, census ->
--             learnlm_census_ro, else learnlm_<alias>_rw), so a login can
--             never be joined to the wrong role by a typo.
--   census (QP-G96 Agent D, F-07): the personal READ-ONLY census login for
--             `historical_content_census --alias census`. This file also
--             sets its session default `default_transaction_read_only = on`
--             (the census refuses a production login without it).
--
-- NO PASSWORD IS SET OR WRITTEN HERE. After this file, the owner runs, in
-- the same psql session, `\password op_<person>_<alias>` and types a
-- one-time password (psql sends only a SCRAM verifier, never the text).
-- The login is created VALID UNTIL now()+24h; the person connects once
-- WITHOUT any role option and runs `\password op_<person>_<alias>` to set
-- their own password; the owner then runs identity_02b (VALID UNTIL
-- 'infinity'). Plan §6 steps 3-5. [ASSUMPTION, check on the branch: Neon accepts a
-- pre-hashed SCRAM verifier from \password for an SQL-created role.]
--
-- Idempotent: an existing login with exactly the required attributes
-- (LOGIN NOINHERIT, no superuser/createrole/createdb/replication/bypassrls)
-- is kept; one with any other attribute is REFUSED. The membership is
-- (re)granted with INHERIT FALSE, SET TRUE (PG 16+ syntax; production is
-- 17.11). Refuses a login that is already a member of any OTHER role (one
-- login, one function) and a login whose mapping was revoked (names are
-- never reused).

\set ON_ERROR_STOP on

\if :{?login}
\else
  \echo 'REFUSED: pass -v login=op_<person>_<alias>'
  DO $$BEGIN RAISE EXCEPTION 'identity_02: login variable missing'; END$$;
\endif

SELECT (:'login' ~ '^op_[a-z0-9]{1,24}_(remediate|preimage|hiddentest|contract|boilerplate|oracle|approve|promote|status|version|certify|educate|activate|census)$')
       AS login_ok,
       CASE substring(:'login' from '_([a-z]+)$')
            WHEN 'hiddentest' THEN 'learnlm_hidden_test_rw'
            WHEN 'census' THEN 'learnlm_census_ro'
            ELSE 'learnlm_' || substring(:'login' from '_([a-z]+)$') || '_rw'
       END AS service,
       (substring(:'login' from '_([a-z]+)$') = 'census') AS is_census
\gset

\if :login_ok
\else
  \echo 'REFUSED: login must be op_<person>_<alias> (lowercase, person without underscore, alias one of the thirteen, or census)'
  DO $$BEGIN RAISE EXCEPTION 'identity_02: invalid login name'; END$$;
\endif

\echo 'login:' :login ' service role:' :service

BEGIN;

-- The service role must already exist, be NOLOGIN for the four new
-- aliases, and be grantable by the owner (ADMIN OPTION on PG 16+).
SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'service') AS service_exists,
       COALESCE((SELECT pg_has_role(current_user, oid, 'MEMBER WITH ADMIN OPTION')
                 FROM pg_roles WHERE rolname = :'service'), false) AS owner_has_admin,
       EXISTS (SELECT 1 FROM pg_auth_members m
                 JOIN pg_roles p ON p.oid = m.member
                 JOIN pg_roles r ON r.oid = m.roleid
                WHERE p.rolname = :'login' AND r.rolname <> :'service') AS other_membership,
       EXISTS (SELECT 1 FROM groups_operatoridentity
                WHERE db_role = :'login' AND revoked_at IS NOT NULL) AS revoked
\gset
\if :revoked
  \echo 'REFUSED:' :login 'was revoked; a login name is never reused (create op_<person>2_<alias>)'
  DO $$BEGIN RAISE EXCEPTION 'identity_02: revoked login'; END$$;
\endif
\if :service_exists
\else
  \echo 'REFUSED: service role' :service 'does not exist; run identity_01 and the grants first'
  DO $$BEGIN RAISE EXCEPTION 'identity_02: service role missing'; END$$;
\endif
\if :owner_has_admin
\else
  \echo 'REFUSED: the connected owner has no ADMIN OPTION on' :service '(plan risk N-3)'
  DO $$BEGIN RAISE EXCEPTION 'identity_02: owner cannot grant the service role'; END$$;
\endif
\if :other_membership
  \echo 'REFUSED:' :login 'is already a member of another role; one login serves one function'
  DO $$BEGIN RAISE EXCEPTION 'identity_02: login has another membership'; END$$;
\endif

-- 1. The login (no password here).
SELECT format('CREATE ROLE %I LOGIN NOINHERIT NOSUPERUSER NOCREATEDB '
              'NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 5 '
              'VALID UNTIL %L', :'login', (now() + interval '24 hours')::text)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'login')
\gexec
-- An existing login with any other attribute is REFUSED, not altered (a
-- non-superuser owner may not even name SUPERUSER/REPLICATION/BYPASSRLS in
-- ALTER ROLE on PG 16+; and a wrong login is a finding, not a fix-up).
SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'login'
               AND (rolsuper OR rolinherit OR rolcreaterole OR rolcreatedb
                    OR rolreplication OR rolbypassrls OR NOT rolcanlogin))
       AS wrong_attributes
\gset
\if :wrong_attributes
  \echo 'REFUSED: existing role' :login 'is not a LOGIN NOINHERIT role without special attributes; investigate (plan §4.5 N-1)'
  DO $$BEGIN RAISE EXCEPTION 'identity_02: existing login has wrong attributes'; END$$;
\endif

-- 2. Connect right on this database (PUBLIC normally has it; explicit).
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), :'login')
\gexec

-- 3. Membership: may SET ROLE to the service role, never inherits it.
SELECT format('GRANT %I TO %I WITH INHERIT FALSE, SET TRUE', :'service', :'login')
\gexec

-- 3b. Census only (F-07): the login's every transaction defaults to READ
--     ONLY, and long statements are bounded (HISTORICAL_CENSUS_RUNBOOK §5).
\if :is_census
SELECT format('ALTER ROLE %I SET default_transaction_read_only = on', :'login')
\gexec
SELECT format('ALTER ROLE %I SET statement_timeout = %L', :'login', '120s')
\gexec
SELECT format('ALTER ROLE %I SET lock_timeout = %L', :'login', '5s')
\gexec
SELECT format('ALTER ROLE %I SET idle_in_transaction_session_timeout = %L',
              :'login', '60s')
\gexec
\endif

-- 4. OPTIONAL fallback F2 (plan §4.3), ONLY if the branch proves that
--    Neon's direct endpoint drops `-c role=`. Leave commented otherwise.
-- SELECT format('ALTER ROLE %I IN DATABASE %I SET role = %L',
--               :'login', current_database(), :'service') \gexec

\echo '== result (expect: rolcanlogin t, rolinherit f, everything else f; one membership, inherit f, set t, admin f)'
SELECT rolname, rolcanlogin, rolinherit, rolsuper, rolcreaterole, rolcreatedb,
       rolreplication, rolbypassrls, rolconnlimit, rolvaliduntil
FROM pg_roles WHERE rolname = :'login';
SELECT r.rolname AS member_of, m.inherit_option, m.set_option, m.admin_option
FROM pg_auth_members m
JOIN pg_roles p ON p.oid = m.member JOIN pg_roles r ON r.oid = m.roleid
WHERE p.rolname = :'login';

COMMIT;

\echo 'NEXT (owner, same session): \\password' :login '  -- one-time password, out of band to the person'
