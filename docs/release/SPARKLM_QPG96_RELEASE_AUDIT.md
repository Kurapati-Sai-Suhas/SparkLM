# SparkLM — QP-G96 Independent Security and Release Audit (Agent E, 2026-12-19)

**Scope.** Read-only audit of integrating the QP-G95 tree into `main` and deploying it. Inputs: `git` read commands in `wt-qpg96`, `git ls-remote origin`, the tracked tree at `2189221`, `register_qpg95.md` (GR-01..200), the runbook/preflight/owner checklist, `render.yaml`, `.github/workflows/*`, `studysphere-ai-11/vercel.json`.
**Not done (not authorised):** no push, merge, PR, deploy, Render/Neon/production access, Judge0 request, flag change or `manage.py`. `gh` is **not authenticated** on this machine, so no GitHub API call was made (branch protection is UNVERIFIED).
**Evidence labels:** TESTED LOCALLY · MOCKED · LIVE JUDGE0 · NEON BRANCH · PRODUCTION · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN.

---

## 1. Release candidate definition

| Item | Value |
|---|---|
| Candidate commit | `21892211cc294c04a91561774504b4e1627200cf` (`2189221`, "QP-G95: production-path closure …", 2026-12-19 13:49 +0530) |
| Candidate tree | `5980f6b67e1af22be3b82e90c17f80b094a32f5d` |
| Remote | `origin/qp/g95-production-path-closure` = `2189221` (verified with `git ls-remote`, 2026-12-19) |
| Base (`origin/main`) | `b90f0052be1d35d31a12750f1e31c1044880ebf7` ("Merge pull request #27: QP1 canonical question readiness"), verified with `git ls-remote` |
| Migration leaf | `groups/0068_qpg94_judge0_ledger` (production expected at `0054_contract_migration_action_class`, main's leaf; **[ASSUMPTION]** to verify on the Neon branch) |
| Local evidence | 8,003 tests pass on PG 15.4 and exact PG 17.11 (QP-G95 closure report) — TESTED LOCALLY. GitHub CI: NOT RUN on this code. |

If QP-G96 adds commits (docs, tests, canary patch) on `qp/g96-real-certification-release`, **that head becomes the candidate** and every gate in §5 that names a commit must be re-checked against it. Nothing below may be applied to a commit other than the one named at merge time.

## 2. Integration analysis

### 2.1 Ancestry and size
- `git merge-base --is-ancestor b90f005 2189221` → exit 0: **`main` can fast-forward to `2189221`** (no divergence; `origin/main` has not moved since PR #27).
- `git log --oneline b90f005..2189221`: **39 commits** (QP-L1 `ecbfee5` … QP-G95 `2189221`), including two already-merged local merges (`ba838ef`, `2759499`).
- `git diff --shortstat b90f005 2189221`: **324 files, +86,098 / −4,043.**
- Unchanged by the range: `render.yaml`, `.github/workflows/*`, `studysphere-ai-11/**` (frontend), `backend/requirements*.txt`, root `scripts/`. Changed config: `backend/LearnLM/LearnLM/settings.py` (operator aliases via `common/operator_aliases.py`, shared grading deadline), `backend/LearnLM/.env.example` (Judge0 host now `judge0-ce.p.rapidapi.com`).
- Deleted: legacy `update_db*.py` scripts and 9 files under `backend/LearnLM/scripts/`.

### 2.2 Migrations Render would apply
Render's start command (`render.yaml:22-26`) runs `python manage.py migrate --noinput` before `daphne`. From main's leaf `0054`, it would apply **16 migrations** in `groups` (no other app changes):

`0055_dcore_phase0_safety`, `0055_quality_run_question_review`, `0056_dcore_phase1_execution_provenance`, `0056_qpg88_evidence_guards`, `0057_dcore_phase3_versions_and_evidence`, `0058_dcore_audit_integrity_guards`, `0059_merge_qpg88_dcore` (merge), `0060_educational_review_checks`, `0061_dcore_reverse_guard`, `0062_operator_identity`, `0063_questionapproval_append_only`, `0064_phase5_certification_schema`, `0065_phase5_certification_guards`, `0066_qpg91_canonical_chain`, `0067_qpg94_activation`, `0068_qpg94_judge0_ledger`.

Character (code read, not run on Neon):
- Every `AddField` on an existing table is nullable or has a DB default; `AlterField`s are `on_delete`/choices/default changes. The schema is **expand-compatible** for the old code on paper — UNVERIFIED on Neon.
- **New CHECK constraints on existing tables** (0055q, 0056q, 0057, 0060, 0064, 0066) fail the migration if production rows violate them; only the Neon rehearsal can show that.
- **17 triggers**, including `BEFORE UPDATE ON groups_question` (trusted-content guard: content columns of `ORACLE_VERIFIED` rows only), `BEFORE DELETE ON groups_question`, and append-only guards on approvals, reviews, quality runs, runtime identity/observation and the ledger.
- `0056_dcore_phase1_execution_provenance` adds 9 columns plus an FK and its index on the **range-partitioned** `groups_codesubmission` (lock-timing risk, runbook §2.4).
- SECURITY DEFINER functions in 0062 (three) and 0067 (one) are **owned by whichever login runs `migrate`**.
- Forward `RunPython` steps are all no-ops; the reverse steps of 0056q, 0059, 0061, 0062, 0065, 0066 and 0068 **refuse** once evidence exists.

### 2.3 Unrelated or unfinished content in the range
| Item | Assessment |
|---|---|
| `ada504f` "WIP (UNVERIFIED) QP-G95 checkpoint … backup only" and `cf4297e` "wip(rc) …" | Intermediate commits. The deployed tree is `2189221`'s, so neither is deployed on its own. A fast-forward would put them on `main`'s first-parent line; a merge commit keeps them off it (§2.4). |
| `docs/release/qpg95_agent_reports/*` (8 files, including `COMMON_RULES.md`) | Process records, not code. `COMMON_RULES.md:4-5` contains absolute local paths, including the owner's Windows user name, in a **public** repository. This is already public on the pushed branch. Hygiene only (E-G96-06). |
| Secret scan (Gemini/Groq/NIM/OpenAI key shapes, Neon connection URIs) over the tree at `2189221` | 0 matches. Only `.env.example` files are tracked. TESTED LOCALLY (pattern scan, values never printed). |
| Untracked `backend/LearnLM/groups/test_qpg96_canary_patchcheck.py` in `wt-qpg96` | QP-G96 Agent A work in progress. It is not part of `2189221`. |

### 2.4 Recommended merge strategy
- **Repository convention.** PRs #25, #26 and #27 are two-parent merge commits whose committer is `GitHub`, with a custom title ("Merge pull request #NN: …"). They were merged with GitHub's **"Create a merge commit"**. `main`'s first-parent history consists of merge commits.
- **Recommendation: open a PR** (head `qp/g95-production-path-closure` at `2189221`, or the QP-G96 head) **into `main`** and merge it with **"Create a merge commit"**. Do not squash, rebase or fast-forward.
  - A PR is the only way `ci.yml` runs on this code before it reaches `main`. It triggers on `pull_request` to `main` and has never run on any of these 39 commits (E-G96-03).
  - Squash or rebase would rewrite or orphan `2189221`, `53f1c6f`, `3f60987` and the other hashes that the register, evidence indexes and reports bind to.
  - A merge commit keeps the WIP commits off `main`'s first-parent line. Its tree equals the candidate tree as long as `main` is still `b90f005` (check: `git rev-parse origin/main^{tree}` = `5980f6b6…`).
- A fast-forward is technically possible. It is **not recommended**: it skips CI before landing, and it breaks the PR-merge convention.

## 3. Deploy-trigger verification

| Trigger | What the repo says | Verified? |
|---|---|---|
| **Render** `sparklm-api` (`render.yaml:7-27`) | `runtime: python`, `plan: free`, `region: virginia`, `rootDir: backend`; build `pip install -r requirements.txt && cd LearnLM && python manage.py collectstatic --noinput`; start `cd LearnLM && python manage.py migrate --noinput && python manage.py ensure_submission_partitions && daphne -b 0.0.0.0 -p $PORT LearnLM.asgi:application`; `healthCheckPath: /healthz`. **No `branch:` and no `autoDeploy:` key**, so the branch and auto-deploy setting come from the Blueprint/dashboard. The usual default is auto-deploy on commit to the repository's default branch, `main`. | Branch, auto-deploy mode (on commit vs after checks pass), zero-downtime behaviour on the free plan, and current env vars: **UNVERIFIED** (dashboard only). |
| **GitHub CI** `ci.yml` | `on: push` and `pull_request` to `main` (`ci.yml:3-7`). Jobs: `backend-tests` (`ankane/pgvector:latest`, unpinned PG; `pytest groups common`), `dependency-audit` (`pip-audit --strict` with two `--ignore-vuln` whose recorded **EXPIRES: 2026-10-01** has passed, `ci.yml:109,116`), `frontend-build`, and `deployment-smoke` (push to `main` only, `continue-on-error: true`, `ci.yml:203-208`). **CI does not gate Render.** It runs in parallel with the deploy. | Not run on this code. |
| **GitHub scheduled jobs** | `maintenance.yml` (cron `17 3 * * *` UTC → `manage.py run_maintenance`) and `question-bank-validation.yml` (cron `15 17 * * *` UTC → `validate_question_bank`, then `reconcile_hidden_tests --limit 25`, which makes **live Judge0** calls through `groups.coding_views._run_on_judge0`). Both check out the **default branch** and connect to **production** with repository secrets. After the merge they run the new code, regardless of Render's deploy state (E-G96-02). | Repository secrets (including whether `JUDGE0_API_KEY` there is the rotated key): **UNVERIFIED**. |
| **GitHub** `keepalive.yml` | Pings `/healthz` only. | — |
| **Vercel** (`studysphere-ai-11/vercel.json`) | Vite SPA, rewrites, CSP, no `git` block, so the dashboard's production branch (normally `main`) deploys on push. The range changes **no** frontend file, so the merge rebuilds an identical SPA. Pushed `qp/*` branches may already have made Vercel preview builds, which are harmless. | Production branch: **UNVERIFIED**. |
| **Branch protection on `main`** | `gh api repos/Kurapati-Sai-Suhas/SparkLM/branches/main/protection` was **not called**: `gh auth status` → "You are not logged into any GitHub hosts". | **UNVERIFIED.** The owner can check in Settings → Branches. |

**Which commit would deploy.** With a PR merge commit `M` on `main`, Render builds `M`, whose tree is `5980f6b6…` = `2189221`. With a fast-forward, Render builds `2189221` itself.

**What happens at startup (from `render.yaml`):**
1. Build: `pip install` (unchanged requirements) and `collectstatic`.
2. Start: `migrate --noinput` applies 0055…0068 as the Render `POSTGRES_USER`, one transaction per migration.
3. Then `ensure_submission_partitions`, then `daphne`.
4. Render's health check `GET /healthz` returns 200 if one DB query succeeds (`common/health.py`). It reports **no build id and no migration state** (GR-35, E-G96-04).

If any migration fails, the start command exits. Earlier migrations in the chain **stay applied**, and the previous instance keeps serving on a partially migrated schema (assuming Render's standard keep-previous-on-failed-deploy behaviour, UNVERIFIED on the free plan).

**What cannot be verified without dashboard access:**
- Render: the deploy branch and auto-deploy mode; env vars, including the GR-196 check that no `<ALIAS>_*`/`CANARY_*` variable is set, flags OFF, `JUDGE0_*`, and the Gemini key update (GR-143); which login `POSTGRES_USER` is (must own the `groups_*` tables); rollback availability; deploy logs.
- Neon: PITR window on the current plan; production migration leaf.
- GitHub: branch protection and required checks; repository secrets.
- Vercel: production branch.

## 4. Security re-audit of `2189221` against GR-01..200

### 4.1 Open Critical/Major items that block a production deploy of the code
| GR | Why it blocks | State |
|---|---|---|
| **GR-158** (Major) | Learner grading now always sends 5.0 s / 256,000 KB. If the provider's maxima are lower, every learner submission is rejected after deploy. | `runtime_identity --check` (7 unbilled GETs) NOT RUN — OWNER APPROVAL REQUIRED |
| **GR-88 / GR-107** (Major) | 16 migrations, 17 triggers and new CHECKs have never run on Neon or a copy of production data. | Neon rehearsal NOT RUN |
| **GR-183** (Major) | Default privileges give `learnlm_census_ro` SELECT on the new ledger tables, including provider tokens. | REVOKE prepared, not applied. Sequencing fixed in E-G96-01 |
| **GR-143** (Critical) | Exposed Gemini key. Rotation is owner-confirmed (2026-12-12). Deletion of the old key and the Render update await owner confirmation. | OWNER APPROVAL REQUIRED (confirmation only; no new rotation) |
| **GR-196 / GR-185** (Minor, deploy-fatal) | A partial or invalid `<ALIAS>_*`/`CANARY_*` variable on Render stops settings from loading (`settings.py:340-343`), so the site is down on deploy. | Render env check NOT RUN |

### 4.2 Open items that block the canonical workflow on production but not the code deploy
- **GR-11, GR-10, GR-139:** no language is Judge0-certified; canary NOT RUN.
- **GR-134, GR-106, GR-186:** per-person logins not created; `-c role=` on the Neon direct endpoint is unverified; legacy shared logins remain until NOLOGIN.
- **GR-130, GR-97:** legacy cutover and census.
- **GR-155 and GR-156:** done in code; roles not applied.

### 4.3 Open items that are not deploy blockers
- Research-validity items: GR-01/02/05/13/14/15/20/164/190/191/192/193.
- Owner decisions on behaviour: GR-187 (custom-wrapper questions lose their wrapped language for learners on deploy), GR-197 (legacy quality runs and approvals become stale on deploy).

**Deploying closes two production Majors.** GR-16 (the coach webhook leaks hidden outputs) and GR-17 (provider statuses graded as WA) are fixed only by deploying.

### 4.4 Permissions and token restrictions
- **Ledger tokens (GR-159/189/195):** only the certification and Oracle lists can read `groups_judge0ledgerevent.token`. Every other gated role carries `LEDGER_TOKEN_DENY`. The census role has **no gate**, so the REVOKE is its only control (GR-195).
- **Who writes the ledger:** grep shows only operator code writes it (`certify_language`, `oracle_execute`, `quality_gate`, `judge0_ledger`, `scripts/qpg95_canary_campaign.py`), never a web request. The tables are therefore **empty** until the first operator run.
- **Deny-lists and column grants:** deny-lists check column-level grants (GR-179). Every deny-list forbids UPDATE, DELETE and TRUNCATE on the ledger (GR-175).
- **0067:** revokes EXECUTE on `groups_lock_question_for_activation` from PUBLIC.
- **0062 (E-G96-09):** the three SECURITY DEFINER helpers keep the default PUBLIC EXECUTE. They have a pinned `search_path` with `pg_temp` last, and expose only the enforcement flag and the caller's own mapping.

### 4.5 Operator identity plan risks
- **GR-184:** the operator is resolved on `default` whatever `--alias` is used. On an operator machine `default` is production.
- **GR-186:** legacy shared logins stay valid until service roles are NOLOGIN.
- **Neon direct endpoint:** `-c role=` and `session_user` behaviour there is unverified (GR-156).
- **E-G96-07:** QP-G95 now refuses any legacy alias whose `<ALIAS>_USER` equals the web login (`common/operator_aliases.py:201-205, 384`). An operator `.env` set up that way fails to load settings for **every** `manage.py` command, read-only ones included. This fails closed, but it is undocumented as a migration note.
- **Clock skew (GR-170):** NTP is required on operator hosts.

### 4.6 Canary safety boundaries (`scripts/qpg95_canary_campaign.py`)
The live stage needs all of the following:
- the exact phrase `"QP-G95 canary 298"` together with `SPARKLM_CANARY_LIVE=1` (lines 31-36, 109-117);
- a campaign ceiling of 298;
- databases named neither `neondb` nor anything on a `neon.tech` host;
- loopback-only connections, with libpq redirection variables cleared and the client-resolved address checked (GR-198);
- the marker on the canary database;
- `default` = `canary`.

E-G96-08 (Nit): `verify_campaign_target` silently skips `assert_non_production` on `ImportError` (lines 463-466). The script's own name, host and marker checks (lines 472-518) still refuse production, so this is defence in depth only.

### 4.7 Settings fail-closed hazard on Render (GR-185/196)
`DATABASES.update(build_operator_aliases(os.environ, …))` runs at settings import (`settings.py:340-343`). Any problem raises `ImproperlyConfigured` in the web process, the Render build's `collectstatic`, and the GitHub scheduled jobs. Render must carry **no** `REMEDIATE/PREIMAGE/HIDDENTEST/CONTRACT/BOILERPLATE/ORACLE/APPROVE/PROMOTE/STATUS/VERSION/CERTIFY/EDUCATE/ACTIVATE_*` and **no** `CANARY_*` variable. This is UNVERIFIED and must be checked in the dashboard before merging. A failure here is likely to fail the **build** (`collectstatic` loads settings) before any migration. That is the safer failure mode, but it is still a failed deploy.

### 4.8 Census REVOKE timing (GR-183) and the ordering defect (E-G96-01)
The owner checklist orders "roles and grants … right after 0068" (Step 4.2) **before** "release-branch push/merge" (Step 4.4) (`SPARKLM_QPG95_OWNER_ACTION_AND_CANARY_CHECKLIST.md:72-74`). With Render auto-migrating, 0068 and every new table exist only **after** the merge, so grants on new tables and the REVOKE cannot precede it.

Two safe orders:
- **(A, preferred, = runbook §4.3 "manual-first"):** take a PITR point → the owner runs `migrate` manually as the table-owner login with `lock_timeout` → immediately run the REVOKE and the grants, then verify → merge, after which Render's `migrate` is a no-op.
- **(B):** merge and auto-migrate → run the REVOKE before **any** ledger-writing operator command. This is safe because the ledger is empty until then (§4.4).

Either way, verify with `SELECT has_table_privilege('learnlm_census_ro','groups_judge0ledgerevent','SELECT'), has_table_privilege('learnlm_census_ro','groups_judge0ledgerrun','SELECT');`, which must return `f, f`.

Optional engineering hardening (needs review, not applied): put a role-conditional `REVOKE` in a follow-up migration (`DO $$ … IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='learnlm_census_ro') …`) so that no manual step is needed.

### 4.9 New findings (QP-G96 Agent E)
| ID | Severity | Finding | Location | Recommendation |
|---|---|---|---|---|
| E-G96-01 | **Major** (procedure) | The REVOKE and the grants on tables created by 0055–0068 are ordered before the merge that creates those tables. | `SPARKLM_QPG95_OWNER_ACTION_AND_CANARY_CHECKLIST.md:72-74` | Use order A or B (§4.8). The QP-G96 procedure (§6) uses A. |
| E-G96-02 | Minor | Scheduled workflows run `main` HEAD against **production** with repository secrets, independent of Render. After the merge, a run that starts before Render finishes migrating runs new code on the old schema. `reconcile_hidden_tests` bills Judge0 daily (up to 25 problems × cases × 2) outside the ledger and budget, and now always sends limits (GR-158). | `.github/workflows/maintenance.yml:31,75`; `question-bank-validation.yml:34,103-105` | Merge outside 03:00–03:45 and 17:00–17:45 UTC (or disable both workflows for the window). The owner should confirm the GitHub `JUDGE0_API_KEY` secret is the rotated key and accept the recurring spend. |
| E-G96-03 | **Major** (gate) | CI has never run on the 39 commits. `pip-audit` ignore expiries (2026-10-01) have passed, so `dependency-audit` may be red for new advisories. The CI PG image is unpinned (`ankane/pgvector:latest`). | `ci.yml:3-7,16,109,116` | Use a PR and require green `backend-tests`, `frontend-build` and `dependency-audit` (or an explicit re-justification). |
| E-G96-04 | Minor | `/healthz` exposes no build id or migration leaf (GR-35), so the deployed commit can be proved only from the Render dashboard or API. | `common/health.py:1-40` | Use the Render "Deploy live" event for commit `M`, plus a read-only leaf query (§6). |
| E-G96-05 | Minor | `render.yaml` sets no `branch`/`autoDeploy`. A failed migration mid-chain leaves earlier migrations applied while the old code serves. | `render.yaml:7-27` | The owner confirms the dashboard settings. Order A surfaces migration failures before any code change. |
| E-G96-06 | Minor (hygiene) | WIP commits are in the range. `qpg95_agent_reports/COMMON_RULES.md` exposes local absolute paths and the OS user name in a public repo. | `docs/release/qpg95_agent_reports/COMMON_RULES.md:4-5` | Use a merge commit (keeps WIP off first-parent). The owner decides whether to replace the paths with placeholders in a docs commit before the PR. |
| E-G96-07 | Minor | New fail-closed rule: a legacy alias whose `<ALIAS>_USER` equals the web login is refused, which breaks every `manage.py` on that machine. | `common/operator_aliases.py:201-205,384` | Add it to the operator migration notes (OPERATOR_IDENTITY §7). Check operator `.env` files before updating them. |
| E-G96-08 | Nit | The canary skips `assert_non_production` on `ImportError`. | `scripts/qpg95_canary_campaign.py:463-466` | Make it a refusal. Not required: the independent checks hold. |
| E-G96-09 | Nit | 0062 SECURITY DEFINER helpers keep PUBLIC EXECUTE. | `groups/migrations/0062_operator_identity.py:55-67` | Accept and document, or REVOKE from PUBLIC and GRANT to the operator roles in a later migration. |
| E-G96-10 | Minor (docs) | The production runbook is stale: candidate `3f60987`, leaf `0066`, and "no activation writer exists" (§9). A superseded banner exists. | `SPARKLM_PRODUCTION_DEPLOYMENT_RUNBOOK.md:6,29,77,83,91` | Follow §5–§7 of this document for main integration. |

No new Critical finding. No secret was found in the tree.

## 5. Gate checklist for `main` (status 2026-12-19)

| # | Gate | Needed for | Status |
|---|---|---|---|
| G0 | Candidate commit named and frozen (§1); `origin/main` still `b90f005` | merge | `2189221` named; `origin/main` = `b90f005` verified 2026-12-19. Re-check at merge. |
| G1 | **Neon branch rehearsal**: 0055→0068 with `lock_timeout`, durations, CHECKs pass on real data, trigger inventory, SECURITY DEFINER owners, old code (`b90f005`) smoke-tested on the migrated branch | merge | **NOT RUN** (OWNER APPROVAL REQUIRED) |
| G2 | **Grants + REVOKEs ready**: exact SQL reviewed; applied on the Neon branch; validation queries pass; production order per §4.8 | merge (order A) / first operator run (order B) | **NOT RUN** (SQL prepared in QP-G96, DOCUMENTED ONLY) |
| G3 | **Identities validated**: per-person NOINHERIT logins, `-c role=` on the Neon direct endpoint, `(session_user, current_user)` check | production operator writes (not the code deploy) | **NOT RUN** |
| G4 | **Provider limits check** (`runtime_identity --check`, 7 unbilled GETs, GR-158) passes | merge (deploy-blocking) | **NOT RUN** (OWNER APPROVAL REQUIRED) |
| G5 | **Canary** (≤ 298 billed) passes in all five languages | canonical activation (not the code deploy) | **NOT RUN** (OWNER APPROVAL REQUIRED) |
| G6 | **Release tests**: local full suite on PG 15 and 17.11 (done for `2189221`, TESTED LOCALLY); GitHub CI green on the PR; QP-G96 head re-run if changed | merge | Local: done for `2189221`. CI: **NOT RUN** |
| G7 | **PITR confirmed**: Neon restore window covers the deploy; restore point recorded immediately before migrating | merge | **NOT RUN** (UNVERIFIED plan window) |
| G8 | **Deployment plan approved** by the owner, including: Render env check (no alias/canary vars, flags OFF, Judge0 host/key, no `JUDGE0_*_LIMIT`); GR-143 confirmations; branch protection reviewed; merge window chosen (E-G96-02) | merge | **NOT RUN** (OWNER APPROVAL REQUIRED) |

## 6. Safe main-integration procedure (for the owner, after authorisation; no force anywhere)

**Pre-checks (read-only, operator machine):**
```
git fetch origin
git rev-parse origin/main                                  # must be b90f0052be1d35d31a12750f1e31c1044880ebf7
git rev-parse origin/qp/g95-production-path-closure        # must be the candidate (2189221… or the QP-G96 head)
git merge-base --is-ancestor origin/main <CANDIDATE>; echo $?   # must be 0
git rev-parse <CANDIDATE>^{tree}                           # record (2189221 → 5980f6b67e1af22be3b82e90c17f80b094a32f5d)
```
If the candidate is a new QP-G96 commit: `git push origin qp/g96-real-certification-release`. That is a plain push of a new branch. Never use `--force`.

**Steps:**
1. **PR and CI.** Open a PR from the candidate branch into `main` (GitHub UI, or `gh pr create --base main --head <branch>`). Wait for `backend-tests`, `frontend-build` and `dependency-audit` to pass. Do **not** merge yet.
2. **Render env check (dashboard, read).** Run §4.7 and preflight §1.
3. **G4 provider limits check.** Run it as authorised. NO-GO if it fails.
4. **PITR point.** Record a Neon restore point or branch and its timestamp (G7).
5. **Manual-first migration (order A).** On the operator machine, set `POSTGRES_*` to the **table-owner login that Render uses**, for this one shell only. Then run:
   ```
   PGOPTIONS="-c lock_timeout=5s -c statement_timeout=15min" python manage.py migrate groups 0068_qpg94_judge0_ledger --noinput
   ```
   This is the only step that uses the production default alias on purpose. Record each migration's duration. On any failure: stop, do not retry blindly, and go to §7.
6. **Grants and REVOKEs, then verify.**
   - Apply the reviewed `docs/release/qpg96_sql/` grant file, including `REVOKE ALL ON groups_judge0ledgerrun FROM learnlm_census_ro; REVOKE ALL ON groups_judge0ledgerevent FROM learnlm_census_ro;`.
   - Run the validation queries (`docs/PRODUCTION_ROLES_AND_GRANTS.md` §6). The census-role ledger check must return `f, f`.
   - The old code (`b90f005`) is now serving on the new schema. Keep this window short, and smoke-test `/healthz` and one learner page.
7. **Merge.** Outside 03:00–03:45 and 17:00–17:45 UTC, merge the PR with **"Create a merge commit"** (title `Merge pull request #NN: QP-G95/96 production-path release`). From the CLI, the equivalent is `gh pr merge <NN> --merge --match-head-commit <CANDIDATE>`.
8. **Verify the remote hash.**
   ```
   git fetch origin
   git rev-parse origin/main^1          # = b90f0052be1d35d31a12750f1e31c1044880ebf7
   git rev-parse origin/main^2          # = <CANDIDATE>
   git rev-parse origin/main^{tree}     # = recorded candidate tree
   ```
9. **Verify the Render deploy (dashboard).**
   - The deploy event shows commit `origin/main` (`M`) and reaches "live".
   - Logs show `migrate`: "No migrations to apply" under order A, or 0055…0068 under order B.
   - `ensure_submission_partitions` runs, then daphne starts.
   - No `ImproperlyConfigured` in the build or start logs.
10. **Health checks.**
    - `curl -s -o /dev/null -w "%{http_code} %{time_total}\n" https://sparklm-api.onrender.com/healthz` returns 200. A cold start can take about 93 s.
    - `…/healthz?ops=1` returns 200.
    - Read-only leaf query (census role): `SELECT name FROM django_migrations WHERE app='groups' ORDER BY id DESC LIMIT 1;` returns `0068_qpg94_judge0_ledger`.
    - Trigger inventory query per the runbook §2.5, plus the ledger triggers and the 0067 function.
    - Flags unset: canonical serving OFF and operator identity OFF.
    - The `deployment-smoke` job on the push commit passes. It is non-blocking, so read its result.
    - Vercel production deployment of `M` is Ready.
    - One learner Run and one Submit on a published legacy question. These are **billed Judge0** calls (about 2), so authorise them explicitly. Provenance shows `cpu_time_limit 5.0`.
    - No new 500s for 30 minutes.
11. **Order B only (if A was not used):** run step 6 immediately after step 9, before any `certify_language`, `oracle_execute`, `quality_gate`, `judge0_ledger` or canary run.

## 7. Rollback

- **Never migrate backwards.** The reverse guards (0056q, 0059, 0061, 0062, 0065, 0066, 0068) refuse once evidence exists, and reversing would destroy evidence.
- **Migration fails (step 5, or Render under order B).** Stop. The DB is partially migrated, with each migration atomic. The old code keeps serving on an expand-compatible schema; G1 must prove this. Decide between:
  - fixing forward in a reviewed change, or
  - **restoring the PITR point** (Neon restore or branch switch to the step-4 timestamp). This loses every write made after that point, so record the time.
- **New code misbehaves after the merge.**
  1. In the Render dashboard, roll back to the previous deploy (`b90f005`). The schema stays at 0068. The old code on the new schema must already have been shown to work in G1.
  2. If data integrity is in doubt, restore the PITR point **as well**.
  3. Then restore `main` through a **revert PR** (`git revert -m 1 <M>`, reviewed, merged normally). Never force-push `main`.
  4. A revert redeploys the old code, whose `migrate` sees the unknown applied migrations 0055–0068. Its exact behaviour is UNVERIFIED and must be rehearsed on the Neon branch in G1.
- **Settings fail to load (GR-196).** Remove the offending variable on Render and redeploy the same commit. No DB action is needed.

## 8. Verdict

**GO/NO-GO for `main` today: NO-GO.**

Blockers:
- G1 Neon rehearsal NOT RUN.
- G2 grants and REVOKEs not applied, and their ordering needs correcting (E-G96-01).
- G4 provider limits check NOT RUN (GR-158; deploy-fatal if the provider maxima are lower).
- G6 CI never run on this code (E-G96-03).
- G7 PITR not confirmed.
- G8 deployment plan not approved, including the Render env check (GR-196) and the GR-143 owner confirmations (old-key deletion, Render key update).
- Branch protection and the Render/Vercel deploy settings are UNVERIFIED.

G3 (identities) and G5 (canary) do not block the code deploy. They block every production canonical/operator write and any activation.

The code itself raises no blocking security defect. The integration is mechanically clean: a fast-forward is possible and there is no frontend or dependency change. The recommended path is a PR with a merge commit, after G1, G2, G4, G6, G7 and G8.
