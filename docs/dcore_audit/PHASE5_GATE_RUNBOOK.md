# D-core Phase 5 gate-closure runbook

**Status: nothing in this runbook has been executed against production.**

Every production step needs an authorised operator and your approval. Commands are written for that operator; this repository never runs them.

Each requirement is tagged with what closes it:

| Tag | Meaning |
|---|---|
| **CODE** | a change in this repository |
| **TEST** | a check that must run and pass |
| **OWNER DECISION** | your call |
| **PRODUCTION OPERATION** | an authorised operator acting on production |
| **EXTERNAL CAPACITY** | Judge0 quota or another paid resource |

Every requirement also names the evidence that proves it is done.

---

## 1. Review and release

### Commits under review

Branch `qp-dcore-phases-0-4`, which has no upstream: nothing is pushed. All six commits are local.

| Commit | Content |
|---|---|
| `ecbfee5` | QP-L1 language-complete readiness. Not on `origin/main` (local ref `b90f005`), so it rides in this PR. |
| `7ad5526` | D-core phases 0–1: safety hardening, execution provenance |
| `6affee0` | Phase 2: canonical model as pure code |
| `862ac4b` | Phase 3: versions, artifacts, derived trust |
| `43d6ba6` | Phase 4: read-only canonicalisation census |
| `e6f25cd` | Pre-PR audit hardening (migration 0058) |
| *(next)* | io_stream execution parity tests and these documents |

| Diff | Size |
|---|---|
| `b90f005..HEAD` (the PR) | 122 files, +23,984 / −3,271 |
| D-core only, `ecbfee5..HEAD` | 108 files, +19,318 / −3,126 |

**Before you review:**
- Run `git fetch origin`. The `origin/main` ref used above is local and was not refreshed.
- If `main` has moved, rebase on it and re-run every check below.

### Checks that must pass on the exact commit being merged

- **TEST:** full backend suite on a fresh test database: `pytest -q -p no:cacheprovider --create-db`.
- **TEST:** `makemigrations --check --dry-run` reports no changes.
- **TEST:** canonical parity, `groups/test_canonical_parity.py` and `groups/test_canonical_io_parity.py`, with **no** `BLOCKED` skips. If Windows Application Control blocks a binary, rerun on Linux.
- **TEST:** flake8 on changed files, no new findings against the baseline.
- **TEST:** writer scan, `groups/test_question_writer_guard.py`: zero unregistered Question or evidence writers.

### Reviewer checklist

1. Every migration (0055–0058) is additive. No `RunPython` rewrites existing rows.
2. No code path produces a learner verdict from a non-attributable provider status (`groups/execution_status.py`).
3. The trusted-content trigger (0058, F1) is understood. After deploy, the 6 trusted questions **cannot** have their graded content edited without demotion.
4. Derived trust (`groups/trust_derivation.py`) is **not** wired into serving. The legacy `Question.adaptive_eligible_for` still decides eligibility.
5. No secret appears in the diff.

**Evidence of completion:** the PR approved by you, with the check output attached for the merge commit.

**Tags:** TEST + OWNER DECISION.

> **Merging is a production operation.** Render's start command is `python manage.py migrate --noinput && … && daphne …`, and `render.yaml` sets no `autoDeploy` or `branch`, so the default branch is the likely auto-deploy target. Do not merge before §2 has been completed, or you have explicitly accepted that the deploy itself will migrate without a lock timeout.

## 2. Database release (migrations 0055–0058)

**Tags:** PRODUCTION OPERATION, after OWNER DECISION.

### Production facts (read-only, 2026-10-13/14)

- PostgreSQL 17.11, latest applied migration `0054`.
- Row counts:

  | Table | Rows |
  |---|---|
  | `groups_question` | 2,926 |
  | `groups_codesubmission` | 44, across 8 partitions |
  | `groups_oracleexecution` | 238 |

- **`lock_timeout = 0`**, so a waiting `ALTER` would queue forever.

### Why migrate before merging

The deploy's start command migrates with no lock timeout. Applying the migrations first, under a 5-second lock timeout, makes that automatic step a no-op.

The **old** code keeps working against the **new** schema, so the window between the migration and the merge is safe:
- new columns are nullable or carry a database default (0057 `source_class`, audit F11);
- the new triggers refuse only deletes, and edits to trusted content;
- the no-delete, trusted-content and lineage triggers don't affect any request path the deployed code uses.

### Procedure (operator machine, production credentials of a role that owns the schema)

```bash
# 0. Restore point: create a Neon branch of production (console or neonctl).
#    Record its name. This is the data-level rollback.

# 1. Read-only preflight, via the census role
python manage.py shell -c "from django.db import connection as c; cur=c.cursor(); cur.execute(\"select name from django_migrations where app='groups' order by id desc limit 1\"); print(cur.fetchone())"
#    Expect ('0054_contract_migration_action_class',). Anything else: STOP.
#    Check pg_stat_activity for transactions older than 60 s; wait until there are none.

# 2. Apply under a 5-second lock timeout (verified locally to reach Django's connections)
PGOPTIONS="-c lock_timeout=5s -c statement_timeout=120s" python manage.py migrate groups 0058 --noinput
#    Each migration is one transaction. On a lock timeout it rolls back cleanly;
#    wait for the blocker to finish and re-run the same command.

# 3. Post-migration verification (read-only)
python manage.py showmigrations groups | tail -6       # 0055–0058 all [X]
```

### Post-migration verification queries

Run these with the census role. Each states its expected result.

```sql
-- 1. Every trigger exists. Expect exactly these 18 names (2 existed before 0055).
SELECT array_agg(DISTINCT tgname ORDER BY tgname) FROM pg_trigger
 WHERE NOT tgisinternal AND tgname IN (
  'groups_question_no_delete_trg', 'groups_question_trusted_content_trg',
  'groups_oracleexecution_append_only_trg', 'groups_oracleexecution_ownership_trg',
  'groups_oracleexecution_version_question_trg',
  'groups_codesubmission_version_question_trg',
  'groups_runtimeidentity_append_only_trg', 'groups_runtimeobservation_append_only_trg',
  'groups_artifact_append_only_trg', 'groups_questionversion_append_only_trg',
  'groups_questionversionartifact_append_only_trg',
  'groups_certificationevidence_append_only_trg',
  'groups_adequacyreport_append_only_trg', 'groups_educationalreview_append_only_trg',
  'groups_questionversion_lineage_trg', 'groups_questionversion_complete_trg',
  'groups_questionversionartifact_declared_trg',
  'groups_certificationevidence_runtime_language_trg');   -- expect 18 elements

-- 2. The cross-link trigger is cloned on EVERY submission partition.
SELECT count(*) = count(t.oid) FROM pg_inherits i
  LEFT JOIN pg_trigger t ON t.tgrelid = i.inhrelid
   AND t.tgname = 'groups_codesubmission_version_question_trg'
 WHERE i.inhparent = 'groups_codesubmission'::regclass;      -- expect true

-- 3. Every CHECK constraint exists (expect 8 rows).
SELECT conname FROM pg_constraint WHERE conname IN (
  'runtime_identity_rapidapi_never_pinned', 'runtime_identity_pinned_requires_image',
  'runtime_identity_monitored_requires_policy_match',
  'artifact_digest_is_content_sha256', 'question_version_parent_iff_not_first',
  'adequacy_risk_tier_1_to_3', 'adequacy_mutant_counts_add_up',
  'submission_idempotency_completed_has_submission');

-- 4. No content or trust changed.
SELECT count(*) FROM groups_question;                                       -- still 2,926
SELECT count(*) FROM groups_question WHERE trust_state='ORACLE_VERIFIED';   -- still 6
SELECT count(*) FROM groups_questionversion;                                -- 0: nothing recorded
```

**Behavioural check (still read-only):** no write is attempted to prove a trigger works. Their behaviour is proven by `groups/test_dcore_audit_guards.py` on the same migration files. In production, the catalog queries above are the evidence.

**Evidence of completion:** the step 3 output and the query output, attached to the release record.

**Then:** merge and deploy the code (§1). The start command's `migrate` reports "No migrations to apply". The deploy log line confirms it.

## 3. Database privileges

**Tags:** PRODUCTION OPERATION + CODE (a role probe, following the existing `_preimage_ops` pattern).

### Least-privilege role `learnlm_version_rw`

Phase 5's only writer of versions and evidence. It follows the existing `learnlm_*_rw` convention.

```sql
CREATE ROLE learnlm_version_rw LOGIN PASSWORD '<set in the secret store, never here>';
GRANT CONNECT ON DATABASE neondb TO learnlm_version_rw;
GRANT USAGE ON SCHEMA public TO learnlm_version_rw;
GRANT SELECT ON groups_question, groups_referencesolution, groups_oracleexecution,
                groups_runtimeidentity, groups_runtimeobservation TO learnlm_version_rw;
GRANT SELECT, INSERT ON groups_questionversion, groups_questionversionartifact,
                        groups_artifact TO learnlm_version_rw;
-- The ids are IDENTITY columns: INSERT alone suffices, no sequence grant
-- (verified on a disposable PostgreSQL database: INSERT succeeds, UPDATE is denied).
-- No UPDATE, DELETE or TRUNCATE anywhere; no UPDATE on groups_question.
```

The CertificationEvidence, AdequacyReport and EducationalReview writers get separate roles of the same shape, each with `INSERT` on its own table only. They are created with the Phase 5 code that uses them.

**CODE:** add a `gate_write_privilege` probe for this role to `question_versions --apply` before it may run against production. Today that command refuses production outright.

### Revoking `TRUNCATE` from the application role (audit F12)

`TRUNCATE` bypasses row-level `BEFORE DELETE` triggers, including the no-delete trigger. The application never truncates.

1. Read-only: confirm the app role's privileges:
   ```sql
   SELECT has_table_privilege('<app_role>', 'groups_question', 'TRUNCATE');
   ```
   Repeat for every `groups_%` table.
2. If the app role **owns** the tables, owner privileges cannot be revoked away. Plan an ownership transfer to a separate `learnlm_owner` role in its own change window, and stop here.
3. Otherwise:
   ```sql
   REVOKE TRUNCATE ON ALL TABLES IN SCHEMA public FROM <app_role>;
   ```
   This takes no table lock, takes effect for new statements, and touches no request path.
4. Verify: the step 1 query returns false. Smoke-test `/healthz` and one Run request.

**Evidence of completion:** before/after privilege query output, and the health check.

## 4. Execution provider

**Tags:** PRODUCTION OPERATION (step A); **EXTERNAL CAPACITY + PRODUCTION OPERATION** (step B).

### A. Metadata check

Non-destructive and possible today. It reads `/about`, `/config_info` and `/languages/{id}`, with no submission:

```bash
python manage.py runtime_identity --json            # read-only view
python manage.py runtime_identity --check           # fails on runtime-policy mismatch,
                                                    # or WAIT configured while the provider
                                                    # reports enable_wait_result=false
```

The 2026-10-04 snapshot (`docs/runtime_identity/`) reported `enable_wait_result: false`.

**Before step B:** set `JUDGE0_RESULT_MODE=poll` in the deployment environment. Do **not** rely on WAIT.

### B. One controlled execution

Requires restored submission quota and an authorised operator. Today the quota is 0/0: **BLOCKED — EXTERNAL CAPACITY**.

1. In a shell with production credentials and `JUDGE0_RESULT_MODE=poll`, submit one trivial Python program (`print(42)`) through `groups.execution_provider.Judge0Provider(...).execute(...)`.
   - Exactly one POST, then GETs on the returned token.
   - It must classify `ACCEPTED`, with stdout `42`.
2. Record the observation:
   ```bash
   python manage.py runtime_identity --record
   ```
   This needs an `INSERT`-only role on `groups_runtimeidentity` and `groups_runtimeobservation`.
3. Verify:
   - `RuntimeObservation` has a row dated today for language 92;
   - its identity's assurance is `MONITORED` (RapidAPI can never be PINNED);
   - the provider dashboard shows exactly **1** submission used.

**Evidence of completion:**
- the classified verdict;
- the observation row id;
- the quota counter before and after;
- `runtime_identity --check` exiting 0.

## 5. C/C++ learner contract

**Tags:** OWNER DECISION, then CODE.

### Audited facts (production, read-only)

- All 1,779 stored C/C++ starters lack `main`: 1,753 C++ `class Solution`, 6 other C++, 20 C function signatures.
- None has a wrapper.
- The grader compiles the learner's text unchanged, so filling in the stub fails to link.

### Recommendation for your approval

1. **New canonical questions:** generated function bindings. The harness owns `main` and I/O.
2. **Existing questions:** convert only as a **new QuestionVersion** during canonicalisation, change class `LANGUAGE_BINDING`.
   - C/C++ certification must be re-earned.
   - No question's contract changes in place.
   - Old submissions stay interpretable by their recorded harness digest.
3. **`io_stream` problems:** whole-program semantics in every language. The harness is `{user_code}`, now execution-tested locally (`test_canonical_io_parity.py`).
4. **Until approved:** the census keeps C/C++ ⚠️ PARTIAL, and nothing switches.

**Evidence of completion:** your written decision recorded in this file, then a Phase 5 PR implementing it.

## 6. Trust policy: adequacy tiers (A1) and equivalence handling (A3)

**Tags:** CODE + TEST (proposal and tooling), OWNER DECISION (approval), PRODUCTION OPERATION (activation), EXTERNAL CAPACITY (evidence runs).

No numerical cutoff is proposed here. Thresholds come from evidence.

### Stages

1. **Proposal (CODE):**
   - a pure `risk_tier(spec)` computed from the spec only, never chosen by the author (A1). Tier 1 is scalars and arrays with an exact comparator; tier 2 is strings, int64 edges, unordered, structures and in-place; tier 3 is floats, checkers, operations, bigint and tight limits;
   - an `AdequacyReport` producer that runs mutants **through the declared comparator** (A2);
   - an equivalence-claim record that requires a second reviewer above a rate set by policy (A3).
2. **Supporting evidence (EXTERNAL CAPACITY):** a pilot of the 6 trusted questions plus about 10 others. Measure mutation kill rates per tier, equivalence-claim rates and reviewer agreement. Record raw counts, not just rates.
3. **Approval (OWNER DECISION):** you choose thresholds from the pilot distribution. They are recorded as a new versioned policy (`dcore-policy-1`, `calibrated: true`) in `trust_derivation.POLICY`, by a reviewed PR.
4. **Activation (PRODUCTION OPERATION):** deploy that PR. Nothing becomes eligible until §7, §9 and the provider gates also hold.

**Evidence of completion:**
- the pilot report;
- the approved policy PR;
- a `question_trust_report` showing `policy dcore-policy-1`.

## 7. Type and width confirmation

**Tags:** CODE + OWNER DECISION (reviewers).

A census label of SAFE is **never** sufficient to convert a question. Every conversion passes a human confirmation that is recorded and auditable.

1. **Worklist:** `canonical_census --out <outside repo>` gives, per question, each parameter's candidate types, width evidence (`java:int32`, `cpp:int32`), observed test ranges, the statement bound and every ambiguity code.
2. **Confirmation record:** a new append-only table, `TypeConfirmation`, holding:
   - the question and the legacy version digest it was made against;
   - the parameter (or `return`);
   - the confirmed canonical type;
   - the evidence shown (frozen);
   - the reviewer;
   - the decision: CONFIRM / CORRECT / ESCALATE;
   - a free-text reason;
   - `created_at`.

   A second reviewer is required when the confirmed type disagrees with the starters, or the statement bound exceeds the starter width (q400 and q564 class).
3. **Use:** the legacy → ProblemSpec adapter (Phase 5) refuses to build a spec unless every typed position has a CONFIRM or CORRECT row bound to the **current** legacy digest. A content change after confirmation invalidates it automatically, because the digest differs.
4. **Audit:**
   - `question_trust_report` lists the confirmations a canonical version was built from;
   - the census reports confirmed / unconfirmed counts.

**Evidence of completion:**
- the migration and tests for `TypeConfirmation`;
- the adapter refusing an unconfirmed question (test);
- one end-to-end pilot conversion with its records.

## 8. Gemini credential rotation

**Tags:** PRODUCTION OPERATION (by you or the account owner).

**Facts:**
- One Google-style key is reachable in 3 commits of the public repository's history.
- None is in the current tree or in this branch.
- None is in the local `.env`, so whether the deployed key is that one can't be determined from here.

**Do not paste any key into chat, tickets or this repository.**

1. In Google AI Studio / Cloud console, list the project's API keys and their creation dates.
2. Create a **new** key, restricted to the Generative Language API and, if possible, to the production egress.
3. In the Render dashboard, set the backend's Gemini environment variable to the new key, then redeploy or restart.
4. Verify with the existing health path, or one AI feature request: a 200 response, and logs with no auth errors.
5. **Revoke the old key(s)** in the console. Confirm that a request using an old key now fails, from the console's test tool and not from this machine.
6. Optional: purge the history with `git filter-repo` plus a force-push. That needs coordination with every clone. Revocation alone is the required step.

**Evidence of completion:**
- console screenshots or audit-log entries showing the old key revoked and the new key created (no key values);
- the production health check passing after the swap.

## 9. Requalifying the six legacy trusted questions

**Tags:** EXTERNAL CAPACITY + OWNER DECISION (references, review) + CODE.

**The questions:** q1436, q1940, q1974, q2057, q2290, q3309. Today they are trusted under the **legacy** rule (`PUBLISHED` + `ORACLE_VERIFIED`). Their execution assurance is UNKNOWN.

**The derived model never inherits that trust.** Before anything relies on it, each question must earn, on a **canonical** version:

1. **Type confirmation (§7).** All 6 are HUMAN_REVIEW_REQUIRED today. Four have generic `Object f(Object...)` Java starters; two have an undeclared width or return type.
2. **A canonical version** built by the adapter: spec, cases and generated starters per offered language.
3. **Canonical correctness:**
   - two agreeing independent sources per case (H plus B, P, M or C), each run at least twice;
   - every run through a binding certified on its runtime **before** it ran (T6);
   - an adequacy report under the calibrated policy (§6).
4. **Language certification** per offered language on the **current** grading runtime: round trip on every case, negative probe, starter compile, keyed to the current harness and generator digests.
5. **Educational review** of the new version with a complete rubric.
6. **Your publish approval**, bound to the version digest.

While this is pending, the legacy predicate keeps governing them, unchanged. Changing that is a separate, explicit decision.

**Evidence of completion:** `question_trust_report --question N` showing all five dimensions derived as satisfied, for each of the 6.

## 10. Rollback

**Tags:** PRODUCTION OPERATION.

**Order.** Roll back the **application** first, then the **schema**:

```text
1. Redeploy the previous application commit (Render: "Rollback" to the prior deploy).
   The old code runs against the new schema safely (see §2).
2. Only if the schema itself must go: with the same PGOPTIONS lock timeout,
   PGOPTIONS="-c lock_timeout=5s" python manage.py migrate groups 0054 --noinput
3. Data-level restore, only for data damage: restore from the Neon branch made in §2 step 0.
```

**What a schema rollback destroys.** It is clean when unused; up/down/up was tested on a disposable database. Once Phase 5 has written rows, rolling back **0055–0058 deletes**:
- `QuestionVersion`, `QuestionVersionArtifact`, `Artifact` (every version and artifact);
- `RuntimeIdentity`, `RuntimeObservation` (runtime evidence);
- `CertificationEvidence`, `AdequacyReport`, `EducationalReview`;
- `ExecutionFailure`, `SubmissionIdempotencyKey`;
- the `CodeSubmission` provenance columns: `runtime_identity`, `execution_assurance`, `limits`, `case_results`, the digests and `question_version`;
- `OracleExecution.runtime_identity`, `question_version` and `source_class`.

After real use, **do not roll back the schema**. Roll forward with a fix instead.

---

## Blocker matrix

| # | Prerequisite | Owner | Tag | Evidence that closes it |
|---|---|---|---|---|
| 1 | PR review and approval | you | OWNER DECISION + TEST | Approved PR; green checks on the merge commit |
| 2 | 0055–0058 applied with a 5 s lock timeout, before merge | operator | PRODUCTION OPERATION | `showmigrations`, trigger and constraint queries |
| 3 | Least-privilege version writer role | operator + dev | PRODUCTION OPERATION + CODE | Role exists; privilege probe passes |
| 4 | `TRUNCATE` revoked from the app role | operator | PRODUCTION OPERATION | `has_table_privilege` = false |
| 5 | POLL mode configured | operator | PRODUCTION OPERATION | Environment shows `JUDGE0_RESULT_MODE=poll` |
| 6 | Judge0 submission capacity | you (plan) | EXTERNAL CAPACITY | Quota > 0 on the dashboard |
| 7 | One controlled execution and RuntimeObservation | operator | EXTERNAL CAPACITY + PRODUCTION OPERATION | Classified verdict; observation row; `--check` = 0 |
| 8 | C/C++ contract | you | OWNER DECISION | Decision recorded in §5 |
| 9 | Adequacy policy (A1/A3) calibrated | you + pilot | CODE + EXTERNAL CAPACITY + OWNER DECISION | Pilot report; policy PR |
| 10 | Type/width confirmation workflow | dev + reviewers | CODE + OWNER DECISION | `TypeConfirmation` tests; adapter refusal test |
| 11 | Gemini key rotated and old key revoked | you | PRODUCTION OPERATION | Console audit entries; health check |
| 12 | Six trusted questions requalified | you + reviewers | EXTERNAL CAPACITY + OWNER DECISION | `question_trust_report` for each |
