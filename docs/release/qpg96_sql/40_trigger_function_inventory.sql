-- QP-G96 40_trigger_function_inventory.sql — PREPARED, NOT RUN on Neon or production.
-- NEON BRANCH = NOT RUN. PRODUCTION = NOT RUN.
--
-- READ-ONLY. Run after migrate reaches groups.0069_qpg96_operator_identity_multi_login
-- (0068 + QP-G96 Agent C's 0069).
-- EXPECTED values: QP-G96 Agent B LOCAL rehearsal (TESTED LOCALLY, PG 17.11,
-- fresh database migrated 0054 -> 0068 step by step).

SET default_transaction_read_only = on;
-- One read-only transaction: a pasted write fails; nothing is ever committed.
BEGIN TRANSACTION READ ONLY;
SET statement_timeout = '60s';

-- I1. Migration leaf. EXPECT last = 0069_qpg96_operator_identity_multi_login,
-- and all 17 of 0055..0069 present (both 0055s and both 0056s).
SELECT count(*) FILTER (WHERE name >= '0055') AS applied_0055_plus,
       max(name) AS last
  FROM django_migrations WHERE app = 'groups';
SELECT name FROM django_migrations WHERE app = 'groups' AND name >= '0055' ORDER BY name;

-- I2. Parent-level user triggers in public. EXPECT 50 rows (49 after 0068 +
-- groups_operatoridentity_append_only_trg from 0069), all tgenabled = 'O'
-- (an 'D' = disabled trigger is a STOP):
--   groups_adequacyreport_append_only_trg, groups_artifact_append_only_trg,
--   groups_certificationevidence_{append_only,runtime_language}_trg,
--   groups_codesubmission_version_question_trg,
--   groups_educationalreview_{append_only,reviewer_id_insert_identity,version_lock}_trg,
--   groups_judge0ledgerevent_{append_only,recorded_by_id_insert_identity}_trg,
--   groups_judge0ledgerrun_{append_only,recorded_by_id_insert_identity}_trg,
--   groups_languagecertification_{append_only,recorded_by_id_insert_identity,runtime_language}_trg,
--   groups_oracleexecution_{append_only,ownership,version_question}_trg,
--   groups_qualityrun_{append_only,recorded_by_id_insert_identity,version_question}_trg,
--   groups_question_{no_delete,trusted_content}_trg,
--   groups_questionapproval_{append_only,approved_by_id_insert_identity,evidence,
--     promoted_by_id_update_identity,version_question}_trg,
--   groups_questionpreimage_captured_by_id_insert_identity_trg,
--   groups_questionreview_{append_only,reviewer_id_insert_identity,run_owner,version_question}_trg,
--   groups_questionversion_{append_only,complete (constraint trigger),
--     created_by_id_insert_identity,lineage}_trg,
--   groups_questionversionartifact_{append_only,declared}_trg,
--   groups_referencesolution_approved_by_id_{insert,update}_identity_trg,
--   groups_remediationaction_applied_by_id_insert_identity_trg,
--   groups_remediationbatch_{created_by_id_insert,frozen_by_id_update}_identity_trg,
--   groups_runtimeidentity_append_only_trg, groups_runtimeobservation_append_only_trg,
--   groups_versionactivation_{activated_by_id_insert_identity,append_only,question_link}_trg
SELECT count(*) AS triggers,
       count(*) FILTER (WHERE t.tgenabled <> 'O') AS not_enabled_origin
  FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE NOT t.tgisinternal AND t.tgparentid = 0 AND n.nspname = 'public';
SELECT c.relname, t.tgname, p.proname AS function, t.tgenabled,
       (t.tgconstraint <> 0) AS constraint_trigger
  FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
  JOIN pg_proc p ON p.oid = t.tgfoid
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE NOT t.tgisinternal AND t.tgparentid = 0 AND n.nspname = 'public'
 ORDER BY 1, 2;

-- I3. The 0058 cross-link trigger is cloned onto EVERY submissions partition
-- (PG 13+). EXPECT clones = partitions (TESTED LOCALLY: 24 = 24).
SELECT (SELECT count(*) FROM pg_inherits
         WHERE inhparent = 'public.groups_codesubmission'::regclass) AS partitions,
       (SELECT count(*) FROM pg_trigger t JOIN pg_inherits i ON i.inhrelid = t.tgrelid
         WHERE i.inhparent = 'public.groups_codesubmission'::regclass
           AND t.tgname = 'groups_codesubmission_version_question_trg') AS clones;

-- I4. groups_* functions. EXPECT 21 rows (20 after 0068 + 0069's
-- groups_operatoridentity_guard); SECURITY DEFINER exactly for
-- groups_lock_question_for_activation (search_path=pg_catalog, public) and the
-- three groups_operator_identity_* (search_path=public, pg_temp); every owner
-- = the table owner (neondb_owner).
SELECT p.proname, pg_get_function_identity_arguments(p.oid) AS args,
       pg_get_userbyid(p.proowner) AS owner, p.prosecdef, p.proconfig
  FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
 WHERE n.nspname = 'public' AND p.proname LIKE 'groups\_%' ORDER BY 1;

-- I5. Oracle append-only trigger is v4 (0065): its body names case_id,
-- question_version_id, source_class and runtime_identity_id. EXPECT all t.
SELECT prosrc LIKE '%NEW.case_id%' AS v4_case_id,
       prosrc LIKE '%NEW.question_version_id%' AS v3_version,
       prosrc LIKE '%NEW.source_class%' AS v3_source_class,
       prosrc LIKE '%NEW.runtime_identity_id%' AS v2_runtime
  FROM pg_proc WHERE proname = 'groups_oracleexecution_append_only';

-- I6. New columns on the partitioned submissions table (0056 x8 + 0057 x1 +
-- runtime_identity). EXPECT 10.
SELECT count(*) AS new_submission_columns
  FROM information_schema.columns
 WHERE table_schema = 'public' AND table_name = 'groups_codesubmission'
   AND column_name IN ('case_results', 'execution_assurance',
       'execution_attributable', 'harness_digest', 'harness_generator_digest',
       'limits', 'provenance_version', 'question_content_digest',
       'runtime_identity_id', 'question_version_id');

-- I7. Constraints added on pre-existing tables are VALID. EXPECT every row
-- convalidated = t, and NO row named operator_identity_one_active_login_per_user
-- (0069 drops that partial unique index; I8 checks it).
SELECT conrelid::regclass AS tbl, conname, contype, convalidated
  FROM pg_constraint
 WHERE conname IN ('approval_review_is_independent',
                   'approval_version_rests_on_evidence',
                   'approval_canonical_schema_binds_version',
                   'review_canonical_schema_binds_version',
                   'qualityrun_canonical_names_version_and_runtime')
 ORDER BY 1, 2;


-- I8. 0069 dropped the one-active-login partial unique index. EXPECT 0.
SELECT count(*) AS old_one_login_index
  FROM pg_indexes WHERE indexname = 'operator_identity_one_active_login_per_user';

ROLLBACK;
