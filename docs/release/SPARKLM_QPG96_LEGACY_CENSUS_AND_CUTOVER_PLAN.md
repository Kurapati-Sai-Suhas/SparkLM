# SparkLM QP-G96: legacy census and cutover plan

**Author:** QP-G96 Agent D. **Date:** 2026-12-19. **Base:** `wt-qpg96` at `2189221`.
**Status:** PLAN. Nothing here has run against Neon or production. The census and the sizing SQL were rehearsed on local test databases only (§6: TESTED LOCALLY, synthetic data).
**Companion:** `SPARKLM_QPG96_PRODUCTION_RESEED_DECISION_REPORT.md`. Its verdict is: no production reseed. This plan is the route that replaces a reseed.
**Builds on, and does not replace:**
- `docs/HISTORICAL_CENSUS_RUNBOOK.md` (GR-97): exact statement capture;
- `docs/LEGACY_APPROVAL_CUTOVER.md` (GR-130): categories A–D and the per-step commands. Its §6 SQL is pinned by `test_qpg94_grants_cutover.py`; leave it unedited.

Evidence labels: TESTED LOCALLY · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN.

---

## 1. Principles

1. **Read first, write never (census).** The census and the sizing queries are SELECT only, inside a READ ONLY transaction, through a login that can write nothing.
2. **Append, never rewrite (cutover).** Legacy approvals, reviews, quality runs, Oracle executions, pre-images and submissions stay exactly as they are. The database enforces this with append-only triggers (0056, 0057, 0063, 0065, 0068), and nobody disables them.
3. **No silent rewrite of approvals.** A legacy approval (`question_version IS NULL`) is never edited, re-pointed or deleted. A new version-bound approval is appended beside it.
4. **No automatic withdrawal.** Nothing in the cutover unpublishes or demotes a question as a side effect. A post-publication educational REJECT stays a manual owner withdrawal. Demotion of a legacy-trusted question is an explicit owner choice (§4.D).
5. **One question, one version, three people.** The technical reviewer, the educational reviewer and the approver are distinct people, on per-person logins (`docs/OPERATOR_IDENTITY.md`).
6. **Local and stand-in results are never production evidence.** The six legacy-trusted questions are **not** certified in five languages, and nothing in this plan assumes they are.

---

## 2. The census (GR-97): exact, read-only, authorised once

### 2.1 Preconditions (all required)

| # | Precondition | Label |
|---|---|---|
| C1 | Owner's **written** authorisation for a production read (GR-97). The flag `--production-read-authorized` records that intent, nothing more. | OWNER APPROVAL REQUIRED |
| C2 | The target is at the **release leaf** `0068_qpg94_judge0_ledger`. The census reads `groups_questionapproval.quality_run_id` and `review_id` (added by 0055), and its gate probes `groups_qualityrun` and `groups_questionreview` (also 0055). At production's current leaf 0054 it fails closed (decision report D96-09). | NOT RUN |
| C3 | Run on the **Neon branch first** (Agent B plan), then production. | OWNER APPROVAL REQUIRED |
| C4 | The census login exists (§2.2). The GR-183 REVOKE on both Judge0 ledger tables has run, and the pre-check in §2.3 prints only `false` and `on`. | OWNER APPROVAL REQUIRED |
| C5 | No deploy or migration window is open (Render auto-migrates on deploy: `render.yaml:24`). | owner |
| C6 | Output path outside the repository, under the owner's private reports folder. The v1 rows contain titles (`HISTORICAL_CENSUS_RUNBOOK.md` §6). | owner |

### 2.2 The census role and an explicit alias, never `default`

Today the command takes `--alias` (default `default`, `historical_content_census.py:51`), and there is **no** `census` alias in `common/operator_aliases.py:49-64`. On Render, `default` is the web application's own login. On the owner's machine, `.env` points `default` at the census role. Relying on that is exactly the kind of implicit default this plan forbids.

**Required form** (the `census` alias was implemented locally in QP-G96 phase 2; it needs review and merge first):
```bash
# owner's machine, Git Bash, from backend/LearnLM; values typed into the
# shell, never echoed; NOT manage.py's default alias
CENSUS_USER=<owner's census login> CENSUS_PASSWORD=<…> CENSUS_HOST=<direct endpoint> \
CENSUS_DB=neondb CENSUS_SSLMODE=require \
python manage.py historical_content_census --alias census \
    --production-read-authorized \
    --json-out <private-dir>/historical_census_<YYYYMMDD>.json
```

**No interim form.** The hardened command refuses `--alias default` on production. Do not override `POSTGRES_*` for the census; configure `CENSUS_*` instead.

**Role** (owner executes; SQL only, NOT RUN). Agent B owns the canonical grant files in `docs/release/qpg96_sql/`. This is the minimum the census needs:
```sql
-- NOLOGIN service role + NOINHERIT personal login (OPERATOR_IDENTITY §4 pattern)
GRANT CONNECT ON DATABASE neondb TO learnlm_census_ro;
GRANT USAGE ON SCHEMA public TO learnlm_census_ro;
GRANT SELECT ON groups_question, groups_referencesolution,
                groups_oracleexecution, groups_questionapproval,
                groups_remediationaction TO learnlm_census_ro;
-- sizing SQL (§3) additionally:
GRANT SELECT ON groups_questionversion, groups_qualityrun, groups_questionreview,
                groups_versionactivation, groups_languagecertification,
                groups_runtimeidentity, groups_codesubmission,
                django_migrations TO learnlm_census_ro;
ALTER ROLE <census_login> SET default_transaction_read_only = on;
ALTER ROLE <census_login> SET statement_timeout = '120s';
ALTER ROLE <census_login> SET lock_timeout = '5s';
ALTER ROLE <census_login> SET idle_in_transaction_session_timeout = '60s';
-- GR-159/GR-183: default privileges would hand it the provider tokens
REVOKE ALL ON groups_judge0ledgerrun, groups_judge0ledgerevent FROM learnlm_census_ro;
```
No INSERT, UPDATE, DELETE or TRUNCATE, at table **or column** level, on any table.

### 2.3 Pre-check (as the census login; every `holds` must be `false`)

```sql
SELECT session_user, current_user,
       current_setting('default_transaction_read_only') AS ro;   -- ro = on
SELECT t, p,
       has_table_privilege(current_user, t, p)
       OR (p IN ('INSERT','UPDATE') AND has_any_column_privilege(current_user, t, p))
       AS holds
FROM unnest(ARRAY['groups_question','groups_questionapproval','groups_qualityrun',
                  'groups_questionreview','groups_oracleexecution',
                  'groups_referencesolution','groups_remediationaction',
                  'groups_questionpreimage','groups_codesubmission',
                  'groups_questionversion','groups_educationalreview',
                  'groups_languagecertification','groups_versionactivation',
                  'groups_operatoridentity','groups_operatoridentitypolicy']) t,
     unnest(ARRAY['INSERT','UPDATE','DELETE','TRUNCATE']) p
ORDER BY 1, 2;
-- GR-183 / D96-02: the census must not read provider tokens (both false)
SELECT has_table_privilege(current_user, 'groups_judge0ledgerevent', 'SELECT') AS event_read,
       has_table_privilege(current_user, 'groups_judge0ledgerrun', 'SELECT')   AS run_read;
```

Since QP-G96 phase 2 the command enforces all of this itself, on every target (`groups/census_gates.py`). It refuses:
- any write on any relation in `public`, at table or column level, including partitions, views, sequences, schema or database CREATE, and the CREATEROLE/CREATEDB attributes;
- any read of either Judge0 ledger table;
- on production, a login that is not `default_transaction_read_only = on`;
- a schema below migration 0055.

The manual pre-check above stays a useful dry check before the day.

### 2.4 What it sends, and what it writes

- Statements: S1 identity; G1–G32 privilege probes (production only); S2–S8 SELECTs (`HISTORICAL_CENSUS_RUNBOOK.md` §2). Locally, 8 statements, all `SELECT` (§6).
- Output: one JSON file, schema `historical-content-census/v1` (`groups/census_schemas/historical_content_census.v1.json`). It is validated by `validate_evidence` before it is written; malformed output → `CommandError`, and nothing is written.
  - Top level: `schema_version`, `generated_at`, `target{database, role, is_production}`, `read_only: true`, `summary`, `questions[]`.
  - Row fields: `question_id`, `title`, `status`, `trust_state`, `verified_language`, `servable`, `placeholder`, `execution_contract_version`, `case_count`, `llm_unverified_cases`, `untagged_cases`, `oracle_backed_cases`, `suite_origin` (EMPTY | LLM_UNVERIFIED | ORACLE_BACKED | PARTLY_ORACLE_BACKED | ORIGIN_UNKNOWN), `canonical_reference_language`, `approvals`, `bound_approvals`, `remediation_actions`, `statement_has_examples`, `starter_languages`.
  - Summary: `questions`, `by_suite_origin{5}`, `servable`, `trusted`, `placeholders`, `servable_with_llm_unverified_cases`, `trusted_with_llm_unverified_cases`, `servable_origin_unknown`, `statements_with_examples`, `approvals_without_bound_evidence`.
- **Reading caveats.**
  - `servable` follows the serving rule. Since QP-G96 D96-06 it excludes RETIRED and BLOCKED questions; the §6 rehearsal predates that change. It does **not** apply the canonical-serving restriction (S10), and production has no activation until `activate_version` runs. Always read it together with `status`.
  - `ORIGIN_UNKNOWN` is never verified content.
  - The census certifies nothing, in any language.
- After the run: archive the file and its SHA-256 privately. Record `generated_at`, database, role and the summary in the owner's log. Never commit it.

### 2.5 Stop conditions

Any refusal; any `holds = true`; `ro ≠ on`; a deploy starting; a summary whose `questions` differs from §3 K8 `questions`. Nothing needs rolling back: the census writes no row. Cancel with Ctrl-C, or with `pg_cancel_backend` for the census login's pid.

---

## 3. Cutover sizing SQL (read-only; run on the branch, then production)

Run as the census login, inside `BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY; … ROLLBACK;` so every statement sees one snapshot.

The text below is byte-for-byte what §6 executed, on PG 17.11 and PG 15, through a SELECT-only non-superuser login in a READ ONLY transaction. The K-numbers below are additions to, not replacements for, `LEGACY_APPROVAL_CUTOVER.md` §6.

```sql
-- K0 who and how: must show the census role and read_only = on
SELECT current_database() AS database, session_user AS login,
       current_user AS role,
       current_setting('default_transaction_read_only') AS default_read_only,
       current_setting('transaction_read_only') AS transaction_read_only;

-- K1 release leaf and the grader-identity cutoff (GR-197).
--    Evidence recorded before 0068 was applied predates the QP-G95 grader.
SELECT name, applied FROM django_migrations
WHERE app = 'groups' ORDER BY applied DESC, id DESC LIMIT 3;

-- K2 one category per question, with counts (precedence OUT > D > A > B > C)
WITH per_q AS (
  SELECT q.id, q.status, q.trust_state,
    (SELECT count(*) FROM groups_questionapproval a
      WHERE a.question_id = q.id AND a.question_version_id IS NULL) AS legacy_approvals,
    (SELECT count(*) FROM groups_questionapproval a
      WHERE a.question_id = q.id AND a.question_version_id IS NOT NULL
        AND a.promoted_at IS NOT NULL) AS versioned_promoted
  FROM groups_question q
)
SELECT CASE
         WHEN status IN ('RETIRED', 'BLOCKED') THEN 'OUT_OF_SCOPE'
         WHEN trust_state = 'ORACLE_VERIFIED' AND versioned_promoted = 0
           THEN 'D_LEGACY_TRUSTED'
         WHEN trust_state = 'ORACLE_VERIFIED' THEN 'TRUSTED_VERSION_BOUND'
         WHEN status = 'PUBLISHED' THEN 'A_PUBLISHED_UNVERIFIED'
         WHEN legacy_approvals > 0 THEN 'B_LEGACY_APPROVED_IN_FLIGHT'
         ELSE 'C_AWAITING_VERSIONED_REVIEW'
       END AS category,
       status, trust_state, count(*) AS questions
FROM per_q GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;

-- K3 per-question work list for B, C and D (ids only, no content)
WITH cutoff AS (
  SELECT COALESCE(max(applied), 'infinity'::timestamptz) AS ts
  FROM django_migrations
  WHERE app = 'groups' AND name = '0068_qpg94_judge0_ledger'
)
SELECT q.id, q.status, q.trust_state, q.verified_language,
  (SELECT count(*) FROM groups_questionapproval a
    WHERE a.question_id = q.id AND a.question_version_id IS NULL) AS legacy_approvals,
  (SELECT count(*) FROM groups_questionapproval a, cutoff
    WHERE a.question_id = q.id AND a.approved_at < cutoff.ts) AS stale_approvals,
  (SELECT count(*) FROM groups_qualityrun r, cutoff
    WHERE r.question_id = q.id AND r.recorded_at < cutoff.ts) AS stale_quality_runs,
  (SELECT count(*) FROM groups_questionversion v
    WHERE v.question_id = q.id) AS versions,
  EXISTS (SELECT 1 FROM groups_versionactivation x
          WHERE x.question_id = q.id) AS activated,
  (SELECT count(*) FROM groups_codesubmission s
    WHERE s.question_id = q.id) AS learner_submissions
FROM groups_question q
WHERE q.status NOT IN ('RETIRED', 'BLOCKED')
  AND (q.trust_state = 'ORACLE_VERIFIED'
       OR q.status <> 'PUBLISHED')
ORDER BY q.id;

-- K4 hand-written custom wrappers (GR-160/GR-187): language names only
SELECT q.id, q.status, q.trust_state,
       array_agg(w.key ORDER BY w.key) AS wrapper_languages
FROM groups_question q,
     LATERAL jsonb_each_text(
       CASE WHEN jsonb_typeof(q.hidden_wrapper_code) = 'object'
            THEN q.hidden_wrapper_code ELSE '{}'::jsonb END) AS w(key, value)
WHERE btrim(w.value) <> ''
GROUP BY q.id, q.status, q.trust_state ORDER BY q.id;

-- K5 stale evidence under the QP-G95 grader identity (GR-197): counts only
WITH cutoff AS (
  SELECT COALESCE(max(applied), 'infinity'::timestamptz) AS ts
  FROM django_migrations
  WHERE app = 'groups' AND name = '0068_qpg94_judge0_ledger'
)
SELECT 'quality_runs' AS kind,
       count(*) FILTER (WHERE r.recorded_at < c.ts) AS before_cutoff,
       count(*) FILTER (WHERE r.question_version_id IS NULL) AS unversioned,
       count(*) AS total
FROM groups_qualityrun r, cutoff c
UNION ALL
SELECT 'reviews', count(*) FILTER (WHERE w.reviewed_at < c.ts),
       count(*) FILTER (WHERE w.question_version_id IS NULL), count(*)
FROM groups_questionreview w, cutoff c
UNION ALL
SELECT 'approvals', count(*) FILTER (WHERE a.approved_at < c.ts),
       count(*) FILTER (WHERE a.question_version_id IS NULL), count(*)
FROM groups_questionapproval a, cutoff c;

-- K6 legacy-trusted questions: certification per language (never assumed)
SELECT q.id, q.verified_language,
       l.lang AS language,
       count(c.id) FILTER (WHERE c.verdict = 'PASS'
                             AND ri.provider <> 'local-standin') AS real_pass,
       count(c.id) FILTER (WHERE c.verdict = 'PASS'
                             AND ri.provider = 'local-standin') AS standin_pass
FROM groups_question q
CROSS JOIN (VALUES ('python'), ('javascript'), ('java'), ('c'), ('cpp')) AS l(lang)
LEFT JOIN groups_questionversion v ON v.question_id = q.id
LEFT JOIN groups_languagecertification c
       ON c.version_id = v.id AND c.language = l.lang
LEFT JOIN groups_runtimeidentity ri ON ri.id = c.runtime_identity_id
WHERE q.trust_state = 'ORACLE_VERIFIED'
GROUP BY q.id, q.verified_language, l.lang ORDER BY q.id, l.lang;

-- K7 learner history per category (counts only; never rewritten by the cutover)
SELECT q.status, q.trust_state, count(s.id) AS submissions,
       count(DISTINCT s.question_id) AS questions_with_submissions
FROM groups_codesubmission s JOIN groups_question q ON q.id = s.question_id
GROUP BY 1, 2 ORDER BY 1, 2;

-- K8 history fingerprint: record before and after every cutover step
SELECT (SELECT count(*) FROM groups_question) AS questions,
       (SELECT count(*) FROM groups_codesubmission) AS submissions,
       (SELECT count(*) FROM groups_questionapproval) AS approvals,
       (SELECT count(*) FROM groups_questionapproval
         WHERE question_version_id IS NULL) AS legacy_approvals,
       (SELECT count(*) FROM groups_qualityrun) AS quality_runs,
       (SELECT count(*) FROM groups_questionreview) AS reviews,
       (SELECT count(*) FROM groups_questionversion) AS versions,
       (SELECT count(*) FROM groups_versionactivation) AS activations,
       (SELECT count(*) FROM groups_languagecertification) AS certifications;
```

**Notes**
- **K1/K3/K5 cutoff.** The cutoff is the time 0068 was applied. Evidence recorded earlier predates the QP-G95 grader identity (GR-197) and is stale by definition. With manual-first migration (runbook §4.3) the code deploy follows within minutes; evidence recorded in that gap is also stale. Record nothing between the migration and the deploy. If 0068 is absent, the cutoff is `infinity`, so everything counts as stale (fail-closed).
- **K6** is an upper bound. A PASS on *any* version of the question is counted, not only the active version's. Treat every 0 as "not certified". Only `question_trust_report --version <V>` decides per-language state.
- **K7/K8** read learner data as counts only, with no user ids and no code. The census role holds SELECT on `groups_codesubmission`, as it did at the 2026-08-13 census (`census_production.json` privileges).

---

## 4. Cutover: categories and the per-question route

### 4.1 Categories

Each question gets exactly one category (K2). Precedence: OUT > D > A > B > C.

| Category (K2 label) | Definition | Default action | Owner approval |
|---|---|---|---|
| OUT_OF_SCOPE | `status` RETIRED or BLOCKED | None. Never re-activated or published. | — |
| **D_LEGACY_TRUSTED** (the six) | `ORACLE_VERIFIED` and no promoted version-bound approval | **Keep as-is** (`LEGACY_APPROVAL_CUTOVER.md` §4 option 1). Labelled legacy trust. **Not certified in any of the five languages**: K6 shows 0 real PASS until the Judge0 campaign runs, and the six are Python-only legacy Oracle evidence. Their contents cannot be edited while trusted (0058 guard: TESTED LOCALLY). | Per question: keep / re-chain without demotion (option 2, `[ASSUMPTION]` to verify on the branch) / demote and re-chain (option 3: trust lapses in the window). |
| TRUSTED_VERSION_BOUND | `ORACLE_VERIFIED` with a promoted version-bound approval | None (expected 0 at first run) | — |
| **A_PUBLISHED_UNVERIFIED** | `PUBLISHED`, `UNVERIFIED` | **None required.** Stays published and served exactly as before. No automatic withdrawal. Re-chaining later is optional. | Only if the census shows LLM_UNVERIFIED or ORIGIN_UNKNOWN suites the owner wants withdrawn. That is a manual `question_status → RETIRED` per question. |
| **B_LEGACY_APPROVED_IN_FLIGHT** | not published, `UNVERIFIED`, ≥ 1 legacy approval | Re-chain from step 1 (§4.2). The legacy approval stays as history and is never reused or edited. | Per question, per step |
| **C_AWAITING_VERSIONED_REVIEW** | not published, `UNVERIFIED`, no legacy approval | Chain from the step reached (K3 `versions` and the runs) | Per question, per step |

**Cross-cutting flags** (shown in K3–K6, not categories):
- **Stale under the QP-G95 grader identity (GR-197).** Any quality run, review or approval before the cutoff (K3 `stale_*`, K5). It cannot carry a question forward: the gate is re-run and approval re-recorded. It is kept, not deleted or rewritten. Expect `question_versions --apply` to write one new version per question even when its content is unchanged (`docs/CUSTOM_WRAPPERS.md` Impact).
- **Hand-written wrapper (GR-160/GR-187, K4).** That language is **blocked** for learners: 409 `language_not_available` on Run, Submit and the agent tool. A reviewed hand-written wrapper has no learner path. Options per question: accept the language as unavailable (default); migrate to the generated or canonical harness (new version, full chain); or retire. OWNER APPROVAL REQUIRED. Earlier snapshots counted 3–5 such questions (e.g. q3307 Java, q27 Python). This count is DOCUMENTED ONLY; K4 measures it.
- **Placeholders** (census `placeholder: true`, ~1,137). Not part of the cutover. They stay unservable (`servable: false`) and wait for the governed P2.7 pipeline once specifications exist. **No bulk reseed** (decision report).

### 4.2 Per-question version-bound route

One question at a time. Each command runs first without its write flag (dry run), on the alias of the named role, by the named person, over a per-person login (`SPARKLM_OPERATOR_IDENTITY` stays OFF until GR-106 activation is separately authorised). Exact command forms: `LEGACY_APPROVAL_CUTOVER.md` §5.

| # | Step | Role / person | Writes (append-only) | Never writes | Label |
|---|---|---|---|---|---|
| 0 | Pre-step evidence: K3 row for `<Q>`, K8 fingerprint, `question_trust_report` | census login | nothing | — | NOT RUN |
| 1 | **Snapshot:** `question_versions --question <Q> --alias version --operator <author>`, then `--apply` (`--operator` required on every database, GR-199) | `learnlm_version_rw`, author | 1 `QuestionVersion` (LEGACY_SNAPSHOT) + artifacts | question columns, approvals | NOT RUN |
| 2 | **Gate v3:** `quality_gate --question <Q> --runner judge0 --max-submissions <N> --alias oracle` (preview), then `--record --confirm` | `learnlm_oracle_rw`, author | 1 `QualityRun` bound to `<V>`; Judge0 ledger rows | question, approvals | OWNER APPROVAL REQUIRED (billed) |
| 3 | **Technical review:** `question_review` (digest), then `question_review_record … --decision accept --confirm --alias approve` | `learnlm_approve_rw`, **technical reviewer** | 1 `QuestionReview` | — | NOT RUN |
| 4 | **Educational review:** `educational_review_record --version <V> --decision accept --rubric <file> --confirm --alias educate` | `learnlm_educate_rw`, **educational reviewer** (≠ step 3) | 1 `EducationalReview` | — | NOT RUN |
| 5 | **Third-person approval:** `question_approve --question <Q> --quality-run <R> --review <RV> --digest <D> --confirm --alias approve` | `learnlm_approve_rw`, **approver** (≠ steps 3 and 4) | 1 `QuestionApproval` with `question_version = <V>` | the legacy approval row (untouched) | NOT RUN |
| 6 | **Activate:** canonical versions only (`activate_version … --apply --confirm --alias activate`). A LEGACY_SNAPSHOT is **not** activated: the command refuses it, because the legacy columns are already the served content. | `learnlm_activate_rw`, approver or owner | 1 `VersionActivation` | — | NOT RUN |
| 7 | **Certify (Judge0, production):** `certify_language --version <V> --runner judge0 --record` per language, within the campaign budget (Agent A plan) | `learnlm_certify_rw` | `LanguageCertification` + `CertificationEvidence` | — | OWNER APPROVAL REQUIRED (billed); never a stand-in |
| 8 | **Promote:** `question_promote --question <Q> --confirm --alias promote` (`--version <V>` for canonical) | `learnlm_promote_rw`, approver | `trust_state`; promotion stamp on the new approval | content | NOT RUN |
| 9 | **Publish:** `preimage_capture` (freeze), then `question_status --batch <K> --question <Q> --to PUBLISHED --digest <live> --reason "…" --apply --confirm --alias status` | `learnlm_preimage_rw`, then `learnlm_status_rw`; approver | pre-image + `STATUS_TRANSITION` action | content, trust | NOT RUN |
| 10 | Post-step evidence: K3 for `<Q>` and K8 again. Only the expected counts may move (versions, runs, reviews and approvals up by one each). `legacy_approvals`, `submissions` and `questions` stay unchanged. | census login | nothing | — | NOT RUN |

**Rules**
- **Order.** For a canonical version, activation (step 6) precedes promotion (GR-144). Judge0 certification (step 7) is what per-language serving eligibility needs, so it runs before promotion and publication; a stand-in never counts. For a legacy snapshot, the order is the one in `LEGACY_APPROVAL_CUTOVER.md` §5, with promotion re-deriving its evidence under lock.
- Any refusal: stop and read it. Nothing is written on a refusal. Never switch role or person to get round one.
- An educational REJECT or REVISE stops the question. A post-publication REJECT is a **manual** withdrawal by the owner, never automatic.
- **Learner-facing effects.** A/B/C questions that stay published keep serving. D questions keep their trust unless the owner chooses option 3. `SPARKLM_CANONICAL_SERVING` stays OFF (D6), so no canonical version is served by this cutover.

### 4.3 Evidence preservation

- Before the first step and after each question: K8 fingerprint + K5 + `pg_stat_database.xact_commit`, recorded in the owner's log with date, database and login.
- Never: UPDATE or DELETE on an evidence row, disabling a trigger, a `--fake` migration, or a TRUNCATE.
- Mistakes are superseded, not edited (`LEGACY_APPROVAL_CUTOVER.md` §8).
- Archive privately: the census JSON, each step's dry-run output, and the Judge0 ledger reconciliation (token-free view).

---

## 5. What the owner must approve (each separately, in writing)

| # | Item | Depends on |
|---|---|---|
| O1 | Verdict: **no production reseed** (decision report) | — |
| O2 | Review and merge the QP-G96 census hardening (D96-01…04, 06, 09; implemented locally, `test_qpg96_census_hardening.py`). Required before O4. | review |
| O3 | Create the census login and grants (§2.2), run the GR-183 REVOKE, and run the pre-check (§2.3): branch first | Agent B/C SQL |
| O4 | Run the census and §3 on the **Neon branch** after the release leaf is applied there | O3, branch rehearsal |
| O5 | Run the census and §3 on **production** after the production migration | O4, migration [AUTH] |
| O6 | Per D question: keep / re-chain / demote and re-chain | O5 results (K2, K3, K6) |
| O7 | Per GR-187 wrapper question: language unavailable / migrate / retire | K4 |
| O8 | Per A question with LLM_UNVERIFIED or ORIGIN_UNKNOWN suite: keep serving (default) or manual RETIRED | census rows |
| O9 | The cutover work list (B, C) and the Judge0 budget for steps 2 and 7 | O5, Agent A campaign plan |
| O10 | Each cutover step, per question | O9, per-person logins, GR-106 decision |

Nothing in O1–O10 deletes, rewrites or automatically withdraws anything.

---

## 6. Local rehearsal (TESTED LOCALLY: synthetic data, not production evidence)

> **Ran 2026-12-19, before the phase-2 hardening.** The hardened command refuses §6.1 (a superuser through `default`) on every target, so only the §6.2 path (a SELECT-only login) still applies. Phase-2 evidence: `groups/test_qpg96_census_hardening.py` (50 tests) and the re-captured 68-statement sequence in `docs/HISTORICAL_CENSUS_RUNBOOK.md` §2.

**Where.** Scratch module `test_g96d_census_rehearsal.py` and `sizing.sql`, both in the session scratchpad `g96/d_work/` (not in the repository). Run from `wt-qpg96/backend/LearnLM` with the suite's isolation plugin and its root guard:
```bash
TEST_POSTGRES_DB=test_learnlm_g96_d TEST_POSTGRES_PORT=5434 G96D_OUT=<dir> \
"<venv python>" -m pytest -q -p no:cacheprovider -p conftest --create-db \
  -c pytest.ini --rootdir . <scratch>/test_g96d_census_rehearsal.py
```
**Results:**
- PG 17.11 (5434, database `test_test_learnlm_g96_d`): **1 passed** (34.7 s).
- PG 15 (5432, `test_test_learnlm_g96_d15`): **1 passed** (20.1 s).
- Every compared output (sizing, probes, fingerprint, gate results) is identical across the two.

**Synthetic legacy-shaped bank** (ids 96001–96009):

| Id | Shape |
|---|---|
| 96001 | PUBLISHED/UNVERIFIED, untagged suite, 1 learner submission |
| 96002 | PENDING_REVIEW, legacy approval dated 2026-08-01, `question_version NULL` |
| 96003 | DRAFT, LLM-tagged suite |
| 96004 | PUBLISHED/ORACLE_VERIFIED: canonical Python reference, 2 agreeing Oracle runs per case, legacy *promoted* approval, 1 learner submission |
| 96005 | DRAFT placeholder, empty suite |
| 96006 | PUBLISHED/UNVERIFIED, LLM-tagged suite, Examples heading |
| 96007 | RETIRED |
| 96008 | PUBLISHED, hand-written Python wrapper |
| 96009 | PENDING_REVIEW, version-bound snapshot + quality run recorded after the cutoff |

### 6.1 Census through the default test alias (superuser, non-production)

8 statements, all `SELECT`; `validate_evidence` → `[]`. Printed:
```
HISTORICAL CONTENT CENSUS (read-only)
  database / role     test_test_learnlm_g96_d / postgres
  questions           9
    EMPTY                 1
    LLM_UNVERIFIED        2
    ORACLE_BACKED         1
    PARTLY_ORACLE_BACKED  0
    ORIGIN_UNKNOWN        5
  servable            8
  trusted             1
  servable + LLM-tagged cases   2
  trusted + LLM-tagged cases    0
  servable, origin unknown      5
  approvals without bound evidence 2
This census certifies nothing, in any language.
```
Sample rows (`census.json`, v1):
```json
{"approvals": 1, "bound_approvals": 0, "canonical_reference_language": "python", "case_count": 2, "execution_contract_version": "v1", "llm_unverified_cases": 0, "oracle_backed_cases": 2, "placeholder": false, "question_id": 96004, "remediation_actions": 0, "servable": true, "starter_languages": ["python"], "statement_has_examples": false, "status": "PUBLISHED", "suite_origin": "ORACLE_BACKED", "title": "G96D synthetic 96004", "trust_state": "ORACLE_VERIFIED", "untagged_cases": 2, "verified_language": "python"}
{"approvals": 0, "bound_approvals": 0, "canonical_reference_language": null, "case_count": 0, "execution_contract_version": "v1", "llm_unverified_cases": 0, "oracle_backed_cases": 0, "placeholder": true, "question_id": 96005, "remediation_actions": 0, "servable": false, "starter_languages": ["python"], "statement_has_examples": false, "status": "DRAFT", "suite_origin": "EMPTY", "title": "G96D synthetic 96005", "trust_state": "UNVERIFIED", "untagged_cases": 0, "verified_language": ""}
{"approvals": 0, "bound_approvals": 0, "canonical_reference_language": null, "case_count": 2, "execution_contract_version": "v1", "llm_unverified_cases": 1, "oracle_backed_cases": 0, "placeholder": false, "question_id": 96006, "remediation_actions": 0, "servable": true, "starter_languages": ["python"], "statement_has_examples": true, "status": "PUBLISHED", "suite_origin": "LLM_UNVERIFIED", "title": "G96D synthetic 96006", "trust_state": "UNVERIFIED", "untagged_cases": 1, "verified_language": ""}
```
Note: the RETIRED q96007 is `servable: true`. That is the §2.4 caveat.

### 6.2 Census through an explicit, SELECT-only, read-only login

The login was a NOLOGIN service role holding SELECT on the 5 census tables, plus a NOINHERIT person login with `-c role=` (the `service_login` helper from `test_qpg94_grants_support.py`). `ALTER ROLE <login> SET default_transaction_read_only = on`, and `SHOW` returned `on`.
- `gate_no_write_privilege(alias, CENSUS_FORBIDDEN)` → passed.
- `historical_content_census --alias <alias>` → identical rows and summary to §6.1.

### 6.3 Gate behaviour

| Probe | Result |
|---|---|
| Login with `GRANT UPDATE (status) ON groups_question` (column-level) → `gate_no_write_privilege` | **Refused:** `this operation must hold no write privilege, but the connected role holds: UPDATE on groups_question` (F-D2 fixed) |
| Same login, target simulated as production (`describe_target` patched to `neondb`), no flag | **Refused:** `refusing: a production read for the GR-97 census is not authorized …` |
| Same, with `--production-read-authorized` | **Refused** by the write gate (same message as the first row) |
| Login with SELECT on `groups_judge0ledgerevent` → gate | **Passed** at the time of this rehearsal (gap D96-02). Since phase 2 the command **refuses** it (`test_a_census_role_that_can_read_the_ledger_is_refused`, 4 cases). |

### 6.4 Sizing SQL §3 (READ ONLY transaction, SELECT-only login on 13 tables)

| Query | Result |
|---|---|
| K0 | login `g94d_op_sizing_…`, role `g94d_sizing_…`, `transaction_read_only = on` |
| K1 | `0068_qpg94_judge0_ledger` (leaf), `0067`, `0066` |
| K2 | A_PUBLISHED_UNVERIFIED 3 · B_LEGACY_APPROVED_IN_FLIGHT 1 · C_AWAITING_VERSIONED_REVIEW 3 (2 DRAFT + 1 PENDING_REVIEW) · D_LEGACY_TRUSTED 1 · OUT_OF_SCOPE 1 |
| K3 | 96002: legacy 1, stale_approvals 1 · 96003 · 96004: legacy 1, stale 1, submissions 1 · 96005 · 96009: versions 1, stale runs 0 (recorded after the cutoff) |
| K4 | 96008 `{python}` |
| K5 | quality_runs 0 stale / 1 · reviews 0 / 0 · approvals 2 stale / 2 unversioned / 2 |
| K6 | 96004: real_pass 0 and standin_pass 0 in c, cpp, java, javascript, python. **Legacy trust ≠ certification.** |
| K7 | PUBLISHED/ORACLE_VERIFIED 1 submission · PUBLISHED/UNVERIFIED 1 |
| K8 | questions 9, submissions 2, approvals 2, legacy 2, runs 1, reviews 0, versions 1, activations 0, certifications 0 |

### 6.5 Non-destruction probes (also in the decision report §6)

- Raw `DELETE FROM groups_question`, `Question.delete()` and `QuerySet.delete()` were all refused.
- A content UPDATE on the trusted q96004 was refused (0058).
- Fingerprint before = after: `[9, 2, 2, 1, 1, a1d91449…]`.

**What this rehearsal does not show:**
- production sizes;
- Neon role behaviour (pooler `session_user`, default privileges);
- execution time on 2,926 questions;
- anything about Judge0.

Those come from O4 and O5, after authorisation.
