-- QP-G96 Agent C - identity_01_service_roles.sql
-- Create the operator SERVICE roles that do not exist yet, as NOLOGIN.
-- Status: NOT RUN on Neon or production. OWNER APPROVAL REQUIRED.
-- Run as: neondb_owner, Neon BRANCH first, DIRECT endpoint:
--   psql "<direct endpoint dsn, neondb_owner>" -v ON_ERROR_STOP=1 -f identity_01_service_roles.sql
--
-- Idempotent: a role that already exists is left exactly as it is (its
-- LOGIN attribute and password are NOT changed here; the nine legacy roles
-- keep their shared login until identity_07, an owner decision).
--
-- This file creates roles only. Their GRANTS are the proved lists of
-- docs/PRODUCTION_ROLES_AND_GRANTS.md §4 (generated from
-- groups/management/commands/_preimage_ops.py; QP-G96 grant SQL is Agent B's
-- docs/release/qpg96_sql/ rehearsal/grant files). Run the grants after this
-- file and before identity_02.
--
-- Rehearsed locally (PG 17.11, inside a rolled-back transaction, as a
-- non-superuser CREATEROLE role standing in for neondb_owner): see plan §8.

\set ON_ERROR_STOP on
BEGIN;

SELECT format('CREATE ROLE %I NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE '
              'NOREPLICATION NOBYPASSRLS', r.rolname)
FROM unnest(ARRAY[
        -- QP-G95 aliases: personal mode only, never a shared login.
        'learnlm_version_rw', 'learnlm_certify_rw',
        'learnlm_educate_rw', 'learnlm_activate_rw',
        -- legacy aliases: created only if absent (normally they exist).
        'learnlm_oracle_rw', 'learnlm_approve_rw', 'learnlm_promote_rw',
        'learnlm_status_rw', 'learnlm_preimage_rw', 'learnlm_remediate_rw',
        'learnlm_hidden_test_rw', 'learnlm_contract_rw',
        'learnlm_boilerplate_rw']) AS r(rolname)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles p WHERE p.rolname = r.rolname)
\gexec

-- The four new roles must be NOLOGIN even if someone created them earlier
-- through a console (which may default to LOGIN): enforce it.
SELECT format('ALTER ROLE %I NOLOGIN', rolname)
FROM pg_roles
WHERE rolname IN ('learnlm_version_rw', 'learnlm_certify_rw',
                  'learnlm_educate_rw', 'learnlm_activate_rw')
  AND rolcanlogin
\gexec

\echo '== result (expect: the four new roles NOLOGIN; owner_has_admin true for every role a person will join)'
SELECT r.rolname, r.rolcanlogin, r.rolsuper,
       pg_has_role(current_user, r.oid, 'MEMBER WITH ADMIN OPTION') AS owner_has_admin
FROM pg_roles r WHERE r.rolname LIKE 'learnlm\_%\_rw' ORDER BY 1;

COMMIT;
