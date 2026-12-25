-- QP-G96 10_roles_and_grants.sql — PREPARED, NOT RUN on Neon or production.
-- NEON BRANCH = NOT RUN. PRODUCTION = NOT RUN. OWNER APPROVAL REQUIRED.
--
-- GENERATED from backend/LearnLM/groups/management/commands/_preimage_ops.py
-- (production_role_grants(role) for every role of CANONICAL_COMMAND_GRANTS
-- and LEGACY_ROLE_GRANTS) at worktree commit 2189221 + working tree. If this
-- file and the module disagree, the module wins: regenerate, do not hand-edit.
--
-- Run as the DATABASE OWNER (neondb_owner on Neon), on the Neon BRANCH first,
-- AFTER `migrate` has reached groups.0068_qpg94_judge0_ledger, then
-- 20_census_revokes.sql, then 30_post_grant_validation.sql.
-- Idempotent: CREATE ROLE is guarded; GRANT of a held privilege is a no-op.
-- Creates NO login and sets NO password. Person logins are a separate owner
-- step (docs/OPERATOR_IDENTITY.md §4; Agent C identity_*.sql).
-- One transaction: any error (e.g. a missing table = migration not applied)
-- rolls back every line.

BEGIN;
SET LOCAL lock_timeout = '5s';

-- Preconditions: schema at 0068 and the pre-existing production roles exist.
DO $$
BEGIN
    IF to_regclass('public.groups_judge0ledgerevent') IS NULL
       OR to_regprocedure('public.groups_lock_question_for_activation(bigint)') IS NULL THEN
        RAISE EXCEPTION 'schema is not at groups.0068: apply the migrations first';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'learnlm_approve_rw') THEN
        RAISE EXCEPTION 'expected pre-existing role learnlm_approve_rw is missing';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'learnlm_census_ro') THEN
        RAISE EXCEPTION 'expected pre-existing role learnlm_census_ro is missing';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'learnlm_oracle_rw') THEN
        RAISE EXCEPTION 'expected pre-existing role learnlm_oracle_rw is missing';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'learnlm_promote_rw') THEN
        RAISE EXCEPTION 'expected pre-existing role learnlm_promote_rw is missing';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'learnlm_status_rw') THEN
        RAISE EXCEPTION 'expected pre-existing role learnlm_status_rw is missing';
    END IF;
END $$;

-- New service roles: NOLOGIN. People connect through their own NOINHERIT
-- logins (OPERATOR_IDENTITY.md §4); none is created here.
DO $$
DECLARE r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['learnlm_version_rw', 'learnlm_certify_rw', 'learnlm_educate_rw', 'learnlm_activate_rw'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN NOSUPERUSER NOCREATEDB '
                           'NOCREATEROLE NOREPLICATION NOBYPASSRLS', r);
        END IF;
    END LOOP;
END $$;
-- Existing roles become NOLOGIN only after person logins exist
-- (OPERATOR_IDENTITY.md §4.6 step 8) — NOT part of this file.

-- learnlm_activate_rw: 10 lines
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO learnlm_activate_rw', current_database()); END $$;
GRANT USAGE ON SCHEMA public TO learnlm_activate_rw;
GRANT SELECT ON groups_question TO learnlm_activate_rw;
GRANT SELECT ON groups_questionversion TO learnlm_activate_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_activate_rw;
GRANT SELECT ON groups_artifact TO learnlm_activate_rw;
GRANT SELECT ON groups_versionactivation TO learnlm_activate_rw;
GRANT SELECT (id) ON groups_user TO learnlm_activate_rw;
GRANT INSERT ON groups_versionactivation TO learnlm_activate_rw;
GRANT EXECUTE ON FUNCTION groups_lock_question_for_activation(bigint) TO learnlm_activate_rw;

-- learnlm_approve_rw: 22 lines
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO learnlm_approve_rw', current_database()); END $$;
GRANT USAGE ON SCHEMA public TO learnlm_approve_rw;
GRANT SELECT ON groups_question TO learnlm_approve_rw;
GRANT SELECT ON groups_referencesolution TO learnlm_approve_rw;
GRANT SELECT ON groups_oracleexecution TO learnlm_approve_rw;
GRANT SELECT (id) ON groups_user TO learnlm_approve_rw;
GRANT SELECT, INSERT ON groups_questionapproval TO learnlm_approve_rw;
GRANT SELECT ON groups_qualityrun TO learnlm_approve_rw;
GRANT SELECT ON groups_questionreview TO learnlm_approve_rw;
GRANT SELECT ON groups_questionversion TO learnlm_approve_rw;
GRANT SELECT ON groups_educationalreview TO learnlm_approve_rw;
GRANT SELECT, INSERT ON groups_questionreview TO learnlm_approve_rw;
GRANT SELECT ON groups_questionapproval TO learnlm_approve_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_approve_rw;
GRANT SELECT ON groups_artifact TO learnlm_approve_rw;
GRANT SELECT ON groups_runtimeidentity TO learnlm_approve_rw;
GRANT SELECT ON groups_runtimeobservation TO learnlm_approve_rw;
GRANT SELECT ON groups_languagecertification TO learnlm_approve_rw;
GRANT SELECT ON groups_certificationevidence TO learnlm_approve_rw;
GRANT SELECT ON groups_versionactivation TO learnlm_approve_rw;
GRANT INSERT ON groups_questionreview TO learnlm_approve_rw;
GRANT INSERT ON groups_questionapproval TO learnlm_approve_rw;

-- learnlm_census_ro: 17 lines
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO learnlm_census_ro', current_database()); END $$;
GRANT USAGE ON SCHEMA public TO learnlm_census_ro;
GRANT SELECT ON groups_question TO learnlm_census_ro;
GRANT SELECT ON groups_questionversion TO learnlm_census_ro;
GRANT SELECT ON groups_questionversionartifact TO learnlm_census_ro;
GRANT SELECT ON groups_artifact TO learnlm_census_ro;
GRANT SELECT ON groups_referencesolution TO learnlm_census_ro;
GRANT SELECT ON groups_runtimeidentity TO learnlm_census_ro;
GRANT SELECT ON groups_runtimeobservation TO learnlm_census_ro;
GRANT SELECT ON groups_languagecertification TO learnlm_census_ro;
GRANT SELECT ON groups_certificationevidence TO learnlm_census_ro;
GRANT SELECT ON groups_versionactivation TO learnlm_census_ro;
GRANT SELECT ON groups_oracleexecution TO learnlm_census_ro;
GRANT SELECT ON groups_qualityrun TO learnlm_census_ro;
GRANT SELECT ON groups_questionreview TO learnlm_census_ro;
GRANT SELECT ON groups_educationalreview TO learnlm_census_ro;
GRANT SELECT ON groups_questionapproval TO learnlm_census_ro;

-- learnlm_certify_rw: 19 lines
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO learnlm_certify_rw', current_database()); END $$;
GRANT USAGE ON SCHEMA public TO learnlm_certify_rw;
GRANT SELECT ON groups_questionversion TO learnlm_certify_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_certify_rw;
GRANT SELECT ON groups_artifact TO learnlm_certify_rw;
GRANT SELECT ON groups_referencesolution TO learnlm_certify_rw;
GRANT SELECT ON groups_runtimeidentity TO learnlm_certify_rw;
GRANT SELECT ON groups_runtimeobservation TO learnlm_certify_rw;
GRANT SELECT ON groups_languagecertification TO learnlm_certify_rw;
GRANT SELECT ON groups_certificationevidence TO learnlm_certify_rw;
GRANT SELECT (id) ON groups_user TO learnlm_certify_rw;
GRANT SELECT ON groups_judge0ledgerrun TO learnlm_certify_rw;
GRANT SELECT ON groups_judge0ledgerevent TO learnlm_certify_rw;
GRANT INSERT ON groups_judge0ledgerrun TO learnlm_certify_rw;
GRANT INSERT ON groups_judge0ledgerevent TO learnlm_certify_rw;
GRANT INSERT ON groups_runtimeidentity TO learnlm_certify_rw;
GRANT INSERT ON groups_runtimeobservation TO learnlm_certify_rw;
GRANT INSERT ON groups_languagecertification TO learnlm_certify_rw;
GRANT INSERT ON groups_certificationevidence TO learnlm_certify_rw;

-- learnlm_educate_rw: 9 lines
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO learnlm_educate_rw', current_database()); END $$;
GRANT USAGE ON SCHEMA public TO learnlm_educate_rw;
GRANT SELECT ON groups_question TO learnlm_educate_rw;
GRANT SELECT ON groups_questionversion TO learnlm_educate_rw;
GRANT SELECT ON groups_questionreview TO learnlm_educate_rw;
GRANT SELECT ON groups_questionapproval TO learnlm_educate_rw;
GRANT SELECT ON groups_educationalreview TO learnlm_educate_rw;
GRANT SELECT (id) ON groups_user TO learnlm_educate_rw;
GRANT INSERT ON groups_educationalreview TO learnlm_educate_rw;

-- learnlm_oracle_rw: 25 lines
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO learnlm_oracle_rw', current_database()); END $$;
GRANT USAGE ON SCHEMA public TO learnlm_oracle_rw;
GRANT SELECT ON groups_question TO learnlm_oracle_rw;
GRANT SELECT, INSERT, UPDATE ON groups_referencesolution TO learnlm_oracle_rw;
GRANT SELECT, INSERT ON groups_oracleexecution TO learnlm_oracle_rw;
GRANT SELECT ON groups_referencesolution TO learnlm_oracle_rw;
GRANT SELECT (id) ON groups_user TO learnlm_oracle_rw;
GRANT SELECT, INSERT ON groups_qualityrun TO learnlm_oracle_rw;
GRANT SELECT ON groups_questionversion TO learnlm_oracle_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_oracle_rw;
GRANT SELECT ON groups_artifact TO learnlm_oracle_rw;
GRANT SELECT ON groups_runtimeidentity TO learnlm_oracle_rw;
GRANT SELECT ON groups_runtimeobservation TO learnlm_oracle_rw;
GRANT SELECT ON groups_languagecertification TO learnlm_oracle_rw;
GRANT SELECT ON groups_certificationevidence TO learnlm_oracle_rw;
GRANT SELECT ON groups_versionactivation TO learnlm_oracle_rw;
GRANT SELECT ON groups_oracleexecution TO learnlm_oracle_rw;
GRANT SELECT ON groups_judge0ledgerrun TO learnlm_oracle_rw;
GRANT SELECT ON groups_judge0ledgerevent TO learnlm_oracle_rw;
GRANT INSERT ON groups_judge0ledgerrun TO learnlm_oracle_rw;
GRANT INSERT ON groups_judge0ledgerevent TO learnlm_oracle_rw;
GRANT INSERT ON groups_oracleexecution TO learnlm_oracle_rw;
GRANT SELECT ON groups_qualityrun TO learnlm_oracle_rw;
GRANT INSERT ON groups_qualityrun TO learnlm_oracle_rw;
GRANT SELECT (id, run_id, kind, source_sha256, stdin_sha256, occurrence, attempt, result_class, outcome, status_id, category, verdict, detail, polls, recorded_by_id, created_at) ON groups_judge0ledgerevent TO learnlm_oracle_rw;

-- learnlm_promote_rw: 23 lines
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO learnlm_promote_rw', current_database()); END $$;
GRANT USAGE ON SCHEMA public TO learnlm_promote_rw;
GRANT SELECT ON groups_question TO learnlm_promote_rw;
GRANT UPDATE (trust_state, verified_language) ON groups_question TO learnlm_promote_rw;
GRANT SELECT ON groups_referencesolution TO learnlm_promote_rw;
GRANT SELECT ON groups_oracleexecution TO learnlm_promote_rw;
GRANT SELECT ON groups_questionapproval TO learnlm_promote_rw;
GRANT UPDATE (promoted_at, promoted_by_id) ON groups_questionapproval TO learnlm_promote_rw;
GRANT SELECT ON groups_qualityrun TO learnlm_promote_rw;
GRANT SELECT ON groups_questionreview TO learnlm_promote_rw;
GRANT SELECT ON groups_questionversion TO learnlm_promote_rw;
GRANT SELECT ON groups_educationalreview TO learnlm_promote_rw;
GRANT SELECT ON groups_remediationbatch TO learnlm_promote_rw;
GRANT SELECT ON groups_questionpreimage TO learnlm_promote_rw;
GRANT SELECT ON groups_remediationaction TO learnlm_promote_rw;
GRANT INSERT ON groups_remediationaction TO learnlm_promote_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_promote_rw;
GRANT SELECT ON groups_artifact TO learnlm_promote_rw;
GRANT SELECT ON groups_runtimeidentity TO learnlm_promote_rw;
GRANT SELECT ON groups_runtimeobservation TO learnlm_promote_rw;
GRANT SELECT ON groups_languagecertification TO learnlm_promote_rw;
GRANT SELECT ON groups_certificationevidence TO learnlm_promote_rw;
GRANT SELECT ON groups_versionactivation TO learnlm_promote_rw;

-- learnlm_status_rw: 23 lines
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO learnlm_status_rw', current_database()); END $$;
GRANT USAGE ON SCHEMA public TO learnlm_status_rw;
GRANT SELECT ON groups_question TO learnlm_status_rw;
GRANT UPDATE (status) ON groups_question TO learnlm_status_rw;
GRANT SELECT ON groups_questionpreimage TO learnlm_status_rw;
GRANT SELECT ON groups_remediationbatch TO learnlm_status_rw;
GRANT SELECT, INSERT ON groups_remediationaction TO learnlm_status_rw;
GRANT SELECT ON groups_questionapproval TO learnlm_status_rw;
GRANT SELECT ON groups_referencesolution TO learnlm_status_rw;
GRANT SELECT ON groups_oracleexecution TO learnlm_status_rw;
GRANT SELECT ON groups_qualityrun TO learnlm_status_rw;
GRANT SELECT ON groups_questionreview TO learnlm_status_rw;
GRANT SELECT ON groups_questionversion TO learnlm_status_rw;
GRANT SELECT ON groups_educationalreview TO learnlm_status_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_status_rw;
GRANT SELECT ON groups_artifact TO learnlm_status_rw;
GRANT SELECT ON groups_runtimeidentity TO learnlm_status_rw;
GRANT SELECT ON groups_runtimeobservation TO learnlm_status_rw;
GRANT SELECT ON groups_languagecertification TO learnlm_status_rw;
GRANT SELECT ON groups_certificationevidence TO learnlm_status_rw;
GRANT SELECT ON groups_versionactivation TO learnlm_status_rw;
GRANT SELECT ON groups_remediationaction TO learnlm_status_rw;
GRANT INSERT ON groups_remediationaction TO learnlm_status_rw;

-- learnlm_version_rw: 9 lines
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO learnlm_version_rw', current_database()); END $$;
GRANT USAGE ON SCHEMA public TO learnlm_version_rw;
GRANT SELECT ON groups_question TO learnlm_version_rw;
GRANT SELECT ON groups_questionversion TO learnlm_version_rw;
GRANT SELECT ON groups_questionversionartifact TO learnlm_version_rw;
GRANT SELECT ON groups_artifact TO learnlm_version_rw;
GRANT INSERT ON groups_questionversion TO learnlm_version_rw;
GRANT INSERT ON groups_artifact TO learnlm_version_rw;
GRANT INSERT ON groups_questionversionartifact TO learnlm_version_rw;

COMMIT;
