-- QP-G96 reset_00_inventory_readonly.sql: PREPARED, NOT RUN on Neon or production.
-- NEON BRANCH = NOT RUN. PRODUCTION = NOT RUN.
--
-- Question-bank reset: the BEFORE inventory
-- (docs/release/SPARKLM_QPG96_PRODUCTION_QUESTION_BANK_RESET_PLAN.md §5).
--
-- READ-ONLY. Every statement is a SELECT; the session is read-only first, so
-- a pasted write fails. Run as the census login (`census` alias, QP-G96),
-- AFTER the release migration (0055+: the no-delete trigger and PROTECT
-- foreign keys must already exist). Prints no secret, no learner identity
-- and no question content: counts, ids, digests and catalog facts only.
-- Save the full output privately; §8's verification compares against it.
-- Every statement was executed by the LOCAL rehearsal (TESTED LOCALLY,
-- PG 15 and 17.11), through a SELECT-only login in a READ ONLY transaction.

SET default_transaction_read_only = on;
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET statement_timeout = '120s';

-- I0. Where and as whom. EXPECT read_only = on, the census login.
SELECT current_database() AS db, session_user AS login, current_user AS role,
       current_setting('transaction_read_only') AS read_only,
       current_setting('server_version') AS server_version;

-- I1. Schema guards that make a literal DELETE impossible. EXPECT one row:
-- groups_question_no_delete_trg, enabled ('O'). If it is MISSING, STOP: the
-- release migration is not applied, and on that code the ORM still cascades
-- question deletion into learner submissions.
SELECT t.tgname, t.tgenabled
  FROM pg_catalog.pg_trigger t
 WHERE t.tgrelid = 'groups_question'::regclass AND NOT t.tgisinternal
   AND t.tgname = 'groups_question_no_delete_trg';

-- I2. Every foreign key INTO groups_question and its database-level delete
-- action. EXPECT every confdeltype = 'a' (NO ACTION): no database cascade
-- anywhere. Django's PROTECT is enforced in Python on top of this.
SELECT c.conrelid::regclass AS referencing_table, c.conname, c.confdeltype
  FROM pg_catalog.pg_constraint c
 WHERE c.contype = 'f' AND c.confrelid = 'groups_question'::regclass
 ORDER BY 1, 2;

-- I3. The bank by status and trust.
SELECT status, trust_state, count(*) AS questions
  FROM groups_question GROUP BY 1, 2 ORDER BY 1, 2;

-- I4. The retirement work list size: every question not yet RETIRED.
SELECT count(*) AS to_retire,
       count(*) FILTER (WHERE trust_state = 'ORACLE_VERIFIED') AS trusted,
       min(id) AS min_id, max(id) AS max_id
  FROM groups_question WHERE status <> 'RETIRED';

-- I5. Learner and platform data that MUST NOT change: exact row counts.
SELECT 'users' AS kind, count(*) AS n FROM groups_user
UNION ALL SELECT 'code_submissions', count(*) FROM groups_codesubmission
UNION ALL SELECT 'submissions_with_question', count(*)
            FROM groups_codesubmission WHERE question_id IS NOT NULL
UNION ALL SELECT 'adaptive_eligible_submissions', count(*)
            FROM groups_codesubmission WHERE adaptive_eligible
UNION ALL SELECT 'topic_mastery', count(*) FROM groups_usertopicmastery
UNION ALL SELECT 'learner_topic_skill', count(*) FROM groups_learnertopicskill
UNION ALL SELECT 'glicko_snapshots', count(*) FROM groups_glickosnapshot
UNION ALL SELECT 'question_skill', count(*) FROM groups_questionskill
UNION ALL SELECT 'recommendation_logs', count(*) FROM groups_recommendationlog
UNION ALL SELECT 'coach_logs', count(*) FROM groups_agenticcoachlog
UNION ALL SELECT 'coding_profiles', count(*) FROM groups_usercodingprofile
UNION ALL SELECT 'user_badges', count(*) FROM groups_userbadge
UNION ALL SELECT 'topics', count(*) FROM groups_topic
UNION ALL SELECT 'coding_portals', count(*) FROM groups_codingportal
ORDER BY 1;

-- I6. Question-pipeline evidence: kept as history, never deleted. The reset
-- APPENDS to pre-images and remediation actions only.
SELECT 'reference_solutions' AS kind, count(*) AS n FROM groups_referencesolution
UNION ALL SELECT 'oracle_executions', count(*) FROM groups_oracleexecution
UNION ALL SELECT 'approvals', count(*) FROM groups_questionapproval
UNION ALL SELECT 'quality_runs', count(*) FROM groups_qualityrun
UNION ALL SELECT 'reviews', count(*) FROM groups_questionreview
UNION ALL SELECT 'versions', count(*) FROM groups_questionversion
UNION ALL SELECT 'educational_reviews', count(*) FROM groups_educationalreview
UNION ALL SELECT 'language_certifications', count(*) FROM groups_languagecertification
UNION ALL SELECT 'activations', count(*) FROM groups_versionactivation
UNION ALL SELECT 'reseed_ledger', count(*) FROM groups_reseedledger
UNION ALL SELECT 'remediation_batches', count(*) FROM groups_remediationbatch
UNION ALL SELECT 'pre_images', count(*) FROM groups_questionpreimage
UNION ALL SELECT 'remediation_actions', count(*) FROM groups_remediationaction
ORDER BY 1;

-- I7. Learner-data fingerprint (digests only; no identities). The reset
-- must leave every one of these byte-identical (§8 V2).
SELECT 'code_submissions' AS kind, md5(coalesce(string_agg(
         concat_ws('|', id, user_id, question_id, status, adaptive_eligible,
                   submitted_at), ',' ORDER BY id, submitted_at), '')) AS digest
  FROM groups_codesubmission
UNION ALL
SELECT 'topic_mastery', md5(coalesce(string_agg(concat_ws('|', id, user_id,
         topic_id, accuracy, reviews, elo_rating, hlr_halflife, hlr_alpha,
         last_practiced), ',' ORDER BY id), ''))
  FROM groups_usertopicmastery
UNION ALL
SELECT 'learner_topic_skill', md5(coalesce(string_agg(concat_ws('|', id,
         user_id, topic_id, rating, rating_deviation, volatility,
         evidence_count), ',' ORDER BY id), ''))
  FROM groups_learnertopicskill
UNION ALL
SELECT 'glicko_snapshots', md5(coalesce(string_agg(concat_ws('|', id, user_id,
         topic_id, question_id, submission_id_value), ',' ORDER BY id), ''))
  FROM groups_glickosnapshot
UNION ALL
SELECT 'question_skill', md5(coalesce(string_agg(concat_ws('|', id,
         question_id, rating, rating_deviation, evidence_count), ','
         ORDER BY id), ''))
  FROM groups_questionskill
UNION ALL
SELECT 'recommendation_logs', md5(coalesce(string_agg(concat_ws('|', id,
         user_id, recommended_topic_id, problem_id, actual_result_correct),
         ',' ORDER BY id), ''))
  FROM groups_recommendationlog
UNION ALL
SELECT 'coach_logs', md5(coalesce(string_agg(concat_ws('|', id, user_id,
         question_id, failed_attempts_count), ',' ORDER BY id), ''))
  FROM groups_agenticcoachlog
UNION ALL
SELECT 'coding_profiles', md5(coalesce(string_agg(concat_ws('|', id, user_id,
         elo_rating, total_submissions, successful_submissions,
         current_streak, highest_streak), ',' ORDER BY id), ''))
  FROM groups_usercodingprofile
UNION ALL
SELECT 'user_badges', md5(coalesce(string_agg(concat_ws('|', id, user_id,
         badge_id, awarded_at), ',' ORDER BY id), ''))
  FROM groups_userbadge
UNION ALL
SELECT 'question_content', md5(coalesce(string_agg(concat_ws('|', id,
         md5(content), md5(hidden_test_cases::text),
         md5(boilerplate_code::text), md5(hidden_wrapper_code::text),
         execution_contract_version, topic_id, base_difficulty), ','
         ORDER BY id), ''))
  FROM groups_question
ORDER BY 1;

-- I8. Submissions per question status (learner history that will point at
-- RETIRED questions afterwards; it is kept, never rewritten).
SELECT q.status, q.trust_state, count(s.id) AS submissions,
       count(DISTINCT s.user_id) AS learners
  FROM groups_codesubmission s JOIN groups_question q ON q.id = s.question_id
 GROUP BY 1, 2 ORDER BY 1, 2;

-- I9. Open remediation batches (an in-flight batch should be finished or
-- abandoned BEFORE the reset batch is captured).
SELECT state, count(*) AS batches
  FROM groups_remediationbatch GROUP BY 1 ORDER BY 1;

ROLLBACK;
