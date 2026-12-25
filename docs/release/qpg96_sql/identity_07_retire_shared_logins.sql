-- QP-G96 Agent C - identity_07_retire_shared_logins.sql
-- Make the nine LEGACY service roles NOLOGIN, so nobody can connect as a
-- shared role any more (OPERATOR_IDENTITY.md §4.6 step 8).
-- Status: NOT RUN on Neon or production. OWNER APPROVAL REQUIRED - a
-- separate owner decision, taken only after enforcement has run cleanly
-- (plan §6 step 16). Run as: neondb_owner, DIRECT endpoint:
--   psql "<direct endpoint dsn, neondb_owner>" -v ON_ERROR_STOP=1 \
--        -f identity_07_retire_shared_logins.sql
--
-- Consequence: the LEGACY-mode alias settings (<ALIAS>_USER = the service
-- role, no <ALIAS>_ROLE) stop connecting; that was the rollback path of
-- identity_90 R4. The password stays stored, so R4 can restore LOGIN.
-- learnlm_census_ro is NOT touched: it is the read-only `default` login of
-- operator machines (operator lookup reads groups_user through it).
-- Idempotent: only roles that exist and can log in are altered.

\set ON_ERROR_STOP on
BEGIN;
SELECT format('ALTER ROLE %I NOLOGIN', rolname)
FROM pg_roles
WHERE rolcanlogin AND rolname IN (
    'learnlm_oracle_rw', 'learnlm_approve_rw', 'learnlm_promote_rw',
    'learnlm_status_rw', 'learnlm_preimage_rw', 'learnlm_remediate_rw',
    'learnlm_hidden_test_rw', 'learnlm_contract_rw', 'learnlm_boilerplate_rw',
    'learnlm_version_rw', 'learnlm_certify_rw', 'learnlm_educate_rw',
    'learnlm_activate_rw')
\gexec

\echo '== expect rolcanlogin = f for every learnlm_*_rw role'
SELECT rolname, rolcanlogin FROM pg_roles
WHERE rolname LIKE 'learnlm\_%\_rw' ORDER BY 1;

\echo '== sessions still open as a shared role (end them deliberately; this file does not)'
SELECT pid, usename, backend_start FROM pg_stat_activity
WHERE usename LIKE 'learnlm\_%\_rw';
COMMIT;
