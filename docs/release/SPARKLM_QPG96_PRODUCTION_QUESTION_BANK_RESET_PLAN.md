# SparkLM QP-G96: production question-bank reset plan

**Author:** QP-G96 Agent D. **Date:** 2026-12-24. **Base:** `wt-qpg96` (after QP-G95 `2189221`, with migration 0069 present).
**Status: PREPARATION ONLY. NOT AUTHORISED, NOT EXECUTED.**

**Owner planning decision, 2026-12-25 (not approval to execute):** "Retire + fresh bank first".
- R1 is accepted: retire, never delete; pipeline records stay as inert history.
- R2: retire only after the fresh canonical bank is ready and eligible for serving.
- R3 is accepted: build the reversible withholding switch first.
- R4 is accepted: demote the six legacy-trusted questions.

The minimum coverage of the fresh bank is still open. See `SPARKLM_QPG96_QUESTION_BANK_RESET_RECONCILIATION.md` §7.
- Production reset: NOT PERFORMED.
- Neon branch rehearsal: NOT RUN.
- Local rehearsal: TESTED LOCALLY on disposable Docker databases (§9).

**Owner decision being planned:** "clear the old question bank and associated question-pipeline data while PRESERVING users, learner submissions, progress, audit history and unrelated platform data."

**SQL files** (both read-only; every statement was executed by the local rehearsal):
- `docs/release/qpg96_sql/reset_00_inventory_readonly.sql`
- `docs/release/qpg96_sql/reset_90_verify_readonly.sql`

Evidence labels: TESTED LOCALLY · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN.

---

## 1. Decision in one paragraph

**"Clear" must mean RETIRE, never DELETE.**

Every question in the old bank is moved to the terminal status `RETIRED` through the existing reviewed writers:
- `preimage_capture` → `question_status --to RETIRED`, each with an append-only audit row;
- optionally `question_demote` for the legacy-trusted questions.

A retired question:
- is never served, recommended, run, graded or adaptively eligible again;
- keeps its row, so every learner submission, progress record, Elo/Glicko history, coach log and every piece of pipeline evidence stays exactly as it was and still points at it.

Associated pipeline data (references, Oracle runs, approvals, versions, certifications, ledger, pre-images, remediation) is made **inert, not deleted**:
- no retired question can be promoted, activated or published again (the promote and activate commands refuse RETIRED; retirement is terminal);
- deleting that data would destroy the audit history the owner also asked to keep, and the database refuses it anyway.

The local rehearsal (§9) proves the following on PG 15 and exact PG 17.11:
- learner row counts and learner-data digests are **identical before and after**;
- a literal DELETE is refused at every layer;
- the reset is idempotent;
- the reset cannot be undone through the application. That last point is why §6 asks for a reversible soak first.

## 2. The critical constraint: what a literal DELETE would do

### 2.1 Production today (code on `main` `b90f005`, migration leaf 0054). DOCUMENTED ONLY, from code

`git show main:backend/LearnLM/groups/models.py` shows these delete behaviours:

| Foreign key into `groups_question` | `on_delete` on `main` | Effect of an ORM delete of a question |
|---|---|---|
| `CodeSubmission.question` (`:1108`) | **CASCADE** | **learner submissions deleted** |
| `AgenticCoachLog.question` (`:1192`) | **CASCADE** | coach history deleted |
| `GlickoSnapshot.question` (`:1668`) | **CASCADE** | rating history deleted |
| `QuestionSkill.question` (`:1407`) | **CASCADE** | shadow-model state deleted |
| `ReferenceSolution.question` (`:735`) | **CASCADE** | references deleted |
| `OracleExecution`, `QuestionApproval`, `QuestionPreImage`, `RemediationAction`, `ReseedLedger` | PROTECT | the whole delete aborts for those questions |

`Question.topic` is also CASCADE on `main` (`:337`). Topic-level learner progress hangs off topics with CASCADE: `UserTopicMastery.topic`, `LearnerTopicSkill.topic`, `RecommendationLog.recommended_topic` and `GlickoSnapshot.topic`. Deleting topics would therefore wipe learner progress too.

At the database level every one of these foreign keys is `NO ACTION` (Django never emits `ON DELETE CASCADE`). A raw SQL `DELETE FROM groups_question` against a question with submissions therefore fails. It is the **Django ORM on `main`** that performs the cascade. On `main`, `seed_data` (`Question.objects.all().delete()`) and `cleanup_question_bank --apply` would do exactly this. They are guarded only by `SPARKLM_ENV` plus a flag.

**There is no RETIRED status on `main`** (it arrives with migration 0055). So the reset described here **cannot run before the release is deployed**, and nothing destructive may run on production before then (decision report §3).

### 2.2 The release (`wt-qpg96`, migrations through 0069). TESTED LOCALLY

| Layer | Evidence | Rehearsal result |
|---|---|---|
| Every FK into `groups_question` is PROTECT (19 constraints at the database, including each `groups_codesubmission` partition) | `0055_dcore_phase0_safety.py:59-100`; inventory I2 | I2: all `confdeltype = 'a'` |
| Row trigger refuses `DELETE FROM groups_question` | `0055:33-46` | raw delete of one row, and of all rows: **REFUSED** (`groups_question rows are never deleted; retire question …`) |
| `Question.delete()` / `QuerySet.delete()` refuse | `models.py:331-352, 703-713` | **REFUSED** (`QuestionDeletionRefused`) |
| `Question.topic` is PROTECT | `models.py:367` | deleting a topic that has questions: **REFUSED** (`ProtectedError`), so learner progress cannot cascade away |
| Append-only evidence | 0056, 0057, 0063, 0065, 0068 | not exercised (nothing in the plan touches them) |

**Conclusion.** On the release, a literal delete is impossible. On `main` it would destroy learner history. A delete-based reset is rejected.

## 3. Inventory of everything that refers to the bank (release code)

FK-and-reference inventory (AST over `*/models.py` and `groups/judge0_ledger.py`; line numbers are `groups/models.py` unless noted).

**Learner-facing**

| Table | Reference into the bank | on_delete | What the reset does to it |
|---|---|---|---|
| `groups_codesubmission` (partitioned) | `question` (:1186), `question_version` (:1256) | PROTECT | **Untouched.** Rows keep pointing at the retired question. `adaptive_eligible` is frozen on the row (`models.py:574-580`) and never recomputed. |
| `groups_agenticcoachlog` | `question` (:1315) | PROTECT | Untouched |
| `groups_glickosnapshot` | `question` (:1837), `topic` (:1835 CASCADE) | PROTECT | Untouched (topics are never deleted) |
| `groups_questionskill` | `question` (:1530, one-to-one) | PROTECT | Untouched. The retired question's rating simply stops moving. |
| `groups_usertopicmastery` (accuracy, Elo, HLR half-life/alpha: the SM-2/HLR state) | `topic` (:1291) | CASCADE via topic | Untouched (topics are kept). `recompute_mastery` reads `adaptive_eligible` and the topic, never question status, so it is unchanged (proved, §9). |
| `groups_learnertopicskill` | `topic` (:1488) | CASCADE via topic | Untouched |
| `groups_recommendationlog` | `recommended_topic` (:1334); `problem_id` is a plain string | CASCADE via topic | Untouched |
| `groups_usercodingprofile` (Elo, streaks, counters), `groups_userbadge`, study sessions and activity | user only | — | Untouched |
| `groups_topic`, `groups_codingportal` | `Topic.portal` CASCADE | — | **Kept.** Deleting them would cascade into learner progress. |
| `groups_executionfailure` | `question_id` plain integer (:2837) | — | Untouched |

**Pipeline**

| Table | Reference into the bank | on_delete | What the reset does to it |
|---|---|---|---|
| `groups_referencesolution`, `groups_oracleexecution`, `groups_questionapproval`, `groups_qualityrun`, `groups_questionreview` | question, version | PROTECT + append-only triggers | Untouched; inert history |
| `groups_questionversion` and its artifacts, `certificationevidence`, `adequacyreport`, `educationalreview`, `languagecertification`, `versionactivation` | question/version | PROTECT + append-only | Untouched; inert |
| `groups_judge0ledgerrun` / `groups_judge0ledgerevent` (`judge0_ledger.py:167, 246`) | version | PROTECT + append-only | Untouched |
| `groups_reseedledger`, `groups_remediationbatch` | question | PROTECT | Untouched (finish or abandon in-flight batches first, I9) |
| `groups_questionpreimage` | question | PROTECT | **Appended:** one pre-image per retired question |
| `groups_remediationaction` | question | PROTECT | **Appended:** one `STATUS_TRANSITION` per retired question; one `TRUST_DEMOTION` per demoted question |

Production sizes are DOCUMENTED ONLY, not re-measured:
- 2,926 questions, all of them in the old bank;
- 6 `ORACLE_VERIFIED`;
- 1,137 placeholders;
- 44 submissions and 207 recommendation logs as of 2026-08-13.

`reset_00_inventory_readonly.sql` measures them on the day.

## 4. The procedure (each step is OWNER APPROVAL REQUIRED; none is run)

| # | Step | How | Role / alias | Writes |
|---|---|---|---|---|
| 0 | **Prerequisites:** the release is deployed (leaf ≥ 0069); grants per `PRODUCTION_ROLES_AND_GRANTS.md`; the census hardening merged; the D6 / new-bank sequencing decided (§7); a learner announcement. | — | owner | — |
| 1 | **PITR point / backup branch** (§6). Record the timestamp. | Neon console | owner | — |
| 2 | **BEFORE inventory:** run `reset_00_inventory_readonly.sql`, save its output privately. Also run the GR-97 census (plan doc §2), so the old bank's origin is archived before it is retired. | read-only SQL; `historical_content_census --alias census` | census login | nothing |
| 3 | **STOP checks:** I1 shows the trigger; I2 is all `'a'`; I9 shows no open batch of another workflow; I4 `to_retire` matches the owner-approved count. | read I1–I9 | owner | — |
| 4 | **Capture pre-images**, one batch per slice of at most 250 ids, keys `qpg96-bank-reset-NNNN` (§5.2). Then freeze each batch. | `preimage_capture --alias preimage --batch <key> --questions <ids> --purpose "QP-G96 question-bank reset" --operator <person> --apply --confirm`, then `--freeze --apply --confirm` | `learnlm_preimage_rw` | pre-images, batch rows |
| 5 | **Retire.** For every question in the batch that is not yet RETIRED: `question_status --alias status --batch <key> --question <Q> --to RETIRED --digest <the frozen pre-image's state_digest> --reason "<owner text>" --operator <person> --apply --confirm`. Run the dry run first for slice 1. | proposed driver (§5.2) | `learnlm_status_rw` | `status` + one `STATUS_TRANSITION` |
| 6 | **Optional, per owner decision:** withdraw legacy trust. For each `ORACLE_VERIFIED` question: `question_demote --alias promote --question <Q> --batch <its reset batch> --expect-trust ORACLE_VERIFIED --reason "…" --operator <person> --apply --confirm`. The rehearsal proved it works in the same batch after retirement. | — | `learnlm_promote_rw` | `trust_state` + one `TRUST_DEMOTION` |
| 7 | **AFTER:** run `reset_00_inventory_readonly.sql` again, then `reset_90_verify_readonly.sql`, and compare (§8). Run the census again. | read-only | census login | nothing |
| 8 | **Smoke test:** a learner's profile shows unchanged history; submitting to a retired id returns 409; the next-problem view behaves as §7 expects. | app | owner | — |

### 5.1 Per-step guarantees (from code, TESTED LOCALLY)

- **Digest-bound.** The `--digest` passed in step 5 is the frozen pre-image's `state_digest`. `question_status` refuses unless the live state still equals it (`question_status.py`: `digest mismatch …`). So a question edited after capture is **refused, not retired**. The operator re-captures it in a new slice.
- **One column only.** `question_status` writes only `status`. The status role holds no privilege on `trust_state` or any content column, and the deny-lists enforce that.
- **Terminal.** `RETIRED` has no outgoing edge (`Question.STATUS_TRANSITIONS`, `models.py:439-455`). `preimage_rollback` refuses to un-retire (`pre_image.py:640-652`; rehearsal: `REFUSED: … question 96201 is RETIRED (withdrawn for good); the restore would make it DRAFT again …`).

### 5.2 Proposed driver (not built; needs review before production)

`question_status` handles one question per call, so 2,926 questions need a driver. The rehearsal used this one (scratch, not committed). A production version must run under the per-person `preimage` and `status` aliases with `--confirm`, print a per-question log, and stop on the first refusal.

```python
def retire_bank(operator, *, prefix="qpg96-bank-reset", slice_size=250):
    todo = list(Question.objects.exclude(status="RETIRED")
                .order_by("pk").values_list("pk", flat=True))
    for start in range(0, len(todo), slice_size):
        ids = todo[start:start + slice_size]
        batch = f"{prefix}-{start // slice_size + 1:04d}"
        call_command("preimage_capture", "--batch", batch, "--questions", *map(str, ids),
                     "--purpose", "QP-G96 question-bank reset", "--operator", operator,
                     "--apply", "--confirm")                       # + --alias preimage
        call_command("preimage_capture", "--batch", batch, "--freeze",
                     "--operator", operator, "--apply", "--confirm")
        for pk in ids:
            record = QuestionPreImage.objects.get(batch__batch_key=batch, question_id=pk)
            call_command("question_status", "--batch", batch, "--question", str(pk),
                         "--to", "RETIRED", "--digest", record.state_digest,
                         "--reason", REASON, "--operator", operator,
                         "--apply", "--confirm")                   # + --alias status
```

Batch keys must be new. A re-run after an interruption uses a new prefix or suffix, because the `todo` list already skips RETIRED questions.

## 6. Idempotency, transactionality, concurrency, backup, rollback

**Idempotency** (TESTED LOCALLY). A second run finds no non-RETIRED question, captures nothing and writes nothing. Pre-image and action counts are unchanged.

**Transactionality.**
- Each `question_status` is atomic: the status write and its audit row commit together or not at all.
- Each capture batch is atomic.
- The reset as a whole is **not** one transaction, by design: thousands of per-question gate runs on Neon. An interruption leaves a consistent, partly retired bank (every question is either fully retired with its audit row, or untouched). Re-running continues.

**Concurrency.**
- A learner submission that began before its question was retired is stored normally; the foreign key is fine.
- After retirement, submit and run return 409 (rehearsal: submit to a retired id → **409**).
- Run in an announced low-traffic window. Do not deploy during it (Render auto-migrates).

**Backup.** Record a Neon PITR timestamp, or create a backup branch, immediately before step 4.

**Rollback.**
- **Inside the application there is none**, on purpose: retirement is terminal and the pre-image rollback refuses to un-retire.
- The only full rollback is a **PITR restore**, which also discards every learner write made after the restore point. That is why the reset should be preceded by a reversible soak (below), and run quickly once started.
- Partial rollback: none. A retired question can return only as a *new* question through the canonical version chain (re-authoring, review, approval, certification, publication).
- **Reversible soak (proposal, not implemented).** Before retiring, withhold the old bank with a serving switch (for example `SPARKLM_LEGACY_BANK_WITHHELD`: `_servable_questions()` excludes every question without an activated canonical version). Leave it in place for an agreed period. Unsetting it restores serving instantly, with nothing written. This is a code change plus a flag: it needs review and the owner's decision under D6 rules. It is the only way to "try" the reset reversibly.

**Neon-branch rehearsal (NOT RUN; Agent B plan).** Run the whole of §4 on a branch of production first, through the same aliases pointed at the branch, and record timings. The branch keeps the database name `neondb`, so the commands apply their production gates there too (`--confirm`, role allow-lists). That is the point of the rehearsal.

**Throughput (estimate method only).** Each `question_status` runs its privilege gates (a few dozen catalog queries) plus the digest work. Time slice 1 on the branch and scale linearly. Expect on the order of seconds per question over Neon, so hours for the whole bank. A production driver should therefore be resumable, which it is: RETIRED questions are skipped.

## 7. Interactions and owner decisions

- **D6 / new bank: the decisive one.** `SPARKLM_CANONICAL_SERVING` is OFF (D6), so no canonical question is served. Once the old bank is retired, **learners have nothing to practise** until new canonical questions are activated, certified on Judge0, published and D6 is switched on.
  - TESTED LOCALLY: after the reset, `/api/code/next/` answered `{"status":"completed","message":"You have solved all available problems! New problems coming soon.","mastery_percentage":100.0,"next_problem":null}`. The **"mastery 100%" message is misleading.** Before a reset that leaves learners with no content, either change that empty-bank message (code change) or sequence the reset after the new bank is live.
  - **Recommended order:** new bank servable first, then retire the old bank.
- **Legacy cutover (GR-130).** The reset supersedes it for the old bank. RETIRED questions are out of scope of every cutover category (`LEGACY_APPROVAL_CUTOVER.md` §3). The six legacy-trusted questions (category D) become RETIRED, with demotion optional (step 6). If the reset is approved, the cutover work list for the old bank is empty, and no Judge0 budget is spent on old questions.
- **Census (GR-97).** Run it **before** (to archive what the old bank held) and **after** (expected: every row `status = RETIRED`, `servable = false` because of the QP-G96 D96-06 fix, and summary `servable 0`).
- **Learner progress views** (TESTED LOCALLY):
  - `/api/code/profile/` returns the same recent submissions before and after (byte-identical JSON).
  - `recompute_mastery` gives identical `UserTopicMastery` before and after.
  - Opening or submitting a retired problem from history returns 409.
  - Onboarding's "I know this topic" path finds no candidate question (it excludes RETIRED), so it marks nothing.
- **Elo / Glicko / IRT.** Learner ratings and histories are unchanged. The retired questions' `QuestionSkill` rows and `base_difficulty` remain as history.
- **Badges and streaks.** Unaffected. They are user-keyed and derived from submissions, which are kept.
- **Judge0.** Not used by the reset.

## 8. Verification with expected outputs

Run after step 6. Compare with the saved BEFORE output (`reset_00`).

| Check | Expected |
|---|---|
| I1, I2 | identical to BEFORE |
| I3 | a single row `RETIRED` (plus `UNVERIFIED`, or `ORACLE_VERIFIED` for questions not demoted) |
| I4 | `to_retire = 0` |
| **I5** (users, submissions, eligible submissions, mastery, learner skill, Glicko, question skill, recommendation logs, coach logs, profiles, badges, topics, portals) | **identical counts** |
| **I7** digests: submissions, mastery, learner skill, Glicko, question skill, recommendation logs, coach logs, profiles, badges, **and question content** | **identical**: no learner byte and no question-content byte changed |
| I6 | identical, except `pre_images` +N, `remediation_actions` +N (+ demotions), `remediation_batches` +slices |
| I8 | every submission now under `RETIRED`; the same total and the same learners |
| V1 not_retired | 0 |
| V2 still_servable | 0 |
| V3 eligible | 0 |
| V4 status_transitions / questions / duplicates | N / N / 0 |
| V5 batches / frozen / pre_images | S / S / N |
| V6 still_trusted | 0 if demoted, else I4 `trusted` |
| V7 with_question / orphaned | I5 `submissions_with_question` / 0 |

Here N is I4 `to_retire` from BEFORE, and S is the number of slices.

## 9. Local rehearsal (TESTED LOCALLY: synthetic data, not production evidence)

**Setup.**
- Scratch module `test_g96d_bank_reset_rehearsal.py` (session scratchpad `g96/d_work/reset/`, never committed).
- Run from `wt-qpg96/backend/LearnLM` with the suite's isolation plugin and root guard: `TEST_POSTGRES_DB=test_learnlm_g96_dreset TEST_POSTGRES_PORT=5434 G96D_OUT=… G96D_SQL=docs/release/qpg96_sql python -m pytest -q -p no:cacheprovider -p conftest --create-db -c pytest.ini --rootdir . …`
- Databases:
  - PG 17.11, 5434, `test_test_learnlm_g96_dreset`: **1 passed**;
  - PG 15, 5432, `test_test_learnlm_g96_dreset15`: **1 passed**.
- The same verification results on both servers. Digests differ between servers only because timestamps differ; before equals after on each.

**Data**
- Seven legacy-shaped questions:

  | Id | Shape |
  |---|---|
  | 96201 | DRAFT |
  | 96202 | PENDING_REVIEW |
  | 96203 | PUBLISHED/UNVERIFIED |
  | 96204 | PUBLISHED/ORACLE_VERIFIED, with a reference, 4 Oracle runs and a promoted legacy approval |
  | 96205 | placeholder |
  | 96206 | already RETIRED |
  | 96207 | LLM-tagged suite |

- Learner data, from 3 learners and 1 staff operator:
  - 12 submissions (one adaptive-eligible);
  - topic mastery, learner topic skill, a Glicko snapshot, question skill;
  - recommendation logs, coach logs, coding profiles (Elo, streaks), a badge.
- Two topics in one portal.

**Procedure** (exactly §4 with `--local`). Slices of 3, so two batches `qpg96-bank-reset-0001/0002`; then demotion of 96204 in its own batch.

**Results**

| | BEFORE | AFTER |
|---|---|---|
| I3 status × trust | DRAFT 3, PENDING_REVIEW 1, PUBLISHED/ORACLE_VERIFIED 1, PUBLISHED/UNVERIFIED 1, RETIRED 1 | **RETIRED/UNVERIFIED 7** |
| I4 to_retire / trusted | 6 / 1 | 0 / 0 |
| I5 learner and platform counts | users 4, code_submissions 12, submissions_with_question 12, adaptive_eligible 1, topic_mastery 3, learner_topic_skill 3, glicko 1, question_skill 1, recommendation_logs 3, coach_logs 3, coding_profiles 3, user_badges 1, topics 2, portals 1 | **identical** |
| I7 digests (9 learner tables + question content) | e.g. code_submissions `35747d75…`, topic_mastery `c4118360…`, question_content `254da9b4…` | **identical** |
| I6 pipeline evidence | approvals 1, oracle 4, references 1, pre_images 0, remediation_actions 0, batches 0 | approvals 1, oracle 4, references 1 (**unchanged**); pre_images **6**, remediation_actions **7** (6 transitions + 1 demotion), batches **2** |
| I8 submissions by status | DRAFT 3, PUBLISHED/ORACLE_VERIFIED 3, PUBLISHED/UNVERIFIED 3, RETIRED 3 (3 learners each) | RETIRED 12, 3 learners |
| V1–V7 | — | 0 · 0 · 0 · 6/6/0 · 2/2/6 · 0 · 12/0 |

**Probes**

| Probe | Result |
|---|---|
| `DELETE FROM groups_question WHERE id = 96201`; `DELETE FROM groups_question` | **REFUSED** (trigger) |
| `question.delete()`; `Question.objects.all().delete()` | **REFUSED** (`QuestionDeletionRefused`) |
| deleting a topic with questions | **REFUSED** (`ProtectedError`) |
| demotion after retirement, same batch | OK |
| second driver run | nothing captured, nothing written |
| `preimage_rollback --allow-divergence` on a reset batch | **REFUSED**: questions are RETIRED (withdrawn for good) |
| `/api/code/profile/` before vs after | identical JSON (4 recent submissions) |
| `recompute_mastery` before vs after | identical mastery rows |
| `/api/code/next/?topic=…` before → after | a legacy question served → `completed … mastery_percentage 100.0, next_problem null` |
| submit to a retired id | **409** |

**What it does not show:**
- production sizes, timings and Neon role behaviour;
- concurrency under real traffic;
- anything on Neon.

## 10. Options considered and rejected

| Option | Verdict | Why |
|---|---|---|
| **Literal DELETE** of questions (and pipeline rows) | **Rejected** | On `main` the ORM cascades into submissions, coach logs, Glicko history and references (§2.1). On the release, the trigger, PROTECT foreign keys and append-only triggers refuse it (§2.2). It would also erase the audit history the owner wants kept. |
| **FK change migration** (e.g. `CodeSubmission.question` → SET_NULL, then delete) | **Rejected; not proposed for implementation** | It strips every learner submission of its question, so history, mastery recompute (which joins `question__topic`), Glicko/QuestionSkill and coach logs lose their meaning. It would need the same change on about 19 foreign keys, including every partition of the partitioned submissions table, and disabling append-only triggers on evidence tables. An irreversible data-loss migration to achieve what status already achieves. If ever reconsidered, it would be a new migration `0070+`, coordinated with the lead (Agent C owns 0069). |
| **Archive-schema move** (move rows to `archive.groups_question`) | **Rejected** | Every foreign key, including those on submission partitions, would have to be re-pointed across schemas. Django models cannot follow. Every learner view joining the question breaks. Large DDL locks on production. |
| **BLOCKED** instead of RETIRED | Not available | BLOCKED has no inbound edge (`STATUS_TRANSITIONS`); its only way out is RETIRED. |
| **Withdraw to PENDING_REVIEW** | Does not clear | DRAFT, PENDING_REVIEW and PUBLISHED are all served alike (`question_status.py` docstring); only RETIRED/BLOCKED withhold. |
| **Reversible serving switch, then RETIRED** (§6) | **Recommended addition** | The only reversible soak. Needs a reviewed code change and an owner flag decision. |
| **RETIRE through the reviewed writers** | **Recommended** | Preserves everything, audited per question, digest-bound, idempotent, proven locally. Terminal by design. |

## 11. Owner authorisation steps (each separately, in writing)

| # | Decision / authorisation |
|---|---|
| R1 | Accept the meaning: "clear" = **retire, never delete**; pipeline data kept as inert history. |
| R2 | Sequencing against D6 and the new bank (§7): reset only after new canonical questions are live, **or** accept an empty-content period, plus a fix for the empty-bank "mastery 100%" message. |
| R3 | Whether to build the reversible soak (serving switch) first (§6). |
| R4 | Whether to demote the legacy-trusted questions (step 6). |
| R5 | Build and review the production driver (§5.2), with per-person aliases and logging. |
| R6 | Neon-branch rehearsal of §4 (NOT RUN). |
| R7 | PITR point, maintenance window and learner announcement. |
| R8 | Production execution of steps 2–8, by named people with personal logins. |

Nothing in this plan has been run against Neon or production. **Production reset: NOT PERFORMED.**
