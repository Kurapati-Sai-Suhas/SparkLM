-- QP-G96 Agent C - identity_04_policy_initial_off.sql
-- Write the owner's policy row EXPLICITLY OFF (enforced = false).
-- Status: NOT RUN on Neon or production. OWNER APPROVAL REQUIRED.
-- Run as: neondb_owner, Neon BRANCH first, DIRECT endpoint:
--   psql "<direct endpoint dsn, neondb_owner>" -v ON_ERROR_STOP=1 \
--        -v note='QP-G96 initial: off' -f identity_04_policy_initial_off.sql
--
-- Behaviour is unchanged by this file: an absent row already means "not
-- enforced" (groups_operator_identity_enforced() = COALESCE(..., false)).
-- Writing the row makes the state explicit and auditable.
--
-- Idempotent and NEVER a switch-off: if a row exists it is left exactly as
-- it is (switching off is identity_90 R1, a separate owner decision).

\set ON_ERROR_STOP on
\if :{?note}
\else
  DO $$BEGIN RAISE EXCEPTION 'identity_04: pass -v note=...'; END$$;
\endif

BEGIN;
INSERT INTO groups_operatoridentitypolicy (id, enforced, changed_at, note)
VALUES (1, false, now(), :'note')
ON CONFLICT (id) DO NOTHING;

\echo '== policy (expect enforced = f unless the owner already switched it on)'
SELECT id, enforced, changed_at, note, groups_operator_identity_enforced() AS function_says
FROM groups_operatoridentitypolicy;
COMMIT;
