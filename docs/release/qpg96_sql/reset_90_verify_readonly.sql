-- QP-G96 reset_90_verify_readonly.sql: PREPARED, NOT RUN on Neon or production.
-- NEON BRANCH = NOT RUN. PRODUCTION = NOT RUN.
--
-- Question-bank reset: the AFTER verification
-- (docs/release/SPARKLM_QPG96_PRODUCTION_QUESTION_BANK_RESET_PLAN.md §8).
-- Run reset_00_inventory_readonly.sql AGAIN first: I5 and I7 must equal the
-- saved BEFORE output (I7 question_content included). Then run this file.
-- READ-ONLY, as the census login. Every statement was executed by the LOCAL
-- rehearsal (TESTED LOCALLY, PG 15 and 17.11).
--
-- :batch is NOT a psql variable here; replace the literal 'qpg96-bank-reset'
-- if the owner chose another batch-key prefix.

SET default_transaction_read_only = on;
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET statement_timeout = '120s';

-- V1. Nothing of the old bank is left un-retired. EXPECT 0.
SELECT count(*) AS not_retired FROM groups_question WHERE status <> 'RETIRED';

-- V2. Nothing is served: the serving rule's content half AND status half.
-- EXPECT 0.
SELECT count(*) AS still_servable
  FROM groups_question
 WHERE status NOT IN ('RETIRED', 'BLOCKED')
   AND content NOT ILIKE '%In this problem, you are tasked with solving the%'
   AND hidden_test_cases IS NOT NULL AND hidden_test_cases <> '[]'::jsonb;

-- V3. Nothing is adaptively eligible any more (eligibility needs PUBLISHED).
-- EXPECT 0.
SELECT count(*) AS eligible
  FROM groups_question
 WHERE status = 'PUBLISHED' AND trust_state = 'ORACLE_VERIFIED';

-- V4. Every retirement left exactly one audit row, bound to a reset batch.
-- EXPECT status_transitions = questions retired by the reset; no question
-- has two reset transitions.
SELECT count(*) AS status_transitions,
       count(DISTINCT a.question_id) AS questions,
       count(*) - count(DISTINCT a.question_id) AS duplicates
  FROM groups_remediationaction a
  JOIN groups_remediationbatch b ON b.id = a.batch_id
 WHERE a.action_class = 'STATUS_TRANSITION'
   AND b.batch_key LIKE 'qpg96-bank-reset%';

-- V5. Every reset batch is frozen and every member has its pre-image.
-- EXPECT frozen = batches, and pre_images = questions retired.
SELECT count(DISTINCT b.id) AS batches,
       count(DISTINCT b.id) FILTER (WHERE b.frozen_at IS NOT NULL) AS frozen,
       count(p.id) AS pre_images
  FROM groups_remediationbatch b
  LEFT JOIN groups_questionpreimage p ON p.batch_id = b.id
 WHERE b.batch_key LIKE 'qpg96-bank-reset%';

-- V6. Trust after the reset (only if the owner chose to demote the legacy
-- trusted questions, plan §4 step 6). EXPECT 0 when demotion was chosen;
-- the BEFORE value (I4 trusted) otherwise.
SELECT count(*) AS still_trusted
  FROM groups_question WHERE trust_state = 'ORACLE_VERIFIED';

-- V7. Learner history still points at its questions (no orphaned rows).
-- EXPECT orphaned = 0 and with_question = I5 submissions_with_question.
SELECT count(*) FILTER (WHERE s.question_id IS NOT NULL) AS with_question,
       count(*) FILTER (WHERE s.question_id IS NOT NULL AND q.id IS NULL)
         AS orphaned
  FROM groups_codesubmission s LEFT JOIN groups_question q
    ON q.id = s.question_id;

ROLLBACK;
