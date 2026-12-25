# SparkLM — Production Deployment Runbook (PREPARED, NOT EXECUTED)

**Current as of QP-G96 (2026-12-25).** This supersedes the QP-G93 version: that version had leaf 0066, the release candidate `3f60987`, and grants applied before the census REVOKE timing was fixed. See "History" at the end.

**Status:** preparation only. Nothing in this runbook has been run against Neon or production. Every step marked **[AUTH]** needs its own explicit owner authorization at the time it is run. Approval of one step does not carry over to the next.

| Item | Value |
|---|---|
| Release candidate | branch `qp/g96-real-certification-release` (local commit; base `2189221` = QP-G95) |
| GitHub `main` | `b90f005`, untouched |
| Migration leaf after release | `groups.0069_qpg96_operator_identity_multi_login` (17 new `groups` migrations, 0055–0069) |
| Production | Render web service; its start command runs `python manage.py migrate --noinput` **with no `lock_timeout`** (`render.yaml`). Neon PostgreSQL **17.11**. Health check `GET /healthz` |
| Detailed procedures | Neon: `SPARKLM_QPG96_NEON_REHEARSAL_PLAN.md`. Identity: `SPARKLM_QPG96_OPERATOR_IDENTITY_PRODUCTION_PLAN.md`. Census and cutover: `SPARKLM_QPG96_LEGACY_CENSUS_AND_CUTOVER_PLAN.md`. Reset: `SPARKLM_QPG96_PRODUCTION_QUESTION_BANK_RESET_PLAN.md` |

---

## 0. Owner checks before anything [no system change]

1. **Gemini (GR-143).** Rotation is complete and owner-confirmed (2026-12-12); do not rotate again. Confirm that the old key is deleted in the provider console and that Render holds the new key.
2. **Render environment.**
   - `JUDGE0_API_HOST = judge0-ce.p.rapidapi.com`.
   - No `JUDGE0_URL` override.
   - No `<ALIAS>_*` or `CANARY_*` variables (GR-196).
   - `SPARKLM_CANONICAL_SERVING` **unset** (D6 not decided).
   - `SPARKLM_OPERATOR_IDENTITY` **unset** until §5.1.
3. **Judge0 limits (GR-145).** Decide `JUDGE0_CPU_TIME_LIMIT=5` and `JUDGE0_MEMORY_LIMIT=256000`. These are the values the live canary used.

## 1. Release gates [AUTH: push and open a PR; nothing merges here]

1. **CI on the actual release commit (GR-208).** Push the branch and open a PR to `main`. Since QP-G96, every pushed branch except `backup/**` runs CI, and `dependency-audit.yml` re-runs the audit weekly. Make the checks required on `main` and have Render wait for them (GR-222, owner). Every job must be green:
   - backend: flake8, compileall, language registry, `pytest groups common`;
   - **dependency audit**, through `scripts/pip_audit_gate.py`. It refuses if any entry in `backend/pip-audit-exceptions.json` is expired or undocumented;
   - frontend: `npm ci`, typecheck, unit tests, build, production-config guard.

   The local reproduction of every job is in `SPARKLM_QPG96_TEST_EVIDENCE_INDEX.md`. It is not a substitute for the GitHub run.
2. **New dependency pins (GR-217).** The first deploy installs Django 5.2.20, DRF 3.18.3, Pillow 13.0.0 and pypdf 7.4.2 (replacing PyPDF2). It removes the unused `langchain` umbrella, and `langsmith ≥ 0.16.12` brings in `meteorjson` in place of `orjson`. Render's build log must show these versions.
3. **Owner reviews.**
   - Accept migration 0069 and its append-only trigger on `groups_operatoridentity`.
   - Decide B-1 (the Part B identity-table REVOKEs) and B-2 (census reads of the other new tables).
   - Decide B-4 (migrate manually first; see §3).
   - Decide GR-210 (the tracked census JSON).
4. **Learner-visible change to announce (GR-190).** After deploy, Elo gains ignore runtime and memory. Existing ratings are not recomputed.

## 2. Neon branch rehearsal [AUTH: Neon access]

Follow `SPARKLM_QPG96_NEON_REHEARSAL_PLAN.md` §3–§8 exactly:
- create a copy-on-write branch;
- connect through a non-default alias on the **direct** endpoint;
- run the steps in this order: 6.1 preflight → 6.2 plan → 6.3 migrate with the reviewed driver → 6.4 inventory → 6.5 verifier (schema) → 6.6 grants → 6.7 census REVOKEs **immediately** → 6.8 validation → 6.9 verifier (grants).

Also run `qpg96_sql/05_census_membership_preflight_readonly.sql` on the branch (GR-214). The hardened census refuses a census role that belongs to any other role. Archive every output labelled **NEON BRANCH**.

**GO for production only if** every item in plan §8 holds:
- production starts at leaf 0054;
- no lock timeout;
- each step takes under 60 s;
- inventory 17 / 50 / 21;
- verifier 6/6 and then 20/20;
- REVOKEs are idempotent;
- the ledger token is readable only by certify and oracle;
- the owner has decided B-1, B-2 and B-4.

## 3. Production sequence [AUTH: each numbered step separately]

The order is fixed (E-G96-01 / B-4). The census REVOKE cannot run before 0068 creates the ledger tables. The deploy must come last, so that Render's untimed `migrate` finds nothing to apply and no ledger row is ever written while the census can still read tokens.

1. **PITR point.** Record a Neon restore timestamp, or create a branch at that point.
2. **Quiet window.** Choose low learner traffic. Avoid 03:00–03:45 UTC (maintenance sweep at 03:17) and 17:00–17:45 UTC (question-bank validation at 17:15).
3. **Read-only preflight.** Run `00_preflight_readonly.sql` and `05_census_membership_preflight_readonly.sql`. STOP unless the results match the expected outputs.
4. **Migrate manually as the owner**, with the reviewed driver `docs/release/qpg96_sql/qpg96_branch_migrate.py` (`lock_timeout 5s`, `statement_timeout 15min`). The resulting leaf must be `0069`. A lock timeout rolls back the whole migration and stops; resume with `--resume` once the cause is gone.
5. **Grants, then census REVOKEs immediately.** Run `10_roles_and_grants.sql`, then `20_census_revokes.sql`: Part A, plus Part B if B-1 is approved.
6. **Validate.** Run `30_post_grant_validation.sql`, then `scripts/qpg96_neon_verify.py --stage migrations` (6/6) and `--stage grants` (20/20).
7. **Only now: merge the PR** with a merge commit; no force push and no history rewrite. Render deploys, and its `migrate` is a no-op.
8. **Post-deploy checks** (§6).

## 4. Rollback

- Restore the PITR point, or switch to the pre-migration branch. Use Render's rollback for the code, then revert through a PR.
- **Never migrate backwards.** The reverse guards (0056_qpg88, 0059, 0061, 0062, 0065, 0066, 0068, 0069) refuse once evidence exists.
- If the migration stopped part-way, it rolled back atomically. Fix the cause and `--resume`. Do not deploy in between.

## 5. After deploy — each a separate [AUTH]

1. **Operator identity (GR-106).** Per `SPARKLM_QPG96_OPERATOR_IDENTITY_PRODUCTION_PLAN.md`:
   - run `identity_00` … `identity_07`: per-person NOINHERIT logins, then mapping rows, then the policy initially OFF, then verification, then switch-on, then retiring the shared logins;
   - check `-c role=` on Neon's direct endpoint first;
   - three named people are needed for three-person review.
2. **Read-only historical census.** Per `docs/HISTORICAL_CENSUS_RUNBOOK.md`:
   - connect as the census role or a personal census login;
   - read-only REPEATABLE READ snapshot;
   - no role membership (§2 preflight);
   - archive the JSON (decision D96-08).

   **Status: NOT PERFORMED.**
3. **Legacy cutover (GR-115).** Per the cutover plan. Nothing is rewritten. Approvals made before versioning cannot be used for new promotions.
4. **First production certification.**
   - Needs `learnlm_certify_rw` and personal logins.
   - Budget: 36 submissions per language, with a hard cap.
   - Run it on a non-production alias first.

   **Status: NOT RUN.** The live canary was a local non-production database only.
5. **Question-bank reset (owner strategy).** **Retire, never delete**: a delete cascades into learner submissions (GR-212). The sequence is `preimage_capture` → freeze → `question_status --to RETIRED`. Owner decisions R1–R4 come first, and learners need a servable new bank before the old one is retired. **Status: NOT AUTHORISED.**
6. **Canonical serving.** `SPARKLM_CANONICAL_SERVING` stays OFF until:
   - D6 is decided;
   - an activation decision has been made;
   - at least one language is certified in production.

## 6. Health checks and smoke tests (after deploy)

1. `GET /healthz` → 200. Confirm the deployed commit in Render's dashboard: `/healthz` carries no build id (GR-209).
2. Migration leaf `0069`; `makemigrations --check` clean.
3. **Learner path.**
   - Open a published question, Run a trivial program, and Submit a correct one; it should be graded.
   - Judge0 must use POLL (`wait=false`), and RapidAPI should show no 4xx responses.
4. **PDF upload (GR-217, pypdf).** As a signed-in user, POST a small text PDF to `api/upload-pdf/`. Expect 200 with `total_chunks ≥ 1`.
5. `SPARKLM_CANONICAL_SERVING` unset, so no canonical question is served.
6. Error tracking: no new 500s for 30 minutes.

## 7. Post-deployment checklist

- [ ] CI green on the merged commit (GR-208)
- [ ] Render build log shows the GR-217 pins
- [ ] PITR point recorded and kept
- [ ] Leaf 0069; inventory 17 / 50 / 21; verifier 6/6 and 20/20
- [ ] Census REVOKEs applied before the deploy (Part B as decided)
- [ ] `/healthz` 200; learner Run/Submit OK; PDF upload OK
- [ ] Flags: canonical serving OFF; operator identity as planned
- [ ] Gemini: old key deleted and Render key updated (owner confirmation)

## 8. Production reseed

**None required, none authorised** (`SPARKLM_QPG96_PRODUCTION_RESEED_DECISION_REPORT.md`). New canonical questions enter only through the full chain: version, Oracle, quality gate, review, educational review, approval by a third person, certification, activation and D6.

---

### History

- **QP-G93 (d31be48):** first version. Leaf 0066, release candidate `3f60987`, 180-submission campaign budget.
- **QP-G94/G95:** header note only (leaf 0068).
- **QP-G96 (this version):**
  - leaf 0069;
  - corrected order (E-G96-01 / B-4), with the census REVOKE timing;
  - F-16 preflight (GR-214);
  - CI and dependency gates (GR-208 / GR-217);
  - the reset strategy (retire, never delete);
  - the live-canary status.
