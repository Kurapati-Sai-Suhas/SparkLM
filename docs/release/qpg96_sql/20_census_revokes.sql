-- QP-G96 20_census_revokes.sql — PREPARED, NOT RUN on Neon or production.
-- NEON BRANCH = NOT RUN. PRODUCTION = NOT RUN. OWNER APPROVAL REQUIRED.
--
-- Run as the DATABASE OWNER (neondb_owner), IMMEDIATELY after migrate reaches
-- groups.0068_qpg94_judge0_ledger and before any certify_language /
-- oracle_execute / quality_gate run (GR-159; runbook §3). Idempotent.
--
-- Why: production carries
--     ALTER DEFAULT PRIVILEGES FOR ROLE neondb_owner GRANT SELECT ON TABLES
--     TO learnlm_census_ro
-- so every table 0055..0068 creates is auto-readable by learnlm_census_ro —
-- and, by INHERIT membership, by learnlm_pilot_rw
-- (docs/P2_7_RESEED_MIGRATION_VERIFIED.md §3). TESTED LOCALLY (QP-G96 Agent B,
-- PG 17.11, default privileges emulated): before this file both roles read
-- groups_judge0ledgerevent.token AND both operator-identity tables.
--
-- Part A is docs/PRODUCTION_ROLES_AND_GRANTS.md §4 verbatim.
-- Part B is NEW (QP-G96 finding B-1, OWNER APPROVAL REQUIRED): without it the
-- documented check §6.2 ("expect zero rows") fails on production, because
-- learnlm_census_ro (and learnlm_pilot_rw through it) can SELECT
-- groups_operatoridentity / groups_operatoridentitypolicy. Nothing in the
-- census reads those tables.
--
-- REVOKE ALL on a table also removes column-level grants on it.
-- learnlm_pilot_rw holds no direct grants (it inherits), so revoking from the
-- census role removes the pilot's access too; part C verifies that.

BEGIN;
SET LOCAL lock_timeout = '5s';

DO $$
BEGIN
    IF to_regclass('public.groups_judge0ledgerevent') IS NULL
       OR to_regclass('public.groups_operatoridentity') IS NULL THEN
        RAISE EXCEPTION 'schema is not at groups.0068: apply the migrations first';
    END IF;
END $$;

-- Part A (GR-159, docs §4): the Judge0 ledger, provider token included.
REVOKE ALL ON groups_judge0ledgerrun   FROM learnlm_census_ro;
REVOKE ALL ON groups_judge0ledgerevent FROM learnlm_census_ro;

-- Part B (QP-G96 B-1, OWNER APPROVAL REQUIRED): the operator-identity mapping.
REVOKE ALL ON groups_operatoridentity       FROM learnlm_census_ro;
REVOKE ALL ON groups_operatoridentitypolicy FROM learnlm_census_ro;

-- Part C: fail the whole transaction if ANY learnlm_* role other than the two
-- ledger token roles can still read the token, or any learnlm_* / op_* role
-- holds anything on the identity tables.
DO $$
DECLARE bad text;
BEGIN
    SELECT string_agg(rolname, ', ') INTO bad
      FROM pg_roles r
     WHERE r.rolname LIKE 'learnlm\_%'
       AND r.rolname NOT IN ('learnlm_certify_rw', 'learnlm_oracle_rw')
       AND (has_any_column_privilege(r.oid, 'groups_judge0ledgerevent', 'SELECT')
            OR has_table_privilege(r.oid, 'groups_judge0ledgerrun', 'SELECT'));
    IF bad IS NOT NULL THEN
        RAISE EXCEPTION 'ledger still readable by: %', bad;
    END IF;
    SELECT string_agg(DISTINCT rolname, ', ') INTO bad
      FROM pg_roles r
     CROSS JOIN unnest(ARRAY['groups_operatoridentity',
                             'groups_operatoridentitypolicy']) AS t(tbl)
     CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE']) AS p(priv)
     WHERE (r.rolname LIKE 'learnlm\_%' OR r.rolname LIKE 'op\_%')
       AND has_table_privilege(r.oid, t.tbl, p.priv);
    IF bad IS NOT NULL THEN
        RAISE EXCEPTION 'identity tables still accessible to: %', bad;
    END IF;
END $$;

COMMIT;

-- NOT done here (owner decision, recorded): the default-privilege rule itself
-- stays, so every FUTURE table the owner creates is again auto-readable by
-- the census role. Re-run this file (and 30_post_grant_validation.sql) after
-- every future migration that creates a sensitive table.
