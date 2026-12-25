# Legacy approval cutover (GR-130, GR-115) — PLAN, NOT EXECUTED

**Status:** plan only (QP-G94 Agent D). Nothing here has been run against production, and no production data was read to write it. Every step marked **[AUTH]** needs its own owner authorization when it is run.

**Principle:** the cutover is **non-destructive**. No approval, review, quality run, Oracle execution, pre-image, remediation action or question row is updated or deleted. Every legacy approval and its history stay exactly as they are (the append-only triggers would refuse a rewrite anyway). New evidence is **appended** next to the old evidence, bound to an exact `QuestionVersion`.

## 1. Why a cutover is needed

Since GR-115 (QP-G90), every approval, technical review and quality run binds the exact `QuestionVersion` it judged (`question_version_id`). Approvals recorded on production before that have `question_version_id IS NULL`. Promotion and publication refuse such an approval (fail-closed). Nothing already published is withdrawn: a refusal only stops a *new* promotion or publication.

So a legacy approval is kept as **history**, but it cannot carry a question further. To move a question forward, its live content is snapshotted as a version and the chain is re-run on that version.

## 2. Prerequisites (all must be true before §5)

| # | Prerequisite | Where |
|---|---|---|
| P1 | Migrations through the release leaf are applied (0055–0068 at QP-G94). | deployment runbook §4 |
| P2 | Roles and grants from `docs/PRODUCTION_ROLES_AND_GRANTS.md` exist and pass the post-grant validation (§6 of that document). | [AUTH] |
| P3 | `question_versions --apply`, `version_record_canonical` and `educational_review_record` have a production role gate instead of the current blanket production refusal. **Done (QP-G95, GR-155):** all three, and `certify_language`, pass `ops.gate_canonical_writer`; `question_versions --apply` needs `--operator` on production. Production still needs the roles (PRODUCTION_ROLES_AND_GRANTS §4) and owner authorization. | done locally; roles + authorization |
| P4 | The version writer assigns its actor by id (patch P1, finding D-F1). Without it, writing a version through any alias other than `default` fails. **Done** (verified QP-G96, D96-07): `groups/question_versions.py` writes `created_by_id=getattr(created_by, "pk", None)` in both `snapshot_legacy` and `record_canonical`. | done in code |
| P5 | Three distinct people with their own logins: technical reviewer, educational reviewer, approver (owner policy QP-G94, GR-153). Per-person logins per `docs/OPERATOR_IDENTITY.md`. | owner |
| P6 | A Neon branch rehearsal of this whole plan on a copy of production (deployment runbook §2). | [AUTH] |

## 3. Categories

Each question is in exactly one category. Precedence: D before A before B before C.

| Cat. | Definition | Action |
|---|---|---|
| **A — Published** | `status = 'PUBLISHED'` and `trust_state = 'UNVERIFIED'` | **None required.** It stays published and is served as before. Optionally re-chain it later (§5) to gain a versioned approval. |
| **B — Legacy-approved, in flight** | not PUBLISHED / RETIRED / BLOCKED, `trust_state = 'UNVERIFIED'`, and at least one approval with `question_version_id IS NULL` | Re-chain (§5). The legacy approval stays as history; it is never reused. |
| **C — Awaiting versioned review** | not PUBLISHED / RETIRED / BLOCKED, `trust_state = 'UNVERIFIED'`, no approval at all, or only version-bound approvals that have not completed | Run the chain (§5) from the step it has reached. |
| **D — Legacy-trusted** | `trust_state = 'ORACLE_VERIFIED'` with no version-bound promoted approval. At the QP-G93 census these were **six** questions (Python only). | **Owner decision per question** (§4). No action by default. |

RETIRED and BLOCKED questions are out of scope (they are never activated or published again).

## 4. The legacy-trusted questions (category D) — owner decisions

These questions are `ORACLE_VERIFIED` on legacy evidence. Their answers already count for the learner model. Options:

1. **Keep as-is (recommended default).** Nothing changes. They stay published and trusted, and the trust report labels them as legacy trust. Their approvals stay `question_version = NULL`. Revisit when canonical conversion (the S11 route) exists.
2. **Re-chain without demotion.** Snapshot the live content and record a version-bound gate, reviews and approval as *additional* evidence. Promotion is not needed (the question is already verified), so trust never lapses. This gives the question a versioned audit trail without changing behaviour. [ASSUMPTION: `question_approve` accepts a question that is already ORACLE_VERIFIED; verify on the branch rehearsal before relying on it.]
3. **Demote, then re-chain.** `question_demote` (learnlm_promote_rw) → full §5 chain → promote. Trust lapses between demotion and re-promotion: submissions in that window stop updating the learner model.
4. **Convert to canonical** (spec + bindings, then the canonical chain with activation). Not available: S11 is not built.

The decision is recorded per question id, with its reason, before any step runs.

## 5. Per-question command sequence

Run one question at a time. Run every command first **without** its write flag (dry run) and read the plan. Each command runs on the alias of the role named, as the person named. `<Q>` is the question id. `<V>` is the version id that step 1 prints.

| Step | Command (production form) | Alias / role | Person |
|---|---|---|---|
| 0 | `question_trust_report --version <V>` (after step 1) and the §6 SELECTs for this `<Q>` | the read-only `census` alias (CENSUS_*, QP-G96), `learnlm_census_ro`; never `default` | anyone |
| 1 | **Snapshot:** `question_versions --question <Q> --alias version` then `--apply --operator <author>` (`--operator` is required with `--apply` on every database since QP-G96, GR-199) | `learnlm_version_rw` | author |
| 2 | **Quality gate v3:** `quality_gate --question <Q> --runner judge0 --max-submissions <N> --alias oracle` (preview), then `--record --confirm` | `learnlm_oracle_rw` | author |
| 3 | **Technical review:** `question_review --question <Q> --quality-run <R> --alias approve` (prints the digest), then `question_review_record --question <Q> --quality-run <R> --digest <D> --decision accept --confirm --alias approve` | `learnlm_approve_rw` | **technical reviewer** |
| 4 | **Educational review:** `educational_review_record --version <V> --decision accept --rubric <file> --confirm --alias educate` | `learnlm_educate_rw` | **educational reviewer** (≠ step 3) |
| 5 | **Approve:** `question_approve --question <Q> --quality-run <R> --review <RV> --digest <D> --confirm --alias approve` | `learnlm_approve_rw` | **approver** (≠ steps 3 and 4) |
| 6 | **Activate** (canonical versions only): `activate_version --version <V> --reason "…" --apply --confirm --alias activate`. A legacy snapshot is **not** activated: `activate_version` refuses a `LEGACY_SNAPSHOT` version, and the legacy columns are already the served content. | `learnlm_activate_rw` | approver or owner |
| 7 | **Promote:** `question_promote --question <Q> --confirm --alias promote` (`--version <V>` for a canonical version) | `learnlm_promote_rw` | approver |
| 8 | **Publish:** capture + freeze a pre-image batch (`preimage_capture`, `learnlm_preimage_rw`), then `question_status --batch <K> --question <Q> --to PUBLISHED --digest <live digest> --reason "…" --apply --confirm --alias status` | `learnlm_status_rw` | approver |

Notes:
- Category B and C start at step 1. Step 1 is idempotent: if the live content already has a version, no new row is written.
- Step 2 bills Judge0 submissions. Use the exact budget the preview prints; never re-run blindly (the Judge0 ledger refuses to start a second run while an unfinished one holds possibly-billed submissions).
- Steps 3–5 enforce reviewer ≠ approver and the three-person rule in code. With operator identity enforced (GR-106), they hold between **logins**, not only between recorded accounts.
- An educational **REJECT** or **REVISE** at step 4 stops the question. Only new content, reviewed again, resolves it. A post-publication educational REJECT is a manual withdrawal (owner decision), not an automatic one.
- If any step refuses, stop and read the refusal. Nothing is written on a refusal. Do not "work around" a refusal with another role.

## 6. Read-only sizing SELECTs

Run on the Neon **branch** first, then (if authorized) on production, as the read-only census login through the `census` alias (`docs/HISTORICAL_CENSUS_RUNBOOK.md` §5: `default_transaction_read_only = on`, `statement_timeout`), after the release migration. A wider read-only sizing set (categories with stale-evidence, wrapper and per-language certification columns) is in `docs/release/SPARKLM_QPG96_LEGACY_CENSUS_AND_CUTOVER_PLAN.md` §3. Every statement is a plain SELECT (ACCESS SHARE only).

```sql
-- 6.1 Overview: questions by status and trust
SELECT status, trust_state, count(*) AS questions
FROM groups_question GROUP BY 1, 2 ORDER BY 1, 2;

-- 6.2 Category D: legacy-trusted (expected: 6 at the QP-G93 census)
SELECT q.id, q.status, q.verified_language
FROM groups_question q
WHERE q.trust_state = 'ORACLE_VERIFIED'
  AND NOT EXISTS (SELECT 1 FROM groups_questionapproval a
                  WHERE a.question_id = q.id
                    AND a.question_version_id IS NOT NULL
                    AND a.promoted_at IS NOT NULL)
ORDER BY q.id;

-- 6.3 Category A: published, not trusted
SELECT count(*) FROM groups_question
WHERE status = 'PUBLISHED' AND trust_state = 'UNVERIFIED';

-- 6.4 Category B: legacy-approved, in flight
SELECT q.id, q.status, count(a.id) AS legacy_approvals,
       max(a.approved_at) AS last_approved
FROM groups_question q
JOIN groups_questionapproval a ON a.question_id = q.id
WHERE q.status NOT IN ('PUBLISHED', 'RETIRED', 'BLOCKED')
  AND q.trust_state = 'UNVERIFIED'
  AND a.question_version_id IS NULL
GROUP BY q.id, q.status ORDER BY q.id;

-- 6.5 Category C: awaiting versioned review (no legacy approval)
SELECT q.id, q.status,
       EXISTS (SELECT 1 FROM groups_questionversion v
               WHERE v.question_id = q.id) AS has_version,
       EXISTS (SELECT 1 FROM groups_qualityrun r
               WHERE r.question_id = q.id
                 AND r.question_version_id IS NOT NULL) AS has_versioned_run,
       EXISTS (SELECT 1 FROM groups_questionreview w
               WHERE w.question_id = q.id
                 AND w.question_version_id IS NOT NULL) AS has_versioned_review
FROM groups_question q
WHERE q.status NOT IN ('PUBLISHED', 'RETIRED', 'BLOCKED')
  AND q.trust_state = 'UNVERIFIED'
  AND NOT EXISTS (SELECT 1 FROM groups_questionapproval a
                  WHERE a.question_id = q.id
                    AND a.question_version_id IS NULL)
ORDER BY q.id;

-- 6.6 Evidence that stays as history (counts only; never rewritten)
SELECT 'approvals' AS kind, count(*) FILTER (WHERE question_version_id IS NULL) AS legacy,
       count(*) AS total FROM groups_questionapproval
UNION ALL
SELECT 'reviews', count(*) FILTER (WHERE question_version_id IS NULL), count(*)
FROM groups_questionreview
UNION ALL
SELECT 'quality_runs', count(*) FILTER (WHERE question_version_id IS NULL), count(*)
FROM groups_qualityrun;

-- 6.7 Questions already carrying a version or an activation
SELECT count(DISTINCT question_id) AS versioned FROM groups_questionversion;
SELECT count(DISTINCT question_id) AS activated FROM groups_versionactivation;
```

[TEST] These eight statements are executed, exactly as written here, by `groups/test_qpg94_grants_cutover.py` on the release schema (PG 15 and 17.11): through a non-superuser login holding only SELECT on the six tables, inside a `READ ONLY` transaction. A missing column on the Neon branch therefore means the branch is not at the release leaf: stop.

Record each result (date, database, role, row counts, question ids). Categories B, C and D are the work list. Category A needs no work.

## 7. Verification after each question

- `question_trust_report --version <V>` shows the chain complete and the labels expected for this point.
- §6.4 / §6.5 no longer list `<Q>` once it is published (or the step it reached is recorded).
- §6.6 legacy counts are **unchanged**: legacy history was not touched.

## 8. Rollback

There is nothing to roll back in the data model. Every step appends. A wrong step is superseded by a new record, never edited:
- a wrong approval is superseded by a later approval;
- a wrong promotion is undone by `question_demote`;
- a wrong publication is undone by a `question_status` transition.

Each of these is itself recorded. Never delete or update an evidence row, and never disable a trigger.
