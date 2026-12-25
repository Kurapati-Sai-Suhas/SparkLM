# SparkLM QP-G96 — Owner Action Checklist

**Date:** 2026-12-25. Every item needs the owner, either to do it or to authorise it explicitly. Authorising one item does not authorise the next. Items are in the order they unblock each other.

## A. Confirmations and decisions (no system change)

- [ ] **A1. Gemini (GR-143).** Confirm that the old key is deleted in the provider console and that Render holds the new key. Rotation is complete; do not rotate again.
- [ ] **A2. Migration 0069 (GR-203).** Review and accept it:
  - it allows several active personal logins per staff account;
  - it adds an append-only trigger on `groups_operatoridentity`: no re-pointing, renaming or deleting, and a mapping can be revoked only once.
- [ ] **A3. B-1 (GR-207).** Approve or decline `20_census_revokes.sql` **Part B**, which stops the census and pilot roles reading the operator-identity tables. If declined, the documented §6.2 check fails on production.
- [ ] **A4. B-2.** Should the census keep reading the other new tables (execution failures, idempotency keys, adequacy reports)?
- [ ] **A5. B-4 / E-G96-01.** Accept that production migrates **manually first**, with the reviewed driver, in a quiet window, and that merge/deploy comes last.
- [ ] **A6. GR-210 / D96-08.** May the production census aggregate JSON be tracked in the public repository?
- [ ] **A7. Three named people** for author, reviewer and approver (three-person review), plus their personal login names (GR-204).
- [ ] **A8. GR-190 (learner-visible).** Accept that, after deploy, Elo gains ignore runtime and memory, with existing ratings not recomputed. Decide whether to tell learners.
- [ ] **A9. GR-206.** The XAI radar still shows runtime-derived Time/Space scores. Should it be redesigned in QP-G97?
- [ ] **A10. GR-217 (new dependencies).** Note:
  - the first deploy installs Django 5.2.20, DRF 3.18.3, Pillow 13.0.0 and pypdf 7.4.2;
  - it drops the unused `langchain` umbrella;
  - `meteorjson` (Trail of Bits' maintained fork of orjson; maintenance window to **2027-05-31**) replaces `orjson`;
  - the one audit exception (Pillow ImageMath, unused by SparkLM) **expires 2027-03-31**. The gate fails after that, or earlier if Pillow publishes a fix, until Pillow is upgraded or the exception re-justified;
  - the gate also enforces a **meteorjson sunset on 2027-05-31**. Before then, approve replacing the LangChain splitter (QP-G97) or a move to whatever langsmith then uses.

## B. GitHub and CI

- [x] **B1. Authorise pushing** `qp/g96-real-certification-release` (a feature branch, not `main`). **Done 2026-12-25:** `9ea2795` pushed; that push alone ran CI, and run 51790162615 was green (GR-208 closed).
- [x] **B1b. Evidence and documentation commits.**
  - `d841a0a` (documents only) was pushed with your authorisation on 2026-12-25; CI run 51795156810 green on it.
  - `48abf00` and `3cca57a` (reset reconciliation, roadmap, GR-225, your bank decision) followed in one push; CI run 51799726068 green.
- [ ] **B2. Open the PR to `main`** (no merge). The lead has prepared the title and description; `gh` is not logged in on the lead's machine, so you open it on GitHub. CI must be green on every job. **Its own CI run formally closes E-G96-03 (GR-225).** Merging waits for C and D.
- [ ] **B3. Make the gates actually gate (GR-222).**
  - In GitHub branch protection for `main`, require exactly these check names: `Backend Tests (pytest + Postgres)`, `Dependency Audit (pip-audit)` and `Frontend Vite Build`. A required check whose name never reports blocks every PR.
  - Do **not** require `Dependency Audit (scheduled)`: it never runs on pull requests.
  - In Render, deploy only after checks pass (Blueprint `autoDeployTrigger`; confirm the field name in Render's documentation). Today Render likely deploys every commit to `main` without waiting for CI.
- [ ] **B4. Keep the weekly audit alive.** GitHub disables scheduled workflows after 60 days with no repository activity on public repositories. If that happens, re-enable `Scheduled Dependency Audit` or run it by hand.
- [ ] **B5. Restore the disabled production schedules (GR-224, pre-existing).** Since 2026-12-01, GitHub has disabled these for inactivity:
  - `Keep production warm`;
  - `SparkLM Maintenance`, whose "Run maintenance" step failed on every run from 2026-11-02;
  - `SparkLM Question Bank Validation`, whose "Validate hidden-test coverage" step failed on every run from 2026-11-01.

  Find and fix the two failures, then re-enable all three in the repository's Actions tab. The warm-keeper can be re-enabled on its own.

## C. Neon branch rehearsal (NOT RUN; plan `SPARKLM_QPG96_NEON_REHEARSAL_PLAN.md`)

- [ ] **C1.** Create a copy-on-write branch of production and set up the non-default alias on the **direct** endpoint. Passwords are typed by you, never sent in chat.
- [ ] **C2.** Authorise plan §6 on the branch:
  1. preflight;
  2. migrate with the driver;
  3. inventory;
  4. verifier;
  5. grants;
  6. census REVOKEs;
  7. validation;
  8. verifier again.
- [ ] **C3.** Run `05_census_membership_preflight_readonly.sql` on the branch (GR-214).
- [ ] **C4.** Optional: the identity SQL and the census sizing on the branch.
- [ ] **C5.** Go/no-go against plan §8; archive the outputs labelled **NEON BRANCH**.

## D. Production (each step separately; runbook §3)

- [ ] **D1.** Record a PITR point.
- [ ] **D2.** Choose a quiet window (avoid 03:00–03:45 and 17:00–17:45 UTC).
- [ ] **D3.** Run the read-only preflights `00_…` and `05_…`.
- [ ] **D4.** Migrate manually to 0069 with the driver.
- [ ] **D5.** Run `10_roles_and_grants.sql`, then **immediately** `20_census_revokes.sql`.
- [ ] **D6.** Run `30_…` and the verifier (6/6, then 20/20).
- [ ] **D7.** Merge the PR with a merge commit. Render deploys, and its `migrate` is a no-op.
- [ ] **D8.** Post-deploy checks (runbook §6), including the PDF upload smoke test.

## E. After deploy (each separately)

- [ ] **E1. Operator identity:**
  1. create the personal NOINHERIT logins;
  2. check `-c role=` on the direct endpoint;
  3. write the mapping rows;
  4. verify with the policy OFF;
  5. switch it on;
  6. retire the shared logins.
- [ ] **E2. Production census,** run once (NOT PERFORMED so far).
- [ ] **E3. Legacy cutover** per the plan (NOT PERFORMED so far).
- [ ] **E4. First production certification:** the certify role, budgeted with a hard cap (NOT RUN so far).
- [x] **E5. Question-bank strategy: decided 2026-12-25, "Retire + fresh bank first"** (planning decision; execution still needs its own authorisation). See `SPARKLM_QPG96_QUESTION_BANK_RESET_RECONCILIATION.md` §7, which includes R1–R4.
  - D-A1/D-A2 **accepted**: "clear" = retire, with pipeline records kept as inert history (no physical deletion).
  - D-A3 **accepted**: retire only after the fresh canonical bank is ready and eligible for serving.
  - D-A4 **accepted**: build the reversible withholding switch first.
  - D-A5 **accepted**: demote the six legacy-trusted questions.
- [ ] **E5b. D-A6:** set the minimum coverage of the fresh bank (questions per topic and language) before the switch-over.
- [ ] **E6. D6:** the canonical serving decision. `SPARKLM_CANONICAL_SERVING` stays OFF until then.

## Already done (no action needed)

- Gemini rotation (2026-12-12).
- Judge0 key rotation; live canary 5/5 PASS on a local non-production database; 220 of 298 possibly billed submissions used.
- QP-G94 `53f1c6f` and QP-G95 `2189221` are on GitHub as feature branches; `main` is untouched.
- QP-G96 release commit `9ea2795` and evidence commit `d841a0a` are on `qp/g96-real-certification-release`. GitHub Actions on `9ea2795` is green (run 51790162615; GR-208 closed).
