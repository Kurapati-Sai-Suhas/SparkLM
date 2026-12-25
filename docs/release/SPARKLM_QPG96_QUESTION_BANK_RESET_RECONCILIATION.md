# SparkLM QP-G96: question-bank reset and fresh-bank reconciliation (Option A)

**Date:** 2026-12-25. **Author:** QP-G96 lead. **Status: ANALYSIS ONLY. Nothing was executed.** No production reset, retirement, deletion, archival or reseed was performed. Nothing connected to Neon.

**Sources:**
- `SPARKLM_QPG96_PRODUCTION_QUESTION_BANK_RESET_PLAN.md` (Agent D; locally rehearsed);
- `SPARKLM_QPG96_PRODUCTION_RESEED_DECISION_REPORT.md`;
- the release code at `9ea2795`, cited by file and line.

Evidence labels: TESTED LOCALLY · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN.

---

## 1. The two statements, and why they only seem to conflict

**The owner's decision (Option A):** "Clear the existing question-bank data and associated question-pipeline records while retaining users, learner submissions, progress, audit history and unrelated platform data. Then populate a fresh canonical question bank."

**The QP-G96 reports:** "Reseed: NOT REQUIRED. Reset: retire, never delete. Production execution: NOT AUTHORIZED."

**Reconciliation.**

- **"Reseed" in the reports is narrow.** It means a wipe-and-reinsert, or a bulk LLM regeneration, of the *old* bank. That is the legacy `reseed_questions` / `seed_data` / `bulk_seed` / `restore_questions` / `cleanup_question_bank` family, which the release deletes.
- **"Reseed not required" does not mean "no fresh bank".** Populating a fresh canonical bank, the second half of Option A, is still required. Without it learners have nothing to practise once the old bank is withdrawn. It is planned for QP-G97, and it happens through the canonical authoring chain, not as a bulk reseed.
- **"Retire, never delete" is how the release implements "clear".** Retired questions disappear from every learner path. Their rows stay as inert history, because:
  - learner submissions, progress and audit history point at them;
  - the release database refuses to delete them.

**Where this differs materially from Option A** (owner decision required, §7):
1. The old questions are **retired, not physically removed**. Their rows remain, never served.
2. The associated pipeline records are **kept as inert audit history, not cleared**. They are themselves audit history, and they are append-only.
3. The fresh bank should be **servable before** the old one is retired. Otherwise learners face an empty bank for a period.

## 2. The owner's nine questions

### Q1. Why is reseeding considered unnecessary?

Because no defect needs a bulk rewrite of the old bank, and every route that does help works one question at a time. The reseed decision report covers this in §1–§2.

- **Regeneration makes more unverified content.** Bulk LLM regeneration produces more unverified expected outputs. That is the GR-86 failure the release retired.
- **A bulk rewrite saves no work.** Every new or regenerated question still needs the full chain: gate → technical review → educational review → third-person approval → Judge0 certification.
- **It is destructive on production today.** On `main` (leaf 0054), wiping questions cascades through the ORM into learner submissions, coach logs, Glicko history and references (`main:groups/models.py`; reset plan §2.1).
- **It is impossible on the release.** The release database refuses it (§2.2 of the reset plan; TESTED LOCALLY).

What *is* necessary is a **fresh canonical bank**, built through the chain (Q6). That is new content with new identifiers, not a reseed of old rows.

### Q2. What does retiring an existing question actually do?

Through the reviewed writers, per question (reset plan §4–§5):

1. **`preimage_capture`** records the question's current state, and **freezes** the batch. The frozen `state_digest` binds the next step.
2. **`question_status --to RETIRED --digest <frozen digest>`** writes **only the `status` column**, plus one append-only `STATUS_TRANSITION` remediation action. It refuses if the live state no longer matches the digest.
3. **Optional:** `question_demote` withdraws legacy trust from the six `ORACLE_VERIFIED` questions.

**RETIRED is terminal:**
- it has no outgoing transition (`Question.STATUS_TRANSITIONS`);
- `preimage_rollback` refuses to un-retire;
- promotion and activation refuse RETIRED.

The question's content, test cases and history are not changed.

### Q3. Does retirement keep old questions out of learner serving?

**Yes.**

- **One rule.** `coding_views.NOT_SERVABLE_STATUSES = (RETIRED, BLOCKED)` (`coding_views.py:121`) is applied inside `_servable_questions()` (`:150`). Every serving and grading path derives from that one predicate:
  - recommendation and next-problem;
  - direct-id run and submit, which answer **409**;
  - onboarding, the agent and the serializers;
  - canonical serving (`canonical_serving.py:644`) and readiness (`question_readiness.py:490`);
  - the census's `servable` field (D96-06).
- **TESTED LOCALLY** (reset plan §9):
  - after retirement, the next-problem endpoint offers nothing;
  - submitting to a retired id returns 409;
  - a learner's profile still lists their past submissions, byte-identical.
- **Caveat.** Staff tools and raw table counts still show the retired rows unless they filter on `status`.

### Q4. Are old versions, test cases, bindings, certifications and approvals retained?

**Yes, all of them, unchanged and inert:**
- hidden test cases (on the question row);
- reference solutions and Oracle executions;
- quality runs and question reviews;
- approvals (append-only);
- versions, artifacts and their bindings (`QuestionVersionArtifact`);
- certification evidence, language certifications and activations;
- the Judge0 ledger (append-only);
- the reseed ledger.

The reset **appends** one pre-image and one `STATUS_TRANSITION` per retired question.

Production today (leaf 0054) has no version, certification, activation or ledger tables at all. They arrive with migrations 0055–0069, and for the old bank they stay empty unless the legacy cutover runs.

### Q5. Can retired records affect new identifiers, versioning or activation?

**No.**

| Concern | Why it cannot collide | Code |
|---|---|---|
| Question ids | Auto-increment primary keys. Rows are never deleted, so ids are never reused; new questions get new ids | `0055` delete trigger; `Question.delete()` refuses |
| Titles | `Question.title` is not unique, so a new question may reuse an old title | `models.py` (`title = CharField(max_length=255)`) |
| Versions | Numbered per question (`UniqueConstraint(question, number)`), so each new question has its own chain | `models.py:3116` |
| Artifacts | Content-addressed (`Artifact.digest` unique). The writer uses `get_or_create`, so identical content is shared, never duplicated or rejected | `models.py:3061`; `question_versions.py:236, 446` |
| References | At most one active per question and language | `models.py:932` |
| Activation | Promotion and activation refuse RETIRED. A returning question must be a **new** question through the chain | reset plan §5.1 |
| Topics and portals | Unique names, **kept**, so new questions attach to the existing topics | `models.py:257, 274` |

One intended interaction: topic-level mastery keeps counting the old submissions, because Option A retains progress.

### Q6. Is a fresh canonical bank already present?

**No.**
- Production has **0** canonical (versioned, certified, activated) questions, and its schema is at leaf 0054, which has no version tables.
- The only canonical question certified on real Judge0 is the canary. That ran on a **local non-production database**, and it is not production certification.

The fresh bank must be built through the full chain:
1. authoring and references;
2. Oracle;
3. the quality gate;
4. technical review;
5. educational review;
6. approval by a third person;
7. Judge0 certification in five languages (paid; separate authorisation);
8. activation;
9. **D6**: turning `SPARKLM_CANONICAL_SERVING` ON.

None of this has started. It is QP-G97 scope, and it depends on the release being deployed, grants, per-person logins and three named staff identities (roadmap).

### Q7. Can retirement plus fresh canonical imports give a clean production state without deletion?

**Yes, for everything a learner sees and everything the pipeline acts on.**
- Once D6 is on, only active canonical questions are served.
- Retired rows are excluded from every serving, grading, recommendation and readiness path, and they can never be promoted or activated again.

**What it does not give is an empty table.** The old rows remain, inert, and staff tools and raw counts show them unless filtered by status. That is the price of keeping learner history and the audit trail intact. It is also what Option A itself asks to retain.

### Q8. Which retained learner records need the historical question references?

| Record | Reference | What breaks without the question row |
|---|---|---|
| `groups_codesubmission` | `question` (PROTECT, nullable), `question_version` | Submission history and the profile view (titles). `recompute_mastery` groups by `question__topic_id` (`recompute_mastery.py:54`), so orphaned submissions drop out of mastery. Streak and counter rebuilds too |
| `groups_agenticcoachlog` | `question` | Coach history |
| `groups_glickosnapshot` | `question`, `topic` | Rating history |
| `groups_questionskill` | `question` (one-to-one) | Item-difficulty history |
| `groups_executionfailure` | `question_id` (plain integer) | Diagnostics lose their subject |
| `groups_recommendationlog` | `problem_id` (plain string), `recommended_topic` | Recommendation history lists ids that no longer resolve |
| `groups_usertopicmastery`, `groups_learnertopicskill` | topic only | Need the **topics** kept, not the questions |
| `groups_usercodingprofile`, badges, sessions | user only | Unaffected |

### Q9. What is the safest strategy for auditability and referential integrity?

1. **Retire through the reviewed writers.** Each retirement is digest-bound, audited per question, idempotent and terminal.
2. **Keep every foreign key PROTECT.**
3. **Sequence it** after the fresh canonical bank is servable.
4. **Optionally soak first.** Precede it with a **reversible withholding soak**: a serving switch that hides the old bank without writing anything. This is a code change, and it needs review.
5. **Take the usual precautions:**
   - a Neon PITR point immediately before;
   - a census before and after, as the archival record of what the old bank held;
   - a full Neon-branch rehearsal first.

## 3. Every affected data category

| Data category | Proposed action | Reason | Effect on learners | Reversible? |
|---|---|---|---|---|
| Old-bank questions (`groups_question`; 2,926 as of the last census, incl. 1,137 placeholders) | **Retire** (status only) | All foreign keys are PROTECT; learner history points here; the database refuses deletion | No longer served; opening one from history returns 409; history still listed | Not in the app (terminal by design). Only a PITR restore, which also discards later learner writes. A withholding soak before retirement is fully reversible |
| The six legacy-trusted questions (`ORACLE_VERIFIED`) | Retire; **optionally demote** trust (R4) | Trust must not survive on withdrawn content | As above | Demotion is audited; re-trusting needs the full chain |
| Question content: statement, starter code, hidden test cases, signatures | Keep unchanged (inert) | Pre-images and audit refer to it; trusted content is protected | None (not served) | Nothing changes |
| Reference solutions, Oracle executions | Keep (inert) | Append-only evidence | None | Nothing changes |
| Quality runs, question reviews, approvals | Keep (inert) | Append-only; the audit history Option A keeps | None | Nothing changes |
| Versions, artifacts, bindings, certifications, language certifications, activations | Keep (inert); none exist for the old bank on production today | Append-only; PROTECT | None | Nothing changes |
| Judge0 ledger | Keep | Append-only billing evidence | None | Nothing changes |
| Pre-images, remediation actions, batches | **Append** one pre-image and one `STATUS_TRANSITION` per question | The audit of the reset itself | None | Append-only |
| Reseed ledger, remediation batches in flight | Finish or abandon open batches first (inventory I9) | Do not retire mid-batch | None | — |
| Learner submissions (`groups_codesubmission`, partitioned) | **Untouched** | Option A retains them | None; history intact | Nothing changes |
| Coach logs, Glicko snapshots, question skill | Untouched | History | None; the retired items' ratings stop moving | Nothing changes |
| Topic mastery, learner topic skill, recommendation logs | Untouched | Progress is retained | None. `recompute_mastery` gives identical rows (TESTED LOCALLY) | Nothing changes |
| Profiles (Elo, streaks), badges, sessions | Untouched | User-keyed | None | Nothing changes |
| Topics and portals | **Keep** | Deleting them cascades into learner progress; new questions attach to them | None | Nothing changes |
| Execution failures | Untouched | Diagnostics | None | Nothing changes |
| Fresh canonical bank | **Create** through the full chain (QP-G97) | Learners need content | New practice content once D6 is on | Each new question can itself be retired later |
| Users and unrelated platform data | Untouched | Out of scope | None | Nothing changes |

## 4. The four strategies compared

| | Physical deletion | Soft retirement | Archival (move rows elsewhere) | Fresh canonical import, new identifiers |
|---|---|---|---|---|
| **What it does** | Removes question rows and pipeline records | Sets `status = RETIRED` per question; rows stay | Moves rows to an archive schema or table | Adds new questions through the chain; does not touch old rows |
| **Learner submissions and progress** | **Destroyed** on `main` (ORM cascade). On the release it is only possible by first changing about 19 foreign keys to SET NULL, which strips submissions of their question and drops them from mastery | **Kept, intact** | Every foreign key, including each submission partition, must be re-pointed across schemas; Django cannot follow | Unaffected |
| **Audit trail** | Erased (append-only triggers would have to be disabled) | **Kept**, plus a per-question retirement audit | Split across schemas; fragile | New audit per new question |
| **Referential integrity** | Broken or nulled | **Preserved** (PROTECT) | At risk during the move | Preserved |
| **Possible on the release** | Refused by the database: delete trigger, PROTECT, append-only triggers | **Yes**, locally rehearsed on PG 15 and 17.11 | Only with heavy DDL and locks on production | Yes, once deployed |
| **Reversibility** | PITR only | PITR only (terminal); reversible if preceded by a withholding soak | Complex | Each question can be retired later |
| **Gives the clean learner-facing outcome** | Yes, with irreversible data loss | **Yes**, with fresh content | Yes, at high risk | Only together with retirement or withholding |
| **Verdict** | **Rejected** | **Recommended** for the old bank | **Rejected** | **Required**: the second half of Option A |

## 5. Recommendation: Option A, implemented as "retire the old bank + build a fresh canonical bank"

1. **Deploy the release** through the runbook: PITR, then a manual migration to 0069, grants, REVOKEs, validation, merge. The RETIRED status exists only from migration 0055.
2. **Archive the old bank's content record** with the read-only census.
3. **Build the fresh canonical bank** to an agreed minimum coverage per topic. Certify on Judge0 (paid; separate authorisation) and activate. Then take the **D6** decision to switch canonical serving on.
4. **Optional:** a reversible withholding soak of the old bank, for an agreed period. This is a new code change, and it needs review.
5. **Retire the old bank** with the reviewed driver. Precede it with a Neon-branch rehearsal, a PITR point, an announced window and optional demotion of the six trusted questions.
6. **Verify** with the inventory and verify SQL and the census, then run a smoke test.

**If the owner wants the old bank withdrawn before a fresh bank exists,** accept an empty-content period. In that case, first fix the misleading empty-bank message ("You have solved all available problems … mastery 100%"); that is a code change.

## 6. What stays unauthorised

- Any production reset, retirement, deletion, archival or reseed.
- Any Neon access.
- Any paid Judge0 operation.
- Enabling `SPARKLM_CANONICAL_SERVING` (D6).

## 7. Owner decisions (these differ materially from the literal Option A)

**Decided by the owner on 2026-12-25: "Retire + fresh bank first".** In the owner's words: "Retire the old question bank only after the fresh canonical bank is ready and eligible for serving. Preserve historical records."

This is a **planning decision, not approval to execute**. Production retirement and deletion remain unauthorised, and every step in the roadmap still needs its own authorisation.

| # | Decision | Recommended | Owner decision (2026-12-25) | Maps to |
|---|---|---|---|---|
| D-A1 | "Clear" the old bank means **retire** (rows kept, never served), not physical deletion | Accept | **Accepted** | Reset plan R1 |
| D-A2 | The associated pipeline records are **kept as inert audit history**, not cleared | Accept | **Accepted** | R1 |
| D-A3 | Sequencing: the fresh canonical bank is servable (D6) **before** the old bank is retired; otherwise accept an empty period and fix the message | New bank first | **Accepted: the fresh bank first**; no empty period | R2 |
| D-A4 | Build the reversible withholding soak first | Yes (small, reviewed code change) | **Accepted** (code change for a later milestone, with review) | R3 |
| D-A5 | Demote the six legacy-trusted questions when they are retired | Yes | **Accepted** | R4 |
| D-A6 | Minimum coverage of the fresh bank before the switch (questions per topic and language) | Owner sets it | **Open**: decided later | new |

**Consequences for the plan:**
- **Retirement waits for the fresh bank.** The old bank's retirement (roadmap P8) cannot start until the fresh canonical bank is certified, activated and eligible for serving (P7), and D6 is decided (P9).
- **No empty-content period** is planned, so the empty-bank message fix is not on the critical path.
- **The withholding switch is built first** (D-A4), as a reviewed code change, and soaks before any retirement.
- **The six legacy-trusted questions** are demoted in the same batches as their retirement (D-A5).

Physical deletion would need its own design: a new destructive migration (0070+), disabled append-only triggers, and accepted loss of history meaning. It conflicts with retaining submissions, progress and audit history, so it is not recommended.

**Production reset: NOT PERFORMED.**
