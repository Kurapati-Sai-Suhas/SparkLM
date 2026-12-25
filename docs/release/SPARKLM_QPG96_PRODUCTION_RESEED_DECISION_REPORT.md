# SparkLM QP-G96: production reseed decision report

**Author:** QP-G96 Agent D. **Date:** 2026-12-19. **Base:** `wt-qpg96` at `2189221` (QP-G95).
**Status:** decision record, prepared only. Nothing here connected to Neon or production. The only database work was on local Docker test databases (PG 17.11 on 5434, PG 15 on 5432).

## Verdict

**Do NOT reseed production. No requirement for a production reseed exists.**

Every defect a reseed might be meant to fix already has a narrower route that is non-destructive and reviewable. Each route works on one question or one change at a time:

| Defect | Route |
|---|---|
| Schema drift | Additive migrations 0055–0068 |
| Unknown content origin (GR-97) | Read-only historical census |
| Unbound legacy approvals (GR-115/GR-130) and stale evidence (GR-197) | Version-bound cutover, per question |
| 1,137 unauthored placeholders | Governed P2.7 reseed pipeline: in place, pre-imaged, ≤ 50 per slice |
| Withdrawing content | `question_status → RETIRED`, never deletion |

A whole-bank reseed (wipe and re-insert, or bulk LLM regeneration) is not just unnecessary. On today's production code it would **destroy learner history** (§3). On the release code it is **refused by the database**, which was proven locally (§6).

This verdict changes only if the owner states a specific requirement that none of the routes above can meet. That requirement would then need its own design, rehearsal and authorisation (§10).

Evidence labels in this document: TESTED LOCALLY · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN.

---

## 1. "Reseed" means six different things here

| # | Operation | What it changes | Where | Production status |
|---|---|---|---|---|
| 1 | **Schema migration** | Tables, columns, constraints and triggers. No question content. | `groups/migrations/0055…0068` | Not applied (production leaf `0054`, DOCUMENTED ONLY: `docs/canonical_census/README.md:46`). Needs [AUTH] (runbook §4). |
| 2 | **Data migration** | Rows, from inside a migration | `0053_question_verified_language.py:27-58` (backfill of `verified_language` for the 6 trusted questions). Already on production. Every later RunPython is a no-op forward with a reverse guard (`0059:60`, `0061:164`, `0062:208`, `0065:220`, `0066:84`, `0068:241`). | **None pending.** No migration in 0055–0068 updates or deletes question, approval or submission rows (their RunSQL bodies are trigger and function DDL only). |
| 3 | **Historical census** | Nothing. It writes a JSON file. | `historical_content_census` (GR-97) | PREPARED, NOT RUN on production. Rehearsed locally (§6). |
| 4 | **Legacy approval cutover** | Appends new version-bound evidence. Never rewrites. | `docs/LEGACY_APPROVAL_CUTOVER.md`, `SPARKLM_QPG96_LEGACY_CENSUS_AND_CUTOVER_PLAN.md` | PLAN. [AUTH per step]. |
| 5 | **Production reseed**, in either of two meanings | (a) Legacy bulk LLM regeneration: `reseed_questions`, `seed_data`, `bulk_seed`, `restore_questions`, `cleanup_question_bank`. (b) The governed P2.7 per-question reseed of placeholders: `reseed_generate` → `reseed_orchestrate` → `reseed_statement` / `declare_signature` → `reseed_contract` → …, each under its own column-scoped role. | (a) is **deleted** in the release (`test_qpg88_writer_protection.py:152-189`: each is an "Unknown command" and runs 0 queries) but **still present on `main`**. (b) is present. | (a) Must never run. (b) Ran for the 4 pilot questions only. The bulk slice is BLOCKED: no operator specifications exist (`docs/P2_21_BULK_SLICE_BLOCKED_NO_SPECIFICATIONS.md:1-30`). Runbook §12: "Not authorized and not required for deployment" (`SPARKLM_PRODUCTION_DEPLOYMENT_RUNBOOK.md:100-102`). |
| 6 | **Test-DB reseed** | Synthetic rows in a disposable local database | `scripts/qpg92_local_reseed_rehearsal.py`, guarded by the name pattern `^(test_)?learnlm_g92_reseed…$` (`:67`), loopback only (`:206`), refusal of Render/`DATABASE_URL` markers (`:88`, `:218`), a marker comment, and ids ≥ 1,000,000 (`:96`). `docs/LOCAL_RESEED_REHEARSAL.md`. | Local only. It cannot reach production. |

The owner's question "should we reseed production?" covers rows 5(a) and 5(b) at bank scale. The answer for both is **no**.

---

## 2. The owner's ten questions

### Q1. Is a production reseed necessary?

**No.** Deployment needs migrations, grants and flags, not content (runbook §12). The release itself refuses to treat old content as trusted. Legacy approvals stop at promotion and publication (fail-closed, GR-115). Untraceable suites are reported, not certified (GR-97). Only work done per question, with evidence, moves a question forward. A reseed would not shorten that work, because every regenerated question would still need the full chain: gate → technical review → educational review → third-person approval → Judge0 certification.

### Q2. Which defect would it solve?

None that lacks a narrower fix.

| Candidate defect | Would a reseed fix it? | Actual remedy |
|---|---|---|
| GR-97: legacy suites with `llm_unverified` or untraceable expected outputs may be served | No. A bulk regeneration produces *more* unverified answers. That is the exact harm GR-86 retired. | Census to size it (§6, plan doc §2). Per question: oracle-backed suite, or RETIRED. |
| GR-115/GR-130: approvals without a `QuestionVersion` | No. Deleting history does not make new evidence. | Version-bound cutover (plan doc §4). |
| GR-197: pre-QP-G95 runs, approvals and snapshots are stale under the new grader identity | No | Re-run the gate and re-approve for each question carried forward. Production holds no versioned evidence yet. |
| 1,137 placeholders (`NOT_AUTHORED`) | Only with authored specifications, and only one question at a time | Governed P2.7 pipeline, in slices of at most 50 (`reseed_orchestrate.py:80`), with pre-images. Blocked on specifications. Not a deployment item. |
| GR-160/GR-187: hand-written wrappers | No | Owner decision per question, or migrate the question to a generated or canonical harness. |
| Six legacy-trusted questions without five-language certification | No | Owner decision per question (keep / re-chain / demote and re-chain). Plan doc §4.D. |

### Q3. Alternatives

1. **Migrations** (additive, already written): 0055–0068. Rollback is restoring a Neon PITR point, not a reverse migration (runbook §4.4). Reverse guards refuse once evidence exists.
2. **Grants:** column-scoped service roles and per-person logins (`docs/PRODUCTION_ROLES_AND_GRANTS.md`, `docs/OPERATOR_IDENTITY.md`). Agents B and C own the QP-G96 SQL for these.
3. **Census:** read-only sizing (plan doc §2–§3).
4. **Version-aware cutover:** append-only, one question at a time (plan doc §4).
5. **Governed per-question reseed** of placeholders only, when specifications exist (P2.7 pipeline).
6. **Retirement:** `question_status --to RETIRED` keeps every reference intact (`models.py:331-341`).

### Q4. Affected tables and rows if a bank reseed were run

Production sizes are DOCUMENTED ONLY and were not re-measured. They come from the 2026-08-13 aggregate census (`backend/LearnLM/census_production.json`) and the 2026-10-14 canonical census:
- 2,926 questions;
- 44 code submissions and 207 recommendation logs (as of August; the current count is unknown);
- 6 trusted questions (`ORACLE_VERIFIED`, Python);
- 1,137 placeholders.

A wipe-and-reinsert reseed would touch `groups_question` and every table that refers to it.

**On production today (code on `main`, leaf 0054).** `git show main:backend/LearnLM/groups/models.py` shows `on_delete`:
- **CASCADE** on `CodeSubmission.question` (`:1108`), `AgenticCoachLog.question` (`:1192`), `GlickoSnapshot.question` (`:1668`), `QuestionSkill.question` (`:1407`), `ReferenceSolution.question` (`:735`) and `Question.topic` (`:337`);
- **PROTECT** on `OracleExecution`, `QuestionApproval`, `QuestionPreImage`, `RemediationAction` and `ReseedLedger`.

Django's collector therefore deletes a question with no protected child together with its learners' submissions, coach logs, Glicko snapshots and references. It refuses (`ProtectedError`) only for the questions that carry an Oracle, approval, pre-image, remediation or ledger row.

`seed_data` on `main` still contains `Question.objects.all().delete()` (`main:…/seed_data.py:36`). It is guarded only by `SPARKLM_ENV` ∈ disposable **and** `--wipe-all-questions`, and that guard's own test states the cascade (`main:common/test_destructive_seed_guard.py:1-19`). `cleanup_question_bank --apply` deletes topics, and the deletion cascades to questions and then to submissions (`main:…/cleanup_question_bank.py:68-73`).

**On the release (`wt-qpg96`).** Every foreign key to `Question` is PROTECT (`0055_dcore_phase0_safety.py:59-100`; `models.py:805, 1186, 1315, 1530, 1620, 1837, 1949, 2183, 2296, 2427, 2633, 2754, 3097, 3382`). `Question.delete()` and `QuerySet.delete()` raise `QuestionDeletionRefused` (`models.py:331-352, 703-713`). A row trigger refuses raw `DELETE FROM groups_question` (`0055:33-46, 141`). The destructive commands are deleted.

### Q5. Effect on each kind of record

| Record | Bank reseed on `main` | Bank reseed on the release | Recommended routes |
|---|---|---|---|
| Learner submissions (`groups_codesubmission`) | **Deleted** by cascade. Mastery and streak rebuilds (`recompute_mastery`, `rebuild_counters`) then lose history. | Refused (PROTECT and trigger) | Untouched. The cutover reads counts only (plan doc K7). |
| Question history (status, trust, content) | Lost; ids are reassigned | Refused | Appended as `QuestionVersion` snapshots. Live columns change only through the reviewed writers. |
| Approvals (`groups_questionapproval`) | Refusal (PROTECT) aborts the reseed for approved questions. Partial runs are possible. | Refused; append-only trigger (`0063`) | Kept as history with `question_version IS NULL`. Never rewritten. A new version-bound approval is appended. |
| References / Oracle executions | References cascade, so canonical oracles are lost. Oracle rows are PROTECT. | Refused | Kept. New references go through `reference_create`/`reference_review`. |
| Certification evidence (`groups_languagecertification`, `certificationevidence`) | Not present on production | PROTECT on version. Append-only. | Appended per version after the Judge0 campaign [AUTH]. |
| Operator identity (`groups_operatoridentity*`) | Not present | Never written by application roles (deny-lists) | Unaffected. Owner-written mapping rows only. |
| Trusted content (6 questions) | Overwritten without demotion | Content UPDATE refused while ORACLE_VERIFIED (`0058_dcore_audit_integrity_guards.py:33-60, 237`; proven in §6) | Owner decision per question (plan doc §4.D) |

### Q6. Repeatability

- A bank reseed is **not repeatable**. LLM regeneration is non-deterministic, deleted ids and history cannot be recreated, and partial PROTECT refusals leave a mixed bank.
- The recommended routes are repeatable or idempotent:
  - the census is read-only;
  - `question_versions --apply` writes no new row when the live content already has a version (`LEGACY_APPROVAL_CUTOVER.md` §5 notes);
  - each governed reseed stage re-derives its state from the question and the append-only action trail (`reseed_orchestrate.py:56-63`).

### Q7. Transactionality

- A bank reseed spans thousands of rows, external LLM calls and many tables. It cannot be one transaction in practice.
- `seed_data` on `main` deletes everything first and then inserts in a loop, so a failure leaves an empty or partial bank.
- The recommended routes are transactional per action:
  - each reviewed writer records its action inside its own write transaction, and a refusal rolls the write back (`test_qpg88_writer_protection.py:92-100`);
  - the census issues only SELECTs (§6).

### Q8. Backup and rollback

- A bank reseed's only rollback is a Neon PITR restore, which would also discard every learner submission made after the restore point.
- The recommended routes need no data rollback:
  - the census changes nothing;
  - cutover mistakes are superseded by new records (`LEGACY_APPROVAL_CUTOVER.md` §8);
  - governed reseed steps restore from pre-images (`preimage_rollback`).
- Migrations: take a PITR point or branch first; never migrate backwards (runbook §4).

### Q9. Rehearsal plan

There is no production reseed, so there is nothing to rehearse for it. The rehearsals that do apply:
1. **Done, TESTED LOCALLY:** census and cutover sizing on PG 17.11 and PG 15 with synthetic legacy-shaped data (§6).
2. Local synthetic lifecycle drill: `scripts/qpg92_local_reseed_rehearsal.py` (`docs/LOCAL_RESEED_REHEARSAL.md`). Run only when the lead says so.
3. Neon **branch** rehearsal of migration, grants, census and one cutover question (Agent B plan): OWNER APPROVAL REQUIRED, NOT RUN.
4. Any future governed placeholder slice: first `--local` on a test database, then a dry run on the branch, then ≤ 5 questions on production, each with a frozen pre-image batch.

### Q10. Authorisation

| Action | Authorisation |
|---|---|
| Production bank reseed (5a), any form | **Not requested; recommended never.** If ever wanted: the owner must name the requirement in writing, a new design and review must establish it, a full Neon-branch rehearsal must pass, and a PITR point must be recorded. |
| Governed placeholder slice (5b) | Owner, per slice: specifications, batch key and question ids. Not part of this release. |
| Census on production (3) | Owner, written (GR-97). See the plan doc §2. |
| Cutover steps (4) | Owner, per step and per question. |
| Migrations, grants, REVOKE (1) | Owner (runbook §3–§4). |
| Test-DB reseed (6) | Lead (local only) |

---

## 3. Hazard that exists on production today (DOCUMENTED ONLY, from code)

Until the release is deployed, production runs `main` (`b90f005`) with CASCADE from Question to CodeSubmission, AgenticCoachLog, GlickoSnapshot, QuestionSkill and ReferenceSolution, and **no** row-delete trigger on `groups_question`. The only barrier against `seed_data` and `cleanup_question_bank --apply` is the `SPARKLM_ENV` allow-list together with an explicit flag. An unset `SPARKLM_ENV` counts as production (`main:common/test_destructive_seed_guard.py:39-47`).

**Recommendation:**
- run no `manage.py` seed or cleanup command against production before the release is deployed;
- the owner confirms that Render's `SPARKLM_ENV` is not a disposable value. The variable *name* only is needed; do not paste values.

Deploying migration 0055 closes this hazard at the database.

## 4. Why "fresh start" is worse than cutover

- **Learner models.** Mastery, streaks and recommendation history key on submissions. Deleting them silently resets every learner, and nothing can rebuild them.
- **Evidence chain.** QP-G87–G95 exist to make every trusted answer traceable to a reviewed reference, Oracle runs, a quality run and three people. A reseed keeps none of the existing traceability and adds none.
- **Placeholders are not blocked by data.** They are blocked by missing operator specifications (P2.21). Regenerating them by LLM is the GR-86 failure mode.

## 5. Findings for the lead

**Update 2026-12-24 (QP-G96 Agent D, phase 2, at the lead's request):** D96-01…D96-07 and D96-09 are now **implemented locally** in `wt-qpg96` (TESTED LOCALLY on PG 15 and exact PG 17.11; not committed, not deployed). Where each one landed:
- D96-01: `common/operator_aliases.py` (`census` alias); `historical_content_census.py` (refuses `--alias default` on production; gates on every target).
- D96-02, D96-03, D96-04, D96-09: `groups/census_gates.py`.
- D96-05: `HISTORICAL_CENSUS_RUNBOOK.md`.
- D96-06: `groups/historical_census.py` (`servable` now excludes RETIRED and BLOCKED).
- D96-07: `LEGACY_APPROVAL_CUTOVER.md` P4 marked done.
- Tests: `groups/test_qpg96_census_hardening.py`, 50 tests, RED then GREEN.

D96-08 needs no change. The table below records each finding as first found.

| ID | Finding | Evidence | Proposal |
|---|---|---|---|
| D96-01 | The census runs on whichever alias is given. Its default is `default` (`historical_content_census.py:51`), and there is no `census` alias (`common/operator_aliases.py:49-64`). On Render, `default` is the web application's own role. The write gate catches a writable role only when the database name is `neondb` (`historical_content_census.py:60`; `_preimage_ops.py:40, 192-205`). | code | Add a `census` alias (`CENSUS_*`, role `learnlm_census_ro`, NOINHERIT personal login allowed). Make `historical_content_census` refuse `--alias default` when `is_production`. Run `gate_no_write_privilege` on **every** target, not only on production. |
| D96-02 | The census gate does not check reads: a role holding SELECT on `groups_judge0ledgerevent` (provider tokens) passes. TESTED LOCALLY (§6, `ledger_read_gap`). This matches GR-195: "the census role has no gate; the REVOKE (GR-183) stays its only control". | §6 | In production mode, also refuse `has_table_privilege(…, 'groups_judge0ledgerevent', 'SELECT') OR has_column_privilege(…, 'token', 'SELECT')`, and the same for `groups_judge0ledgerrun`. Until then, the owner runs the GR-183 REVOKE and the pre-check in the plan doc §2.3. |
| D96-03 | `CENSUS_FORBIDDEN` covers 8 tables only (`historical_content_census.py:35-41`). A census role with writes on `groups_codesubmission`, `groups_questionversion`, the evidence tables or the identity tables passes. | code | Forbid INSERT, UPDATE, DELETE and TRUNCATE on every table in `public` (the `held_writes` approach in `test_qpg94_grants_support.py`), or at least add the QP-G89+ tables. |
| D96-04 | The census statements run in autocommit, one snapshot each (`HISTORICAL_CENSUS_RUNBOOK.md` §8). Nothing checks `default_transaction_read_only`. | doc and code | Wrap `collect` in `transaction.atomic(using=alias)` + `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY`. Refuse unless `current_setting('transaction_read_only') = 'on'`. |
| D96-05 | `HISTORICAL_CENSUS_RUNBOOK.md` §1 and the command docstring still say "use the default alias". | doc | Superseded by the plan doc §2. Update the runbook once D96-01 lands. |
| D96-06 | The census row field `servable` is content-based and ignores `status`: a RETIRED question counted as servable in the rehearsal. | §6 | Document it (the plan doc does), or add a `served_now` column in a v2 schema. |
| D96-07 | `LEGACY_APPROVAL_CUTOVER.md` P4 ("version writer assigns its actor by id") is already implemented (`question_versions.py:256, 388` use `created_by_id`). | code | Mark P4 done in the next documentation pass. That doc's §6 SQL block is parsed by `test_qpg94_grants_cutover.py:27-33` and must keep exactly 8 statements. |
| D96-09 | The census cannot run on production at leaf 0054. S7 reads `groups_questionapproval.quality_run_id` and `review_id`, which are added by `0055_quality_run_question_review.py:88-95`. The gate probes `groups_qualityrun` and `groups_questionreview`, which do not exist before 0055: it fails closed with an error (GR-107). The cutover sizing SQL needs 0057, 0064 and 0067 as well. | code (not executed on a 0054 database) | Sequence: run the census only after the release leaf 0068 is applied, first on the Neon branch. The plan doc §2.1 states this. |
| D96-08 | `backend/LearnLM/census_production.json` (a production aggregate census, 2026-08-13, role `learnlm_census_ro`) is tracked in the public repository. It holds counts only, with no titles or content. | `git ls-files` | Keep it as the historical baseline. Never commit a v1 per-question census: it contains titles (runbook §6). |

## 6. Local evidence (TESTED LOCALLY; synthetic data; not production evidence)

**Setup**
- Scratch test module (never committed): `test_g96d_census_rehearsal.py` with `sizing.sql`, in the session scratchpad `g96/d_work/`.
- Run from `wt-qpg96/backend/LearnLM`:
  `TEST_POSTGRES_DB=test_learnlm_g96_d TEST_POSTGRES_PORT=5434 G96D_OUT=… python -m pytest -q -p no:cacheprovider -p conftest --create-db -c pytest.ini --rootdir . …/test_g96d_census_rehearsal.py`
- Result: **1 passed** on PG 17.11 (`test_test_learnlm_g96_d`) and **1 passed** on PG 15 (`test_test_learnlm_g96_d15`). The outputs are identical.

**Deletion and rewrite probes on the release schema** (the question had a learner submission):

| Probe | Result |
|---|---|
| `DELETE FROM groups_question WHERE id = 96001` (raw SQL) | REFUSED: `groups_question rows are never deleted; retire question 96001 instead (D-core Phase 0)` |
| `question.delete()` | REFUSED: `QuestionDeletionRefused: question 96001 cannot be deleted; transition it to RETIRED …` |
| `Question.objects.filter(...).delete()` | REFUSED: `QuestionDeletionRefused: questions are never deleted …` |
| content UPDATE on the ORACLE_VERIFIED q96004 | REFUSED: `question 96004 is ORACLE_VERIFIED: its graded content and verified language cannot change while it is trusted; demote it first` |
| fingerprint (counts + md5 of id/status/trust/content/suite) before and after the census, sizing and probes | unchanged: `[9, 2, 2, 1, 1, a1d91449…]` |

The census and cutover rehearsal results are in the plan doc §6.

---

## 7. What the owner must decide

1. **Accept the verdict:** no production reseed (default). OWNER APPROVAL REQUIRED only to *override* it.
2. Confirm that no seed or cleanup command runs against production before deployment, and that Render's `SPARKLM_ENV` is a production value (§3).
3. Authorise, separately and later, the census (plan doc §2) and the cutover (plan doc §4). Both are non-destructive.
4. D96-01…D96-04 are implemented locally (§5 update). They need review and merge before the census runs, because the census must run with the hardened command.
